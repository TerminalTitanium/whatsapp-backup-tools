import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace

from tests.archiver.test_offline_forward import PHOTO, _prepared, _row, _run


def test_shared_original_path_selects_the_content_of_each_message(tmp_path, logger):
    prepared = replace(_prepared(tmp_path), media_roots=("whatsapp", "legacy-whatsapp"))
    _row(tmp_path, "whatsapp", b"first")
    _row(tmp_path, "legacy-whatsapp", b"other")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET key_id='m1'")
        db.execute("ALTER TABLE message_media ADD COLUMN file_hash BLOB")
        db.execute("UPDATE message_media SET file_hash=?", (hashlib.sha256(b"first").digest(),))
        db.execute(
            "INSERT INTO message (_id,chat_row_id,from_me,timestamp,key_id) VALUES (2,1,0,1700000000000,'m2')"
        )
        db.execute(
            "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type,file_hash) VALUES (2,1,?,'image/jpeg',?)",
            (PHOTO, hashlib.sha256(b"other").digest()),
        )
    result = _run(prepared, tmp_path, logger)
    assert (result["copied"], result["conflicts"], result["errors"]) == (2, 0, 0)
    archive = tmp_path / "account"
    with closing(sqlite3.connect(archive / ".wa_media_archiver.db")) as db:
        first = dict(
            db.execute("SELECT message_row_id,archive_path FROM offline_current_attachments")
        )
    assert first[1] != first[2]
    assert (archive / first[1]).read_bytes() == b"first" and (
        archive / first[2]
    ).read_bytes() == b"other"
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET _id=_id+100,timestamp=timestamp+42000000000")
        db.execute("UPDATE message_media SET message_row_id=message_row_id+100")
    updated = _run(prepared, tmp_path, logger)
    assert (updated["copied_bytes"], updated["conflicts"], updated["errors"]) == (0, 0, 0)
    with closing(sqlite3.connect(archive / ".wa_media_archiver.db")) as db:
        assert dict(
            db.execute("SELECT message_row_id,archive_path FROM offline_current_attachments")
        ) == {101: first[1], 102: first[2]}


def test_extended_variants_use_their_own_digest_and_current_row_id(tmp_path, logger):
    prepared = replace(_prepared(tmp_path), media_roots=("whatsapp", "legacy-whatsapp"))
    _row(tmp_path, "whatsapp", b"first")
    _row(tmp_path, "legacy-whatsapp", b"other")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.executescript("""
            DELETE FROM message_media;
            UPDATE message SET key_id='m1';
            CREATE TABLE message_media_map (message_row_id INTEGER,chat_row_id INTEGER,media_row_id INTEGER);
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY,file_path TEXT,mime_type TEXT,file_hash BLOB,external_url TEXT);
            INSERT INTO message_media_map VALUES (1,1,23),(1,1,41);
        """)
        db.executemany(
            "INSERT INTO extended_media_data VALUES (?,?, 'image/jpeg',?,NULL)",
            [
                (23, PHOTO, hashlib.sha256(b"first").digest()),
                (41, PHOTO, hashlib.sha256(b"other").digest()),
            ],
        )
    assert _run(prepared, tmp_path, logger)["copied"] == 2
    archive = tmp_path / "account"
    index = archive / ".wa_media_archiver.db"
    with closing(sqlite3.connect(index)) as db:
        first = dict(
            db.execute(
                "SELECT media_row_id,archive_path FROM offline_current_attachments WHERE kind='extended'"
            )
        )
    assert {k: (archive / p).read_bytes() for k, p in first.items()} == {23: b"first", 41: b"other"}
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE extended_media_data SET row_id=row_id+100")
        db.execute("UPDATE message_media_map SET media_row_id=media_row_id+100")
    assert _run(prepared, tmp_path, logger)["copied_bytes"] == 0
    with closing(sqlite3.connect(index)) as db:
        assert dict(
            db.execute(
                "SELECT media_row_id,archive_path FROM offline_current_attachments WHERE kind='extended'"
            )
        ) == {123: first[23], 141: first[41]}


def test_a_new_variant_keeps_existing_conflict_suffix_and_directory(tmp_path, logger):
    occupant = "Media/WhatsApp Images/album/photo.jpg"
    prepared = _prepared(tmp_path, occupant)
    _row(tmp_path, "whatsapp", b"occupant", original=occupant)
    _row(tmp_path, "whatsapp", b"first")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET key_id='m1'")
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute(
            "INSERT INTO message (_id,chat_row_id,from_me,timestamp,key_id) VALUES (2,1,0,1700000000000,'m2')"
        )
        db.execute(
            "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type) VALUES(2,1,?,'image/jpeg')",
            (PHOTO,),
        )
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    with closing(sqlite3.connect(tmp_path / "account/.wa_media_archiver.db")) as db:
        (actual,) = db.execute(
            "SELECT archive_path FROM offline_current_attachments WHERE original_path=?", (PHOTO,)
        ).fetchone()
    assert actual.endswith("_1.jpg")
    other = "Media/WhatsApp Images/another.jpg"
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET timestamp=timestamp+42000000000 WHERE _id=2")
        db.execute(
            "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type) VALUES(2,1,?,'image/jpeg')",
            (other,),
        )
    _row(tmp_path, "whatsapp", b"second", original=other)
    result = _run(prepared, tmp_path, logger)
    assert (result["copied"], result["skipped"]) == (1, 2)
    with closing(sqlite3.connect(tmp_path / "account/.wa_media_archiver.db")) as db:
        assert db.execute(
            "SELECT archive_path FROM offline_current_attachments WHERE original_path=?", (PHOTO,)
        ).fetchone() == (actual,)


