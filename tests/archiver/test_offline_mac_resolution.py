"""Projection, reuse and integrity of confirmed supplementary Android attachments."""

import csv
import hashlib
import os
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.archiver.test_offline_forward import PHOTO, _prepared, _row, _run
from wab_archiver import offline_forward, offline_mac_media


def _source(tmp_path, label, data):
    path = tmp_path / label
    path.write_bytes(data)
    return offline_mac_media.MacFile(
        path,
        "sources/mac/media/files/" + label,
        hashlib.sha256(data).hexdigest(),
        len(data),
        "same.jpg",
    )


def _gaps(tmp_path):
    with (tmp_path / "logs/missing_media_report.csv").open(newline="") as stream:
        return list(csv.DictReader(stream))


def test_mac_source_repairs_conflict_without_attributing_wrong_inventory_file(
    tmp_path, logger, monkeypatch
):
    prepared = _prepared(tmp_path)
    mac = _source(tmp_path, "packaged", b"correct")
    _row(tmp_path, "whatsapp", b"wrong")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("ALTER TABLE message_media ADD COLUMN file_hash BLOB")
        db.execute("UPDATE message_media SET file_hash=?", (bytes.fromhex(mac.sha256),))
    assert _run(prepared, tmp_path, logger)["conflicts"] == 1
    monkeypatch.setattr(offline_mac_media, "load_mappings", lambda *args: {(1, "media", 1): mac})
    repaired = _run(prepared, tmp_path, logger)
    assert repaired["mac_attachments"] == repaired["copied"] == 1
    assert repaired["errors"] == repaired["conflicts"] == 0 and _gaps(tmp_path) == []
    with (tmp_path / "logs/unreferenced_media_report.csv").open(newline="") as stream:
        (unused,) = csv.DictReader(stream)
    assert unused["local_path"].endswith(PHOTO)
    assert next((tmp_path / "account/Contacts").rglob("*.jpg")).read_bytes() == b"correct"

    def cannot_hash(*args):
        pytest.fail("Unchanged supplemental source was rehashed")

    with monkeypatch.context() as repeat:
        # Older Windows Python cannot distinguish ctime from creation time,
        # so verification must rehash even when the filename/mtime matches.
        if os.name != "nt" or sys.version_info >= (3, 12):
            repeat.setattr(offline_forward.hashlib, "file_digest", cannot_hash)
        assert _run(prepared, tmp_path, logger)["copied_bytes"] == 0

    old = mac.path.stat()
    mac.path.write_bytes(b"corrupt")
    os.utime(mac.path, ns=(old.st_atime_ns, old.st_mtime_ns))
    with pytest.raises(offline_forward.MediaProcessingError, match="confirmed mapping"):
        _run(prepared, tmp_path, logger)


def test_mac_verification_preserves_large_unsigned_file_ids(tmp_path, logger, monkeypatch):
    prepared = _prepared(tmp_path)
    mac = _source(tmp_path, "packaged", b"correct")
    monkeypatch.setattr(offline_mac_media, "load_mappings", lambda *args: {(1, "media", 1): mac})
    actual = offline_forward._mac_stat_signature

    def windows_stat(st):
        return actual(
            SimpleNamespace(
                st_dev=(1 << 64) - 1,
                st_ino=(1 << 128) - 13,
                st_size=st.st_size,
                st_mtime_ns=st.st_mtime_ns,
                st_ctime_ns=st.st_ctime_ns,
            )
        )

    monkeypatch.setattr(offline_forward, "_mac_stat_signature", windows_stat)
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    with closing(sqlite3.connect(tmp_path / "account/.wa_media_archiver.db")) as db:
        device, inode = db.execute("SELECT device,inode FROM offline_mac_verified").fetchone()
        assert device == f"id:{(1 << 64) - 1:x}"
        assert inode == f"id:{(1 << 128) - 13:x}"
    assert _run(prepared, tmp_path, logger)["copied_bytes"] == 0


def test_pathless_variants_and_native_only_message_use_independent_slots(
    tmp_path, logger, monkeypatch
):
    prepared = _prepared(tmp_path)
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.executescript("""
            UPDATE message SET message_type=1;
            UPDATE message_media SET file_path=NULL;
            INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,message_type)
            VALUES (2,1,0,1,1700000000100,1);
            CREATE TABLE message_media_map (message_row_id INTEGER,chat_row_id INTEGER,media_row_id INTEGER);
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY,file_path TEXT,mime_type TEXT,file_hash BLOB,external_url TEXT);
            INSERT INTO message_media_map VALUES (1,1,8),(1,1,9);
            INSERT INTO extended_media_data VALUES (8,NULL,'image/jpeg',NULL,NULL),(9,NULL,'image/jpeg',NULL,NULL);
        """)
    never = (1, "extended", 9)
    mapped = {
        (1, "media", 1): _source(tmp_path, "one", b"one"),
        (1, "extended", 8): _source(tmp_path, "two", b"two"),
        (2, "media", 0): _source(tmp_path, "three", b"three"),
    }
    mapped = {key: replace(mac, filename="numeric-cache.bin") for key, mac in mapped.items()}
    monkeypatch.setattr(offline_mac_media, "load_mappings", lambda *args: mapped)
    result = _run(prepared, tmp_path, logger)
    assert result["mac_attachments"] == result["copied"] == 3
    assert len(_gaps(tmp_path)) == 1 and _gaps(tmp_path)[0]["media_row_id"] == str(never[2])
    target = tmp_path / "account"
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as db:
        current = {
            (m, k, i): p
            for m, k, i, p in db.execute(
                "SELECT message_row_id,kind,media_row_id,archive_path FROM offline_current_attachments"
            )
        }
    assert current[1, "media", 1].endswith(".jpg")
    assert current[1, "extended", 8].endswith(".jpg")
    assert current[never] is None
    assert len(set(current.values())) == 4
    for key, mac in mapped.items():
        assert (target / current[key]).read_bytes() == mac.path.read_bytes()
    assert _run(prepared, tmp_path, logger)["copied_bytes"] == 0


def test_fresh_repair_retains_an_earlier_android_destination_on_basename_collision(
    tmp_path, logger, monkeypatch
):
    known = "Media/WhatsApp Images/other/photo.jpg"
    mapped = _source(tmp_path, "package", b"recovered")

    def prepare(root, use_map):
        root.mkdir()
        prepared = _prepared(root)
        _row(root, "whatsapp", b"android", original=known)
        with closing(sqlite3.connect(prepared.database)) as db, db:
            db.executescript("""
                UPDATE message SET key_id='mac-first';
                INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,key_id)
                VALUES (2,1,0,1,1700000000001,'android-second');
            """)
            db.execute(
                "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type)"
                " VALUES (2,1,?,'image/jpeg')",
                (known,),
            )
        if not use_map:
            assert _run(prepared, root, logger)["missing"] == 1
        with monkeypatch.context() as m:
            m.setattr(offline_mac_media, "load_mappings", lambda *args: {(1, "media", 1): mapped})
            assert _run(prepared, root, logger)["errors"] == 0
        with closing(sqlite3.connect(root / "account/.wa_media_archiver.db")) as index:
            return dict(
                index.execute("SELECT message_row_id,archive_path FROM offline_current_attachments")
            )

    repaired = prepare(tmp_path / "existing", False)
    fresh = prepare(tmp_path / "fresh", True)
    assert repaired == fresh
    assert fresh[2].endswith("/photo.jpg") and fresh[1].endswith("/photo_1.jpg")
