"""Recover exact Android message attachments through the public CLI using saved Mac files."""

import csv
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from unittest.mock import patch

import pytest
from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, RELATIVE, SECOND, _database, _open_photos
from wab_archiver.main import main


def _recover(root, report, directory, *args):
    argv = [
        "wab-archiver",
        "recover-media",
        "--root",
        str(root),
        "--device",
        "phone-a",
        "--account",
        PRIMARY_PHONE,
        "--report",
        str(report),
        "--source",
        str(directory),
        *args,
    ]
    with patch.object(sys, "argv", argv), pytest.raises(SystemExit) as result:
        main()
    return result.value.code


def _latest(root):
    state = json.loads((root / "wab" / PRIMARY_PHONE / ".wab-import/state.json").read_bytes())
    return root / "sources/phone-a/logs" / state["history"][-1]["receipt"]


def test_recover_conflict_and_pathless_file_then_replay_without_mac(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    initial = _database(
        10,
        "Photos",
        [
            (20, "known", 1700000000000, "shared.jpg", FIRST),
            (21, "pathless", 1700000000100, "missing.jpg", SECOND),
        ],
    )
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(initial)
        db.execute("UPDATE message_media SET file_path=NULL WHERE message_row_id=21")
        db.commit()
        native = db.serialize()
    inputs = {f"{STD}/msgstore.db": (native, T0), f"{MSTD}/{RELATIVE}": (b"wrong bytes", T0)}
    assert _capture(root, FakeDevice(inputs)) == 0
    (snapshot,) = _snapshots(root)
    options = ("--base", "databases/whatsapp/msgstore.db", "--account", PRIMARY_PHONE)
    assert _import(root, snapshot, *options) == 0
    previous = _latest(root) / "missing_media_report.csv"
    saved_report = previous.read_bytes()
    folder = tmp_path / "Mac files"
    folder.mkdir()
    (folder / "shared.jpg").write_bytes(b"same name, unrelated image")
    (folder / "renamed file.bin").write_bytes(FIRST)
    (folder / "other, file.jpg").write_bytes(SECOND)
    assert _recover(root, previous, folder) == 0
    assert _recover(root, previous, folder) == 0
    assert (folder / "renamed file.bin").read_bytes() == FIRST
    folder.rename(tmp_path / "disconnected")

    assert _import(root, snapshot, *options) == 0
    repaired = _latest(root)
    with (repaired / "missing_media_report.csv").open(newline="") as f:
        assert list(csv.DictReader(f)) == []
    target = root / "wab" / PRIMARY_PHONE
    expected = {"known": FIRST, "pathless": SECOND}
    paths = _open_photos(target, "Photos", expected)
    assert len(set(paths.values())) == len(expected)
    assert _import(root, snapshot, *options) == 0
    receipt = json.loads((_latest(root) / "receipt.json").read_bytes())
    assert receipt["summary"]["copied_bytes"] == 0
    assert previous.read_bytes() == saved_report
    assert (snapshot / "databases/whatsapp/msgstore.db").read_bytes() == native
    assert (root / "sources/phone-a/media/whatsapp/Media" / RELATIVE).read_bytes() == b"wrong bytes"
    rebuilt = tmp_path / "viewer-rebuild"
    assert _replay(root, rebuilt) == 0
    assert _open_photos(rebuilt, "Photos", expected) == paths

    # The saved package is the replay source after disconnecting the original Mac directory.
    payload = root / "sources/mac/media/files" / hashlib.sha256(SECOND).hexdigest()
    signature = payload.stat()
    payload.write_bytes(b"x" * len(SECOND))
    os.utime(payload, ns=(signature.st_atime_ns, signature.st_mtime_ns))
    assert _import(root, snapshot, *options) == 1
    assert _open_photos(target, "Photos", expected) == paths
    assert _replay(root, tmp_path / "corrupt-rebuild") == 1
    assert not (tmp_path / "corrupt-rebuild").exists()
