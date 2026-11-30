"""Resolve Android archive contacts from exact native identities in the current database."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from wab_archiver.android_handler import meaningful_contact_name as _meaningful
from wab_archiver.offline_chat_paths import confirmed_phone_links, jid_values
from wab_archiver.offline_chat_paths import phone_from_jid as phone_from_jid
from wab_archiver.offline_native_names import native_lid_names


def contact_value(jid_row_id_sql, column="display_name"):
    return f"(SELECT {column} FROM _managed_contacts WHERE jid_row_id={jid_row_id_sql})"


def has_managed_contacts(conn):
    return bool(
        conn.execute("SELECT 1 FROM sqlite_temp_master WHERE name='_managed_contacts'").fetchone()
    )


def managed_source(database):
    parent = Path(database).parent
    root = parent.parent if parent.name == "Whatsapp Databases" else parent
    return (root / ".wab-import" / "state.json").is_file()


def sender_name_sql(sender_id, chat_jid, is_group, from_me):
    return (
        f"COALESCE({contact_value(sender_id)}, CASE WHEN {from_me}=0 AND NOT ({is_group}) "
        f"THEN {contact_value(chat_jid)} END, CASE WHEN {from_me}=0 THEN 'Unknown Contact' ELSE '' END)"
    )


@dataclass(frozen=True)
class ManagedContactResolution:
    """Account-local lookup rows reusable by independent SQLite connections."""

    mappings: tuple
    contacts: tuple
    names: tuple


def resolve_managed_contacts(conn, archive):
    """Map typed native identities only. A suffix or a numeric LID is not phone evidence."""
    jids = jid_values(conn)
    phones, mapped = confirmed_phone_links(conn, jids)
    lids = {rid for rid, jid in jids.items() if jid.endswith("@lid")}
    names = {}
    if archive is not None:
        names = {
            str(num): name
            for num, raw in archive.execute("SELECT number,display_name FROM contacts")
            if (name := _meaningful(raw))
        }
    labels = native_lid_names(conn, jids)
    if (
        archive is not None
        and archive.execute(
            "SELECT 1 FROM sqlite_master WHERE name='offline_native_contact_names'"
        ).fetchone()
    ):
        # A deliberately selected older snapshot must not override newer saved evidence.
        labels.update(
            dict(
                archive.execute("SELECT native_jid,display_name FROM offline_native_contact_names")
            )
        )
    local_names = {rid: labels[jids[rid]] for rid in lids if jids[rid] in labels}
    # A native LID label also names its explicitly mapped phone if all such
    # locally observed names agree. The captured address book still wins.
    aliases = defaultdict(set)
    for lid, name in local_names.items():
        if lid in mapped:
            aliases[phones[mapped[lid]]].add(name)
    for phone, labels in aliases.items():
        if len(labels) == 1:
            names.setdefault(phone, next(iter(labels)))
    # A domainless legacy ID is still an opaque navigation key. It supplies no phone
    # or display name. Separate keys when two distinct identities share the same digits.
    users = {}
    self_rows = set()
    identities = defaultdict(set)
    raw = (
        "raw_string"
        if "raw_string" in {r[1] for r in conn.execute("PRAGMA table_info(jid)")}
        else "NULL"
    )
    for rid, raw_user, raw_jid in conn.execute(f"SELECT _id, user, {raw} FROM jid"):
        if raw_jid == "lid_me":
            self_rows.add(rid)
        jid = jids.get(rid)
        user = re.split(r"[:.]", jid.split("@")[0] if jid else str(raw_user or ""))[0]
        users[rid] = user
        identities[user].add(jid or f"jid-row:{rid}")
    rows = []
    for rid, user in users.items():
        jid = jids.get(rid)
        phone = phones.get(mapped.get(rid, rid))
        name = names.get(phone) or local_names.get(rid)
        if rid in self_rows:
            name = "You"
        elif jid == "0@s.whatsapp.net":
            name = "WhatsApp"
        if jid == "0@s.whatsapp.net":
            key = "0"
        elif phone:
            key = phone
        elif jid:
            # A PN can disappear from the next snapshot; its key may still identify
            # a preserved conversation. Unmapped native identities retain their domain.
            key = jid
        elif user and len(identities[user]) == 1:
            key = user
        else:
            key = jid or f"jid-row:{rid}"
        rows.append((rid, jid, phone, name or ("+" + phone if phone else "Unknown Contact"), key))
    return ManagedContactResolution(tuple(mapped.items()), tuple(rows), tuple(names.items()))


def prepare_managed_contacts(conn, archive, resolution=None):
    """Materialize the lookup rows in private TEMP tables for the new connection."""
    if resolution is None:
        resolution = resolve_managed_contacts(conn, archive)
    conn.executemany("INSERT INTO _jid_map_resolved VALUES (?,?)", resolution.mappings)
    conn.executemany(
        "INSERT OR IGNORE INTO _lid_map_resolved VALUES (?,?)",
        ((rid, lid) for lid, rid in resolution.mappings),
    )
    conn.execute("""CREATE TEMP TABLE _managed_contacts (
        jid_row_id INTEGER PRIMARY KEY, native_jid TEXT, phone TEXT, display_name TEXT NOT NULL, chat_key TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX _managed_native ON _managed_contacts(native_jid)")
    conn.execute("CREATE INDEX _managed_key ON _managed_contacts(chat_key)")
    conn.executemany("INSERT INTO _managed_contacts VALUES (?,?,?,?,?)", resolution.contacts)
    conn.executemany("INSERT INTO _contacts_resolved VALUES (?,?,NULL)", resolution.names)
    conn.execute("CREATE TEMP TABLE _resolution_done (done INTEGER PRIMARY KEY)")


def contact_revision(conn):
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='offline_contact_state'"
    ).fetchone():
        return 0
    row = conn.execute("SELECT revision FROM offline_contact_state WHERE id=1").fetchone()
    return row[0] if row else 0
