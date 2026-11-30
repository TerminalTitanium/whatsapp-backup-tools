"""Native LID labels survive missing and older observations across publication and replay."""

import sqlite3
from contextlib import closing

from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _base, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.viewer_client import archive_client


def test_native_lid_labels_survive_old_and_missing_observations_and_replay(tmp_path):
    root = tmp_path / "sources-and-accounts"
    root.mkdir()
    device = FakeDevice({})
    number = "12025550181"
    jid = number + "@lid"
    snapshots = []
    for i, name in enumerate(["Old name", "Older than selected", "New name", None, "+12•••181"]):
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(_base(number, {1: f"message {i}"}, None))
            db.execute("UPDATE jid SET raw_string=?", (jid,))
            db.execute("CREATE TABLE lid_display_name (lid_row_id INTEGER,display_name,username)")
            if name:
                db.execute("INSERT INTO lid_display_name VALUES (1,?,NULL)", (name,))
            db.commit()
            device.files[f"{STD}/msgstore.db"] = (db.serialize(), 1700000000 + i)
        previous = set(_snapshots(root))
        assert _capture(root, device) == 0
        (snap,) = set(_snapshots(root)) - previous
        snapshots.append(snap)
    target = root / "wab" / PRIMARY_PHONE
    options = ("--base", "databases/whatsapp/msgstore.db", "--account", PRIMARY_PHONE)

    def display(archive):
        with archive_client(archive) as client:
            (chat,) = client.get("/api/chats").get_json()
            assert chat["id"] == jid and chat["phone_number"] == ""
            return chat["display_name"]

    assert _import(root, snapshots[0], *options) == 0
    assert display(target) == "Old name"
    # Simulate opening a pre-T09 managed archive. The previous working DB
    # must establish the last label before the incoming DB removes it.
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as arc:
        arc.execute("DROP TABLE offline_native_contact_names")
        arc.commit()
    assert _import(root, snapshots[3], *options, "--confirm-next") == 0
    assert display(target) == "Old name"
    assert _import(root, snapshots[2], *options, "--confirm-next") == 0
    assert display(target) == "New name"
    assert _import(root, snapshots[1], *options, "--confirm-next") == 0
    assert display(target) == "New name"
    assert _import(root, snapshots[4], *options, "--confirm-next") == 0
    assert display(target) == "New name"
    restored = tmp_path / "restored"
    assert _replay(root, restored) == 0
    assert display(restored) == "New name"
