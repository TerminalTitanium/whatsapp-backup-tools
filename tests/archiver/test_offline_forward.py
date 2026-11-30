"""Forward processing on synthetic captured inventory entries and prepared Android DBs."""

import base64
import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from tests.conftest import make_android_db
from wab_archiver import main, media_inventory, offline_forward
from wab_archiver.offline_selection import PreparedBase, SavedBase

PHOTO = "Media/WhatsApp Images/photo.jpg"


def _prepared(tmp_path, path=PHOTO):
    db = tmp_path / "selected.db"
    with closing(make_android_db(db)) as conn:
        conn.execute("INSERT INTO jid (_id,user,raw_string) VALUES (1,'555','555@s.whatsapp.net')")
        conn.execute("INSERT INTO chat (_id,jid_row_id) VALUES (1,1)")
        conn.execute(
            "INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp) "
            "VALUES (1,1,0,1,1700000000000)"
        )
        conn.execute(
            "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type) "
            "VALUES (1,1,?,'image/jpeg')",
            (path,),
        )
        conn.commit()
    base = SavedBase(
        "test", "snap", "whatsapp", "msgstore.db", "databases/whatsapp/msgstore.db", 12, "x" * 64
    )
    return PreparedBase(base, db, "account", ("whatsapp",), None)


def _row(device, root, data, *, suffix="", original=PHOTO, state="ok"):
    local = device / "media" / root / (original + suffix)
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(data)
    with closing(media_inventory.open_inventory(str(device))) as conn:
        media_inventory.save_file(
            conn,
            {
                "root": root,
                "rel_path": original.removeprefix("Media/"),
                "local_path": local.relative_to(device).as_posix(),
                "state": state,
                "size": len(data),
                "remote_size": len(data),
                "remote_mtime": "1",
                "basis": "transfer",
                "sha256": None,
                "md5": None,
                "verified_run": None,
                "local_mtime_ns": local.stat().st_mtime_ns,
                "first_run": "test",
            },
        )
        conn.commit()
    return local


def _run(prepared, tmp_path, logger, **kwargs):
    target = tmp_path / "account"
    target.mkdir(exist_ok=True)
    report = tmp_path / "logs"
    report.mkdir(exist_ok=True)
    return offline_forward.import_prepared(
        prepared, tmp_path, target, logger, report_dir=report, **kwargs
    )


def test_colliding_local_name_and_repeat_without_file_hash_reads(tmp_path, logger, monkeypatch):
    prepared = _prepared(tmp_path)
    source = _row(tmp_path, "whatsapp", b"photo", suffix="~1")
    with closing(sqlite3.connect(prepared.database)) as conn:
        conn.execute("ALTER TABLE message_media ADD COLUMN file_hash TEXT")
        conn.execute(
            "UPDATE message_media SET file_hash=?",
            (base64.b64encode(hashlib.sha256(b"photo").digest()).decode(),),
        )
        conn.commit()
    assert _run(prepared, tmp_path, logger)["copied_bytes"] == 5
    (dest,) = (tmp_path / "account" / "Contacts").rglob("*.jpg")
    assert dest.read_bytes() == b"photo" and not dest.samefile(source)
    inode = dest.stat().st_ino

    def fail(*args):
        pytest.fail("An unchanged attachment was read for a content hash")

    monkeypatch.setattr(main, "file_md5", fail)
    monkeypatch.setattr(offline_forward, "file_md5", fail)
    monkeypatch.setattr(offline_forward.hashlib, "file_digest", fail)
    published = tmp_path / "account/Whatsapp Databases/msgstore.db"
    inode_before = published.stat().st_ino
    second = _run(prepared, tmp_path, logger, reuse_published_database=True)
    assert published.stat().st_ino == inode_before
    assert second["skipped"] == 1 and second["copied_bytes"] == second["errors"] == 0
    assert dest.stat().st_ino == inode


def test_conflicting_roots_require_message_digest(tmp_path, logger):
    prepared = replace(_prepared(tmp_path), media_roots=("whatsapp", "legacy-whatsapp"))
    _row(tmp_path, "whatsapp", b"left")
    _row(tmp_path, "legacy-whatsapp", b"rite")
    result = _run(prepared, tmp_path, logger)
    assert (result["copied"], result["missing"], result["conflicts"], result["errors"]) == (
        0,
        1,
        1,
        0,
    )
    assert (tmp_path / "account/Whatsapp Databases/msgstore.db").is_file()
    with closing(sqlite3.connect(prepared.database)) as conn:
        conn.execute("ALTER TABLE message_media ADD COLUMN file_hash TEXT")
        conn.execute("UPDATE message_media SET file_hash=?", (hashlib.sha256(b"rite").hexdigest(),))
        conn.commit()
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    (dest,) = (tmp_path / "account/Contacts").rglob("*.jpg")
    assert dest.read_bytes() == b"rite"


def test_zero_missing_or_unindexed_sources_do_not_prevent_database(tmp_path, logger):
    prepared = _prepared(tmp_path)
    stray = tmp_path / "media/whatsapp" / PHOTO
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"unindexed file")
    result = _run(prepared, tmp_path, logger)
    assert (result["missing"], result["conflicts"], result["errors"]) == (1, 0, 0)
    assert (tmp_path / "logs/missing_media_report.csv").exists()
    assert (tmp_path / "account/.wa_media_archiver.db").is_file()
    assert not (tmp_path / "account/Contacts").exists()


