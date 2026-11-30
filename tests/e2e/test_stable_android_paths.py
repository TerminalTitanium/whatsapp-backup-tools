"""Verify managed attachment routes through capture, successive imports, Viewer and replay."""

import hashlib
import json
import sqlite3
from contextlib import closing
from urllib.parse import quote

from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MBIZ, MSTD, T0
from tests.conftest import make_android_db
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from wab_viewer.main import create_app

RELATIVE = "WhatsApp Documents/shared.jpg"
FIRST = b"original photo in the group"
SECOND = b"another photo with the same source path"


def _database(chat_id, subject, messages):
    with closing(make_android_db(":memory:")) as db:
        db.executescript("""
            ALTER TABLE jid ADD COLUMN server TEXT;
            ALTER TABLE message_media ADD COLUMN file_hash BLOB;
        """)
        group = chat_id + 1
        sender = chat_id + 2
        db.executemany(
            "INSERT INTO jid (_id,user,server,raw_string) VALUES (?,?,?,?)",
            [
                (group, "120363000001", "g.us", "120363000001@g.us"),
                (sender, "10000000001", "s.whatsapp.net", "10000000001@s.whatsapp.net"),
            ],
        )
        db.execute(
            "INSERT INTO chat (_id,jid_row_id,subject,sort_timestamp,display_message_row_id)"
            " VALUES (?,?,?,?,?)",
            (chat_id, group, subject, max(row[2] for row in messages), messages[-1][0]),
        )
        for msg_id, key, timestamp, name, data in messages:
            db.execute(
                "INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,"
                "message_type,key_id) VALUES (?,?,0,?,?,1,?)",
                (msg_id, chat_id, sender, timestamp, key),
            )
            db.execute(
                "INSERT INTO message_media (message_row_id,chat_row_id,file_path,mime_type,"
                "media_name,file_hash) VALUES (?,?,?,'image/jpeg',?,?)",
                (msg_id, chat_id, "Media/" + RELATIVE, name, hashlib.sha256(data).digest()),
            )
        db.commit()
        return db.serialize()


def _import_group(root, device, chat_id, subject, sender_name, messages, *options):
    device.files[f"{STD}/msgstore.db"] = (_database(chat_id, subject, messages), T0)
    device.contacts = (
        0,
        f"Row: 0 display_name={sender_name}, data1=10000000001@s.whatsapp.net, "
        "data4=NULL, mimetype=vnd.android.cursor.item/vnd.com.whatsapp.profile\n",
    )
    previous = set(_snapshots(root))
    assert _capture(root, device) == 0
    (snap,) = set(_snapshots(root)) - previous
    assert (
        _import(
            root,
            snap,
            "--base",
            "databases/whatsapp/msgstore.db",
            "--account",
            PRIMARY_PHONE,
            "--media-root",
            "whatsapp",
            "--media-root",
            "whatsapp-business",
            *options,
        )
        == 0
    )
    return snap


def _open_photos(target, subject, expected, sender=None):
    with create_app(target).test_client() as client:
        groups = [c for c in client.get("/api/chats").get_json() if c["type"] == "group"]
        group = next(c for c in groups if c["display_name"] == subject)
        params = {"chat_id": group["id"], "chat_type": "group"}
        messages = client.get("/api/messages", query_string=params).get_json()
        gallery = client.get("/api/media", query_string={**params, "archived": 1}).get_json()
        paths = {}
        for key, data in expected.items():
            (message,) = [m for m in messages if m["stanza_id"] == key]
            if sender is not None:
                assert message["sender"] == sender
            path = message["archive_path"]
            assert any(
                m["msg_id"] == message["msg_id"] and m["archive_path"] == path for m in gallery
            )
            response = client.get("/media/" + quote(path))
            assert response.status_code == 200 and response.data == data
            paths[key] = path
        return paths


