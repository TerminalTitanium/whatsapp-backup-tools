"""Device report scope, historical source evidence, and preserved attachment provenance."""

import csv
import json
import sqlite3
from contextlib import closing

from tests.archiver.test_offline_forward import _row
from wab_archiver import offline_attachments, offline_reports, preservation


def _index(target):
    target.mkdir(parents=True)
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as db, db:
        offline_attachments.create_tables(db)


def _selection(snapshot="first"):
    return {
        "account": "A",
        "media_roots": ["whatsapp"],
        "base": {
            "device": "phone",
            "local_path": "databases/whatsapp/msgstore.db",
            "snapshot": snapshot,
            "sha256": ({"first": "a", "second": "b", "third": "c"}[snapshot]) * 64,
        },
    }


def _capture_manifest(device, owner="B"):
    folder = device / "snapshots" / "first"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(
        json.dumps(
            dict(
                format=1,
                kind="wab-device-capture",
                snapshot="first",
                device={"label": "phone"},
                roots=[],
                status="complete",
                finished_at="now",
                databases=[],
                base_confirmations={"base": {"account": owner}},
            )
        )
    )


def _peer(target, device):
    (target / ".wab-import").mkdir(parents=True)
    (target / ".wab-import/state.json").write_text(
        json.dumps(
            dict(
                format=1,
                device=device,
                account=target.name,
                pending=None,
                history=[
                    {
                        "base": {"device": device, "sha256": "b" * 64},
                        "receipt": "import-old",
                        "media_roots": ["whatsapp-business"],
                    }
                ],
            )
        )
    )


def _rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _run(root, db=None, gaps=(), refs=(), run="import-1", complete=True):
    device = root / "sources/phone"
    directory = device / "logs" / run
    directory.mkdir(parents=True, exist_ok=True)
    return offline_reports.write_media_reports(
        directory,
        device,
        root / "wab/A",
        "A",
        db or _selection(),
        gaps,
        refs,
        processing_complete=complete,
    )


def _gap(path="Media/old.jpg", **changes):
    return {
        "message_id": 12,
        "kind": "extended",
        "media_row_id": 3,
        "from_me": 0,
        "sender_jid": "444@s.whatsapp.net",
        "chat_jid": "123@g.us",
        "stanza_id": "native-key",
        "attachment_identity": '["native","old"]',
        "file_path": path,
        "outcome": "missing",
        "counted_missing": True,
        "reason": "Source unavailable",
        **changes,
    }


def test_cross_account_legacy_references_scope_and_failure_evidence(tmp_path):
    device = tmp_path / "sources/phone"
    device.mkdir(parents=True)
    _index(tmp_path / "wab/A")
    other = tmp_path / "wab/B"
    _peer(other, "phone")
    irrelevant = tmp_path / "wab/C"
    _peer(irrelevant, "other-device")
    _capture_manifest(device)
    same = "Media/WhatsApp Images/тест,one.jpg"
    a = _row(device, "whatsapp", b"a", original=same).relative_to(device).as_posix()
    b = _row(device, "whatsapp-business", b"other", original=same).relative_to(device).as_posix()
    orphan = (
        _row(device, "whatsapp", b"orphan", original="Media/old.jpg").relative_to(device).as_posix()
    )
    with closing(sqlite3.connect(other / ".wa_media_archiver.db")) as conn, conn:
        conn.execute(
            "CREATE TABLE offline_media_sources(local_path TEXT,size INTEGER,source_mtime INTEGER,sha256 TEXT)"
        )
        conn.execute(
            "INSERT INTO offline_media_sources VALUES (?,?,?,NULL)",
            (b, 5, (device / b).stat().st_mtime_ns),
        )
    with closing(sqlite3.connect(irrelevant / ".wa_media_archiver.db")) as conn, conn:
        offline_reports.remember_references(conn, [orphan])
    old = device / "logs/import-old"
    old.mkdir(parents=True)
    (old / "receipt.json").write_text(
        json.dumps(
            dict(
                account="B",
                device="phone",
                run="import-old",
                published=True,
                summary={"missing": 0, "conflicts": 0},
            )
        )
    )
    failed = _gap(same, outcome="copy_error", local_path=a, counted_missing=False)
    result = _run(tmp_path, gaps=[failed], refs=[a])
    assert result["report_scope"]["checked_accounts"] == ["A", "B"]
    assert result["report_scope"]["status"] == "complete"
    assert result["report_outcomes"] == {"copy_error": 1}
    source_rows = _rows(result_path := device / "logs/import-1/unreferenced_media_report.csv")
    assert [r["local_path"] for r in source_rows] == [orphan]
    original = result_path.read_bytes()
    # The failed copy is still a verified reference even after a rollback of A's index.
    (other / ".wa_media_archiver.db").rename(other / "saved.db")
    result = _run(tmp_path, run="import-2")
    assert result["report_scope"]["status"] == "partial"
    assert list(result["report_scope"]["unavailable_accounts"]) == ["B"]
    assert result["report_scope"]["copy_error_accounts"] == ["A"]
    rows = _rows(device / "logs/import-2/unreferenced_media_report.csv")
    assert {r["local_path"] for r in rows} == {orphan, b}
    assert all(r["coverage"] == "partial" for r in rows)
    assert original == result_path.read_bytes()
    assert _rows(device / "logs/import-2/missing_media_report.csv") == []


