"""Replay native Android entity files with their verified source identities."""

import json
import logging
import sqlite3
import zipfile
from contextlib import closing

import pytest
from tests.fixtures.protobuf_factory import build_history_sync_with_orders, build_text_wmi
from tests.merger.conftest import _build_wmi_with_receipts
from wab_archiver import increment_entities as entities
from wab_archiver import increment_merger as merger

LOG = logging.getLogger(__name__)


def test_text_replay_on_legacy_database_without_message_key(mock_db, tmp_path):
    jid = "5550100@s.whatsapp.net"
    text = build_text_wmi(jid, "LEGACY", "legacy delivered", 1, 1729000100)
    (tmp_path / "messages.bin").write_bytes(build_history_sync_with_orders(jid, [(62, text)]))
    with closing(sqlite3.connect(mock_db)) as db:
        db.execute("ALTER TABLE message DROP COLUMN key_id")
        ids = entities.ReplayIds.from_base(db)
        stats = merger.apply_increment_folder(
            db, str(tmp_path), LOG, {}, {}, {}, {}, None, None, ids
        )
        assert stats["messages_inserted"] == 1
        assert db.execute(
            "SELECT count(*) FROM message WHERE text_data='legacy delivered'"
        ).fetchone() == (1,)
        assert ids.messages[62] is None


@pytest.mark.parametrize("table,pk", entities.PRIMARY_KEYS.items())
def test_native_entity_round_trip_keeps_sqlite_primary_key(mock_db, tmp_path, table, pk):
    with closing(sqlite3.connect(mock_db)) as db:
        db.execute(f"CREATE TABLE {table} ({pk} INTEGER PRIMARY KEY, stamp INT, detail TEXT)")
        change = tmp_path / "modified.json"
        delete = tmp_path / "deleted.json"
        # A native JID-keyed table stores the translated JID as its own primary key.
        source = 43
        stored = 1 if pk.endswith("jid_row_id") else source
        db.execute(f"INSERT INTO {table} VALUES (6,1,'unrelated')")
        change.write_text(json.dumps({"rows": [{pk: source, "stamp": 2, "detail": "hello"}]}))
        assert merger.apply_entity_modifications(db, table, str(change), LOG, {source: 1}) == 1
        change.write_text(json.dumps([{pk: source, "stamp": 3}]))
        for _ in range(2):
            assert merger.apply_entity_modifications(db, table, str(change), LOG, {source: 1}) == 1
        assert db.execute(
            f"SELECT stamp,detail FROM {table} WHERE {pk}=?", (stored,)
        ).fetchone() == (3, "hello")
        delete.write_text(json.dumps({"deleted_ids": [source]}))
        assert merger.apply_entity_deletions(db, table, str(delete), LOG, {source: 1}) == 1
        assert db.execute(f"SELECT * FROM {table}").fetchall() == [(6, 1, "unrelated")]


def test_receipts_follow_order_ids_across_packages_and_absorb_generated_receipts(mock_db, tmp_path):
    jid = "5550100@s.whatsapp.net"
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    with closing(sqlite3.connect(mock_db)) as db:
        db.executescript("""
            CREATE TABLE receipt_user (_id INTEGER PRIMARY KEY, message_row_id INTEGER NOT NULL,
                receipt_user_jid_row_id INTEGER NOT NULL, receipt_timestamp INTEGER,
                read_timestamp INTEGER, played_timestamp INTEGER);
            CREATE TABLE receipt_device (_id INTEGER PRIMARY KEY, message_row_id INTEGER NOT NULL,
                receipt_device_jid_row_id INTEGER NOT NULL, delivered INTEGER);
        """)
        ids = entities.ReplayIds.from_base(db)
        wmi = _build_wmi_with_receipts(
            jid,
            "SYNTH_A",
            "with receipt",
            1,
            1729000100,
            4,
            [{"user_jid": jid, "read_timestamp": 1729000101}],
        )
        second = build_text_wmi(jid, "SYNTH_B", "second", 0, 1729000102)
        (one / "messages.bin").write_bytes(
            build_history_sync_with_orders(jid, [(180, wmi), (199, second)])
        )
        (one / "receipt_user_modified_1.json").write_text(
            json.dumps(
                [
                    {
                        "_id": 1,
                        "message_row_id": 199,
                        "receipt_user_jid_row_id": 1,
                        "read_timestamp": 3,
                    },
                    {
                        "_id": 41,
                        "message_row_id": 180,
                        "receipt_user_jid_row_id": 1,
                        "read_timestamp": 9,
                    },
                ]
            )
        )
        (two / "receipt_user_deleted_1.json").write_text(json.dumps({"deleted_ids": [1]}))
        (two / "receipt_device_modified_1.json").write_text(
            json.dumps(
                [
                    {
                        "_id": 29,
                        "message_row_id": 180,
                        "receipt_device_jid_row_id": 1,
                        "delivered": 77,
                    }
                ]
            )
        )
        for package in (one, two):
            merger.apply_increment_folder(db, str(package), LOG, {}, {}, {}, {}, None, None, ids)
        assert db.execute(
            "SELECT r._id,m.key_id,r.read_timestamp FROM receipt_user r JOIN message m ON m._id=r.message_row_id"
        ).fetchall() == [(41, "SYNTH_A", 9)]
        assert db.execute(
            "SELECT m.key_id,r.delivered FROM receipt_device r JOIN message m ON m._id=r.message_row_id"
        ).fetchall() == [("SYNTH_A", 77)]
        third = tmp_path / "three"
        third.mkdir()
        (third / "deletedMessages_1.json").write_text(json.dumps({"deleted_ids": [180, 102]}))
        merger.apply_increment_folder(
            db, str(third), LOG, {}, {}, {}, {}, None, None, ids, preserve_source_rows=True
        )
        assert db.execute("SELECT key_id FROM message ORDER BY _id").fetchall() == [
            ("INITIAL_KEY_1",),
            ("SYNTH_B",),
        ]
        assert db.execute("SELECT count(*) FROM receipt_user").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM receipt_device").fetchone() == (0,)


