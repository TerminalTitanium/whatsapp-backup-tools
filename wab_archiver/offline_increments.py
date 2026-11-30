"""Validate and fold explicitly confirmed snapshot increments on disposable files."""

import json
import logging
import re
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

from wab_archiver import increment_entities, increment_merger, preservation
from wab_archiver.offline_database import prepare_payload, validate_database

_INCREMENT_NAME = re.compile(
    r"msgstore-increment-([0-9]+)(?:-[^/]+?)?(?:\.db|(?:\.db)?\.(?:crypt14|crypt15|zip))",
    re.IGNORECASE,
)


def package_number(name: str) -> int | None:
    match = _INCREMENT_NAME.fullmatch(name)
    if match:
        return int(match.group(1)) or None
    return None


def applied_order(names: dict[str, str]) -> list[str]:
    """The upstream validator may return a prefix. Require the entire confirmed selection."""
    by_number = {}
    for path, original in names.items():
        number = package_number(Path(original).name)
        if number is None or number in by_number:
            raise ValueError("Invalid or duplicate increment sequence number")
        by_number[number] = path
    # Canonical filenames keep capture collision suffixes and native case out of sequence parsing.
    canonical = {f"msgstore-increment-{n}.zip": p for n, p in by_number.items()}
    ordered = increment_merger.validate_increment_sequence(
        list(canonical), logging.getLogger(__name__)
    )
    if len(ordered) != len(names):
        raise ValueError("Increment sequence contains a gap; the selection was not applied")
    return [canonical[name] for name in ordered]


def _flat_name(name) -> bool:
    return (
        isinstance(name, str)
        and name not in ("", ".", "..")
        and not any(c in name for c in "/\\:\x00")
    )


def _message_count(frame: bytes) -> int:
    # A direct WebMessageInfo has a length-delimited MessageKey at field 1.
    # HistorySync wraps repeated Conversations, HistorySyncMsg and WebMessageInfo.
    fields = increment_merger.parse_wire_fields(frame)
    if fields.get(1) and fields[1][0][0] == 2:
        return 1
    count = 0
    for _, conversation in fields.get(2, []):
        for _, sync in increment_merger.parse_wire_fields(conversation).get(2, []):
            records = increment_merger.parse_wire_fields(sync).get(1, [])
            if not records:
                raise ValueError("Missing WebMessageInfo in increment message frame")
            count += len(records)
    return count


def _check_messages(stream):
    # The normal merger tolerates a truncated tail or an unreadable frame. In offline mode
    # verify every physical WebMessageInfo. The native messages_updated and chunk counts
    # also include source-side changes that have no serialized message here.
    while (length := increment_merger.parse_varint(stream)) is not None:
        data = stream.read(length)
        messages = increment_merger.extract_messages_from_proto_frame(data)
        if (
            len(data) != length
            or not messages
            or any(not msg.get("key_id") for msg in messages)
            or len(messages) != _message_count(data)
        ):
            raise ValueError("Incomplete or unsupported increment message frame")


def _rows(document, key):
    items = document.get(key) if isinstance(document, dict) else document
    if not isinstance(items, list):
        raise ValueError("Invalid increment JSON record list")
    return items


def entity_schema(database: Path) -> dict[str, set[str]]:
    uri = database.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return {
            table: increment_merger.get_table_columns(db, table, None)
            for table in increment_merger._SUPPORTED_ENTITY_TABLES
        }


def _check_entity(name, document, schema) -> None:
    table, operation, _ = re.split(r"_(modified|deleted)_", name, maxsplit=1)
    if table not in increment_merger._SUPPORTED_ENTITY_TABLES:
        raise ValueError(f"Unsupported increment entity: {table}")
    if operation == "modified" and isinstance(document, dict):
        rows = document.get(table, document.get("rows", [document]))
    else:
        rows = _rows(document, "deleted_ids")
    if not isinstance(rows, list):
        raise ValueError("Invalid increment entity records")
    columns = schema[table] if schema is not None else None
    if rows and schema is not None and not columns:
        raise ValueError(f"Increment entity table is absent from the selected database: {table}")
    for row in rows:
        if table in increment_entities.PRIMARY_KEYS:
            increment_entities.record_id(table, row, deletion=operation == "deleted")
        if operation == "deleted" and type(row) in (int, str):
            continue
        if not isinstance(row, dict) or not row or (columns and not row.keys() <= columns):
            raise ValueError(f"Unsupported increment entity record for {table}")


def _check_entity_manifest(groups, members) -> None:
    """Honor the native header's table-to-file mapping before applying its records."""
    if not isinstance(groups, dict):
        raise ValueError("Invalid increment entity declarations")
    declared = set()
    for tables in groups.values():
        if not isinstance(tables, list):
            raise ValueError("Invalid increment entity declarations")
        for table in tables:
            if not isinstance(table, dict) or not _flat_name(table.get("table_name")):
                raise ValueError("Invalid increment entity declaration")
            name = table["table_name"]
            key = increment_entities.PRIMARY_KEYS.get(name)
            if key and table.get("table_id_field", key) != key:
                raise ValueError(f"Unsupported increment identity for {name}")
            for operation, field in (
                ("modified", "modified_entity_files"),
                ("deleted", "deleted_id_files"),
            ):
                files = table.get(field, [])
                if not isinstance(files, list):
                    raise ValueError("Invalid increment entity member list")
                for file in files:
                    if (
                        not _flat_name(file)
                        or not file.startswith(f"{name}_{operation}_")
                        or not file.endswith(".json")
                        or file in declared
                    ):
                        raise ValueError("Conflicting increment entity member declaration")
                    declared.add(file)
    present = {
        name
        for name in members
        if name.endswith(".json") and ("_modified_" in name or "_deleted_" in name)
    }
    if declared != present:
        raise ValueError("The declared increment entity files differ from the package")


