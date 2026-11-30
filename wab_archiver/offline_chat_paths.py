"""Assign managed Android chat folders from the native database and the account index."""

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing

from shared.db import build_contact_folder_name, format_phone, sanitize_filename
from wab_archiver.android_handler import contact_names_from_text, load_contacts
from wab_archiver.capture import _path_key, _unique_path
from wab_archiver.offline_selection import _safe_child, selection_digests

CURRENT_CONTACT_PATH_FORMAT = 2


def contact_path_format(record, *, default=1):
    """Unversioned import receipts assigned physical names using the original T08 reader."""
    version = record.get("contact_path_format", default)
    if type(version) is not int or version not in (1, CURRENT_CONTACT_PATH_FORMAT):
        raise ValueError("Unsupported contact path format in import history")
    return version


def _full_jid(value):
    if not isinstance(value, str) or value.count("@") != 1:
        return False
    user, server = value.split("@")
    return bool(user and server and not any(c.isspace() or not c.isprintable() for c in value))


def jid_values(db: sqlite3.Connection) -> dict[int, str]:
    """Full native identities; the numeric user alone does not identify a JID domain."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(jid)")}
    raw = "raw_string" if "raw_string" in columns else "NULL"
    domain = "server" if "server" in columns else "NULL"
    values = {}
    for row_id, user, server, stored in db.execute(f"SELECT _id, user, {domain}, {raw} FROM jid"):
        if _full_jid(stored):
            raw_user, raw_server = stored.split("@")
            if server and raw_server != server:
                continue
            if user and raw_user != user and not raw_user.startswith((f"{user}:", f"{user}.")):
                continue
            values[row_id] = stored
        elif (
            (not stored or stored == user)
            and user
            and server
            and _full_jid(composed := f"{user}@{server}")
        ):
            values[row_id] = composed
    return values


def phone_from_jid(jid):
    """Return E.164 digits only for a full native WhatsApp phone JID."""
    if not isinstance(jid, str):
        return None
    match = re.fullmatch(r"([1-9][0-9]{0,14})(?:\.[0-9]+)?(?::[0-9]+)?@s\.whatsapp\.net", jid)
    return match[1] if match else None


def confirmed_phone_links(conn, jids):
    """Return verified phone digits by JID row and unambiguous LID-to-phone row links."""
    phones = {}
    lids = set()
    for rid, jid in jids.items():
        if phone := phone_from_jid(jid):
            phones[rid] = phone
        elif jid.endswith("@lid"):
            lids.add(rid)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    pairs = []
    if "jid_map" in tables:
        pairs.extend(conn.execute("SELECT lid_row_id,jid_row_id FROM jid_map"))
    if "account_jid_row_id" in {r[1] for r in conn.execute("PRAGMA table_info(chat)")}:
        pairs.extend(
            conn.execute(
                "SELECT jid_row_id,account_jid_row_id FROM chat WHERE account_jid_row_id IS NOT NULL"
            )
        )
    candidates = defaultdict(set)
    for a, b in pairs:
        if a in phones:
            a, b = b, a
        if a in lids and b in phones:
            candidates[a].add(b)
    mapped = {
        lid: min(targets)
        for lid, targets in candidates.items()
        if len({phones[t] for t in targets}) == 1
    }
    return phones, mapped


def chat_jids(db: sqlite3.Connection, jids: dict[int, str] | None = None) -> dict[int, str]:
    if jids is None:
        jids = jid_values(db)
    return {
        row: jids[jid] for row, jid in db.execute("SELECT _id, jid_row_id FROM chat") if jid in jids
    }


def _read_chats(database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        identities = chat_jids(db)
        return [
            (row, identities.get(row), user, subject)
            for row, user, subject in db.execute(
                "SELECT c._id, j.user, c.subject FROM chat c LEFT JOIN jid j ON j._id=c.jid_row_id ORDER BY c._id"
            )
        ]


def _selection_scope(base_hash, record):
    return ":".join(selection_digests(base_hash, record))


def _media_references(database):
    """Only native rows with an archiveable reference can identify an old folder."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        yield from db.execute(
            "SELECT chat_row_id,file_path FROM message_media WHERE file_path IS NOT NULL"
        )
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"extended_media_data", "message_media_map"} <= tables:
            yield from db.execute("""SELECT m.chat_row_id,e.file_path FROM message_media_map m
                                JOIN extended_media_data e ON e.row_id=m.media_row_id
                                WHERE e.file_path IS NOT NULL""")
        if "message_vcard" in tables:
            yield from db.execute("""SELECT m.chat_row_id,'vcard:' || m._id FROM message_vcard v
                                JOIN message m ON m._id=v.message_row_id""")


