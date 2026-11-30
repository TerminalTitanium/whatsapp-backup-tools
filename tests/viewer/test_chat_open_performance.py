"""Regression guards for managed request reuse and HD filtering."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from tests.conftest import make_android_db, make_archive_db, seed_android_db
from wab_viewer import context, fts
from wab_viewer.main import create_app
from wab_viewer.managed_contacts import contact_revision
from wab_viewer.routes import messages


def _managed_app(root):
    (root / ".wab-import").mkdir(parents=True)
    (root / ".wab-import/state.json").write_text("{}")
    with (
        closing(make_android_db(root / "msgstore.db")) as db,
        closing(make_archive_db(root / ".wa_media_archiver.db")) as archive,
    ):
        seed_android_db(db, archive)
        db.execute("UPDATE jid SET raw_string='123456789@s.whatsapp.net'")
        db.commit()
        archive.execute(
            "CREATE TABLE offline_contact_state (id INTEGER PRIMARY KEY,revision INTEGER)"
        )
        archive.execute("INSERT INTO offline_contact_state VALUES(1,1)")
        archive.commit()
    return create_app(root)


def test_closed_viewer_releases_all_connections_before_archive_move(tmp_path):
    root = tmp_path / "archive"
    app = _managed_app(root)
    ctx = app.extensions["viewer"]
    with app.test_request_context():
        pooled = ctx.get_wa()
    local = ctx.get_wa()
    started = threading.Event()
    done = threading.Event()

    def read_archive():
        with closing(sqlite3.connect(ctx.archive_db_path)) as db:
            started.set()
            db.execute("SELECT count(*) FROM contacts").fetchone()
        done.set()

    ctx.start_worker(read_archive)
    assert started.wait(5)
    ctx.close()
    assert done.is_set()
    for conn in (pooled, local, ctx.cache_conn, ctx.archive_conn):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")
    moved = root.rename(tmp_path / "moved")
    with closing(sqlite3.connect((moved / "msgstore.db").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT count(*) FROM message").fetchone()[0] == 1


def test_managed_connections_are_reused_across_workers_and_revision_safe(tmp_path, monkeypatch):
    app = _managed_app(tmp_path)
    ctx = app.extensions["viewer"]
    real_resolve = context.resolve_managed_contacts
    resolutions = []

    def counted(*args):
        resolutions.append(1)
        return real_resolve(*args)

    monkeypatch.setattr(context, "resolve_managed_contacts", counted)
    entered = threading.Barrier(3, timeout=10)
    updated = threading.Barrier(3, timeout=10)

    def label(conn):
        return conn.execute(
            "SELECT display_name FROM _managed_contacts WHERE jid_row_id=1"
        ).fetchone()[0]

    def reading():
        with app.test_request_context():
            conn = ctx.get_wa()
            assert label(conn) == "Alice"
            entered.wait()
            updated.wait()
            assert ctx.get_wa() is conn
            assert label(conn) == "Alice"
            return conn

    def next_request():
        with app.test_request_context():
            conn = ctx.get_wa()
            return conn, label(conn)

    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(reading)
        second = workers.submit(reading)
        entered.wait()
        with closing(sqlite3.connect(ctx.archive_db_path)) as archive:
            archive.execute("UPDATE contacts SET display_name='Changed'")
            archive.execute("UPDATE offline_contact_state SET revision=2")
            archive.commit()
        updated.wait()
        old_connections = (first.result(), second.result())
        assert old_connections[0] is not old_connections[1]
        assert len(resolutions) == 1  # independent SQLite leases share only immutable lookup rows
    with ThreadPoolExecutor(max_workers=1) as workers:
        fresh_conn, fresh_label = workers.submit(next_request).result()
    assert fresh_conn not in old_connections
    assert fresh_label == "Changed"
    assert len(resolutions) == 2
    # A different request worker must receive the already initialized connection.
    with ThreadPoolExecutor(max_workers=1) as workers:
        repeated_conn, repeated_label = workers.submit(next_request).result()
    assert repeated_conn is fresh_conn
    assert repeated_label == "Changed"
    assert len(resolutions) == 2


def test_pool_discards_failed_requests_and_isolates_viewer_apps(tmp_path):
    first = _managed_app(tmp_path / "first")
    second = _managed_app(tmp_path / "second")
    ctx_first = first.extensions["viewer"]
    ctx_second = second.extensions["viewer"]
    with closing(sqlite3.connect(ctx_second.archive_db_path)) as archive:
        archive.execute("UPDATE contacts SET display_name='Other archive'")
        archive.execute("UPDATE offline_contact_state SET revision=2")
        archive.commit()
    with pytest.raises(RuntimeError, match="request failed"), first.test_request_context():
        failed = ctx_first.get_wa()
        failed.execute("UPDATE _managed_contacts SET display_name='Transient'")
        raise RuntimeError("request failed")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        failed.execute("SELECT 1")
    with first.test_request_context():
        conn_first = ctx_first.get_wa()
        assert (
            conn_first.execute("SELECT display_name FROM _managed_contacts").fetchone()[0]
            == "Alice"
        )
    with second.test_request_context():
        conn_second = ctx_second.get_wa()
        assert (
            conn_second.execute("SELECT display_name FROM _managed_contacts").fetchone()[0]
            == "Other archive"
        )
    assert conn_first is not conn_second


def test_managed_idle_connections_are_bounded(tmp_path):
    app = _managed_app(tmp_path)
    ctx = app.extensions["viewer"]
    active = threading.Barrier(6, timeout=10)

    def reading():
        with app.test_request_context():
            conn = ctx.get_wa()
            active.wait()
            return conn

    with ThreadPoolExecutor(max_workers=6) as workers:
        conns = list(workers.map(lambda _: reading(), range(6)))
    assert len(set(conns)) == 6  # no concurrent request is forced to share a connection
    assert ctx._managed_wa_idle.qsize() == 4
    closed = 0
    for conn in conns:
        try:
            conn.execute("SELECT 1")
        except sqlite3.ProgrammingError:
            closed += 1
    assert closed == 2


def test_shared_metadata_connections_return_correct_rows_in_concurrent_workers(tmp_path):
    app = _managed_app(tmp_path)
    ctx = app.extensions["viewer"]
    archive = ctx.get_archive()
    cache = ctx.get_cache()
    archive.executemany(
        "INSERT INTO contacts VALUES (?,?,?)", [(str(i), str(i), str(i)) for i in range(8)]
    )
    archive.commit()
    cache.executemany(
        "INSERT INTO sync_meta VALUES (?,?)", [(f"probe{i}", str(i)) for i in range(8)]
    )
    cache.commit()
    active = threading.Barrier(8, timeout=10)

    def reading(i):
        active.wait()
        for _ in range(200):
            assert contact_revision(archive) == 1
            assert archive.execute(
                "SELECT display_name FROM contacts WHERE number=?", (str(i),)
            ).fetchone()[0] == str(i)
            assert cache.execute(
                "SELECT value FROM sync_meta WHERE key=?", (f"probe{i}",)
            ).fetchone()[0] == str(i)

    # On Python 3.12, concurrent statements on the same shared statement cache
    # can yield another worker's row (or none) even for an unchanged database.
    with ThreadPoolExecutor(max_workers=8) as workers:
        list(workers.map(reading, range(8)))


def test_lazy_fts_reuses_exact_physical_chat_filter(tmp_path, monkeypatch):
    app = _managed_app(tmp_path)
    ctx = app.extensions["viewer"]
    with closing(sqlite3.connect(ctx.wa_db_path)) as db:
        db.executescript("""
            INSERT INTO jid VALUES (2,'123456789','123456789@lid');
            INSERT INTO chat VALUES (20,2,NULL,0,1700000001000,2);
            INSERT INTO message VALUES (2,20,0,2,1700000001000,'unrelated LID',0,NULL);
        """)
        db.commit()
    # Simulate a reopened Viewer after the normal source update, not a live native update.
    app = create_app(tmp_path)
    ctx = app.extensions["viewer"]

    def no_duplicate_resolution(*args, **kwargs):
        pytest.fail("Lazy FTS should use the timeline's already resolved physical chat filter")

    monkeypatch.setattr(fts, "_ensure_jid_map_resolved", no_duplicate_resolution)
    observed = []

    def index_synchronously(ctx, chat_id, chat_type, android_chat_filter):
        observed.append(android_chat_filter)
        fts._build_fts_chat(
            ctx.get_cache(),
            ctx.source_type,
            ctx.wa_db_path,
            chat_id,
            chat_type,
            android_chat_filter=android_chat_filter,
        )

    monkeypatch.setattr(messages, "_maybe_start_indexing", index_synchronously)
    with app.test_client() as client:
        for key, mid in (("123456789", 1), ("123456789@lid", 2)):
            query = {"chat_id": key, "chat_type": "contact"}
            timeline = client.get("/api/messages", query_string=query).get_json()
            assert [r["msg_id"] for r in timeline] == [mid]
    assert observed == [("m.chat_row_id = ?", [10]), ("m.chat_row_id = ?", [20])]
    assert [
        tuple(r)
        for r in ctx.get_cache().execute("SELECT rowid,chat_id FROM message_index ORDER BY rowid")
    ] == [(1, "123456789"), (2, "123456789@lid")]


def test_hd_association_lookup_is_not_correlated_and_preserves_chat_statistics(tmp_path):
    app = _managed_app(tmp_path)
    ctx = app.extensions["viewer"]
    with closing(sqlite3.connect(ctx.wa_db_path)) as db:
        db.executescript("""
            CREATE TABLE message_association(parent_message_row_id INTEGER, child_message_row_id INTEGER, association_type INTEGER);
            CREATE INDEX message_media_message_row_id ON message_media(message_row_id);
            INSERT INTO message VALUES (2,10,0,1,1700000001000,'SD',1,NULL),
                (3,10,0,1,1700000002000,'HD',1,NULL),
                (4,10,0,1,1700000003000,'still visible',1,NULL);
            INSERT INTO message_media (_id,message_row_id,chat_row_id,file_path) VALUES
                (1,2,10,'SD.jpg'),(2,3,10,'HD.jpg');
            INSERT INTO message_association VALUES (2,3,12),(4,5,7),(NULL,3,12);
        """)
        db.commit()
    app = create_app(tmp_path)
    ctx = app.extensions["viewer"]
    with app.test_request_context():
        conn = ctx.get_wa()
        assert ctx.caps.has_android_hd
        stat_sql = f"""SELECT COUNT(*) FROM ({ctx.queries.android_stat_aggregate_select}
                        WHERE m.chat_row_id=? {ctx.queries.android_filter})"""
        plan = [r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + stat_sql, (10,))]
        # A list subquery evaluates the qualifying parent IDs once; association
        # rows with a null parent must not suppress unrelated messages.
        assert any("LIST SUBQUERY" in r for r in plan)
        assert not any("CORRELATED" in r for r in plan)
    with app.test_client() as client:
        query = {"chat_id": "123456789", "chat_type": "contact"}
        info = client.get("/api/chat-info", query_string=query).get_json()
        assert (info["total"], info["received"], info["sent"]) == (3, 3, 0)
        timeline = client.get("/api/messages", query_string=query).get_json()
        assert {r["msg_id"] for r in timeline} == {1, 3, 4}
