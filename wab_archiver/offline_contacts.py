"""Apply saved contact observations to a managed archive without touching its media."""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from wab_archiver import capture, offline_selection
from wab_archiver.android_handler import _is_meaningful_contact_value
from wab_archiver.contact_store import read_contact_evidence
from wab_archiver.offline_chat_paths import confirmed_phone_links, jid_values


def _verified_legacy_names(database, aliases):
    """Keep a historical LID association when the account confirms these exact phone digits."""
    legacy_lids = [(number, name) for kind, number, name in aliases if kind == "lid"]
    if not database or not legacy_lids:
        return {}
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        jids = jid_values(db)
        phones, links = confirmed_phone_links(db, jids)
    targets = {}
    for lid, target in links.items():
        targets.setdefault(jids[lid], set()).add(phones[target])
    names = {}
    for number, name in legacy_lids:
        if targets.get(number + "@lid") == {number}:
            names.setdefault(number, set()).add(name)
    return {number: (next(iter(labels)), 0) for number, labels in names.items() if len(labels) == 1}


def update_display_names(index: sqlite3.Connection, device_dir: Path, native_database=None) -> int:
    """Persist newer meaningful names and advance the Viewer revision in the same transaction."""
    source_revision, incoming, legacy_aliases = read_contact_evidence(device_dir)
    incoming = _verified_legacy_names(native_database, legacy_aliases) | incoming
    with index:
        index.execute("BEGIN IMMEDIATE")
        index.execute("""CREATE TABLE IF NOT EXISTS offline_contact_state (
            id INTEGER PRIMARY KEY CHECK (id=1), observed_ns INTEGER NOT NULL, revision INTEGER NOT NULL
        )""")
        index.execute("""CREATE TABLE IF NOT EXISTS offline_contact_observations (
            number TEXT PRIMARY KEY, observed_ns INTEGER NOT NULL
        )""")
        state = index.execute(
            "SELECT observed_ns, revision FROM offline_contact_state WHERE id=1"
        ).fetchone()
        known = {
            number: (display, stamp)
            for number, display, stamp in index.execute(
                "SELECT c.number, c.display_name, o.observed_ns FROM contacts c "
                "LEFT JOIN offline_contact_observations o ON o.number=c.number"
            )
        }
        # Old captures indexed numeric LIDs and national spellings of a different
        # canonical number. Remove a matching unconfirmed name only with typed evidence.
        # A name already confirmed against a phone source always retains its provenance.
        names = {
            number: "" for _, number, name in legacy_aliases if known.get(number) == (name, None)
        }
        observations = []
        for number, (name, stamp) in incoming.items():
            previous, observed = known.get(number, ("", None))
            if observed is not None and stamp < observed:
                continue
            if name != previous:
                if (
                    number not in names
                    and stamp == (observed or 0)
                    and _is_meaningful_contact_value("display_name", previous or "")
                ):
                    continue
                names[number] = name
            else:
                names.pop(number, None)
            if observed is None or stamp > observed:
                observations.append((number, stamp))
        index.executemany(
            "INSERT INTO contacts(number,folder,display_name) VALUES (?,'',?) "
            "ON CONFLICT(number) DO UPDATE SET display_name=excluded.display_name",
            names.items(),
        )
        index.executemany(
            "INSERT INTO offline_contact_observations VALUES (?,?) "
            "ON CONFLICT(number) DO UPDATE SET observed_ns=excluded.observed_ns",
            observations,
        )
        if state is None or names or source_revision > state[0]:
            observed, revision = state or (0, 0)
            index.execute(
                "INSERT OR REPLACE INTO offline_contact_state VALUES (1,?,?)",
                (max(observed, source_revision), revision + int(bool(names) or state is None)),
            )
    return len(names)


def run_refresh_contacts(root, device, account) -> int:
    from wab_archiver import offline_import

    root = Path(root).expanduser().resolve()
    try:
        capture._resolve_device_dir(str(root), device)
        with offline_selection._publication_lock(root):
            offline_selection._account_name(account, {}, root)
            target = offline_selection._safe_child(root, f"wab/{account}")
            device_dir = offline_selection._safe_child(root, f"sources/{device}")
            state = offline_import._load_state(target, device, account)
            if state["pending"]:
                raise ValueError("Finish the pending account import before refreshing contacts")
            if not state["history"]:
                raise ValueError("The selected account has no published import")
            offline_import._database_files(target)
            if not (target / offline_import._WORKING_DB).is_file():
                raise ValueError("The managed working database is missing")
            if not device_dir.is_dir():
                raise ValueError("The saved device directory is missing")
            uri = (target / offline_import._INDEX).resolve().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True)) as index:
                changed = update_display_names(
                    index, device_dir, target / offline_import._WORKING_DB
                )
    except (OSError, ValueError, sqlite3.Error, capture.CaptureError) as exc:
        print(f"Contact refresh failed: {exc}", file=sys.stderr)
        return 1
    print(f"Updated contact names: {changed}. Media files copied: 0.")
    return 0
