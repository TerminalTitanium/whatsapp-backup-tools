"""Preserve native device receipts when message replay reallocates add-on row IDs."""

from __future__ import annotations

import json

_NATIVE = "message_add_on_receipt_device"
_PENDING = "wab_unlinked_addon_receipts"
_IDENTITY = """key_id, parent_message_row_id, sender_jid_row_id, from_me, message_add_on_type,
               CASE WHEN message_add_on_type IN (1, 56) THEN 0 ELSE timestamp END"""


def _has_table(conn, name):
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def unlinked_count(conn):
    if not _has_table(conn, _PENDING):
        return 0
    return conn.execute(f"SELECT count(*) FROM {_PENDING}").fetchone()[0]


def _event_keys(messages):
    keys = set()
    for msg in messages:
        keys.add(msg.get("key_id"))
        for field in ("edit_info", "revoke_info", "pin_info", "reaction_info"):
            if info := msg.get(field):
                keys.add(info.get("target_key_id"))
        for reaction in msg.get("embedded_reactions") or ():
            keys.add(reaction.get("reaction_key_id") or reaction.get("target_key_id"))
        for vote in msg.get("embedded_poll_votes") or ():
            keys.add(vote.get("key_id"))
    return {k for k in keys if k}


def before_messages(conn, messages):
    if not _has_table(conn, _NATIVE):
        return None
    if "message_add_on_row_id" not in {r[1] for r in conn.execute(f"PRAGMA table_info({_NATIVE})")}:
        return None
    if not {"_id", "key_id"} <= {r[1] for r in conn.execute("PRAGMA table_info(message)")}:
        return None
    columns = {r[1] for r in conn.execute("PRAGMA table_info(message_add_on)")}
    if (
        not {
            "_id",
            "key_id",
            "parent_message_row_id",
            "sender_jid_row_id",
            "from_me",
            "message_add_on_type",
            "timestamp",
        }
        <= columns
    ):
        return None
    keys = sorted(_event_keys(messages))
    old = {}
    # Edits can share their target's key. Reactions have their own stanza key and
    # delivery can revise their timestamp without changing the reaction's identity.
    for start in range(0, len(keys), 400):
        batch = keys[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        for row in conn.execute(
            f"SELECT _id, {_IDENTITY} FROM message_add_on WHERE key_id IN ({placeholders}) "
            f"OR parent_message_row_id IN (SELECT _id FROM message WHERE key_id IN ({placeholders}))",
            batch + batch,
        ):
            old.setdefault(row[1:], set()).add(row[0])
    high = conn.execute("SELECT COALESCE(MAX(_id),0) FROM message_add_on").fetchone()[0]
    return high, old, set(keys)


def after_messages(conn, before, ids, ceiling):
    if before is None:
        return
    high, old, keys = before
    previous, ids.addon_sequence = ids.addon_sequence, ceiling
    added = []
    rebuilt = {}
    for row in conn.execute(f"SELECT _id, {_IDENTITY} FROM message_add_on WHERE _id>?", (high,)):
        rebuilt.setdefault(row[1:], []).append(row[0])
    for identity, locals_ in rebuilt.items():
        if identity[0] not in keys or len(locals_) != 1:
            added.append(None)
            continue
        local = locals_[0]
        prior = old.get(identity, set())
        original = next(iter(prior)) if len(prior) == 1 else None
        if not prior:
            added.append(local)
        elif (
            original is not None
            and not conn.execute("SELECT 1 FROM message_add_on WHERE _id=?", (original,)).fetchone()
        ):
            # An embedded reaction with the same identity may be re-created by the
            # merger. Move existing receipts with it, including those from the base.
            conn.execute(
                f"UPDATE {_NATIVE} SET message_add_on_row_id=? WHERE message_add_on_row_id=?",
                (local, original),
            )
            for source, mapped in list(ids.addons.items()):
                if mapped == original:
                    ids.addons[source] = local
            if original <= ids.base_max["message_add_on"]:
                ids.addons.setdefault(original, local)
        else:
            added.append(None)
    # A one-slot advance and one new logical event identify the same source row.
    # Multiple allocations carry no authoritative event-to-row ordering in WMI.
    if (
        previous is not None
        and ceiling == previous + 1
        and len(added) == 1
        and added[0] is not None
    ):
        ids.addons[ceiling] = added[0]
    removed_candidates = [pk for group in old.values() for pk in group]
    for start in range(0, len(removed_candidates), 400):
        batch = removed_candidates[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        cursor = conn.execute(
            f"SELECT r.* FROM {_NATIVE} r LEFT JOIN message_add_on a ON a._id=r.message_add_on_row_id "
            f"WHERE a._id IS NULL AND r.message_add_on_row_id IN ({placeholders})",
            batch,
        )
        columns = [col[0] for col in cursor.description]
        for values in cursor.fetchall():
            row = dict(zip(columns, values, strict=True))
            local = row["message_add_on_row_id"]
            sources = [pk for pk, mapped in ids.addons.items() if mapped == local]
            if len(sources) == 1:
                row["message_add_on_row_id"] = sources[0]
            elif sources or local > ids.base_max["message_add_on"]:
                raise ValueError("Cannot identify the source of a replaced add-on receipt")
            _hold(conn, row)


def _hold(conn, row):
    # The parent stays in the phone's ID space. Other foreign keys use the local database.
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {_PENDING} (receipt_device_id INTEGER PRIMARY KEY, fields TEXT NOT NULL)"
    )
    conn.execute(
        f"INSERT OR REPLACE INTO {_PENDING} VALUES (?,?)",
        (row["receipt_device_id"], json.dumps(row)),
    )
    conn.execute(f"DELETE FROM {_NATIVE} WHERE receipt_device_id=?", (row["receipt_device_id"],))


def apply_receipt(conn, source, jid_map, ids, *, deletion=False):
    """Handle unlinked receipts without attaching them to a coincidental local row ID."""
    pk = "receipt_device_id"
    record_id = source[pk] if isinstance(source, dict) else source
    held = None
    if _has_table(conn, _PENDING):
        if deletion:
            return (
                conn.execute(
                    f"DELETE FROM {_PENDING} WHERE receipt_device_id=?", (record_id,)
                ).rowcount
                > 0
            )
        held = conn.execute(
            f"SELECT fields FROM {_PENDING} WHERE receipt_device_id=?", (record_id,)
        ).fetchone()
    if deletion:
        return False
    row = json.loads(held[0]) if held else {}
    if held and (
        not isinstance(row, dict)
        or row.get(pk) != record_id
        or not row.keys() <= {c[1] for c in conn.execute(f"PRAGMA table_info({_NATIVE})")}
    ):
        raise ValueError("Invalid retained add-on receipt fields")
    parent = source.get("message_add_on_row_id", row.get("message_add_on_row_id"))
    if parent is None or type(parent) is not int or parent <= 0:
        if not held:
            return False
    local = ids.addons.get(
        parent, parent if type(parent) is int and parent <= ids.base_max["message_add_on"] else None
    )
    resolved = (
        local is not None
        and conn.execute("SELECT 1 FROM message_add_on WHERE _id=?", (local,)).fetchone()
    )
    if not held and resolved:
        return False
    if not held:
        cursor = conn.execute(f"SELECT * FROM {_NATIVE} WHERE {pk}=?", (record_id,))
        if existing := cursor.fetchone():
            row.update(dict(zip((col[0] for col in cursor.description), existing, strict=True)))
    for col, value in source.items():
        row[col] = ids.parent(conn, "jid", value, jid_map) if col.endswith("jid_row_id") else value
    if resolved or parent is None or (type(parent) is int and parent <= 0):
        row["message_add_on_row_id"] = local if resolved else parent
        names = ", ".join(f'"{col}"' for col in row)
        placeholders = ", ".join("?" for _ in row)
        conn.execute(f"INSERT INTO {_NATIVE} ({names}) VALUES ({placeholders})", list(row.values()))
        conn.execute(f"DELETE FROM {_PENDING} WHERE receipt_device_id=?", (record_id,))
    else:
        if type(parent) is not int:
            raise ValueError("Invalid incremental add-on receipt parent")
        _hold(conn, row)
    return True