def _validate_zip(package: Path, schema: dict | None) -> int | None:
    try:
        with zipfile.ZipFile(package) as archive:
            members = archive.namelist()
            if "header.json" not in members or any(not _flat_name(n) for n in members):
                raise ValueError("Expected a flat WhatsApp increment with header.json")
            if len({n.casefold() for n in members}) != len(members):
                raise ValueError("Duplicate member in increment")
            header = json.loads(archive.read("header.json"))
            if not isinstance(header, dict) or header.get("format", "protobuf") != "protobuf":
                raise ValueError("Unsupported increment header")
            if "entities" in header:
                _check_entity_manifest(header["entities"], members)
            added = header.get("added_messages", {})
            if not isinstance(added, dict) or added.get("format", "protobuf") != "protobuf":
                raise ValueError("Unsupported increment message format")
            if "filename" in added and (
                added["filename"] != "messages.bin" or "messages.bin" not in members
            ):
                raise ValueError("Expected the declared increment messages.bin member")
            metadata = header.get("header", {})
            if not isinstance(metadata, dict):
                raise ValueError("Invalid nested increment header")
            created = header.get("creation_date", metadata.get("creation_date"))
            if created is not None and (type(created) is not int or created < 0):
                raise ValueError("Invalid increment creation date")
            sequence = header.get("sequences", "sequences.json")
            nested = header.get("deleted_messages", {})
            if not isinstance(nested, dict):
                raise ValueError("Invalid increment deletion metadata")
            flat_deletions = header.get("deleted_message_ids_files", [])
            nested_deletions = nested.get("deleted_message_ids_files", [])
            for deletions in (flat_deletions, nested_deletions):
                if not isinstance(deletions, list) or any(not _flat_name(n) for n in deletions):
                    raise ValueError("Invalid increment deletion member reference")
            if flat_deletions and nested_deletions and flat_deletions != nested_deletions:
                raise ValueError("Conflicting increment deletion member references")
            deletions = flat_deletions or nested_deletions
            if not _flat_name(sequence) or len(set(deletions)) != len(deletions):
                raise ValueError("Invalid increment member reference")
            if set(deletions) - set(members) or ("sequences" in header and sequence not in members):
                raise ValueError("A declared increment member is missing")
            if sequence in ("header.json", "messages.bin", *deletions) or {
                "header.json",
                "messages.bin",
            }.intersection(deletions):
                raise ValueError("Conflicting increment member roles")
            payload = False
            for name in members:
                if name == "header.json":
                    continue
                if name == "messages.bin":
                    with archive.open(name) as stream:
                        _check_messages(stream)
                elif name == sequence:
                    rows = _rows(json.loads(archive.read(name)), "sequences")
                    if not all(
                        isinstance(r, dict)
                        and isinstance(r.get("name"), str)
                        and bool(r["name"])
                        and type(r.get("value", r.get("seq"))) is int
                        and r.get("value", r.get("seq")) >= 0
                        for r in rows
                    ):
                        raise ValueError("Invalid increment sequence metadata")
                elif (
                    name in deletions
                    or name.startswith("deletedMessages_")
                    and name.endswith(".json")
                ):
                    rows = _rows(json.loads(archive.read(name)), "deleted_ids")
                    if not all(isinstance(i, (int, str)) and str(i).isdigit() for i in rows):
                        raise ValueError("Invalid increment message deletion IDs")
                elif name.endswith(".json") and ("_modified_" in name or "_deleted_" in name):
                    _check_entity(name, json.loads(archive.read(name)), schema)
                else:
                    raise ValueError(f"Unsupported increment member: {name}")
                payload = True
            if not payload:
                raise ValueError("Increment has no recognized payload")
            # Compare only unambiguous Unix seconds/milliseconds, in the same unit.
            if created is not None and 10**9 <= created < 10**10:
                return created * 1000
            if created is not None and 10**12 <= created < 10**13:
                return created
            return None
    except (zipfile.BadZipFile, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("Invalid incremental backup archive") from exc


def prepare_package(
    source: Path, destination: Path, key: Path | None, schema: dict | None = None
) -> int | None:
    prepare_payload(source, destination, key, increment=True)
    try:
        return _validate_zip(destination, schema)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def merge(database: Path, packages: list[Path], work: Path) -> tuple[Path, Path | None]:
    # Keep deletion preservation in this preparation until the account publisher commits.
    staged_archive = work / "preservation"
    merged = work / "merged" / "msgstore.db"
    increment_merger.merge_increments(
        str(database),
        [str(p) for p in packages],
        None,
        str(merged),
        str(work / "merge"),
        logging.getLogger(__name__),
        str(staged_archive),
        preserve_source_rows=True,
    )
    validate_database(merged)
    saved = Path(preservation.get_preserved_db_path(str(staged_archive)))
    return merged, saved if saved.is_file() else None
