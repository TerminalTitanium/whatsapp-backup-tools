"""Apply native incremental entity records to the corresponding rows of a restored database."""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass, field

from wab_archiver import increment_addons

PRIMARY_KEYS = {
    "frequent": "_id",
    "jid_user_metadata": "jid_row_id",
    "lid_chat_state": "jid_row_id",
    "media_refs": "_id",
    "message_add_on_receipt_device": "receipt_device_id",
    "primary_device_version": "user_jid_row_id",
    "receipt_device": "_id",
    "receipt_orphaned": "_id",
    "receipt_user": "_id",
    "user_device": "_id",
    "user_device_info": "user_jid_row_id",
}


def record_id(table: str, row, *, deletion: bool = False) -> int:
    """Native changes identify one integer primary key, including sparse updates."""
    pk = PRIMARY_KEYS[table]
    if deletion and type(row) is int:
        value = row
    elif isinstance(row, dict) and (not deletion or set(row) == {pk}):
        value = row.get(pk)
        for column, item in row.items():
            if not isinstance(column, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", column):
                raise ValueError(f"Invalid incremental column name in {table}")
            if item is None or isinstance(item, str):
                continue
            if type(item) is int and -(2**63) <= item < 2**63:
                continue
            if type(item) is float and math.isfinite(item):
                continue
            raise ValueError(f"Invalid SQLite value in incremental entity {table}")
    else:
        raise ValueError(f"Invalid incremental entity record for {table}")
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError(f"Invalid incremental primary key for {table}")
    return value


def max_id(conn, table):
    if any(r[1] == "_id" for r in conn.execute(f"PRAGMA table_info({table})")):
        return conn.execute(f"SELECT COALESCE(MAX(_id), 0) FROM {table}").fetchone()[0]
    return 0


@dataclass
class ReplayIds:
    """Source row identities carried between packages within one merge."""

    base_max: dict[str, int]
    messages: dict[int, int | None] = field(default_factory=dict)
    message_keys: dict[int, str] = field(default_factory=dict)
    chats: dict[int, int] = field(default_factory=dict)
    addons: dict[int, int] = field(default_factory=dict)
    generated_receipts: set[int] = field(default_factory=set)
    deleted_receipt_ids: set[int] = field(default_factory=set)
    addon_sequence: int | None = None
    has_unnumbered_messages: bool = False

    @classmethod
    def from_base(cls, conn):
        limits = {name: max_id(conn, name) for name in ("message", "chat", "jid", "message_add_on")}
        row = None
        if conn.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence'").fetchone():
            row = conn.execute(
                "SELECT seq FROM sqlite_sequence WHERE name='message_add_on'"
            ).fetchone()
        return cls(limits, addon_sequence=row[0] if row else None)

    def parent(self, conn, table, source_id, translations):
        if source_id is None or (type(source_id) is int and source_id <= 0):
            return source_id  # Native NULL and sentinel values.
        if type(source_id) is not int:
            raise ValueError(f"Invalid incremental {table} reference")
        local = translations.get(
            source_id, source_id if source_id <= self.base_max[table] else None
        )
        if (
            local is None
            or not conn.execute(f"SELECT 1 FROM {table} WHERE _id=?", (local,)).fetchone()
        ):
            raise ValueError(f"Unresolved incremental {table} reference")
        return local

    def remember_messages(self, conn, messages, jid_cache, chat_cache):
        columns = {r[1] for r in conn.execute("PRAGMA table_info(message)")}
        if not {"key_id", "from_me", "chat_row_id"} <= columns:
            # Older schemas can store messages but cannot verify the source row identity.
            for msg in messages:
                if oid := msg.get("order_id"):
                    self.messages[oid] = None
                else:
                    self.has_unnumbered_messages = True
            return
        for msg in messages:
            oid = msg.get("order_id")
            if not oid:
                if msg.get("key_id") and not self.has_unnumbered_messages:
                    self.has_unnumbered_messages = (
                        conn.execute(
                            "SELECT 1 FROM message WHERE key_id=? AND _id>? LIMIT 1",
                            (msg["key_id"], self.base_max["message"]),
                        ).fetchone()
                        is not None
                    )
                continue
            if not msg.get("key_id"):
                continue
            jid = jid_cache.get(msg["remote_jid"])
            chat = chat_cache.get(jid)
            if chat is not None:
                candidates = conn.execute(
                    "SELECT _id FROM message WHERE key_id=? AND from_me=? AND chat_row_id=? LIMIT 2",
                    (msg["key_id"], msg["from_me"], chat),
                ).fetchall()
            else:
                # Status-only frames need not create a chat or populate the caches.
                # Match their remote JID as well as the stanza and direction.
                user, _, server = msg["remote_jid"].rpartition("@")
                jid_cols = {r[1] for r in conn.execute("PRAGMA table_info(jid)")}
                if not {"user", "server"} <= jid_cols:
                    self.messages[oid] = None
                    self.message_keys[oid] = msg["key_id"]
                    continue
                candidates = conn.execute(
                    "SELECT m._id FROM message m JOIN chat c ON c._id=m.chat_row_id "
                    "JOIN jid j ON j._id=c.jid_row_id WHERE m.key_id=? AND m.from_me=? "
                    "AND j.user=? AND j.server=? LIMIT 2",
                    (msg["key_id"], msg["from_me"], user, server),
                ).fetchall()
            if oid in self.message_keys and self.message_keys[oid] != msg["key_id"]:
                raise ValueError("Conflicting incremental source message identity")
            self.message_keys[oid] = msg["key_id"]
            self.messages[oid] = candidates[0][0] if len(candidates) == 1 else None

    def remember_generated_receipts(self, conn, before):
        self.generated_receipts.update(
            row[0] for row in conn.execute("SELECT _id FROM receipt_user WHERE _id>?", (before,))
        )
        for occupied in self.generated_receipts & self.deleted_receipt_ids:
            self.move_generated_receipt(conn, occupied)

    def move_generated_receipt(self, conn, occupied):
        available = max(max_id(conn, "receipt_user"), max(self.deleted_receipt_ids, default=0)) + 1
        conn.execute("UPDATE receipt_user SET _id=? WHERE _id=?", (available, occupied))
        self.generated_receipts.remove(occupied)
        self.generated_receipts.add(available)

    def reconcile_receipt(self, conn, row):
        """Keep the phone's PK while incorporating receipts synthesized from WebMessageInfo."""
        source = row["_id"]
        pair = (row.get("message_row_id"), row.get("receipt_user_jid_row_id"))
        if None in pair:
            if source in self.generated_receipts:
                raise ValueError("Ambiguous incremental receipt identity")
            return
        synthesized = [
            r[0]
            for r in conn.execute(
                "SELECT _id FROM receipt_user WHERE message_row_id=? AND receipt_user_jid_row_id=?",
                pair,
            )
            if r[0] in self.generated_receipts
        ]
        if len(synthesized) > 1:
            raise ValueError("Ambiguous generated receipt identity")
        if source in self.generated_receipts and source not in synthesized:
            # A different synthesized receipt happens to occupy this phone row ID.
            self.move_generated_receipt(conn, source)
        if synthesized:
            prior = synthesized[0]
            if prior != source:
                if conn.execute("SELECT 1 FROM receipt_user WHERE _id=?", (source,)).fetchone():
                    conn.execute("DELETE FROM receipt_user WHERE _id=?", (prior,))
                else:
                    conn.execute("UPDATE receipt_user SET _id=? WHERE _id=?", (source, prior))
            self.generated_receipts.remove(prior)


def apply_records(
    conn: sqlite3.Connection, table, rows, jid_map, ids: ReplayIds, *, deletion=False
):
    pk = PRIMARY_KEYS[table]
    info = conn.execute(f"PRAGMA table_info({table})").fetchall()
    if [(r[1], r[2].upper()) for r in info if r[5]] != [(pk, "INTEGER")]:
        raise ValueError(f"Unsupported incremental primary key schema for {table}")
    cols = {r[1] for r in info}
    count = 0
    for source in rows:
        source_id = record_id(table, source, deletion=deletion)
        if not deletion and not source.keys() <= cols:
            raise ValueError(f"Unsupported incremental column for {table}")
        if table == "message_add_on_receipt_device" and increment_addons.apply_receipt(
            conn, source, jid_map, ids, deletion=deletion
        ):
            count += 1
            continue
        if deletion:
            value = jid_map.get(source_id, source_id) if pk.endswith("jid_row_id") else source_id
            if table == "receipt_user":
                ids.deleted_receipt_ids.add(value)
                if value in ids.generated_receipts:
                    # Keep the unnumbered WMI receipt but vacate the deleted phone ID.
                    ids.move_generated_receipt(conn, value)
                    continue
            count += conn.execute(f'DELETE FROM {table} WHERE "{pk}"=?', (value,)).rowcount
            continue
        row = source.copy()
        for col, value in source.items():
            if col.endswith("jid_row_id"):
                row[col] = ids.parent(conn, "jid", value, jid_map)
            elif col == "message_row_id":
                row[col] = ids.parent(conn, "message", value, ids.messages)
                if (
                    value in ids.message_keys
                    and not conn.execute(
                        "SELECT 1 FROM message WHERE _id=? AND key_id=?",
                        (row[col], ids.message_keys[value]),
                    ).fetchone()
                ):
                    raise ValueError("Incremental message parent identity has changed")
            elif col == "chat_row_id":
                row[col] = ids.parent(conn, "chat", value, ids.chats)
            elif col == "message_add_on_row_id":
                row[col] = ids.parent(conn, "message_add_on", value, ids.addons)

        if table == "receipt_user":
            ids.deleted_receipt_ids.discard(source_id)
            ids.reconcile_receipt(conn, row)
        columns = [c for c in row if c != pk]
        if conn.execute(f'SELECT 1 FROM {table} WHERE "{pk}"=?', (row[pk],)).fetchone():
            if columns:
                assignments = ", ".join(f'"{c}"=?' for c in columns)
                conn.execute(
                    f'UPDATE {table} SET {assignments} WHERE "{pk}"=?',
                    [row[c] for c in columns] + [row[pk]],
                )
        else:
            names = ", ".join(f'"{c}"' for c in row)
            params = ", ".join("?" for _ in row)
            conn.execute(f"INSERT INTO {table} ({names}) VALUES ({params})", list(row.values()))
        count += 1
    return count
