"""Exercise avatar-only updates and portable offline reconstruction through the public CLI."""

import json
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image
from tests.archiver.test_capture import BIZ, STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MSTD, T0
from tests.e2e.test_offline_account_import import (
    PRIMARY_PHONE,
    SECOND_PHONE,
    _archived_media,
    _import,
)
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, RELATIVE, _database
from wab_archiver import offline_import
from wab_archiver.avatar_store import AVATAR_MANIFEST
from wab_archiver.main import main

GROUP = "120363000001@g.us"


def _avatar_command(root, action, *args, account=PRIMARY_PHONE):
    argv = [
        "wab-archiver",
        action,
        "--root",
        str(root),
        "--device",
        "phone-a",
        "--account",
        account,
    ]
    with (
        patch.object(sys, "argv", argv + list(map(str, args))),
        pytest.raises(SystemExit) as result,
    ):
        main()
    return result.value.code


def _package(root, folder, entries):
    mapping = folder / "links.tsv"
    mapping.write_text(
        "jid\tfile\tobserved_at\n"
        + "".join(f"{jid}\t{filename}\t{stamp}\n" for jid, filename, stamp in entries)
    )
    assert (
        _avatar_command(root, "capture-avatars", "--profile-dir", folder, "--avatar-map", mapping)
        == 0
    )


def _visible(target):
    avatar = json.loads((target / AVATAR_MANIFEST).read_bytes())["avatars"][GROUP]
    return (target / "Avatars/images" / (avatar["sha256"] + "." + avatar["extension"])).read_bytes()


def test_avatar_only_refresh_and_portable_import_replay(tmp_path, capsys):
    root = tmp_path / "collection"
    root.mkdir()
    profile = tmp_path / "export"
    profile.mkdir()
    for color in ["blue", "yellow", "red"]:
        Image.new("RGB", (5, 5), color).save(profile / (color + ".png"))
    blue = (profile / "blue.png").read_bytes()
    yellow = (profile / "yellow.png").read_bytes()
    native = _database(10, "Sample group", [(1, "attachment", 1700000000000, "one.jpg", FIRST)])
    device = FakeDevice(
        {
            f"{STD}/msgstore.db": (native, T0),
            f"{BIZ}/msgstore.db": (native, T0),
            f"{MSTD}/{RELATIVE}": (FIRST, T0),
        }
    )
    assert _capture(root, device) == 0
    (snap,) = _snapshots(root)
    opts = ("--base", "databases/whatsapp/msgstore.db", "--account", PRIMARY_PHONE)
    _package(root, profile, [(GROUP, "blue.png", "2023-01-01T00:00:00Z")])
    assert _import(root, snap, *opts) == 0
    assert (
        _import(
            root,
            snap,
            "--base",
            "databases/whatsapp-business/msgstore.db",
            "--account",
            SECOND_PHONE,
        )
        == 0
    )
    target = root / "wab" / PRIMARY_PHONE
    other = root / "wab" / SECOND_PHONE
    assert _visible(target) == blue and not (other / AVATAR_MANIFEST).exists()
    (message_media,) = _archived_media(target)
    media_stat = message_media.stat()

    _package(root, profile, [(GROUP, "yellow.png", "2024-01-01T00:00:00Z")])
    _package(root, profile, [(GROUP, "red.png", "2022-01-01T00:00:00Z")])
    _package(root, profile, [])
    with patch.object(
        offline_import,
        "import_prepared",
        side_effect=AssertionError("message import during refresh"),
    ):
        assert _avatar_command(root, "refresh-avatars") == 0
        assert "Message media files copied: 0" in capsys.readouterr().out
        assert _visible(target) == yellow
        assert _avatar_command(root, "refresh-avatars") == 0
        assert "Avatar images copied: 0" in capsys.readouterr().out
        assert _avatar_command(root, "refresh-avatars", "--archive", other) == 1
        assert _avatar_command(root, "refresh-avatars", account=SECOND_PHONE) == 0
        assert not (other / AVATAR_MANIFEST).exists()
    assert message_media.stat().st_ino == media_stat.st_ino
    assert message_media.stat().st_mtime_ns == media_stat.st_mtime_ns
    assert message_media.read_bytes() == FIRST

    shutil.rmtree(profile)
    relocated = tmp_path / "relocated"
    shutil.copytree(root / "sources", relocated / "sources")
    moved_snapshot = relocated / snap.relative_to(root)
    assert _import(relocated, moved_snapshot, *opts) == 0
    rebuilt = tmp_path / "replayed"
    assert _replay(relocated, rebuilt) == 0
    assert _visible(relocated / "wab" / PRIMARY_PHONE) == _visible(rebuilt) == yellow