def test_malformed_reference_rolls_back_package(mock_db, tmp_path):
    with closing(sqlite3.connect(mock_db)) as db:
        db.execute("CREATE TABLE receipt_device (_id INTEGER PRIMARY KEY, message_row_id INTEGER)")
        db.commit()
        (tmp_path / "receipt_device_modified_1.json").write_text(
            json.dumps([{"_id": 1, "message_row_id": 100}, {"_id": 2, "message_row_id": 999999}])
        )
        with pytest.raises(ValueError, match="Unresolved incremental message reference"):
            merger.apply_increment_folder(db, str(tmp_path), LOG, None, None, {}, {}, None, None)
        assert db.execute("SELECT COUNT(*) FROM receipt_device").fetchone() == (0,)


def test_companion_device_jids_remain_distinct_for_receipts(mock_db, tmp_path):
    with closing(sqlite3.connect(mock_db)) as db:
        db.execute("ALTER TABLE jid ADD COLUMN device INTEGER DEFAULT 0")
        db.execute("ALTER TABLE jid ADD COLUMN agent INTEGER DEFAULT 0")
        db.execute(
            "CREATE TABLE receipt_device (_id INTEGER PRIMARY KEY, receipt_device_jid_row_id INTEGER)"
        )
        (tmp_path / "jid_modified_1.json").write_text(
            json.dumps(
                [
                    {
                        "_id": 101,
                        "user": "5550100",
                        "server": "s.whatsapp.net",
                        "device": 1,
                        "agent": 1,
                    },
                    {
                        "_id": 102,
                        "user": "5550100",
                        "server": "s.whatsapp.net",
                        "device": 1,
                        "agent": 2,
                    },
                ]
            )
        )
        (tmp_path / "receipt_device_modified_1.json").write_text(
            json.dumps(
                [
                    {"_id": 7, "receipt_device_jid_row_id": 101},
                    {"_id": 8, "receipt_device_jid_row_id": 102},
                ]
            )
        )
        merger.apply_increment_folder(db, str(tmp_path), LOG, None, None, {}, {}, None, None)
        assert db.execute(
            "SELECT r._id,j.device,j.agent FROM receipt_device r JOIN jid j ON j._id=r.receipt_device_jid_row_id ORDER BY r._id"
        ).fetchall() == [(7, 1, 1), (8, 1, 2)]


@pytest.mark.parametrize("preserve", [False, True])
def test_numbered_message_envelopes_and_empty_base_rows(mock_db, tmp_path, preserve):
    # Both original SQLite rows and serialized HistorySync envelopes may have no text.
    with closing(sqlite3.connect(mock_db)) as base:
        base.execute("UPDATE message SET text_data=NULL WHERE _id=100")
        base.commit()
    jid = "5550100@s.whatsapp.net"
    message = build_text_wmi(jid, "NO_PREVIEW", "", 0, 1729000100)
    package = tmp_path / "msgstore-increment-1.zip"
    with zipfile.ZipFile(package, "w") as z:
        z.writestr("header.json", "{}")
        z.writestr("messages.bin", build_history_sync_with_orders(jid, [(180, message)]))
    result = str(tmp_path / "merged.db")
    merger.merge_increments(
        mock_db,
        [str(package)],
        None,
        result,
        str(tmp_path / "stage"),
        LOG,
        None,
        preserve_source_rows=preserve,
    )
    with closing(sqlite3.connect(result)) as output:
        keys = output.execute("SELECT key_id FROM message ORDER BY _id").fetchall()
        assert keys == ([("INITIAL_KEY_1",), ("NO_PREVIEW",)] if preserve else [])


def test_generated_receipt_yields_deleted_source_pk(mock_db, tmp_path):
    with closing(sqlite3.connect(mock_db)) as db:
        db.execute(
            "CREATE TABLE receipt_user (_id INTEGER PRIMARY KEY, message_row_id INT, receipt_user_jid_row_id INT, read_timestamp INT)"
        )
        ids = entities.ReplayIds.from_base(db)
        db.execute("INSERT INTO receipt_user VALUES (1,100,1,78)")
        ids.remember_generated_receipts(db, 0)
        entities.apply_records(db, "receipt_user", [1], {}, ids, deletion=True)
        rows = db.execute("SELECT * FROM receipt_user").fetchall()
        assert rows == [(2, 100, 1, 78)]
