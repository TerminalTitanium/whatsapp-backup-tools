"""Retain meaningful native LID labels across managed Android imports and replay."""

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing

from wab_archiver.android_handler import meaningful_contact_name
from wab_archiver.offline_chat_paths import jid_values
from wab_archiver.offline_selection import _safe_child


def native_lid_names(conn, jids=None):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='lid_display_name'").fetchone():
        return {}
    if jids is None:
        jids = jid_values(conn)
    labels = defaultdict(set)
    for rid, raw in conn.execute("SELECT lid_row_id,display_name FROM lid_display_name"):
        jid = jids.get(rid, "")
        name = meaningful_contact_name(raw)
        if jid.endswith("@lid") and name:
            labels[jid].add(name)
    return {jid: next(iter(values)) for jid, values in labels.items() if len(values) == 1}


def _read(database, snapshot, increment_count):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        names = native_lid_names(conn)
    # Capture allocates a sortable UTC second, with a numeric ordinal when it collides.
    # An extension of the same selected snapshot can bring in newer native rows.
    run = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z)(?:-([0-9]+))?", snapshot)
    order = f"{run[1]}/{int(run[2] or 1):03d}" if run else ""
    observation = f"{order}/{increment_count:012d}"
    return [(jid, name, observation) for jid, name in names.items()]


def import_observations(prepared, target):
    previous = _safe_child(target, "Whatsapp Databases/msgstore.db")
    index = _safe_child(target, ".wa_media_archiver.db")
    state = _safe_child(target, ".wab-import/state.json")
    observations = []
    if previous.is_file() and index.is_file() and state.is_file():
        with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            migrated = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='offline_native_contact_names'"
            ).fetchone()
        if not migrated:
            # Read a pre-T09 archive's previous published database before it is replaced.
            history = json.loads(state.read_bytes()).get("history", [])
            if history:
                last = history[-1]
                observations.extend(
                    _read(previous, last["base"]["snapshot"], len(last.get("applied_order", ())))
                )
    observations.extend(_read(prepared.database, prepared.base.snapshot, len(prepared.increments)))
    return observations


def store_observations(index, observations):
    index.execute("""CREATE TABLE IF NOT EXISTS offline_native_contact_names (
        native_jid TEXT PRIMARY KEY, display_name TEXT NOT NULL, observation TEXT NOT NULL
    )""")
    if not observations:
        return
    known = {
        jid: (name, stamp)
        for jid, name, stamp in index.execute(
            "SELECT native_jid,display_name,observation FROM offline_native_contact_names"
        )
    }
    updates = {}
    for jid, name, stamp in observations:
        previous = updates.get(jid) or known.get(jid)
        if previous is None or stamp > previous[1]:
            updates[jid] = (name, stamp)
    names_changed = any(
        jid not in known or known[jid][0] != name for jid, (name, _) in updates.items()
    )
    index.executemany(
        "INSERT OR REPLACE INTO offline_native_contact_names VALUES (?,?,?)",
        ((jid, name, stamp) for jid, (name, stamp) in updates.items()),
    )
    if names_changed:
        index.execute("UPDATE offline_contact_state SET revision=revision+1 WHERE id=1")