def test_vcard_reuses_first_actual_path_after_native_row_renumbering(tmp_path, logger):
    prepared = _prepared(tmp_path)
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.executescript("""
            DELETE FROM message_media;
            UPDATE message SET key_id='card', message_type=4, text_data='Old name';
            CREATE TABLE message_vcard (message_row_id INTEGER, vcard TEXT);
            INSERT INTO message_vcard VALUES (1, 'BEGIN:VCARD
FN:Initial name
END:VCARD');
        """)
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    index = tmp_path / "account/.wa_media_archiver.db"
    with closing(sqlite3.connect(index)) as db:
        original = db.execute(
            "SELECT archive_path FROM offline_current_attachments WHERE kind='vcard'"
        ).fetchone()[0]
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET _id=8,text_data='New name', timestamp=timestamp+42000000000")
        db.execute("UPDATE message_vcard SET message_row_id=8")
    assert _run(prepared, tmp_path, logger)["copied_bytes"] == 0
    with closing(sqlite3.connect(index)) as db:
        assert db.execute(
            "SELECT message_row_id, kind,media_row_id, original_path,archive_path FROM offline_current_attachments"
        ).fetchall() == [(8, "vcard", 0, "vcard:8", original)]


def test_upgrade_adopts_route_from_previous_published_message(tmp_path, logger):
    prepared = _prepared(tmp_path)
    _row(tmp_path, "whatsapp", b"first")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET key_id='adopted'")
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    index = tmp_path / "account/.wa_media_archiver.db"
    with closing(sqlite3.connect(index)) as db, db:
        original = db.execute("SELECT archive_path FROM offline_media_sources").fetchone()[0]
        db.execute("DROP TABLE offline_current_attachments")
        db.execute("DROP TABLE offline_attachment_paths")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET _id=200,timestamp=timestamp+42000000000")
        db.execute("UPDATE message_media SET message_row_id=200")
    assert _run(prepared, tmp_path, logger)["copied_bytes"] == 0
    with closing(sqlite3.connect(index)) as db:
        assert db.execute(
            "SELECT message_row_id,archive_path FROM offline_current_attachments"
        ).fetchall() == [(200, original)]


def test_new_hashed_variants_reuse_the_matching_older_attachment(tmp_path, logger):
    prepared = _prepared(tmp_path)
    _row(tmp_path, "whatsapp", b"first")
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET key_id='album'")
        db.execute("ALTER TABLE message_media ADD COLUMN file_hash BLOB")
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    archive = tmp_path / "account"
    index = archive / ".wa_media_archiver.db"
    with closing(sqlite3.connect(index)) as db:
        (first,) = db.execute("SELECT archive_path FROM offline_current_attachments").fetchone()
    original_stat = (archive / first).stat()
    _row(tmp_path, "legacy-whatsapp", b"other")
    prepared = replace(prepared, media_roots=("whatsapp", "legacy-whatsapp"))
    with closing(sqlite3.connect(prepared.database)) as db, db:
        db.execute("UPDATE message SET timestamp=timestamp+42000000000")
        # Process the new content first. It must not claim the old file by its path or row ID.
        db.execute("UPDATE message_media SET file_hash=?", (hashlib.sha256(b"other").digest(),))
        db.execute(
            "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type,file_hash) VALUES(1,1,?,'image/jpeg',?)",
            (PHOTO, hashlib.sha256(b"first").digest()),
        )
    result = _run(prepared, tmp_path, logger)
    assert (result["copied"], result["skipped"], result["conflicts"], result["errors"]) == (
        1,
        1,
        0,
        0,
    )
    with closing(sqlite3.connect(index)) as db:
        paths = dict(
            db.execute("SELECT media_row_id,archive_path FROM offline_current_attachments")
        )
    assert paths[2] == first
    assert (archive / paths[1]).read_bytes() == b"other"
    assert (archive / first).read_bytes() == b"first"
    assert (archive / first).stat().st_ino == original_stat.st_ino
    assert (archive / first).stat().st_mtime_ns == original_stat.st_mtime_ns
    assert _run(prepared, tmp_path, logger, reuse_published_database=True)["copied_bytes"] == 0
