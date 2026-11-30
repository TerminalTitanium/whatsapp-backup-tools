"""Parent identity for native device receipts attached to reactions and edits."""

import json
import sqlite3
from contextlib import closing

import pytest
from wab_archiver import increment_addons as addons
from wab_archiver import increment_entities as entities


@pytest.fixture
def database():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE message (_id INTEGER PRIMARY KEY, key_id TEXT);
            INSERT INTO message VALUES (21,'base'), (22,'edited');
            CREATE TABLE message_add_on (
                _id INTEGER PRIMARY KEY AUTOINCREMENT, key_id TEXT, parent_message_row_id INTEGER,
                from_me INTEGER, sender_jid_row_id INTEGER, message_add_on_type INTEGER, timestamp INTEGER
            );
            CREATE TABLE message_add_on_receipt_device (
                receipt_device_id INTEGER PRIMARY KEY, message_add_on_row_id INTEGER,
                receipt_device_timestamp INTEGER, primary_device_version INTEGER
            );
            INSERT INTO message_add_on VALUES (7,'reaction',21,0,12,56,500);
            INSERT INTO message_add_on_receipt_device VALUES (1,7,1000,4);
        """)
        yield db, entities.ReplayIds.from_base(db)


def test_single_allocation_is_distinguished_from_replayed_reaction(database):
    db, ids = database
    rows = [
        {"key_id": "base", "embedded_reactions": [{"reaction_key_id": "reaction"}]},
        {"key_id": "edit", "edit_info": {"target_key_id": "edited"}},
    ]
    before = addons.before_messages(db, rows)
    db.executescript("""
        DELETE FROM message_add_on WHERE _id=7;
        INSERT INTO message_add_on VALUES (8,'reaction',21,0,12,56,501);
        INSERT INTO message_add_on VALUES (9,'edited',22,1,-1,74,700);
    """)
    addons.after_messages(db, before, ids, 8)
    entities.apply_records(
        db,
        "message_add_on_receipt_device",
        [{"receipt_device_id": 2, "message_add_on_row_id": 8, "receipt_device_timestamp": 800}],
        {},
        ids,
    )
    assert db.execute("""
        SELECT r.receipt_device_id,a.key_id FROM message_add_on_receipt_device r
        JOIN message_add_on a ON a._id=r.message_add_on_row_id ORDER BY r.receipt_device_id
    """).fetchall() == [(1, "reaction"), (2, "edited")]
    assert addons.unlinked_count(db) == 0


@pytest.mark.parametrize("replace", [False, True])
def test_receipt_survives_revoke_or_replacement_of_original_reaction(database, replace):
    db, ids = database
    event = {"key_id": "next", "reaction_info": {"target_key_id": "base"}}
    before = addons.before_messages(db, [event])
    db.execute("DELETE FROM message_add_on WHERE _id=7")
    if replace:
        db.execute("INSERT INTO message_add_on VALUES (8,'next',21,0,12,56,700)")
    addons.after_messages(db, before, ids, 8 if replace else 7)
    assert not db.execute("SELECT * FROM message_add_on_receipt_device").fetchall()
    assert addons.unlinked_count(db) == 1
    held = db.execute("SELECT fields FROM wab_unlinked_addon_receipts").fetchone()
    assert json.loads(held[0]) == {
        "receipt_device_id": 1,
        "message_add_on_row_id": 7,
        "receipt_device_timestamp": 1000,
        "primary_device_version": 4,
    }


def test_ambiguous_parent_keeps_fields_and_sparse_updates_until_resolved(database):
    db, ids = database
    before = addons.before_messages(db, [{"key_id": "one"}, {"key_id": "two"}])
    db.executescript("""
        INSERT INTO message_add_on VALUES (8,'one',21,0,12,56,800);
        INSERT INTO message_add_on VALUES (9,'two',22,1,-1,56,850);
    """)
    addons.after_messages(db, before, ids, 9)
    table = "message_add_on_receipt_device"
    record = {"receipt_device_id": 2, "message_add_on_row_id": 8, "receipt_device_timestamp": 950}
    entities.apply_records(db, table, [record], {}, ids)
    entities.apply_records(
        db, table, [{"receipt_device_id": 2, "primary_device_version": 5}], {}, ids
    )
    held = db.execute(
        "SELECT fields FROM wab_unlinked_addon_receipts WHERE receipt_device_id=2"
    ).fetchone()
    assert json.loads(held[0]) == {**record, "primary_device_version": 5}
    assert not db.execute(f"SELECT 1 FROM {table} WHERE receipt_device_id=2").fetchone()
    # A subsequent update may explicitly change the parent to an identified base row.
    entities.apply_records(
        db, table, [{"receipt_device_id": 2, "message_add_on_row_id": 7}], {}, ids
    )
    assert db.execute(f"SELECT * FROM {table} WHERE receipt_device_id=2").fetchone() == (
        2,
        7,
        950,
        5,
    )
    assert addons.unlinked_count(db) == 0


def test_older_schema_without_addon_identity_columns_is_accepted():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE message_add_on (id INTEGER PRIMARY KEY)")
        db.execute(
            "CREATE TABLE message_add_on_receipt_device (receipt_device_id INTEGER PRIMARY KEY)"
        )
        assert addons.before_messages(db, []) is None
