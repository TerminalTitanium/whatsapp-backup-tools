"""Continue an existing Android account from offline iPhone captures."""

import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.archiver.test_capture import BIZ, STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import T0
from tests.e2e.test_ios_backup_preflight import (
    BUSINESS,
    STANDARD,
    _add_file,
    _chat_db,
    _create_backup,
    _snapshot,
)
from tests.e2e.test_offline_account_import import (
    PRIMARY_PHONE,
    SECOND_PHONE,
    _base,
    _import,
    _Terminal,
)
from wab_archiver import managed_ios
from wab_archiver.main import main
from wab_viewer import archive_collection

A, B = PRIMARY_PHONE, SECOND_PHONE
ANDROID_BASE = "databases/whatsapp/msgstore.db"


def _cli(*args):
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2]), PYTHONUTF8="1")
    return subprocess.run(
        [sys.executable, "-m", "wab_archiver.main", *map(str, args)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


@pytest.fixture
def collection(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    android = FakeDevice(
        {
            f"{STD}/msgstore.db": (_base("15550001001", {1: "Android first account"}), T0),
            f"{BIZ}/msgstore.db": (_base("15550001002", {1: "Android second account"}), T0),
        }
    )
    assert _capture(root, android) == 0
    (snapshot,) = _snapshots(root)
    assert _import(root, snapshot, "--base", ANDROID_BASE, "--account", A) == 0
    assert (
        _import(root, snapshot, "--base", "databases/whatsapp-business/msgstore.db", "--account", B)
        == 0
    )
    return root, snapshot


def _ios_args(root, backup, account=None, business=False):
    args = ["import-ios", "--root", str(root), "--device", "iphone", "--ios-backup", str(backup)]
    if account:
        args.extend(["--account", account])
    if business:
        args.append("--business")
    return args


def _ios_backup(path, text="iPhone first account", owner=None, media=False):
    _create_backup(path)
    db = _add_file(path, STANDARD, "ChatStorage.sqlite", _chat_db("15550001001", text, 1))
    _add_file(path, BUSINESS, "ChatStorage.sqlite", _chat_db("15550001002", "iPhone business", 1))
    if owner:
        _add_file(
            path,
            STANDARD,
            "Library/Preferences/group.net.whatsapp.WhatsApp.shared.plist",
            plistlib.dumps({"OwnJabberID": owner[1:] + "@s.whatsapp.net"}),
        )
    if media:
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("INSERT INTO ZWAMEDIAITEM(Z_PK,ZMEDIALOCALPATH) VALUES (1,'photo.jpg')")
            conn.execute("UPDATE ZWAMESSAGE SET ZMEDIAITEM=1, ZMESSAGETYPE=1")
            conn.commit()
        _add_file(path, STANDARD, "Message/photo.jpg", b"synthetic image")
    return db


def _messages(client, url):
    (chat,) = client.get(url + "api/chats").get_json()
    return str(
        client.get(
            url + "api/messages", query_string={"chat_id": chat["id"], "chat_type": "contact"}
        ).get_json()
    )


def test_account_continuation_and_offline_recovery(collection, tmp_path, monkeypatch):
    root, snapshot = collection
    backup = tmp_path / "phone-backup"
    _ios_backup(backup, media=True)
    before = _snapshot(backup)
    target, other = root / "wab" / A, root / "wab" / B
    other_before = _snapshot(other)
    state = target / ".wab-import/state.json"
    android_state = state.read_bytes()
    result = _cli(*_ios_args(root, backup, A))
    assert result.returncode == 0, result.stderr
    assert before == _snapshot(backup)
    (record,) = managed_ios.source_history(target)
    assert state.read_bytes() == android_state and _snapshot(other) == other_before
    assert record["owner_basis"] == "operator" and record["device"] == "iphone"
    assert sorted(root.joinpath("wab").iterdir()) == [target, other]
    relocated = backup.rename(tmp_path / "renamed-backup")
    repeat = _cli(*_ios_args(root, relocated, A))
    assert repeat.returncode == 0 and "already in the account" in repeat.stdout
    assert _cli(*_ios_args(root, relocated, B)).returncode == 1
    second = tmp_path / "another-backup"
    _ios_backup(second, text="iPhone later capture", owner=A)
    assert _cli(*_ios_args(root, second, B)).returncode == 1
    assert _cli(*_ios_args(root, second, A)).returncode == 0
    history = managed_ios.source_history(target)
    assert len(history) == 2 and history[-1]["owner_basis"] == "native-and-operator"
    assert _snapshot(other) == other_before
    assert _cli(*_ios_args(root, relocated, B, business=True)).returncode == 0
    assert len(managed_ios.source_history(other)) == 1
    # Failed Android publication rolls back its own files only.
    with patch("wab_archiver.offline_import.import_prepared", side_effect=OSError("interrupted")):
        assert _import(root, snapshot, "--base", ANDROID_BASE) == 1
    assert managed_ios.source_history(target) == history
    # A subsequent successful Android publication leaves the iPhone captures intact.
    assert _import(root, snapshot, "--base", ANDROID_BASE) == 0
    assert managed_ios.source_history(target) == history
    for original in (relocated, second):
        shutil.rmtree(original)
    # Actual CLI rebuild after the Android account and both original iPhone backups are gone.
    runs = [entry["receipt"] for entry in json.loads(state.read_bytes())["history"]]
    portable = target.rename(tmp_path / "portable")
    result = _cli(
        "replay",
        "--root",
        root,
        "--device",
        "phone-a",
        "--account",
        A,
        "--output",
        target,
        "--include-ios",
        *[v for run in runs for v in ("--receipt", run)],
    )
    assert result.returncode == 0, result.stderr
    assert managed_ios.source_history(target) == history
    assert managed_ios.source_history(portable) == history
    opened = []
    native_app = archive_collection.create_app

    def track(*args, **kwargs):
        app = native_app(*args, **kwargs)
        opened.append(app.extensions["viewer"])
        return app

    monkeypatch.setattr(archive_collection, "create_app", track)
    try:
        app = archive_collection.create_collection_app(
            archive_collection.discover_archives(root / "wab")
        )
        client = app.test_client()
        android_url = client.get("/").headers["Location"]
        html = client.get(android_url).get_data(as_text=True)
        account_picker = html.split('id="archive-switcher"', 1)[1].split("</details>", 1)[0]
        assert account_picker.count("<a href=") == 2
        assert A in account_picker and B in account_picker and "iPhone" not in account_picker
        assert "Android first account" in _messages(client, android_url)
        urls = re.findall(r'href="([^"]+/sources/[0-9a-f]+/)"', html)
        assert len(urls) == 2
        assert "iPhone first account" in _messages(client, urls[0])
        assert "iPhone later capture" in _messages(client, urls[1])
        media = list((target / managed_ios.HISTORY / record["id"]).glob("Contacts/**/*photo*"))
        assert len(media) == 1
        assert (
            client.get(
                urls[0]
                + "media/"
                + media[0].relative_to(target / managed_ios.HISTORY / record["id"]).as_posix()
            ).data
            == b"synthetic image"
        )
        assert (
            client.get(android_url + "media/" + media[0].relative_to(target).as_posix()).status_code
            == 403
        )
        direct = archive_collection.create_collection_app([portable], direct=True).test_client()
        assert "Source history" in direct.get("/").get_data(as_text=True)
        assert "iPhone later capture" in _messages(direct, "/sources/" + history[1]["id"] + "/")
    finally:
        for ctx in opened:
            ctx.close()


def test_contradictory_and_interrupted_sources(collection, tmp_path):
    root, _ = collection
    backup = tmp_path / "phone"
    _ios_backup(backup, owner=A)
    assert _cli(*_ios_args(root, backup, "+15550001999")).returncode == 1
    assert _cli(*_ios_args(root, backup, B)).returncode == 1
    assert not managed_ios.source_history(root / "wab" / A)
    original = managed_ios._rename_new

    def interrupted(source, destination):
        if destination.parent.name == "ios":
            raise OSError("simulated interruption")
        original(source, destination)

    argv = ["wab-archiver", *_ios_args(root, backup)]
    with (
        patch.object(sys, "argv", argv),
        patch.object(sys, "stdin", _Terminal(A + "\n")),
        patch.object(sys, "stderr", _Terminal()),
        patch.object(managed_ios, "_rename_new", interrupted),
        pytest.raises(SystemExit) as failed,
    ):
        main()
    assert failed.value.code == 1 and not managed_ios.source_history(root / "wab" / A)
    assert _cli(*_ios_args(root, backup, A)).returncode == 0
    assert len(managed_ios.source_history(root / "wab" / A)) == 1
    saved = next(
        p for p in (root / "sources/.ios-captures").iterdir() if not p.name.startswith(".")
    )
    with closing(sqlite3.connect(saved / "Manifest.db")) as db:
        file_id = db.execute(
            "SELECT fileID FROM Files WHERE relativePath='ChatStorage.sqlite'"
        ).fetchone()[0]
    (saved / file_id[:2] / file_id).write_bytes(b"changed")
    assert _cli(*_ios_args(root, backup, A)).returncode == 1


def test_missing_media_later_arrival_and_lost_recovery_sources(collection, tmp_path):
    root, _ = collection
    backup = tmp_path / "phone"
    _ios_backup(backup, media=True)
    with closing(sqlite3.connect(backup / "Manifest.db")) as db:
        media_id = db.execute(
            "SELECT fileID FROM Files WHERE relativePath='Message/photo.jpg'"
        ).fetchone()[0]
    photo = backup / media_id[:2] / media_id
    photo.unlink()
    result = _cli(*_ios_args(root, backup, A))
    assert result.returncode == 0 and "Missing: 1" in result.stdout
    photo.write_bytes(b"synthetic image")
    result = _cli(*_ios_args(root, backup, A))
    assert result.returncode == 0 and "Media copied: 1" in result.stdout
    target = root / "wab" / A
    history = managed_ios.source_history(target)
    assert len(history) == 2
    capture_id = history[0]["id"]
    saved = root / "sources/.ios-captures" / capture_id
    confirmation = root / "sources/.ios-confirmations" / A / (capture_id + ".json")
    output = tmp_path / "rebuilt"
    args = ["replay", "--root", root, "--device", "phone-a", "--account", A, "--output", output]
    result = _cli(*args)
    assert result.returncode == 0, result.stderr
    assert managed_ios.source_history(output) == history
    shutil.rmtree(output)
    receipt_path = saved / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    receipt_path.write_text(json.dumps({**receipt, "account": B}))
    assert _cli(*args).returncode == 1 and not output.exists()
    receipt_path.write_text(json.dumps(receipt))
    shutil.rmtree(saved)
    assert _cli(*args).returncode == 1 and not output.exists()
    confirmation.unlink()
    assert _cli(*args).returncode == 1 and not output.exists()


def test_backup_which_changes_during_owner_prompt_is_rejected(collection, tmp_path, monkeypatch):
    root, _ = collection
    backup = tmp_path / "phone"
    _ios_backup(backup)
    status = backup / "Status.plist"
    status.write_bytes(plistlib.dumps({"SnapshotState": "finished"}))

    def interrupt(_prompt):
        status.write_bytes(plistlib.dumps({"SnapshotState": "running"}))
        return A

    monkeypatch.setattr("wab_archiver.offline_account._read_line", interrupt)
    with (
        patch.object(sys, "argv", ["wab-archiver", *_ios_args(root, backup)]),
        patch.object(sys, "stdin", _Terminal()),
        patch.object(sys, "stderr", _Terminal()),
        pytest.raises(SystemExit) as error,
    ):
        main()
    assert error.value.code == 1
    assert not managed_ios.source_history(root / "wab" / A)