def _legacy_folders(previous, index, state):
    """One-time adoption based on the last published DB and its actual archive copies."""
    if not previous.is_file() or not index.is_file():
        return {}, set()
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='offline_chat_folders'").fetchone():
            return {}, set()
        history = json.loads(state.read_bytes()).get("history", []) if state.is_file() else []
        old_scope = (
            _selection_scope(history[-1]["base"]["sha256"], history[-1]) if history else None
        )
        jids = {}
        prior_chats = _read_chats(previous)
        for row, jid, _, _ in prior_chats:
            if jid or old_scope:
                jids[row] = jid or f"base:{old_scope}:chat:{row}"
        refs = defaultdict(set)

        for chat_row, path in _media_references(previous):
            refs[path].add(jids.get(chat_row))
        unassigned = set()
        folders = defaultdict(set)
        owners = defaultdict(set)
        for path, archived in db.execute("SELECT original_path, archive_path FROM archive_copies"):
            parts = archived.split("/")
            if len(parts) < 3 or parts[0] not in ("Groups", "Contacts"):
                continue
            folder = (parts[0], parts[1])
            candidates = refs.get(path, {None})
            key = _path_key("/".join(folder))
            owners[key].update(candidates)
            if None in candidates:
                unassigned.add((path, key))
            for jid in candidates:
                if jid:
                    folders[jid].add(folder)
        # T06 also saved assignments while reporting missing files. In a single-selection
        # archive the previous published DB identifies the exact row that created that entry.
        # After several selections the old local row ID alone cannot establish ownership.
        indexed_folders = set(owners)
        old_groups = dict(db.execute("SELECT chat_row_id, folder FROM groups"))
        old_contacts = dict(db.execute("SELECT number, folder FROM contacts"))
        for row, _, user, subject in prior_chats:
            if subject is not None:
                container, folder = "Groups", old_groups.get(str(row))
            else:
                container, folder = "Contacts", old_contacts.get(user)
            if not folder:
                continue
            key = _path_key(f"{container}/{folder}")
            if key in indexed_folders:
                continue
            if len(history) != 1 or row not in jids:
                raise ValueError(
                    "Historical chat folder without a verified assignment requires operator confirmation"
                )
            owners[key].add(jids[row])
            folders[jids[row]].add((container, folder))

        assignments = {}
        for jid, choices in folders.items():
            if len(choices) != 1:
                raise ValueError(
                    "Multiple historical folders for a chat require operator confirmation"
                )
            (folder,) = choices
            if owners[_path_key("/".join(folder))] != {jid}:
                raise ValueError(
                    "Ambiguous historical chat folder ownership requires operator confirmation"
                )
            assignments[jid] = folder
        for container, projected in (("Groups", old_groups), ("Contacts", old_contacts)):
            for folder in projected.values():
                if folder and (key := _path_key(f"{container}/{folder}")) not in owners:
                    unassigned.add(("", key))
        return assignments, unassigned


