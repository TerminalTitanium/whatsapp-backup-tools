"""Rebuild a Viewer archive through the offline CLI using only captured synthetic inputs."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from unittest.mock import patch

import pytest
from tests.archiver.conftest import _create_synthetic_crypt15, _requires_wa_crypt_tools
from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import IMG, MSTD, T0
from tests.conftest import make_android_db
from tests.e2e.test_increment_multi_cycle import (
    _create_ground_truth_base_db,
    _package_increment_zip,
)
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _archived_media, _import
from tests.fixtures.protobuf_factory import build_history_sync_frame, build_text_wmi
from wab_archiver.main import main
from wab_viewer.main import create_app


def _package(path, number):
    jid = "5550101@s.whatsapp.net"
    timestamp = 1729000100 + number
    message = build_text_wmi(jid, f"INC_{number}", f"New message {number}", 0, timestamp)
    header = {"format": "protobuf", "header": {"creation_date": timestamp * 1000}}
    members = {"messages.bin": build_history_sync_frame(jid, [message])}
    if number == 1:
        header["deleted_message_ids_files"] = ["deletedMessages_1.json"]
        members["deletedMessages_1.json"] = json.dumps({"deleted_ids": [1]})
    members["header.json"] = json.dumps(header)
    _package_increment_zip(str(path), members)
    return path.read_bytes()


def _replay(root, output, *runs):
    args = [
        "wab-archiver",
        "replay",
        "--root",
        str(root),
        "--device",
        "phone-a",
        "--account",
        PRIMARY_PHONE,
        "--output",
        str(output),
    ]
    for run in runs:
        args.extend(["--receipt", run])
    with (
        patch.object(sys, "argv", args),
        patch("wab_archiver.adb_extractor._run_adb", side_effect=AssertionError("unexpected ADB")),
        pytest.raises(SystemExit) as result,
    ):
        main()
    return result.value.code


def _check_archive(target, photo):
    with closing(sqlite3.connect(target / "Whatsapp Databases/msgstore.db")) as current:
        messages = dict(current.execute("SELECT key_id, text_data FROM message"))
    assert len(messages) == 51
    assert messages["INC_1"] == "New message 1" and messages["INC_2"] == "New message 2"
    assert "BASE_001" not in messages
    (archived,) = _archived_media(target)
    with closing(sqlite3.connect(target / "Whatsapp Databases/preserved_messages.db")) as saved:
        assert saved.execute(
            "SELECT stanza_id,text_body,archive_path FROM preserved_messages"
        ).fetchall() == [("BASE_001", "Alice message 1", archived.relative_to(target).as_posix())]
    with create_app(target).test_client() as viewer:
        chats = viewer.get("/api/chats").get_json()
        assert any(chat["id"] == "5550101" for chat in chats)
        shown = viewer.get("/api/messages?chat_id=5550101&chat_type=contact&limit=100").get_json()
        assert {"New message 1", "New message 2", "Alice message 1"} <= {
            msg.get("text_body") for msg in shown
        }
        response = viewer.get("/media/" + archived.relative_to(target).as_posix())
        assert response.status_code == 200 and response.data == photo


def test_viewer_preserves_native_rows_on_import_and_replay(tmp_path):
    with closing(make_android_db(":memory:")) as db:
        db.executescript("""
            ALTER TABLE jid ADD COLUMN server TEXT;
            INSERT INTO jid (_id, user, server) VALUES (1, '5550101', 's.whatsapp.net');
            INSERT INTO chat (_id, jid_row_id, hidden, display_message_row_id)
                VALUES (1, 1, 0, 7), (2, 1, 0, 99);
            INSERT INTO message (_id, chat_row_id, message_type, text_data, key_id)
                VALUES (7, 1, 0, NULL, 'empty-with-receipt');
            CREATE TABLE receipt_user (message_row_id INTEGER, receipt_timestamp INTEGER);
            INSERT INTO receipt_user VALUES (7, 1700000000000);
        """)
        payload = db.serialize()

    root = tmp_path / "collection"
    root.mkdir()
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db": (payload, T0)})) == 0
    (snap,) = _snapshots(root)
    assert (
        _import(root, snap, "--base", "databases/whatsapp/msgstore.db", "--account", PRIMARY_PHONE)
        == 0
    )
    imported = root / "wab" / PRIMARY_PHONE
    rebuilt = tmp_path / "standalone-replay"
    assert _replay(root, rebuilt) == 0

    for archive in (imported, rebuilt):
        with create_app(archive).test_client() as viewer:
            assert viewer.get("/api/chats").status_code == 200
        with closing(sqlite3.connect(archive / "Whatsapp Databases/msgstore.db")) as db:
            assert db.execute(
                "SELECT key_id, receipt_timestamp FROM message JOIN receipt_user ON message_row_id = _id"
            ).fetchall() == [("empty-with-receipt", 1700000000000)]
            assert db.execute(
                "SELECT _id, hidden, display_message_row_id FROM chat ORDER BY _id"
            ).fetchall() == [(1, 0, 7), (2, 0, 99)]


@_requires_wa_crypt_tools
@pytest.mark.parametrize("publish_base_first", [False, True])
def test_increment_chain_and_fresh_replay_with_deleted_attachment(tmp_path, publish_base_first):
    db_path = tmp_path / "fixture.db"
    _create_ground_truth_base_db(str(db_path))
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("ALTER TABLE message_media ADD COLUMN message_url TEXT")
        db.execute(
            "INSERT INTO message_media(message_row_id,chat_row_id,file_path,mime_type,media_name)"
            " VALUES (1,1,?,'image/jpeg','original.jpg')",
            ("Media/" + IMG,),
        )
        db.commit()
    root = tmp_path / "collection"
    root.mkdir()
    photo = b"synthetic image from a deleted message"
    names = [
        "msgstore.db.crypt15",
        "msgstore-increment-1.db.crypt15",
        "msgstore-increment-2.db.crypt15",
    ]
    paths = ["databases/whatsapp/" + n for n in names]
    payloads = [
        db_path.read_bytes(),
        _package(tmp_path / "one.zip", 1),
        _package(tmp_path / "two.zip", 2),
    ]
    remote = {
        f"{MSTD}/{IMG}": (photo, T0),
        f"{STD}/msgstore-increment-3.db.crypt15": (b"unused", T0),
    }
    keys = []
    for number, (name, payload) in enumerate(zip(names, payloads, strict=True), 1):
        key = tmp_path / f"key{number}"
        key.write_text(f"{number:02x}" * 32)
        remote[f"{STD}/{name}"] = (_create_synthetic_crypt15(payload, key.read_text()), T0)
        keys.append(str(key))
    assert _capture(root, FakeDevice(remote)) == 0
    (snap,) = _snapshots(root)
    base, one, two = paths
    args = ("--base", base, "--account", PRIMARY_PHONE, "--key-file", keys[0])
    manifest = snap / "manifest.json"
    initial = manifest.read_bytes()
    assert _import(root, snap, *args, "--increment", two, "--increment-key", two, keys[2]) == 1
    assert _import(root, snap, *args, "--increment", one, "--increment-key", one, keys[2]) == 1
    assert manifest.read_bytes() == initial and not (root / "wab" / PRIMARY_PHONE).exists()

    target = root / "wab" / PRIMARY_PHONE
    if publish_base_first:
        assert _import(root, snap, *args, "--no-increments") == 0
        (original_copy,) = _archived_media(target)
        saved_inode = original_copy.stat().st_ino
    assert _import(root, snap, *args, "--increment", one, "--increment-key", one, keys[1]) == 0
    assert (
        _import(
            root,
            snap,
            "--base",
            base,
            "--increment",
            two,
            "--increment",
            one,
            "--increment-key",
            two,
            keys[2],
        )
        == 0
    )
    assert _import(root, snap, "--base", base, "--no-increments") == 1
    assert _import(root, snap, "--base", base) == 0
    state = json.loads((target / ".wab-import/state.json").read_bytes())
    runs = [entry["receipt"] for entry in state["history"]]
    assert len(runs) == (3 if publish_base_first else 2)
    if publish_base_first:
        assert _archived_media(target) == [original_copy]
        assert original_copy.stat().st_ino == saved_inode
    latest = state["history"][-1]
    assert [i["local_path"] for i in latest["selected_increments"]] == [two, one]
    assert latest["applied_order"] == [one, two]
    _check_archive(target, photo)

    source = root / "sources/phone-a"

    def digests():
        return {
            p.relative_to(source): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in source.rglob("*")
            if p.is_file() and "logs" not in p.relative_to(source).parts
        }

    evidence = digests()
    missing_step = tmp_path / "missing-step"
    assert _replay(root, missing_step, runs[-1]) == 1
    assert not missing_step.exists()
    restored = tmp_path / "from-state"
    assert _replay(root, restored) == 0
    _check_archive(restored, photo)
    target.rename(tmp_path / "original-account")
    rebuilt = root / "wab" / PRIMARY_PHONE
    assert _replay(root, rebuilt, *runs) == 0
    _check_archive(rebuilt, photo)
    assert digests() == evidence
