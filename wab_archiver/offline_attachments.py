"""Native Android attachment identities and their permanent and current index entries."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass

from shared.hashing import file_md5

from .android_handler import ASSOCIATION_TYPE_HD_PHOTO, ASSOCIATION_TYPE_HD_VIDEO
from .offline_chat_paths import chat_jids, jid_values
from .offline_selection import _safe_child, selection_digests


@dataclass(frozen=True)
class Attachment:
    message_id: int
    kind: str
    media_id: int
    original: str
    digest: str | None
    identity: str
    message_key: str | None
    unique_path: bool
    chat_jid: str | None = None
    stanza_id: str | None = None
    sender_jid: str | None = None
    from_me: int | None = None
    timestamp: int | None = None
    mime_type: str | None = None
    media_name: str | None = None
    size: int | None = None
    message_url: str | None = None
    report_only: str | None = None
    chat_row_id: int | None = None

    @property
    def native(self):
        return self.message_key is not None


def _encode(parts):
    return json.dumps(parts, ensure_ascii=True, separators=(",", ":"))


def deleted_attachment(message, index, scope):
    """Identify one attachment retained from an incremental deletion."""
    path = message["original_path"] or ""
    if not path and message["media_type"] not in (
        "image",
        "video",
        "audio",
        "document",
        "sticker",
        "gif",
    ):
        return None
    jid, stanza = message["chat_jid"], message["stanza_id"]
    participant = (
        message["sender_jid"] if message["chat_type"] == "group" and not message["from_me"] else ""
    )
    stable = bool(jid and stanza and not stanza.startswith("msg_") and participant is not None)
    identity = (
        ["native", jid, message["from_me"], stanza, participant, "media", ["path", path]]
        if stable
        else ["deleted", scope, message["chat_id"], stanza, path]
    )
    return Attachment(
        message["msg_id"],
        "deleted",
        index,
        path,
        None,
        _encode(identity),
        _encode(identity[1:-1]) if stable else None,
        True,
        jid,
        stanza,
        message["sender_jid"],
        message["from_me"],
        message["timestamp_ms"],
        None,
        message["media_name"],
        message.get("media_size"),
    )


def read_attachments(database, scope, decode_hash):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        jids = jid_values(db)
        chats = chat_jids(db, jids)
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        msg_cols = {r[1] for r in db.execute("PRAGMA table_info(message)")}
        stanza = "m.key_id" if "key_id" in msg_cols else "NULL"
        sender = "m.sender_jid_row_id" if "sender_jid_row_id" in msg_cols else "NULL"
        # These Android message types require an external payload even when WhatsApp
        # retained only its message metadata. Link previews and embedded cards do not.
        payload_types = "(1,2,3,9,13,20,28,42,43,81,82)"
        required = f"m.message_type IN {payload_types}" if "message_type" in msg_cols else "0"
        queries = []
        linked = []
        for kind, table in (("media", "message_media"), ("extended", "extended_media_data")):
            cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
            if "file_path" not in cols:
                continue

            def column(*names):
                return next((f"a.{name}" for name in names if name in cols), "NULL")

            sha = column("file_hash")
            if kind == "extended":
                if "message_media_map" not in tables:
                    continue
                join = "JOIN message_media_map x ON x.media_row_id=a.row_id JOIN message m ON m._id=x.message_row_id"
                media_id = "a.row_id"
                linked.append("SELECT message_row_id FROM message_media_map")
                # An explicit mapped extended-media item is itself attachment evidence.
                condition = "1"
            else:
                join = "JOIN message m ON m._id=a.message_row_id"
                media_id = "a.rowid"
                linked.append("SELECT message_row_id FROM message_media")
                condition = required
            queries.append(f"""
                SELECT m._id, m.chat_row_id, m.from_me, {stanza}, {sender}, m.timestamp,
                       '{kind}', {media_id}, a.file_path, {sha},
                       {column("mime_type")}, {column("media_name")}, {column("file_size", "media_size")},
                       {column("message_url", "external_url")}, {condition}
                FROM {table} a {join} WHERE a.file_path IS NOT NULL OR ({condition})
            """)
        unlinked = " UNION ALL ".join(q + " WHERE message_row_id IS NOT NULL" for q in linked)
        if unlinked:
            queries.append(f"""
                SELECT m._id, m.chat_row_id, m.from_me, {stanza}, {sender}, m.timestamp,
                       'media', 0, NULL, NULL, NULL, NULL, NULL, NULL, 1
                FROM message m WHERE {required} AND m._id NOT IN ({unlinked})
            """)
        if "message_vcard" in tables and "message_type" in msg_cols:
            queries.append(f"""
                SELECT m._id, m.chat_row_id, m.from_me, {stanza}, {sender}, m.timestamp,
                       'vcard', 0, 'vcard:' || m._id, NULL, NULL, NULL, NULL, NULL, 0
                FROM message m WHERE m.message_type IN (4,14)
                AND EXISTS (SELECT 1 FROM message_vcard v WHERE v.message_row_id=m._id)
            """)
        rows = list(db.execute(" UNION ALL ".join(queries))) if queries else []
        hd_parents = set()
        assoc_cols = {r[1] for r in db.execute("PRAGMA table_info(message_association)")}
        if {"parent_message_row_id", "child_message_row_id", "association_type"} <= assoc_cols:
            hd_parents = {
                r[0]
                for r in db.execute(
                    """
                SELECT ma.parent_message_row_id FROM message_association ma
                JOIN message_media mm ON mm.message_row_id=ma.child_message_row_id
                WHERE ma.association_type IN (?,?) AND NULLIF(mm.file_path,'') IS NOT NULL
            """,
                    (ASSOCIATION_TYPE_HD_PHOTO, ASSOCIATION_TYPE_HD_VIDEO),
                )
            }

    messages = defaultdict(set)
    variants = Counter()
    path_counts = Counter()
    prepared = []
    result = {}
    for (
        mid,
        cid,
        outgoing,
        key,
        sender_id,
        ts,
        kind,
        rid,
        path,
        raw,
        mime,
        name,
        size,
        url,
        required,
    ) in rows:
        jid = chats.get(cid)
        is_hd_parent = kind == "media" and mid in hd_parents
        report_only = None
        if jid != "status@broadcast" and required and not path and not is_hd_parent:
            report_only = "pathless"
        elif path and jid != "status@broadcast" and not path.lower().startswith("media/.statuses/"):
            if is_hd_parent:
                report_only = "hd_parent"
            elif required and not path.lower().startswith("media/whatsapp "):
                report_only = "outside_filter"
        metadata = (
            jid,
            key,
            jids.get(sender_id),
            outgoing,
            ts,
            mime,
            name,
            size,
            url,
            report_only,
            cid,
        )
        digest = decode_hash(raw)
        if path is None:
            # These rows were never part of T08's path assignment. Keep their local
            # attachment slots scoped to the selection without changing physical IDs.
            if report_only == "pathless":
                identity = _encode(["selection", scope, mid, kind, rid])
                result[mid, kind, rid] = Attachment(
                    mid, kind, rid, "", digest, identity, None, False, *metadata
                )
            continue
        participant = ""
        if jid and jid.endswith("@g.us") and not outgoing:
            participant = jids.get(sender_id)
        native = (jid, outgoing, key, participant)
        messages[native].add(mid)
        discriminator = digest or path
        variants[mid, kind, discriminator] += 1
        path_counts[mid, kind, path] += 1
        prepared.append((mid, kind, rid, path, digest, native, discriminator, metadata))

    for mid, kind, rid, path, digest, native, discriminator, metadata in prepared:
        jid, outgoing, key, participant = native
        stable = bool(
            jid
            and outgoing in (0, 1)
            and isinstance(key, str)
            and key
            and participant is not None
            and len(messages[native]) == 1
        )
        unique_path = path_counts[mid, kind, path] == 1
        if kind == "vcard":
            slot = ["embedded"]
        elif digest is not None and variants[mid, kind, discriminator] == 1:
            slot = ["sha256", digest]
        else:
            slot = ["path", path]
            stable = stable and unique_path
        group = _encode([*native, kind]) if stable else None
        identity = (
            _encode(["native", *native, kind, slot])
            if stable
            else _encode(["selection", scope, mid, kind, rid])
        )
        result[mid, kind, rid] = Attachment(
            mid, kind, rid, path, digest, identity, group, unique_path, *metadata
        )
    return result


def create_tables(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS offline_attachment_paths (
            identity TEXT PRIMARY KEY, original_path TEXT NOT NULL, archive_path TEXT NOT NULL,
            local_path TEXT NOT NULL, size INTEGER NOT NULL, source_mtime INTEGER NOT NULL,
            archive_mtime INTEGER NOT NULL, md5 BLOB NOT NULL, sha256 TEXT, message_key TEXT
        )
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS offline_attachment_message ON offline_attachment_paths(message_key,original_path)"
    )
    db.execute("""
        CREATE TABLE IF NOT EXISTS offline_current_attachments (
            message_row_id INTEGER NOT NULL, kind TEXT NOT NULL, media_row_id INTEGER NOT NULL,
            original_path TEXT NOT NULL, archive_path TEXT,
            PRIMARY KEY(message_row_id, kind, media_row_id)
        )
    """)


def project(db, item, path):
    if item.kind not in ("deleted", "retained"):
        db.execute(
            "INSERT OR REPLACE INTO offline_current_attachments VALUES (?,?,?,?,?)",
            (item.message_id, item.kind, item.media_id, item.original, path),
        )


def remember(db, item, archive_path, local, size, source_mtime, archive_mtime, md5, sha):
    db.execute(
        "INSERT OR REPLACE INTO offline_attachment_paths VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            item.identity,
            item.original,
            archive_path,
            local,
            size,
            source_mtime,
            archive_mtime,
            md5,
            sha,
            item.message_key,
        ),
    )
    project(db, item, archive_path)


def migrate_legacy(target, current_scope, decode_hash):
    """Bind unambiguous copies to the *published* DB before the incoming DB replaces it."""
    dbfile = _safe_child(target, "Whatsapp Databases/msgstore.db")
    index = _safe_child(target, ".wa_media_archiver.db")
    if not (dbfile.is_file() and index.is_file()):
        return
    with closing(sqlite3.connect(index)) as db, db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "offline_current_attachments" in tables or "offline_media_sources" not in tables:
            return
        state = _safe_child(target, ".wab-import/state.json")
        scope = current_scope
        if state.is_file():
            history = json.loads(state.read_bytes())["history"]
            if history:
                previous = history[-1]
                scope = selection_digests(previous["base"]["sha256"], previous)
        items = read_attachments(dbfile, scope, decode_hash)
        db.execute("BEGIN IMMEDIATE")
        create_tables(db)
        for item in items.values():
            if not item.original:
                continue
            rows = db.execute(
                """SELECT s.archive_path,s.local_path,s.size,s.source_mtime,s.archive_mtime,f.md5,s.sha256
                   FROM offline_media_sources s JOIN files f USING(original_path)
                   WHERE s.original_path=?""",
                (item.original,),
            ).fetchall()
            if item.kind == "vcard":
                rows = []
                for path, size, md5 in db.execute(
                    "SELECT a.archive_path,f.size,f.md5 FROM archive_copies a JOIN files f USING(original_path) WHERE a.original_path=?",
                    (item.original,),
                ):
                    file = _safe_child(target, path)
                    if not file.is_file() or file.stat().st_size != size or file_md5(file) != md5:
                        raise ValueError("Previously archived vCard differs from its index")
                    rows.append((path, "", size, 0, file.stat().st_mtime_ns, md5, None))
            if rows:
                unique = {r[0]: r for r in rows}
                if len(unique) != 1 or len({r[1] for r in rows}) > 1:
                    raise ValueError(
                        "Several established attachment paths require confirmation before migration"
                    )
                stored = next(iter(unique.values()))
                if stored[0].split("/", 1)[0] not in ("Groups", "Contacts"):
                    raise ValueError("Invalid legacy attachment destination")
                _safe_child(target, stored[0])
                if item.digest and stored[-1] and item.digest != stored[-1]:
                    raise ValueError(
                        "Previously indexed contents conflict with the native attachment digest"
                    )
                remember(db, item, *stored)
