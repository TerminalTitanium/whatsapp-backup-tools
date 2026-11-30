"""Native receipt identities and unresolved add-on receipts survive offline CLI replay."""

import json
import sqlite3
from contextlib import closing

from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import T0
from tests.archiver.test_offline_increments import _zip
from tests.e2e.test_increment_multi_cycle import (
    _build_reaction_wmi_with_participant,
    _create_ground_truth_base_db,
)
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.fixtures.protobuf_factory import build_history_sync_with_orders, build_text_wmi


def test_native_receipts_survive_repeat_and_fresh_replay(tmp_path):
    base = tmp_path / "fixture.db"
    _create_ground_truth_base_db(str(base))
    with closing(sqlite3.connect(base)) as db:
        db.executescript("""
            ALTER TABLE message_media ADD COLUMN message_url TEXT;
            CREATE TABLE receipt_device (
                _id INTEGER PRIMARY KEY, message_row_id INTEGER,
                receipt_device_jid_row_id INTEGER, receipt_timestamp INTEGER
            );
            CREATE TABLE message_add_on_receipt_device (
                receipt_device_id INTEGER PRIMARY KEY, message_add_on_row_id INTEGER,
                receipt_device_jid_row_id INTEGER, receipt_timestamp INTEGER
            );
        """)

    group = "120363028374928192@g.us"
    participant = "5550103@s.whatsapp.net"
    update = build_text_wmi(group, "NEW_MESSAGE", "New group message", 0, 1729000100)
    react_a = _build_reaction_wmi_with_participant(
        group, "REACTION_A", "BASE_030", "A", 1729000101, participant
    )
    react_b = _build_reaction_wmi_with_participant(
        group, "REACTION_B", "BASE_031", "B", 1729000102, participant
    )
    pending = {
        "receipt_device_id": 11,
        "message_add_on_row_id": 1,
        "receipt_device_jid_row_id": 5,
        "receipt_timestamp": 1729000120000,
    }
    package = _zip(
        **{
            "header.json": {},
            "messages.bin": build_history_sync_with_orders(
                group, [(120, update), (121, react_a), (122, react_b)]
            ),
            "sequences.json": {
                "sequences": [
                    {"name": "message", "value": 122},
                    {"name": "message_add_on", "value": 2},
                ]
            },
            "receipt_device_modified_1.json": [
                {
                    "_id": 7,
                    "message_row_id": 120,
                    "receipt_device_jid_row_id": 5,
                    "receipt_timestamp": 1729000120000,
                }
            ],
            "message_add_on_receipt_device_modified_1.json": [pending],
        }
    )
    root = tmp_path / "collection"
    root.mkdir()
    inputs = {
        f"{STD}/msgstore.db": (base.read_bytes(), T0),
        f"{STD}/msgstore-increment-1.zip": (package, T0),
    }
    assert _capture(root, FakeDevice(inputs)) == 0
    (snapshot,) = _snapshots(root)
    base_path = "databases/whatsapp/msgstore.db"
    inc_path = "databases/whatsapp/msgstore-increment-1.zip"
    archive = root / "wab" / PRIMARY_PHONE

    def check_archive(target):
        with closing(sqlite3.connect(target / "Whatsapp Databases/msgstore.db")) as db:
            assert db.execute("""
                SELECT m.key_id, j.raw_string, r.receipt_timestamp FROM receipt_device r
                JOIN message m ON m._id = r.message_row_id
                JOIN jid j ON j._id = r.receipt_device_jid_row_id
            """).fetchall() == [("NEW_MESSAGE", participant, 1729000120000)]
            # A local add-on matches the numeric source ID, but either new event could own it.
            assert db.execute("SELECT count(*) FROM message_add_on WHERE _id=1").fetchone() == (1,)
            assert db.execute("SELECT count(*) FROM message_add_on").fetchone() == (2,)
            assert db.execute("SELECT count(*) FROM message_add_on_receipt_device").fetchone() == (
                0,
            )
            ((fields,),) = db.execute("SELECT fields FROM wab_unlinked_addon_receipts").fetchall()
            assert json.loads(fields) == pending
            return db.execute("SELECT key_id, text_data FROM message ORDER BY key_id").fetchall()

    assert (
        _import(
            root, snapshot, "--base", base_path, "--account", PRIMARY_PHONE, "--increment", inc_path
        )
        == 0
    )
    messages = check_archive(archive)
    assert len(messages) == 51 and ("NEW_MESSAGE", "New group message") in messages
    assert _import(root, snapshot, "--base", base_path) == 0
    assert check_archive(archive) == messages

    logs = root / "sources" / "phone-a" / "logs"
    receipts = [json.loads(p.read_bytes()) for p in logs.glob("import-*/receipt.json")]
    assert len(receipts) == 2
    assert all(
        r["status"] == "complete" and r["summary"]["unlinked_addon_receipts"] == 1 for r in receipts
    )
    rebuilt = tmp_path / "rebuilt"
    assert _replay(root, rebuilt) == 0
    assert check_archive(rebuilt) == messages
    (report,) = logs.glob("replay-*/receipt.json")
    replay = json.loads(report.read_bytes())
    assert replay["status"] == "complete"
    assert [step["summary"]["unlinked_addon_receipts"] for step in replay["steps"]] == [1]
