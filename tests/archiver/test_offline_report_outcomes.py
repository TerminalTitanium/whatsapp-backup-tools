"""Per-message evidence for managed missing-media and device-usage reports."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace

from tests.archiver.test_offline_forward import PHOTO, _prepared, _row, _run
from wab_archiver import main, offline_forward


def _evidence(monkeypatch):
    evidence = {}
    forward = main.run_forward_mode

    def capture(*args, offline_media, **kwargs):
        summary = forward(*args, offline_media=offline_media, **kwargs)
        evidence["rows"] = offline_media.report_rows()
        evidence["refs"] = set(offline_media.referenced_local_paths)
        evidence["orphan_media_rows"] = offline_media.orphan_media_rows
        return summary

    monkeypatch.setattr(main, "run_forward_mode", capture)
    return evidence


def test_pathless_native_attachments_keep_identity_and_exclude_non_media(
    tmp_path, logger, monkeypatch
):
    prepared = _prepared(tmp_path)
    digest = hashlib.sha256(b"unavailable document").digest()
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.executescript("""
            ALTER TABLE message_media ADD COLUMN file_hash BLOB;
            ALTER TABLE message_media ADD COLUMN file_size INTEGER;
            UPDATE message SET message_type=9,key_id='document-stanza';
            UPDATE message_media SET file_path=NULL, media_name='statement.pdf', file_size=20;
            INSERT INTO message (_id, chat_row_id, from_me, timestamp, message_type, key_id)
            VALUES (2,1,1,1700000000000,2,'voice-without-media-row'),
                   (3,1,1,1700000000000,0,'link'),
                   (4,1,1,1700000000000,7,'service'),
                   (5,1,1,1700000000000,4,'card'),
                   (6,1,1,1700000000000,8,'unknown-without-a-payload'),
                   (7,1,1,1700000000000,3,'album'),
                   (8,2,1,1700000000000,1,'status');
            INSERT INTO jid(_id,user,raw_string) VALUES (2,'status','status@broadcast');
            INSERT INTO chat(_id,jid_row_id) VALUES (2,2);
            INSERT INTO message_media(message_row_id,chat_row_id,mime_type,message_url)
            VALUES (3,1,'image/jpeg','https://example.test/link');
            CREATE TABLE message_media_map (message_row_id INTEGER,chat_row_id INTEGER,media_row_id INTEGER);
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY,file_path TEXT,mime_type TEXT,file_hash BLOB,external_url TEXT);
            INSERT INTO message_media_map VALUES (7,1,1),(7,1,2);
            INSERT INTO extended_media_data VALUES (1,NULL,'video/mp4',NULL,NULL),(2,NULL,'video/mp4',NULL,NULL);
        """)
        db.execute("UPDATE message_media SET file_hash=? WHERE message_row_id=1", (digest,))
    evidence = _evidence(monkeypatch)
    summary = _run(prepared, tmp_path, logger)
    assert summary["missing"] == 0  # The pre-T10 counter covered rows with original paths.
    gaps = {(r["message_id"], r["kind"], r["media_row_id"]): r for r in evidence["rows"]}
    assert set(gaps) == {(1, "media", 1), (2, "media", 0), (7, "extended", 1), (7, "extended", 2)}
    assert len({r["attachment_identity"] for r in gaps.values()}) == len(gaps)
    item = gaps[1, "media", 1]
    assert (
        item["stanza_id"],
        item["chat_jid"],
        item["media_name"],
        item["size"],
        item["sha256"],
    ) == ("document-stanza", "555@s.whatsapp.net", "statement.pdf", 20, digest.hex())
    assert all(
        r["file_path"] == "" and r["outcome"] == "missing" and r["counted_missing"] is False
        for r in gaps.values()
    )
    assert not evidence["refs"]


def test_same_numeric_variant_does_not_overwrite_primary_gap(tmp_path, logger, monkeypatch):
    prepared = _prepared(tmp_path)
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.executescript("""
            UPDATE message SET key_id='same-stanza';
            CREATE TABLE message_media_map (message_row_id INTEGER,chat_row_id INTEGER,media_row_id INTEGER);
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY,file_path TEXT,mime_type TEXT,file_hash BLOB,external_url TEXT);
            INSERT INTO message_media_map VALUES (1,1,1);
        """)
        db.execute("INSERT INTO extended_media_data VALUES(1,?,'image/jpeg',NULL,NULL)", (PHOTO,))
    evidence = _evidence(monkeypatch)
    assert _run(prepared, tmp_path, logger)["missing"] == 2
    rows = evidence["rows"]
    assert {(r["kind"], r["media_row_id"]) for r in rows} == {("media", 1), ("extended", 1)}
    assert len({r["attachment_identity"] for r in rows}) == 2
    assert all(r["counted_missing"] and r["file_path"] == PHOTO for r in rows)


def test_matching_sources_are_referenced_even_if_copy_fails(tmp_path, logger, monkeypatch):
    prepared = replace(
        _prepared(tmp_path), media_roots=("whatsapp", "legacy-whatsapp", "whatsapp-business")
    )
    good = b"confirmed bytes"
    digest = hashlib.sha256(good).digest()
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET key_id='file-stanza'")
        db.execute("ALTER TABLE message_media ADD COLUMN file_hash BLOB")
        db.execute("UPDATE message_media SET file_hash=?", (digest,))
    paths = [
        _row(tmp_path, root, data).relative_to(tmp_path).as_posix()
        for root, data in zip(prepared.media_roots, (good, good, b"unrelated"), strict=True)
    ]
    evidence = _evidence(monkeypatch)

    def fail(source, target):
        raise OSError("synthetic copy failure")

    with monkeypatch.context() as broken:
        broken.setattr(offline_forward.shutil, "copy", fail)
        assert _run(prepared, tmp_path, logger)["errors"] == 1
    (gap,) = evidence["rows"]
    assert (gap["outcome"], gap["counted_missing"], gap["sha256"]) == (
        "copy_error",
        False,
        digest.hex(),
    )
    assert gap["local_path"] in paths[:2] and "synthetic copy failure" in gap["reason"]
    assert evidence["refs"] == set(paths[:2])
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    assert evidence["rows"] == [] and evidence["refs"] == set(paths[:2])


def test_unverified_candidates_are_separate_from_confirmed_sources(tmp_path, logger, monkeypatch):
    prepared = replace(_prepared(tmp_path), media_roots=("whatsapp", "whatsapp-business"))
    candidates = {
        _row(tmp_path, root, root.encode()).relative_to(tmp_path).as_posix()
        for root in prepared.media_roots
    }
    evidence = _evidence(monkeypatch)
    assert _run(prepared, tmp_path, logger)["conflicts"] == 1
    (gap,) = evidence["rows"]
    assert gap["outcome"] == "conflict" and gap["counted_missing"]
    assert set(gap["candidate_local_paths"]) == candidates and not evidence["refs"]


def test_hd_parents_and_nonstandard_native_paths_keep_their_actual_outcomes(
    tmp_path, logger, monkeypatch
):
    prepared = _prepared(tmp_path)
    hd = "Media/WhatsApp Images/hd.jpg"
    custom = "Media/Custom/report.pdf"
    absolute = "/external/old-report.pdf"
    absent_parent = "Media/WhatsApp Images/lq-absent.jpg"
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.executescript("""
            UPDATE message SET key_id='lq-stanza',message_type=1;
            CREATE TABLE message_association (parent_message_row_id INTEGER,child_message_row_id INTEGER,association_type INTEGER);
            INSERT INTO message_association VALUES (1,2,12),(5,2,12);
        """)
        for mid, path, typ in ((2, hd, 1), (3, custom, 9), (4, absolute, 9), (5, absent_parent, 1)):
            db.execute(
                "INSERT INTO message(_id,chat_row_id,from_me,timestamp,message_type,key_id) VALUES (?,1,0,1700000000000,?,?)",
                (mid, typ, f"stanza-{mid}"),
            )
            db.execute(
                "INSERT INTO message_media(message_row_id,chat_row_id,file_path,mime_type) VALUES (?,1,?,'application/octet-stream')",
                (mid, path),
            )
    sources = {
        _row(tmp_path, "whatsapp", path.encode(), original=path).relative_to(tmp_path).as_posix()
        for path in (PHOTO, hd, custom)
    }
    evidence = _evidence(monkeypatch)
    summary = _run(prepared, tmp_path, logger)
    assert (summary["copied"], summary["missing"], summary["conflicts"], summary["errors"]) == (
        1,
        0,
        0,
        0,
    )
    assert {(r["file_path"], r["outcome"]) for r in evidence["rows"]} == {
        (custom, "not_archived"),
        (absolute, "missing"),
    }
    assert all(r["counted_missing"] is False for r in evidence["rows"])
    assert evidence["refs"] == sources


def test_pathless_rows_cannot_change_the_earlier_physical_attachment_identity(tmp_path):
    from wab_archiver import offline_attachments

    prepared = _prepared(tmp_path)
    digest = hashlib.sha256(b"same").digest()
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("ALTER TABLE message_media ADD COLUMN file_hash BLOB")
        db.execute("UPDATE message SET key_id='native-stanza',message_type=1")
        db.execute("UPDATE message_media SET file_hash=?", (digest,))
        db.execute(
            "INSERT INTO message_media(message_row_id,chat_row_id,file_hash) VALUES(1,1,?)",
            (digest,),
        )
        # A second no-row message duplicates the native stanza in the same direct chat.
        db.execute(
            "INSERT INTO message(_id,chat_row_id,from_me,timestamp,message_type,key_id) SELECT 2,chat_row_id,from_me,timestamp,message_type,key_id FROM message"
        )
    attachments = offline_attachments.read_attachments(
        prepared.database, ("scope",), offline_forward._message_digest
    )
    saved = attachments[1, "media", 1]
    assert (
        saved.identity
        == f'["native","555@s.whatsapp.net",0,"native-stanza","","media",["sha256","{digest.hex()}"]]'
    )
    assert len({r.identity for r in attachments.values()}) == 3


def test_orphan_media_rows_never_claim_a_source_or_a_message(tmp_path, logger, monkeypatch):
    prepared = _prepared(tmp_path)
    orphan = "Media/WhatsApp Images/orphan.jpg"
    _row(tmp_path, "whatsapp", b"no native message", original=orphan)
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute(
            "INSERT INTO message_media(message_row_id,chat_row_id,file_path) VALUES (184849,1,?)",
            (orphan,),
        )
        db.executescript("""
            CREATE TABLE message_media_map (message_row_id INTEGER,chat_row_id INTEGER,media_row_id INTEGER);
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY,file_path TEXT,mime_type TEXT,file_hash BLOB,external_url TEXT);
            INSERT INTO message_media_map VALUES (99111,1,7);
        """)
        db.execute("INSERT INTO extended_media_data(row_id,file_path) VALUES (7,?)", (orphan,))
    evidence = _evidence(monkeypatch)
    result = _run(prepared, tmp_path, logger)
    assert result["errors"] == 0 and result["missing"] == 1
    assert evidence["orphan_media_rows"] == 2 and not evidence["refs"]
    (actual,) = evidence["rows"]
    assert actual["message_id"] == 1 and actual["file_path"] == PHOTO