def test_retained_album_preserves_exact_missing_item_and_historical_context(tmp_path):
    target = tmp_path / "wab/A"
    _index(target)
    device = tmp_path / "sources/phone"
    device.mkdir(parents=True)
    old = _gap()
    result = _run(tmp_path, gaps=[old])
    assert result["report_outcomes"] == {"missing": 1}
    items = [
        dict(
            kind="media",
            media_row_id=2,
            original_path="Media/main.jpg",
            archive_path="Contacts/main.jpg",
        ),
        dict(kind="extended", media_row_id=3, original_path=old["file_path"], archive_path=None),
    ]
    with closing(preservation.open_preservation_db(str(target))) as conn, conn:
        conn.execute(
            """INSERT INTO preserved_messages(
           chat_id,chat_jid,chat_type,stanza_id,msg_id,timestamp_ms,sender,sender_jid,from_me,media_type,
           archive_path,original_path,service_metadata,preserved_at,preservation_reason,source_platform)
           VALUES ('123','123@g.us','group','native-key',12,17000,'x','444@s.whatsapp.net',0,'image',
           'Contacts/main.jpg','Media/main.jpg',?,'now','deleted','android')""",
            (json.dumps({"attachments": items}),),
        )
    _run(tmp_path, db=_selection("second"), run="import-2")
    path = device / "logs/import-2/missing_media_report.csv"
    (retained,) = _rows(path)
    assert (retained["snapshot"], retained["database_sha256"], retained["message_id"]) == (
        "first",
        "a" * 64,
        "12",
    )
    assert (retained["scope"], retained["counted_missing"], retained["attachment_identity"]) == (
        "retained",
        "0",
        old["attachment_identity"],
    )
    # Repair the exact variant in the archive index while old retained metadata still describes its original gap.
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as db, db:
        db.execute(
            "INSERT INTO offline_attachment_paths VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                old["attachment_identity"],
                old["file_path"],
                "Contacts/repaired.jpg",
                "media/local",
                1,
                2,
                3,
                b"x",
                None,
                "old",
            ),
        )
    _run(tmp_path, db=_selection("third"), run="import-3")
    assert _rows(device / "logs/import-3/missing_media_report.csv") == []
    _run(tmp_path, db=_selection("third"), run="import-4")
    assert _rows(device / "logs/import-4/missing_media_report.csv") == []


def test_incomplete_enumeration_writes_both_headers_without_current_index(tmp_path):
    d = tmp_path / "sources/phone"
    d.mkdir(parents=True)
    result = _run(tmp_path, complete=False)
    assert result["report_scope"]["status"] == "partial"
    assert result["report_scope"]["checked_accounts"] == []
    assert _rows(d / "logs/import-1/missing_media_report.csv") == []
    assert _rows(d / "logs/import-1/unreferenced_media_report.csv") == []
    assert not (tmp_path / "wab/A/.wa_media_archiver.db").exists()


def test_legacy_verified_alternate_source_distinguishes_changed_inventory_version(tmp_path):
    import hashlib
    from collections import defaultdict

    device = tmp_path / "sources/phone"
    device.mkdir(parents=True)
    target = tmp_path / "wab/B"
    _index(target)
    same = "Media/WhatsApp Images/shared.jpg"
    a = _row(device, "whatsapp", b"both", original=same)
    b = _row(device, "whatsapp-business", b"both", original=same)
    want = hashlib.sha256(b"both").hexdigest()
    source = a.relative_to(device).as_posix()
    alternate = b.relative_to(device).as_posix()
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as db, db:
        db.execute(
            "INSERT INTO offline_attachment_paths VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("id", same, "Contacts/photo", source, 4, a.stat().st_mtime_ns, 0, b"x", want, "key"),
        )
        db.execute(
            "INSERT INTO offline_current_attachments VALUES(1,'media',2,?,'Contacts/photo')",
            (same,),
        )
        db.execute("CREATE TABLE offline_media_hashes(local_path,size,mtime,sha256)")
        db.execute(
            "INSERT INTO offline_media_hashes VALUES(?,?,?,?)",
            (alternate, 4, b.stat().st_mtime_ns, want),
        )
    state = {
        "account": "B",
        "history": [
            {"media_roots": ["whatsapp", "whatsapp-business"]},
            {"media_roots": ["whatsapp"]},
        ],
    }
    refs = defaultdict(set)
    scope = {"issues": []}
    candidates = set()
    offline_reports._source_references(target, refs, candidates)
    offline_reports._legacy_equivalents(device, target, state, refs, candidates, scope)
    assert scope == {"issues": []}
    assert offline_reports._inventory_rows(device, "phone", set(), refs, candidates, scope) == []
    # B's own first T10 run seeds qualified earlier matches before replacing an old receipt.
    _peer(target, "phone")
    state_path = target / ".wab-import/state.json"
    full_state = json.loads(state_path.read_text())
    entry = full_state["history"][0]
    full_state["history"] = [{**entry, **step} for step in state["history"]]
    state_path.write_text(json.dumps(full_state))
    offline_reports._update_gaps(device, target, {**_selection(), "account": "B"}, [], scope, True)
    migrated = defaultdict(set)
    assert not offline_reports._source_references(target, migrated, set())
    assert migrated[alternate] == refs[alternate]
    # Reusing the same relative path for different bytes invalidates its old source proof.
    with closing(sqlite3.connect(device / "media-inventory.db")) as db, db:
        db.execute(
            "UPDATE media_files SET sha256=? WHERE local_path=?",
            (hashlib.sha256(b"new!").hexdigest(), alternate),
        )
    (row,) = offline_reports._inventory_rows(device, "phone", set(), refs, candidates, scope)
    assert (row["local_path"], row["reason"]) == (alternate, "source_metadata_changed")