def test_failed_copy_leaves_no_partial_output_and_retry_succeeds(tmp_path, logger, monkeypatch):
    prepared = _prepared(tmp_path)
    _row(tmp_path, "whatsapp", b"photo")

    def broken(source, destination):
        with open(destination, "wb") as stream:
            stream.write(b"truncated")
        raise OSError("synthetic interrupted copy")

    with monkeypatch.context() as patcher:
        patcher.setattr(offline_forward.shutil, "copy", broken)
        assert _run(prepared, tmp_path, logger)["errors"] == 1
    assert not list((tmp_path / "account/Contacts").rglob("*.jpg"))
    assert _run(prepared, tmp_path, logger)["copied"] == 1


@pytest.mark.parametrize("source_name", ["host", r"C:\Users\synthetic\must-stay-absent.pdf"])
def test_untrusted_document_name_confined_to_archive(tmp_path, logger, source_name):
    path = "Media/WhatsApp Documents/file.pdf"
    prepared = _prepared(tmp_path, path)
    _row(tmp_path, "whatsapp", b"doc", original=path)
    outside = tmp_path / "must-stay-absent.pdf"
    with closing(sqlite3.connect(prepared.database)) as conn:
        name = str(outside) if source_name == "host" else source_name
        conn.execute("UPDATE message_media SET media_name=?", (name,))
        conn.commit()
    result = _run(prepared, tmp_path, logger)
    assert result["copied"] == 1
    assert not outside.exists()
    assert next((tmp_path / "account/Contacts").rglob("*.pdf")).name == outside.name


def test_matching_multiple_transfer_roots_cache_content_comparison(tmp_path, logger, monkeypatch):
    prepared = replace(_prepared(tmp_path), media_roots=("whatsapp", "legacy-whatsapp"))
    _row(tmp_path, "whatsapp", b"same")
    _row(tmp_path, "legacy-whatsapp", b"same")
    assert _run(prepared, tmp_path, logger)["copied"] == 1

    def unexpected(*args):
        pytest.fail("Unchanged multi-root comparison read file contents")

    monkeypatch.setattr(offline_forward.hashlib, "file_digest", unexpected)
    monkeypatch.setattr(offline_forward, "file_md5", unexpected)
    monkeypatch.setattr(main, "file_md5", unexpected)
    result = _run(prepared, tmp_path, logger, reuse_published_database=True)
    assert result["skipped"] == 1 and result["errors"] == 0


def test_scope_cannot_reuse_old_viewer_mapping_without_source_evidence(tmp_path, logger):
    prepared = _prepared(tmp_path)
    _row(tmp_path, "whatsapp", b"first")
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    other_root = replace(prepared, media_roots=("legacy-whatsapp",))
    result = _run(other_root, tmp_path, logger)
    assert result["errors"] == result["conflicts"] == result["missing"] == 1


def test_in_root_mapping_to_unrelated_file_is_unresolved(tmp_path, logger):
    prepared = _prepared(tmp_path)
    source = _row(tmp_path, "whatsapp", b"photo")
    other = source.with_name("unrelated.jpg")
    source.rename(other)
    with closing(media_inventory.open_inventory(str(tmp_path))) as conn:
        conn.execute(
            "UPDATE media_files SET local_path=?", (other.relative_to(tmp_path).as_posix(),)
        )
        conn.commit()
    result = _run(prepared, tmp_path, logger)
    assert result["missing"] == result["conflicts"] == result["errors"] == 1
    assert result["copied"] == 0


def test_prior_byte_mapping_conflict_omits_incoming_attachment(tmp_path, logger):
    prepared = _prepared(tmp_path)
    _row(tmp_path, "whatsapp", b"first")
    assert _run(prepared, tmp_path, logger)["copied"] == 1
    _row(tmp_path, "legacy-whatsapp", b"other")
    result = _run(replace(prepared, media_roots=("legacy-whatsapp",)), tmp_path, logger)
    assert result["conflicts"] == 1 and result["errors"] == 0
    assert result["report_outcomes"] == {"conflict": 1}
    (dest,) = (tmp_path / "account/Contacts").rglob("*.jpg")
    assert dest.read_bytes() == b"first"


def test_conflict_history_still_requires_evidence_for_every_message(tmp_path, logger):
    prepared = _prepared(tmp_path)
    _row(tmp_path, "whatsapp", b"returned")
    with closing(media_inventory.open_inventory(str(tmp_path))) as conn:
        conn.execute(
            "INSERT INTO media_conflicts(root,rel_path,run_id,detected_at,kind) "
            "VALUES ('whatsapp',?,'snap','then','device-differs')",
            (PHOTO.removeprefix("Media/"),),
        )
        conn.commit()
    assert _run(prepared, tmp_path, logger)["copied"] == 0
    digest = hashlib.sha256(b"returned").digest()
    with closing(sqlite3.connect(prepared.database)) as conn:
        conn.execute("ALTER TABLE message_media ADD COLUMN file_hash BLOB")
        conn.execute("UPDATE message_media SET file_hash=?", (digest,))
        conn.execute(
            "INSERT INTO message (_id,chat_row_id,from_me,timestamp) VALUES (2,1,0,1700000000000)"
        )
        conn.execute(
            "INSERT INTO message_media(message_row_id,chat_row_id,file_path,mime_type) "
            "VALUES(2,1,?,'image/jpeg')",
            (PHOTO,),
        )
        conn.commit()
    second = _run(prepared, tmp_path, logger)
    assert second["copied"] == 0 and second["missing"] == 2 and second["conflicts"] == 1
    with closing(sqlite3.connect(prepared.database)) as conn:
        conn.execute("UPDATE message_media SET file_hash=?", (digest,))
        conn.commit()
    last = _run(prepared, tmp_path, logger)
    assert last["copied"] == 1 and last["skipped"] == 1 and last["conflicts"] == 0