def test_import_rolls_back_avatar_manifest_on_failed_state_commit(tmp_path, monkeypatch):
    root = tmp_path / "collection"
    root.mkdir()
    profile = tmp_path / "export"
    profile.mkdir()
    db = _database(10, "Sample group", [(1, "one", 1700000000000, "one.jpg", FIRST)])
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db": (db, T0)})) == 0
    (snap,) = _snapshots(root)
    target = root / "wab" / PRIMARY_PHONE
    opts = ("--base", "databases/whatsapp/msgstore.db", "--account", PRIMARY_PHONE)
    Image.new("RGB", (2, 2), "blue").save(profile / "blue.png")
    _package(root, profile, [(GROUP, "blue.png", "2023-01-01T00:00:00Z")])
    assert _import(root, snap, *opts) == 0
    Image.new("RGB", (2, 2), "red").save(profile / "red.png")
    _package(root, profile, [(GROUP, "red.png", "2024-01-01T00:00:00Z")])
    write = offline_import._write

    def fail_commit(path, state):
        if (
            path == target / offline_import._STATE
            and (state.get("pending") or {}).get("phase") == "committed"
        ):
            raise OSError("simulated failure publishing account state")
        write(path, state)

    with monkeypatch.context() as patcher:
        patcher.setattr(offline_import, "_write", fail_commit)
        assert _import(root, snap, *opts) == 1
    assert _visible(target) == (profile / "blue.png").read_bytes()
    assert _import(root, snap, *opts) == 0
    assert _visible(target) == (profile / "red.png").read_bytes()


def test_external_avatar_refresh_waits_for_managed_import_target(tmp_path, monkeypatch):
    from wab_archiver import offline_avatars, offline_selection

    root = tmp_path / "collection"
    root.mkdir()
    profile = tmp_path / "export"
    profile.mkdir()
    native = _database(10, "Group", [(1, "one", 1700000000000, "one.jpg", FIRST)])
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db": (native, T0)})) == 0
    (snap,) = _snapshots(root)
    opts = ("--base", "databases/whatsapp/msgstore.db", "--account", PRIMARY_PHONE)
    assert _import(root, snap, *opts) == 0
    target = root / "wab" / PRIMARY_PHONE
    external = tmp_path / "external"
    external.mkdir()
    Image.new("RGB", (3, 3), "red").save(profile / "red.png")
    _package(external, profile, [(GROUP, "red.png", "2024-01-01T00:00:00Z")])

    writing = threading.Event()
    attempted = threading.Event()
    resume = threading.Event()
    forward = offline_import.import_prepared
    lock = offline_selection._publication_lock

    def hold_import(*args, **kwargs):
        writing.set()
        assert resume.wait(5)
        return forward(*args, **kwargs)

    @contextmanager
    def observe_lock(directory):
        if directory == target and writing.is_set():
            attempted.set()
        with lock(directory):
            yield

    monkeypatch.setattr(offline_import, "import_prepared", hold_import)
    monkeypatch.setattr(offline_selection, "_publication_lock", observe_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        importing = pool.submit(_import, root, snap, *opts)
        assert writing.wait(5)
        refresh = pool.submit(
            offline_avatars.run_avatar_command,
            SimpleNamespace(
                command="refresh-avatars",
                root=external,
                device="phone-a",
                account=PRIMARY_PHONE,
                archive=target,
            ),
        )
        try:
            assert attempted.wait(5)
            assert not refresh.done()
        finally:
            resume.set()
        assert importing.result(timeout=5) == refresh.result(timeout=5) == 0
    assert _visible(target) == (profile / "red.png").read_bytes()
