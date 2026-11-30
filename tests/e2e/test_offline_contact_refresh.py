"""Refresh a managed account's names offline and read them through Viewer's normal routes."""

import sqlite3
import sys
import time
from contextlib import closing
from unittest.mock import patch

import pytest
from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _archived_media, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, RELATIVE, _database
from wab_archiver.main import main
from wab_viewer.main import create_app

CONTACT = "10000000001"
UNNAMED = "12025550133"
LID = "177777777777777"


def _native_database():
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(_database(10, "Project", [(20, "photo", 1700000000000, "photo.jpg", FIRST)]))
        db.executemany(
            "INSERT INTO jid (_id,user,server,raw_string) VALUES (?,?,?,?)",
            [
                (13, UNNAMED, "s.whatsapp.net", UNNAMED + "@s.whatsapp.net"),
                (14, LID, "lid", LID + "@lid"),
            ],
        )
        for cid, jid_id in [(22, 12), (23, 13), (24, 14)]:
            db.execute(
                "INSERT INTO chat (_id,jid_row_id,sort_timestamp,display_message_row_id) "
                "VALUES (?,?,1700000000000,?)",
                (cid, jid_id, cid),
            )
            db.execute(
                "INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,"
                "text_data,message_type,key_id) VALUES (?,?,0,?,1700000000000,'Hello',0,?)",
                (cid, cid, jid_id, f"key-{cid}"),
            )
        db.executescript("""
            ALTER TABLE message ADD COLUMN starred INTEGER DEFAULT 0;
            UPDATE message SET text_data='quartz', starred=1 WHERE _id=20;
            CREATE TABLE call_log (_id INTEGER PRIMARY KEY, call_id, jid_row_id,
                                   from_me, timestamp, video_call, duration, call_result);
            INSERT INTO call_log VALUES (101,'known-call',12,0,1700000100000,0,120,1);
            INSERT INTO call_log VALUES (102,'lid-call',14,0,1700000110000,0,120,1);
        """)
        db.commit()
        return db.serialize()


def _export(name):
    return (
        0,
        f"Row: 0 display_name={name}, data1={CONTACT}@s.whatsapp.net, "
        "data4=NULL, mimetype=vnd.android.cursor.item/vnd.com.whatsapp.profile\n",
    )


def _refresh(root):
    args = [
        "wab-archiver",
        "refresh-contacts",
        "--root",
        str(root),
        "--device",
        "phone-a",
        "--account",
        PRIMARY_PHONE,
    ]
    with (
        patch.object(sys, "argv", args),
        patch("wab_archiver.adb_extractor._run_adb", side_effect=AssertionError("unexpected ADB")),
        patch(
            "wab_archiver.main._copy_or_skip", side_effect=AssertionError("unexpected media copy")
        ),
        pytest.raises(SystemExit) as result,
    ):
        main()
    assert result.value.code == 0


def _check_viewer(target, name, *, index=False):
    with create_app(target).test_client() as viewer:
        chats = viewer.get("/api/chats").get_json()
        direct = {str(c["id"]): c for c in chats if c["type"] == "contact"}
        assert direct[CONTACT]["display_name"] == name
        assert direct[UNNAMED]["display_name"] == "+" + UNNAMED
        unknown = next(c for key, c in direct.items() if key.startswith(LID))
        assert unknown["display_name"].casefold() == "unknown contact"
        group = next(c for c in chats if c["type"] == "group")
        query = {"chat_id": group["id"], "chat_type": "group"}
        for _ in range(2):
            (message,) = viewer.get("/api/messages", query_string=query).get_json()
            assert message["sender"] == name
        starred = viewer.get("/api/starred", query_string={"q": name}).get_json()["messages"]
        assert [row["sender_name"] for row in starred] == [name]
        calls = {r["id"]: r for r in viewer.get("/api/calls").get_json()["calls"]}
        assert calls["known-call"]["caller_name"] == name
        assert calls["lid-call"]["caller_name"] == "Unknown Contact"
        assert not calls["lid-call"]["caller_phone"]
        if index:
            assert viewer.post("/api/index/all").status_code == 200
            deadline = time.monotonic() + 10
            while viewer.get("/api/index/progress").get_json()["running"]:
                assert time.monotonic() < deadline
                time.sleep(0.01)
        hits = viewer.get("/api/search", query_string={**query, "q": "quartz"}).get_json()[
            "results"
        ]
        assert [hit["sender"] for hit in hits] == [name]