class ChatPaths:
    def __init__(self, prepared, device_dir, target, logger):
        self.target = target
        self.scope = _selection_scope(prepared.base.sha256, prepared.selection or {})
        frozen = _safe_child(device_dir, f"snapshots/{prepared.base.snapshot}/contacts/wa_contacts")
        self.path_names = {}
        version = contact_path_format(prepared.selection or {}, default=CURRENT_CONTACT_PATH_FORMAT)
        if frozen.is_file():
            if version == 1:
                self.path_names = load_contacts(str(frozen), logger, legacy_frozen_paths=True)
            else:
                self.path_names = contact_names_from_text(frozen.read_text(encoding="utf-8"))
        self.database = prepared.database
        self.chats = _read_chats(self.database)
        self.legacy, self.unassigned = _legacy_folders(
            _safe_child(target, "Whatsapp Databases/msgstore.db"),
            _safe_child(target, ".wa_media_archiver.db"),
            _safe_child(target, ".wab-import/state.json"),
        )
        self.rows = {}

    def bind(self, index, contacts, number_map, contact_index, group_index):
        self.index = index
        self.number_map = number_map
        index.execute("""CREATE TABLE IF NOT EXISTS offline_chat_folders (
            identity TEXT PRIMARY KEY, container TEXT NOT NULL, folder TEXT NOT NULL,
            path_key TEXT NOT NULL UNIQUE
        )""")
        index.execute("""CREATE TABLE IF NOT EXISTS offline_unassigned_chat_paths (
            original_path TEXT NOT NULL, folder_key TEXT NOT NULL,
            PRIMARY KEY (original_path, folder_key)
        )""")
        index.executemany(
            "INSERT OR IGNORE INTO offline_unassigned_chat_paths VALUES (?,?)", self.unassigned
        )
        historical_paths = set()
        self.unassigned_folders = set()
        for path, key in index.execute(
            "SELECT original_path,folder_key FROM offline_unassigned_chat_paths"
        ):
            if path:
                historical_paths.add(path)
            self.unassigned_folders.add(key)
        if historical_paths and any(
            path in historical_paths for _, path in _media_references(self.database)
        ):
            raise ValueError("Unassigned historical attachment path requires operator confirmation")
        self.paths = {}
        self.taken = {"Contacts": set(), "Groups": set()}
        for jid, container, folder, key in index.execute(
            "SELECT identity, container, folder, path_key FROM offline_chat_folders"
        ):
            if (
                container not in self.taken
                or "/" in folder
                or key != _path_key(f"{container}/{folder}")
            ):
                raise ValueError("Invalid stored chat folder")
            _safe_child(self.target, f"{container}/{folder}")
            self.paths[jid] = (container, folder)
            self.taken[container].add(_path_key(folder))
        for container in self.taken:
            directory = _safe_child(self.target, container)
            if directory.is_dir():
                self.taken[container].update(_path_key(p.name) for p in directory.iterdir())
        self.taken["Contacts"].update(_path_key(folder) for folder, _ in contact_index.values())
        self.taken["Groups"].update(_path_key(item["folder"]) for item in group_index.values())
        for jid, (container, folder) in self.legacy.items():
            self._store(jid, container, folder)
        # A sender can have a display name in Viewer without owning a direct chat folder.
        for number, display in contacts.items():
            if display:
                contact_index[number] = (contact_index.get(number, ("", ""))[0], display)
        for row, jid, user, subject in self.chats:
            identity = jid or f"base:{self.scope}:chat:{row}"
            group = jid.endswith("@g.us") if jid else subject is not None
            if group:
                proposed = subject or jid or f"Group {row}"
            elif user and (not jid or jid.endswith("@s.whatsapp.net")):
                number = number_map.get(user, user)
                proposed = build_contact_folder_name(self.path_names.get(number), number)
            else:
                proposed = jid or f"Chat {row}"
            container, folder = self._folder(identity, group, proposed)
            self.rows[row] = (container, folder)
            if container == "Groups":
                group_index[str(row)] = {"folder": folder, "subject": subject or ""}
            elif user and (not jid or jid.endswith("@s.whatsapp.net")):
                number = number_map.get(user, user)
                contact_index[number] = (folder, contact_index.get(number, ("", ""))[1])

    def _store(self, identity, container, folder):
        if "/" in folder or not folder:
            raise ValueError("Invalid stored chat folder")
        _safe_child(self.target, f"{container}/{folder}")
        self.index.execute(
            "INSERT INTO offline_chat_folders VALUES (?,?,?,?)",
            (identity, container, folder, _path_key(f"{container}/{folder}")),
        )
        self.taken[container].add(_path_key(folder))
        self.paths[identity] = (container, folder)
        return container, folder

    def _folder(self, identity, group, proposed):
        if identity in self.paths:
            return self.paths[identity]
        container = "Groups" if group else "Contacts"
        desired = sanitize_filename(str(proposed)).strip(". ") or ("Group" if group else "Contact")
        if _path_key(f"{container}/{desired}") in self.unassigned_folders:
            raise ValueError("Unassigned historical chat folder requires operator confirmation")
        return self._store(identity, container, _unique_path(desired, self.taken[container]))

    def sender_label(self, sender, from_me):
        if from_me or not sender:
            return "Me"
        number = self.number_map.get(sender, sender)
        return self.path_names.get(number) or format_phone(number)

    def folder(self, chat, subject):
        if isinstance(chat, int) or (isinstance(chat, str) and chat.isdecimal()):
            assigned = self.rows.get(int(chat))
            if assigned:
                return assigned
        # Incremental deletion records can outlive their chat in the native DB.
        identity = chat if _full_jid(chat) else f"base:{self.scope}:detached:{chat}"
        group = chat.endswith("@g.us") if _full_jid(chat) else subject is not None
        return self._folder(identity, group, subject or chat or "Unknown")