def test_renamed_group_with_shared_original_paths_and_new_attachment(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    device = FakeDevice({f"{MSTD}/{RELATIVE}": (FIRST, T0), f"{MBIZ}/{RELATIVE}": (SECOND, T0)})
    first_time = 1700000000000
    _import_group(
        root,
        device,
        10,
        "Group #1 at 50%25",
        "First Sender",
        [
            (20, "old-photo", first_time, "photo.jpg", FIRST),
        ],
    )
    target = root / "wab" / PRIMARY_PHONE
    first = _open_photos(target, "Group #1 at 50%25", {"old-photo": FIRST})["old-photo"]
    original = target / first
    stat = original.stat()
    snap = _import_group(
        root,
        device,
        30,
        "Renamed Group",
        "Renamed Sender",
        [
            (40, "old-photo", first_time + 370 * 86400000, "renamed.jpg", FIRST),
            (41, "new-photo", first_time + 10, "photo.jpg", SECOND),
        ],
        "--confirm-next",
    )
    state = json.loads((target / ".wab-import/state.json").read_bytes())
    receipt = root / "sources/phone-a/logs" / state["history"][-1]["receipt"] / "receipt.json"
    summary = json.loads(receipt.read_bytes())["summary"]
    assert (summary["copied"], summary["copied_bytes"]) == (1, len(SECOND))
    photos = {"old-photo": FIRST, "new-photo": SECOND}
    final = _open_photos(target, "Renamed Group", photos, "Renamed Sender")
    assert final["old-photo"] == first and final["new-photo"] != first
    assert (target / final["new-photo"]).parent == original.parent
    assert (original.stat().st_ino, original.stat().st_mtime_ns) == (stat.st_ino, stat.st_mtime_ns)
    assert _import(root, snap, "--base", "databases/whatsapp/msgstore.db") == 0
    assert _open_photos(target, "Renamed Group", photos) == final
    restored = tmp_path / "restored"
    assert _replay(root, restored) == 0
    assert _open_photos(restored, "Renamed Group", photos) == final

    # The surviving photo still uses the same Android path as the deleted message.
    _import_group(
        root,
        device,
        30,
        "Renamed Group",
        "Renamed Sender",
        [(41, "new-photo", first_time + 10, "photo.jpg", SECOND)],
        "--confirm-next",
    )
    with closing(sqlite3.connect(target / "Whatsapp Databases/preserved_messages.db")) as db:
        assert db.execute(
            "SELECT archive_path FROM preserved_messages WHERE stanza_id = 'old-photo'"
        ).fetchall() == [(first,)]


def test_primary_and_extended_attachments_survive_viewer_cache_and_preservation(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    first_time = 1700000000000
    payload = _database(10, "Album", [(20, "album", first_time, "one.jpg", FIRST)])
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(payload)
        db.executescript("""
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY, file_path TEXT,
                mime_type TEXT, file_hash BLOB, width INTEGER, height INTEGER, file_size INTEGER,
                external_url TEXT);
            CREATE TABLE message_media_map (message_row_id INTEGER, media_row_id INTEGER,
                chat_row_id INTEGER);
            INSERT INTO message_media_map VALUES (20, 71, 10);
        """)
        db.execute(
            "INSERT INTO extended_media_data VALUES (71,?,'image/jpeg',?,0,0,?,NULL)",
            ("Media/" + RELATIVE, hashlib.sha256(SECOND).digest(), len(SECOND)),
        )
        db.commit()
        payload = db.serialize()
    device = FakeDevice(
        {
            f"{STD}/msgstore.db": (payload, T0),
            f"{MSTD}/{RELATIVE}": (FIRST, T0),
            f"{MBIZ}/{RELATIVE}": (SECOND, T0),
        }
    )
    assert _capture(root, device) == 0
    (snap,) = _snapshots(root)
    assert (
        _import(
            root,
            snap,
            "--base",
            "databases/whatsapp/msgstore.db",
            "--account",
            PRIMARY_PHONE,
            "--media-root",
            "whatsapp",
            "--media-root",
            "whatsapp-business",
        )
        == 0
    )
    target = root / "wab" / PRIMARY_PHONE
    with create_app(target).test_client() as viewer:
        params = {"chat_id": "10", "chat_type": "group"}
        for _ in range(2):
            messages = viewer.get("/api/messages", query_string=params).get_json()
            (msg,) = [m for m in messages if m["stanza_id"] == "album"]
            paths = {item["archive_path"] for item in msg["attachments"]}
            assert len(paths) == 2
            assert {viewer.get("/media/" + quote(path)).data for path in paths} == {FIRST, SECOND}
        gallery = viewer.get("/api/media", query_string={**params, "archived": 1}).get_json()
        assert {item["archive_path"] for item in gallery} == paths

    _import_group(
        root,
        device,
        10,
        "Album",
        "Sender",
        [(21, "later", first_time + 100, "later.jpg", FIRST)],
        "--confirm-next",
    )
    with create_app(target).test_client() as viewer:
        messages = viewer.get("/api/messages", query_string=params).get_json()
        (old,) = [m for m in messages if m["stanza_id"] == "album"]
        assert {item["archive_path"] for item in old["attachments"]} == paths
