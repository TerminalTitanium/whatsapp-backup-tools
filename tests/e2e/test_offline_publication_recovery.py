"""A failed managed import must select the same media paths on retry and receipt replay."""

import os
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest
from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, RELATIVE, _database
from wab_archiver import offline_import
from wab_archiver.offline_publication import MediaPublication, rollback_new_media


class SimulatedProcessExit(BaseException):
    """Leave the on-disk receipt pending as an abrupt process exit would."""


@pytest.mark.parametrize("interrupted", [False, True], ids=["failure", "process-exit"])
def test_retry_and_replay_agree_after_media_publication_fails(tmp_path, interrupted):
    root = tmp_path / "collection"
    root.mkdir()
    native = _database(10, "First", [(1, "one", 1700000000000, "one.jpg", FIRST)])
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(native)
        db.executescript("""
            CREATE TABLE message_vcard (message_row_id INTEGER, vcard TEXT);
            INSERT INTO message (_id, chat_row_id, from_me, timestamp, message_type, text_data, key_id)
                VALUES (2, 10, 1, 1700000000000, 4, 'Saved contact', 'card');
            INSERT INTO message_vcard VALUES (2, 'BEGIN:VCARD
FN:Saved contact
END:VCARD');
        """)
        native = db.serialize()
    assert (
        _capture(
            root,
            FakeDevice({f"{STD}/msgstore.db": (native, T0), f"{MSTD}/{RELATIVE}": (FIRST, T0)}),
        )
        == 0
    )
    (snap,) = _snapshots(root)
    options = (
        "--base",
        "databases/whatsapp/msgstore.db",
        "--account",
        PRIMARY_PHONE,
        "--media-root",
        "whatsapp",
    )
    target = root / "wab" / PRIMARY_PHONE
    import_prepared = offline_import.import_prepared

    def fail_after_media(*args, **kwargs):
        import_prepared(*args, **kwargs)
        assert len(list(target.rglob("*.jpg"))) == len(list(target.rglob("*.vcf"))) == 1
        if interrupted:
            raise SimulatedProcessExit()
        raise OSError("synthetic failure after media publication")

    with patch.object(offline_import, "import_prepared", fail_after_media):
        if interrupted:
            with pytest.raises(SimulatedProcessExit):
                _import(root, snap, *options)
        else:
            assert _import(root, snap, *options) == 1
            assert not (target / "Groups/First").exists()

    assert _import(root, snap, *options) == 0
    restored = tmp_path / "restored"
    assert _replay(root, restored) == 0
    (photo,) = target.rglob("*.jpg")
    (replayed,) = restored.rglob("*.jpg")
    assert photo.relative_to(target) == replayed.relative_to(restored)
    assert photo.relative_to(target).parts[:2] == ("Groups", "First")
    assert photo.read_bytes() == replayed.read_bytes() == FIRST
    (card,) = target.rglob("*.vcf")
    (replayed_card,) = restored.rglob("*.vcf")
    assert card.relative_to(target) == replayed_card.relative_to(restored)
    assert card.read_bytes() == replayed_card.read_bytes()


def test_rollback_preserves_preexisting_folders_and_sibling_files(tmp_path):
    recovery = tmp_path / ".wab-import/recovery"
    recovery.mkdir(parents=True)
    old = tmp_path / "Groups/Existing"
    old.mkdir(parents=True)
    sibling = old / "prior.jpg"
    sibling.write_bytes(b"previous bytes")
    new = old / "2024" / "new.jpg"
    with MediaPublication(tmp_path) as publication:
        publication.publish(new, lambda stage: stage.write_bytes(FIRST))
    rollback_new_media(tmp_path, recovery)
    rollback_new_media(tmp_path, recovery)
    assert old.is_dir() and sibling.read_bytes() == b"previous bytes"
    assert not new.parent.exists()


def test_rollback_leaves_externally_replaced_destination_intact(tmp_path):
    recovery = tmp_path / ".wab-import/recovery"
    recovery.mkdir(parents=True)
    new = tmp_path / "Groups/Group/new.vcf"
    with MediaPublication(tmp_path) as publication:
        publication.publish(new, lambda stage: stage.write_bytes(b"generated vcard"))
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"separate file")
    replacement.replace(new)
    with pytest.raises(ValueError, match="was replaced"):
        rollback_new_media(tmp_path, recovery)
    assert new.read_bytes() == b"separate file"


def test_rollback_leaves_attachment_edited_in_place_intact(tmp_path):
    recovery = tmp_path / ".wab-import/recovery"
    recovery.mkdir(parents=True)
    dest = tmp_path / "Contacts/A/card.vcf"
    with MediaPublication(tmp_path) as publication:
        publication.publish(dest, lambda stage: stage.write_bytes(b"first version"))
    dest.write_bytes(b"new content written in place")
    with pytest.raises(ValueError, match="was edited"):
        rollback_new_media(tmp_path, recovery)
    assert dest.read_bytes() == b"new content written in place"


@pytest.mark.parametrize("directory", [False, True], ids=["file", "folder"])
@pytest.mark.parametrize("interrupted", [False, True], ids=["collision", "interruption"])
def test_concurrent_destination_survives_publication_and_rollback(tmp_path, directory, interrupted):
    recovery = tmp_path / ".wab-import/recovery"
    recovery.mkdir(parents=True)
    parent = tmp_path / "Groups/New"
    raced = parent / ("External" if directory else "external.vcf")
    attachment = raced / "card.vcf" if directory else raced
    previous_write = parent / "own.jpg"
    with MediaPublication(tmp_path) as publication:
        publication.publish(previous_write, lambda stage: stage.write_bytes(FIRST))
        record = publication._record
        other_inode = None

        def concurrent_writer(staged, destination, is_directory):
            nonlocal other_inode
            record(staged, destination, is_directory)
            if destination == raced:
                if directory:
                    raced.mkdir()
                else:
                    raced.write_bytes(b"concurrent file")
                other_inode = raced.stat().st_ino
                if interrupted:
                    raise SimulatedProcessExit()

        with (
            patch.object(publication, "_record", side_effect=concurrent_writer),
            pytest.raises(SimulatedProcessExit if interrupted else FileExistsError),
        ):
            publication.publish(attachment, lambda stage: stage.write_bytes(b"imported"))
    assert raced.stat().st_ino == other_inode
    rollback_new_media(tmp_path, recovery)
    assert raced.stat().st_ino == other_inode
    if directory:
        assert not list(raced.iterdir())
    else:
        assert raced.read_bytes() == b"concurrent file"
    assert not previous_write.exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows uses exclusive os.rename")
def test_rollback_recovers_crash_during_exclusive_hardlink_fallback(tmp_path):
    recovery = tmp_path / ".wab-import/recovery"
    recovery.mkdir(parents=True)
    destination = tmp_path / "Groups/Fallback/new.jpg"
    destination.parent.mkdir(parents=True)
    with (
        MediaPublication(tmp_path) as publication,
        patch("wab_archiver.offline_publication._posix_exclusive_rename", return_value=None),
        patch("pathlib.Path.unlink", side_effect=SimulatedProcessExit),
        pytest.raises(SimulatedProcessExit),
    ):
        publication.publish(destination, lambda stage: stage.write_bytes(FIRST))
    assert destination.read_bytes() == FIRST and destination.stat().st_nlink == 2
    rollback_new_media(tmp_path, recovery)
    assert not destination.exists() and destination.parent.is_dir()
