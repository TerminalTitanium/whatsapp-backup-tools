"""Preflight native increment declarations and entity identities before merge."""

import sqlite3
from contextlib import closing

import pytest
from tests.archiver.test_offline_increments import _messages, _zip
from wab_archiver.offline_increments import entity_schema, prepare_package


def _entity_header():
    return {
        "entities": {
            "modified": [
                {
                    "table_name": "receipt_user",
                    "table_id_field": "_id",
                    "modified_entity_files": ["receipt_user_modified_0.json"],
                    "deleted_id_files": ["receipt_user_deleted_0.json"],
                    "records_count_in_db": 1500,
                }
            ],
        },
    }


@pytest.fixture
def validate(tmp_path):
    base = tmp_path / "base.db"
    with closing(sqlite3.connect(base)) as db:
        db.execute(
            "CREATE TABLE receipt_user (_id INTEGER PRIMARY KEY, "
            "message_row_id INTEGER, receipt_timestamp INTEGER)"
        )
        db.commit()
    schema = entity_schema(base)
    source = tmp_path / "msgstore-increment-1.zip"
    dest = tmp_path / "checked.zip"

    def check(header, **overrides):
        members = {
            "header.json": header,
            "receipt_user_modified_0.json": {"rows": [{"_id": 8, "message_row_id": 4}]},
            "receipt_user_deleted_0.json": {"deleted_ids": [7]},
        }
        members.update(overrides)
        source.write_bytes(_zip(**members))
        try:
            prepare_package(source, dest, None, schema)
        except ValueError:
            assert not dest.exists()
            raise

    return check


def test_native_entity_package_can_describe_sparse_changes_to_a_larger_table(validate):
    validate(_entity_header())


def test_native_message_counters_can_exceed_the_number_of_wire_messages(validate):
    header = _entity_header()
    header["added_messages"] = {
        "filename": "messages.bin",
        "format": "protobuf",
        "messages_updated": 3,
        "messages_count_on_backup": 200,
        "chunks": [{"chunk_number": 1, "messages_count": 3}],
    }
    validate(header, **{"messages.bin": _messages("single-physical-record")})


def test_native_header_cannot_mark_an_absent_message_file_as_applied(validate):
    header = _entity_header()
    header["added_messages"] = {"filename": "messages.bin", "format": "protobuf"}
    with pytest.raises(ValueError, match="messages.bin"):
        validate(header)


@pytest.mark.parametrize(
    "modified_file", ["missing_modified_0.json", "receipt_user_deleted_0.json"]
)
def test_rejects_mismatched_entity_member_declaration(validate, modified_file):
    header = _entity_header()
    header["entities"]["modified"][0]["modified_entity_files"] = [modified_file]
    with pytest.raises(ValueError, match="entity"):
        validate(header)


def test_rejects_a_package_missing_a_declared_entity_file(validate):
    header = _entity_header()
    header["entities"]["modified"][0]["modified_entity_files"].append(
        "receipt_user_modified_1.json"
    )
    with pytest.raises(ValueError, match="entity"):
        validate(header)


def test_rejects_inconsistent_native_id_declaration(validate):
    header = _entity_header()
    header["entities"]["modified"][0]["table_id_field"] = "message_row_id"
    with pytest.raises(ValueError, match="identity"):
        validate(header)


@pytest.mark.parametrize(
    ("name", "rows"),
    [
        ("receipt_user_modified_0.json", [{"message_row_id": 4}]),
        ("receipt_user_modified_0.json", [{"_id": 8, "unknown_field": 1}]),
        ("receipt_user_deleted_0.json", [True]),
        ("receipt_user_deleted_0.json", [{"message_row_id": 4}]),
    ],
)
def test_rejects_an_unusable_native_identity_or_column(validate, name, rows):
    with pytest.raises(ValueError):
        validate(_entity_header(), **{name: rows})
