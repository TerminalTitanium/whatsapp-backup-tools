"""Indexed Viewer routes for Android conversations retained under older, untyped IDs."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from wab_archiver.offline_chat_paths import _full_jid

from .managed_contacts import phone_from_jid


def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA main.table_info({table})")}


def _native_expr(columns):
    # Only an incoming direct message can attribute its conversation via the sender.
    parts = []
    if "chat_jid" in columns:
        parts.append("NULLIF(p.chat_jid,'')")
    parts.append("CASE WHEN instr(p.chat_id,'@')>0 THEN p.chat_id END")
    if {"sender_jid", "from_me"} <= columns:
        parts.append(
            "CASE WHEN p.chat_type='contact' AND p.from_me=0 THEN NULLIF(p.sender_jid,'') END"
        )
    parts.append("''")
    return f"COALESCE({','.join(parts)})"


def _route(raw, kind, jid, live_keys):
    if kind != "contact":
        return raw
    native = jid if _full_jid(jid) else raw if _full_jid(raw) else None
    if native:
        return live_keys.get(native) or phone_from_jid(native) or native
    # Legacy rows with no native identity cannot be attributed using digits alone.
    return "legacy-contact:" + raw


def refresh_retained_routes(ctx, *, force=False):
    """Build one row per distinct retained identity, once per changed database."""
    path = ctx.preserved_db_path
    if not ctx.caps.managed_android or path is None or not path.is_file():
        return False
    stamp = []
    for file in (path, Path(str(path) + "-wal")):
        try:
            st = file.stat()
            stamp.append((st.st_ino, st.st_size, st.st_mtime_ns))
        except FileNotFoundError:
            stamp.append(None)
    stamp = json.dumps(stamp)
    cache = ctx.get_cache()
    cached = cache.execute("SELECT value FROM sync_meta WHERE key='retained_routes_v1'").fetchone()
    if not force and cached and cached[0] == stamp:
        return False
    live_keys = dict(
        ctx.get_wa().execute(
            "SELECT native_jid,chat_key FROM _managed_contacts WHERE native_jid IS NOT NULL"
        )
    )
    routes = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        messages = _columns(conn, "preserved_messages")
        if {"chat_id", "chat_type", "timestamp_ms"} <= messages:
            for raw, kind, jid, oldest, newest, count in conn.execute(f"""
                SELECT p.chat_id,p.chat_type,{_native_expr(messages)} AS native,
                       MIN(p.timestamp_ms),MAX(p.timestamp_ms),COUNT(*)
                FROM main.preserved_messages p GROUP BY p.chat_id,p.chat_type,native
            """):
                routes[raw, kind, jid] = (_route(raw, kind, jid, live_keys), oldest, newest, count)
        chats = _columns(conn, "preserved_chats")
        if {"chat_id", "chat_type"} <= chats:
            counts = Counter((raw, kind) for raw, kind, _ in routes)
            stats = [c if c in chats else "0" for c in ("oldest_ts", "newest_ts", "msg_count")]
            for raw, kind, jid, oldest, newest, count in conn.execute(f"""
                SELECT p.chat_id,p.chat_type,{_native_expr(chats)},{",".join(stats)}
                FROM main.preserved_chats p
            """):
                if not jid and counts[raw, kind]:
                    continue
                routes.setdefault(
                    (raw, kind, jid), (_route(raw, kind, jid, live_keys), oldest, newest, count)
                )
    with cache:
        cache.execute("BEGIN IMMEDIATE")
        cache.execute("""CREATE TABLE IF NOT EXISTS retained_chat_routes (
            stored_id TEXT, chat_type TEXT, native_jid TEXT, chat_key TEXT,
            oldest_ts INTEGER, newest_ts INTEGER, msg_count INTEGER,
            PRIMARY KEY(stored_id,chat_type,native_jid)
        )""")
        cache.execute(
            "CREATE INDEX IF NOT EXISTS retained_routes_by_key ON retained_chat_routes(chat_key,chat_type)"
        )
        cache.execute("DELETE FROM retained_chat_routes")
        cache.executemany(
            "INSERT INTO retained_chat_routes VALUES (?,?,?,?,?,?,?)",
            ((*identity, *data) for identity, data in routes.items()),
        )
        cache.execute("INSERT OR REPLACE INTO sync_meta VALUES ('retained_routes_v1',?)", (stamp,))
    return True


def use_retained_routes(conn, cache_path):
    """Attach the navigation cache read-only to a URI-enabled preserved reader.

    The main connection must use sqlite3.connect(..., uri=True) so SQLite
    interprets the attached filename as a URI on every platform.
    """
    conn.execute(
        "ATTACH DATABASE ? AS navigation", (Path(cache_path).resolve().as_uri() + "?mode=ro",)
    )
    messages = _columns(conn, "preserved_messages")
    if {"chat_id", "chat_type"} <= messages:
        projected = ", ".join(
            'p."' + col.replace('"', '""') + '"'
            for col in sorted(messages - {"chat_id", "chat_jid"})
        )
        conn.execute(f"""
            CREATE TEMP VIEW preserved_messages AS
            SELECT p.rowid AS rowid, r.chat_key AS chat_id, NULLIF(r.native_jid,'') AS chat_jid, {projected}
            FROM navigation.retained_chat_routes r JOIN main.preserved_messages p
              ON p.chat_id=r.stored_id AND p.chat_type=r.chat_type AND {_native_expr(messages)}=r.native_jid
        """)
    chats = _columns(conn, "preserved_chats")
    info = ("subject", "description", "created_ts", "creator_jid", "members_json")
    fields = [f"MAX(p.{c}) AS {c}" if c in chats else f"NULL AS {c}" for c in info]
    parent = ""
    if {"chat_id", "chat_type"} <= chats:
        parent = (
            "LEFT JOIN main.preserved_chats p ON p.chat_id=r.stored_id AND p.chat_type=r.chat_type "
            f"AND {_native_expr(chats)}=r.native_jid"
        )
    conn.execute(f"""
        CREATE TEMP VIEW preserved_chats AS
        SELECT r.chat_key AS chat_id, r.chat_type, NULLIF(MAX(r.native_jid),'') AS chat_jid,
               MIN(r.oldest_ts) AS oldest_ts, MAX(r.newest_ts) AS newest_ts,
               SUM(r.msg_count) AS msg_count, {",".join(fields)}
        FROM navigation.retained_chat_routes r {parent}
        GROUP BY r.chat_key,r.chat_type
    """)