def test_contact_refresh_updates_warm_chat_group_and_search_without_media(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    device = FakeDevice(
        {f"{STD}/msgstore.db": (_native_database(), T0), f"{MSTD}/{RELATIVE}": (FIRST, T0)}
    )
    device.contacts = _export("First Name")
    assert _capture(root, device) == 0
    (first,) = _snapshots(root)
    assert (
        _import(
            root,
            first,
            "--base",
            "databases/whatsapp/msgstore.db",
            "--account",
            PRIMARY_PHONE,
            "--media-root",
            "whatsapp",
        )
        == 0
    )
    sources = root / "sources/phone-a"
    book = sources / "contacts/wa_contacts"
    original_book = book.read_bytes()
    target = root / "wab" / PRIMARY_PHONE
    _check_viewer(target, "First Name", index=True)
    (photo,) = _archived_media(target)
    stat = photo.stat()
    history = (target / ".wab-import/state.json").read_bytes()
    device.contacts = _export("New Name")
    assert _capture(root, device) == 0
    current_book = book.read_bytes()

    # The separate refresh must work even when the captured media isn't mounted.
    media = sources / "media"
    parked = tmp_path / "parked-media"
    media.rename(parked)
    try:
        _refresh(root)
        _check_viewer(target, "New Name")
        book.write_bytes(original_book)
        _refresh(root)
        _check_viewer(target, "New Name")
        book.write_bytes(current_book)
        _refresh(root)
    finally:
        parked.rename(media)

    assert (target / ".wab-import/state.json").read_bytes() == history
    assert _archived_media(target) == [photo]
    assert (photo.stat().st_ino, photo.stat().st_mtime_ns) == (stat.st_ino, stat.st_mtime_ns)
    assert photo.read_bytes() == FIRST
    rebuilt = tmp_path / "rebuilt"
    assert _replay(root, rebuilt) == 0
    _check_viewer(rebuilt, "New Name", index=True)

    # The original sender is still identifiable after a later base removes the message.
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(_native_database())
        db.executescript("""
            DELETE FROM message_media WHERE message_row_id=20;
            DELETE FROM message WHERE _id=20;
            INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,text_data,
                                 message_type,key_id)
                VALUES (21,10,0,12,1700000000010,'Current message',0,'later');
            UPDATE chat SET display_message_row_id=21 WHERE _id=10;
        """)
        device.files[f"{STD}/msgstore.db"] = (db.serialize(), T0)
    previous = set(_snapshots(root))
    assert _capture(root, device) == 0
    (last,) = set(_snapshots(root)) - previous
    assert (
        _import(
            root,
            last,
            "--base",
            "databases/whatsapp/msgstore.db",
            "--account",
            PRIMARY_PHONE,
            "--media-root",
            "whatsapp",
            "--confirm-next",
        )
        == 0
    )
    device.contacts = _export("Later Name")
    assert _capture(root, device) == 0
    _refresh(root)
    with create_app(target).test_client() as viewer:
        group = next(c for c in viewer.get("/api/chats").get_json() if c["type"] == "group")
        query = {"chat_id": group["id"], "chat_type": "group"}
        messages = viewer.get("/api/messages", query_string=query).get_json()
        retained = next(m for m in messages if m.get("is_preserved"))
        assert retained["text_body"] == "quartz" and retained["sender"] == "Later Name"
        starred = viewer.get("/api/starred", query_string={"q": "Later Name"}).get_json()[
            "messages"
        ]
        assert [r["sender_name"] for r in starred] == ["Later Name"]


@pytest.mark.parametrize("removed", [(22,), (24,), (22, 24)], ids=["phone", "lid", "both"])
def test_retained_contact_with_shared_phone_and_lid_digits_stays_separate(tmp_path, removed):
    root = tmp_path / "collection"
    root.mkdir()
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(_native_database())
        db.execute("DELETE FROM call_log")
        db.execute("UPDATE message SET key_id='shared-stanza' WHERE _id IN (22,24)")
        db.execute("UPDATE jid SET user=?,raw_string=? WHERE _id=14", (CONTACT, CONTACT + "@lid"))
        db.execute("UPDATE message SET text_data='tokenphone' WHERE _id=22")
        db.execute("UPDATE message SET text_data='tokenlid' WHERE _id=24")
        db.commit()
        original = db.serialize()
        for cid in removed:
            (rid,) = db.execute("SELECT jid_row_id FROM chat WHERE _id=?", (cid,)).fetchone()
            db.execute("DELETE FROM message WHERE chat_row_id=? OR sender_jid_row_id=?", (cid, rid))
            db.execute("DELETE FROM chat WHERE _id=?", (cid,))
            db.execute("DELETE FROM jid WHERE _id=?", (rid,))
        db.commit()
        db.execute(
            "DELETE FROM message_media WHERE message_row_id NOT IN (SELECT _id FROM message)"
        )
        db.execute(
            "UPDATE chat SET display_message_row_id=NULL WHERE display_message_row_id NOT IN (SELECT _id FROM message)"
        )
        db.commit()
        current = db.serialize()
    device = FakeDevice({f"{STD}/msgstore.db": (original, T0), f"{MSTD}/{RELATIVE}": (FIRST, T0)})
    device.contacts = _export("Known Name")
    assert _capture(root, device) == 0
    (first,) = _snapshots(root)
    opts = (
        "--base",
        "databases/whatsapp/msgstore.db",
        "--account",
        PRIMARY_PHONE,
        "--media-root",
        "whatsapp",
    )
    assert _import(root, first, *opts) == 0
    device.files[f"{STD}/msgstore.db"] = (current, T0)
    assert _capture(root, device) == 0
    (second,) = set(_snapshots(root)) - {first}
    assert _import(root, second, *opts, "--confirm-next") == 0
    archives = [root / "wab" / PRIMARY_PHONE]
    if len(removed) == 2:
        rebuilt = tmp_path / "rebuilt"
        assert _replay(root, rebuilt) == 0
        archives.append(rebuilt)
    for archive in archives:
        _assert_separate_threads(archive)


def _assert_separate_threads(archive):
    with create_app(archive).test_client() as client:
        peers = {c["id"]: c for c in client.get("/api/chats").get_json() if c["type"] == "contact"}
        assert peers[CONTACT]["display_name"] == "Known Name"
        assert peers[CONTACT + "@lid"]["display_name"] == "Unknown Contact"
        assert not peers[CONTACT + "@lid"]["phone_number"]
        assert client.post("/api/index/all").status_code == 200
        deadline = time.monotonic() + 10
        while client.get("/api/index/progress").get_json()["running"]:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        for key, token in [(CONTACT, "tokenphone"), (CONTACT + "@lid", "tokenlid")]:
            query = {"chat_id": key, "chat_type": "contact"}
            messages = client.get("/api/messages", query_string=query).get_json()
            assert [row["text_body"] for row in messages] == [token]
            hits = client.get("/api/search", query_string={**query, "q": "token*"}).get_json()[
                "results"
            ]
            assert [row["text_body"] for row in hits] == [token]
