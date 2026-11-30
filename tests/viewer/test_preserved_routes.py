"""Read historical Android contact identifiers without changing the saved database."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from wab_viewer.preserved_routes import refresh_retained_routes, use_retained_routes


def test_legacy_retained_contacts_require_individual_native_evidence(tmp_path):
    tmp_path = tmp_path / "archive #1%25"
    tmp_path.mkdir()
    source = tmp_path / "preserved_messages.db"
    cache_path = tmp_path / "viewer.db"
    with (
        closing(sqlite3.connect(cache_path)) as cache,
        closing(sqlite3.connect(":memory:")) as live,
        closing(sqlite3.connect(source.as_uri(), uri=True)) as db,
    ):
        cache.execute("CREATE TABLE sync_meta(key TEXT PRIMARY KEY,value TEXT)")
        live.execute("CREATE TEMP TABLE _managed_contacts(native_jid,chat_key)")
        live.execute("INSERT INTO _managed_contacts VALUES ('33@lid','12')")
        db.executescript("""
            CREATE TABLE preserved_messages (chat_id TEXT,chat_type TEXT,sender_jid TEXT,from_me INTEGER,timestamp_ms INTEGER);
            CREATE INDEX by_chat ON preserved_messages(chat_id,chat_type,timestamp_ms);
            INSERT INTO preserved_messages VALUES ('12','contact','12@s.whatsapp.net',0,10),
                ('12','contact','12@lid',0,20),('12','contact',NULL,1,30),
                ('33@lid','contact',NULL,1,40);
            CREATE TABLE preserved_chats(chat_id TEXT, chat_type TEXT, newest_ts INTEGER);
            INSERT INTO preserved_chats VALUES ('12','contact',30);
        """)
        ctx = SimpleNamespace(
            caps=SimpleNamespace(managed_android=True),
            preserved_db_path=source,
            get_cache=lambda: cache,
            get_wa=lambda: live,
        )
        assert refresh_retained_routes(ctx)
        assert not refresh_retained_routes(ctx)
        use_retained_routes(db, cache_path)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM navigation.retained_chat_routes")
        assert db.execute(
            "SELECT chat_id,chat_jid,rowid FROM preserved_messages ORDER BY rowid"
        ).fetchall() == [
            ("12", "12@s.whatsapp.net", 1),
            ("12@lid", "12@lid", 2),
            ("legacy-contact:12", None, 3),
            ("12", "33@lid", 4),
        ]
        assert db.execute(
            "SELECT chat_id,msg_count,newest_ts FROM preserved_chats ORDER BY newest_ts"
        ).fetchall() == [("12@lid", 1, 20), ("legacy-contact:12", 1, 30), ("12", 2, 40)]
        assert db.execute(
            "SELECT DISTINCT chat_id FROM main.preserved_messages ORDER BY chat_id"
        ).fetchall() == [("12",), ("33@lid",)]
