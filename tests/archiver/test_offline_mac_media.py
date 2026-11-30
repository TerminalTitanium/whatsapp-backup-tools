"""Confirmed Mac sources are bound to a native attachment, its owner and its exact input."""

import csv
import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, SECOND_PHONE, _import
from tests.e2e.test_offline_media_reports import BASE, MISSING, _latest
from tests.e2e.test_stable_android_paths import FIRST, SECOND, _database
from wab_archiver import offline_attachments, offline_selection
from wab_archiver import offline_mac_media as mac
from wab_archiver.offline_forward import _message_digest


def _report(root, *, pathless=False, unknown=False):
    raw = _database(1, "Group", [(3, "stanza", 1701000000000, "photo.jpg", FIRST)])
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(raw)
        if pathless:
            db.execute("UPDATE message_media SET file_path=NULL")
        if unknown:
            db.execute("UPDATE message_media SET file_hash=NULL")
        db.commit()
        raw = db.serialize()
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db": (raw, T0)})) == 0
    (snapshot,) = _snapshots(root)
    assert _import(root, snapshot, "--base", BASE, "--account", PRIMARY_PHONE) == 0
    return snapshot, _latest(root, PRIMARY_PHONE) / MISSING


def _recover(root, report, source, choices=None):
    return mac.recover_media(root, "phone-a", PRIMARY_PHONE, report, [source], choices=choices)


def _read(path, delimiter=","):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=delimiter))


def _write(path, rows, delimiter=","):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]), delimiter=delimiter)
        w.writeheader()
        w.writerows(rows)


@pytest.mark.parametrize("pathless", [False, True])
def test_verified_payload_reuse_missing_original_path_and_legacy_hints(
    tmp_path, monkeypatch, pathless
):
    snapshot, report = _report(tmp_path, pathless=pathless)
    source = tmp_path / "Mac"
    source.mkdir()
    (source / "photo.jpg").write_bytes(SECOND)
    good = source / "renamed-💾"
    good.write_bytes(FIRST)
    hints = tmp_path / "sources/mac/media/attachment-map.tsv"
    hints.parent.mkdir(parents=True)
    _write(
        hints,
        [{"message_row_id": "3", "sha256": "f" * 64, "archive_input_path": "Mac/photo.jpg"}],
        "\t",
    )
    prior = hints.read_bytes()
    assert _import(tmp_path, snapshot, "--base", BASE) == 0
    outcome = _recover(tmp_path, report, source, hints)
    assert hints.read_bytes() == prior
    assert (outcome["added"], outcome["unmatched"]) == (1, 0)
    folder = tmp_path / "sources/mac/media"
    (saved,) = _read(folder / "confirmed-attachments.tsv", "\t")
    assert saved["file_path"] == ("" if pathless else "Media/WhatsApp Documents/shared.jpg")
    assert saved["mac_file"] == str(good)
    assert (folder / saved["saved_file"]).read_bytes() == FIRST and good.read_bytes() == FIRST
    good.unlink()
    monkeypatch.setattr(mac, "_walk", lambda *_: pytest.fail("rescanned known sources"))
    assert _recover(tmp_path, report, source)["already_saved"] == 1
    with offline_selection.prepare_base(
        tmp_path, "phone-a", snapshot.name, BASE, account=PRIMARY_PHONE, remember=False
    ) as prep:
        items = offline_attachments.read_attachments(
            prep.database, (prep.base.sha256,), _message_digest
        )
        key, item = next(iter(items.items()))
        got = mac.load_mappings(tmp_path / "sources/phone-a", prep, items)
        assert list(got) == [key] and got[key].path.read_bytes() == FIRST
        other = replace(prep, base=replace(prep.base, sha256="d" * 64))
        next_key = (928, item.kind, 77)
        changed = replace(item, message_id=next_key[0], media_id=next_key[2])
        assert next_key in mac.load_mappings(
            tmp_path / "sources/phone-a", other, {next_key: changed}
        )
        same_id_different = replace(changed, stanza_id="other stanza")
        assert not mac.load_mappings(
            tmp_path / "sources/phone-a", other, {next_key: same_id_different}
        )
        assert not mac.load_mappings(
            tmp_path / "sources/phone-a", replace(other, account=SECOND_PHONE), {next_key: changed}
        )


def test_no_digest_needs_exact_operator_choice_and_different_file_cannot_supersede_it(tmp_path):
    _, report = _report(tmp_path, unknown=True, pathless=True)
    (r,) = _read(report)
    source = tmp_path / "Mac"
    source.mkdir()
    first = source / "photo.jpg"
    first.write_bytes(FIRST)
    result = _recover(tmp_path, report, source)
    assert result["unmatched"] == 1 and not (tmp_path / "sources/mac").exists()
    choices = tmp_path / "choices.tsv"
    _write(
        choices,
        [dict(attachment_identity=r["attachment_identity"], source_file="Mac/photo.jpg")],
        "\t",
    )
    assert _recover(tmp_path, report, source, choices)["added"] == 1
    repeat = mac.recover_media(
        tmp_path,
        "phone-a",
        PRIMARY_PHONE,
        report,
        [source],
        choices=choices,
        mac_device="another-mac",
    )
    assert repeat["already_saved"] == 1 and not (tmp_path / "sources/another-mac").exists()
    before = (tmp_path / "sources/mac/media/confirmed-attachments.tsv").read_bytes()
    first.write_bytes(SECOND)
    with pytest.raises(ValueError, match="different Mac file"):
        _recover(tmp_path, report, source, choices)
    assert (tmp_path / "sources/mac/media/confirmed-attachments.tsv").read_bytes() == before


def test_reject_tampered_report_and_out_of_scope_hint(tmp_path):
    _, report = _report(tmp_path)
    (r,) = _read(report)
    source = tmp_path / "Mac"
    source.mkdir()
    good = tmp_path / "outside.jpg"
    good.write_bytes(FIRST)
    hints = tmp_path / "legacy.tsv"
    _write(hints, [dict(archive_input_path="outside.jpg", sha256=r["sha256"])], "\t")
    assert _recover(tmp_path, report, source, hints)["matched"] == 0
    (source / "unrelated").write_bytes(SECOND)
    r["sha256"] = hashlib.sha256(SECOND).hexdigest()
    wrong = tmp_path / "changed.csv"
    _write(wrong, [r])
    with pytest.raises(ValueError, match="differs from its original message database"):
        _recover(tmp_path, wrong, source)
    assert not (tmp_path / "sources/mac").exists()


def test_operator_table_cannot_cross_owner_context(tmp_path):
    _, report = _report(tmp_path, unknown=True)
    (row,) = _read(report)
    source = tmp_path / "files"
    source.mkdir()
    file = source / "match"
    file.write_bytes(FIRST)
    choice = tmp_path / "pick.tsv"
    _write(
        choice,
        [
            dict(
                attachment_identity=row["attachment_identity"],
                source_file=str(file),
                account=SECOND_PHONE,
            )
        ],
        "	",
    )
    with pytest.raises(ValueError, match="different report selection"):
        _recover(tmp_path, report, source, choice)
    assert not (tmp_path / "sources/mac").exists()
