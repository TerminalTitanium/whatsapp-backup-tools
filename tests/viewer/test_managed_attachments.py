"""Read managed attachments by their native message and media slots throughout Viewer."""

import json
import sqlite3
from contextlib import closing

from tests.conftest import make_android_db, make_archive_db, seed_android_db
from wab_archiver.preservation import PRESERVED_SCHEMA_TABLES
from wab_viewer.main import create_app


def test_messages_and_gallery_open_managed_slots_even_with_a_shared_source_path(tmp_path):
    paths = {
        "one": "Contacts/A/one.jpg",
        "two": "Contacts/A/two.jpg",
        "extra": "Contacts/A/extra.pdf",
    }
    common = "Media/WhatsApp Images/shared.jpg"
    folder = tmp_path / "Contacts/A"
    folder.mkdir(parents=True)
    for key, path in paths.items():
        (tmp_path / path).write_bytes(key.encode())

    with (
        closing(make_android_db(tmp_path / "msgstore.db")) as db,
        closing(make_archive_db(tmp_path / ".wa_media_archiver.db")) as index,
    ):
        seed_android_db(db, index)
        db.executescript("""
            CREATE TABLE message_media_map (message_row_id, media_row_id, chat_row_id);
            CREATE TABLE extended_media_data (row_id INTEGER PRIMARY KEY, file_path, mime_type,
                width, height, file_size, external_url);
            INSERT INTO extended_media_data VALUES (10, 'Media/Documents/new.pdf', 'application/pdf', 0,0,5,NULL);
            INSERT INTO message_media_map VALUES (2,10,10);
        """)
        index.executescript("""
            CREATE TABLE offline_current_attachments (message_row_id, kind, media_row_id, original_path, archive_path,
                PRIMARY KEY(message_row_id,kind,media_row_id));
            CREATE TABLE offline_attachment_paths(identity PRIMARY KEY, archive_path, size);
        """)
        index.execute(
            "INSERT INTO archive_copies(original_path, archive_path) VALUES (?, ?)",
            (common, paths["two"]),
        )
        for mid, dest in [(2, paths["one"]), (3, paths["two"]), (4, None), (5, None)]:
            db.execute(
                "INSERT INTO message (_id,chat_row_id,timestamp,message_type,from_me,key_id) VALUES (?,10,?,1,1,?)",
                (mid, 1700000000000 + mid, f"media-{mid}"),
            )
            row = db.execute(
                "INSERT INTO message_media(message_row_id,file_path,media_name) VALUES (?,?,'same.jpg')",
                (mid, common),
            )
            if mid != 5:
                index.execute(
                    "INSERT INTO offline_current_attachments VALUES (?, 'media', ?, ?, ?)",
                    (mid, row.lastrowid, common, dest),
                )
        index.execute(
            "INSERT INTO offline_current_attachments VALUES (2,'extended',10,?,?)",
            ("Media/Documents/new.pdf", paths["extra"]),
        )
        index.executemany(
            "INSERT INTO offline_attachment_paths VALUES (?, ?, ?)",
            [(key, path, len(key)) for key, path in paths.items()],
        )
        index.commit()
        db.commit()

    app = create_app(tmp_path)
    app.config["TESTING"] = True
    ctx = app.extensions["viewer"]
    query = dict(chat_id="123456789", chat_type="contact")
    with app.test_client() as client:
        live = client.get(
            "/api/messages/at", query_string={**query, "msg_id": 2, "ts": 1700000000002}
        ).get_json()
        by_id = {item["msg_id"]: item for item in live}
        assert {item["archive_path"] for item in by_id[2]["attachments"]} == {
            paths["one"],
            paths["extra"],
        }
        assert by_id[2]["archive_path"] == paths["one"]
        assert by_id[3]["archive_path"] == paths["two"]
        assert by_id[4]["archive_path"] is None and by_id[5]["archive_path"] is None
        assert client.get("/media/" + paths["one"]).data == b"one"
        assert client.get("/media/" + paths["two"]).data == b"two"
        assert client.get("/media/" + paths["extra"]).data == b"extra"
        # The warm cache previously picked a different message's copy by original_path.
        arc = ctx.get_archive()
        for mid in (2, 3, 4, 5):
            arc.execute(
                "INSERT OR REPLACE INTO recent_messages(chat_id,chat_type,msg_id,archive_path,media_type,timestamp_ms,sender,from_me,text_body) VALUES ('123456789','contact',?,?,'image',?,'test',1,'')",
                (mid, paths["two"], 1700000000000 + mid),
            )
        arc.commit()
        cached = client.get("/api/messages", query_string=query).get_json()
        assert {m["msg_id"]: m["archive_path"] for m in cached if m["msg_id"] in (2, 3, 4, 5)} == {
            2: paths["one"],
            3: paths["two"],
            4: None,
            5: None,
        }
        assert len(next(m for m in cached if m["msg_id"] == 2)["attachments"]) == 2
        gallery = client.get(
            "/api/media", query_string={**query, "types": "all", "archived": 1}
        ).get_json()
        assert sorted((m["msg_id"], m["archive_path"]) for m in gallery) == sorted(
            [(2, paths["one"]), (2, paths["extra"]), (3, paths["two"])]
        )
        documents = client.get(
            "/api/media", query_string={**query, "types": "document", "archived": 1}
        ).get_json()
        assert [(m["msg_id"], m["archive_path"]) for m in documents] == [(2, paths["extra"])]
        counts = client.get("/api/media/count", query_string=query).get_json()
        assert counts["archived"] == 3


def test_preserved_message_keeps_each_gallery_attachment(tmp_path):
    with (
        closing(make_android_db(tmp_path / "msgstore.db")) as db,
        closing(make_archive_db(tmp_path / ".wa_media_archiver.db")) as index,
    ):
        seed_android_db(db, index)
        index.execute("""CREATE TABLE offline_current_attachments (
            message_row_id, kind, media_row_id, original_path, archive_path,
            PRIMARY KEY(message_row_id,kind,media_row_id))""")
        index.commit()
    variants = [
        dict(archive_path="Contacts/A/photo.jpg", media_type="image", media_name="photo.jpg"),
        dict(archive_path="Contacts/A/file.pdf", media_type="document", media_name="file.pdf"),
    ]
    with closing(sqlite3.connect(tmp_path / "preserved_messages.db")) as retained:
        retained.executescript(PRESERVED_SCHEMA_TABLES)
        retained.execute(
            """INSERT INTO preserved_messages (
            chat_id, chat_type, stanza_id, msg_id, timestamp_ms, sender, from_me, media_type,
            archive_path, service_metadata, preserved_at, preservation_reason, source_platform)
            VALUES ('123456789','contact','historical',123,1700000000100,'A',1,'image',
            ?,?,'now','missing_from_backup','android')""",
            (variants[0]["archive_path"], json.dumps({"attachments": variants})),
        )
        retained.commit()

    app = create_app(tmp_path)
    app.config["TESTING"] = True
    query = dict(chat_id="123456789", chat_type="contact")
    with app.test_client() as client:
        rows = client.get("/api/messages", query_string=query).get_json()
        assert next(r for r in rows if r.get("is_preserved"))["attachments"] == variants
        gallery = client.get(
            "/api/media", query_string={**query, "types": "all", "archived": 1}
        ).get_json()
        assert {r["archive_path"] for r in gallery} == {v["archive_path"] for v in variants}
        counts = client.get("/api/media/count", query_string=query).get_json()
        assert counts["archived"] == 2


def test_gallery_cursor_keeps_all_live_and_preserved_slots_at_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr("wab_viewer.routes.media.GALLERY_PAGE_SIZE", 2)
    with (
        closing(make_android_db(tmp_path / "msgstore.db")) as db,
        closing(make_archive_db(tmp_path / ".wa_media_archiver.db")) as index,
        closing(sqlite3.connect(tmp_path / "preserved_messages.db")) as retained,
    ):
        seed_android_db(db, index)
        index.executescript("""
            CREATE TABLE offline_current_attachments (
                message_row_id, kind, media_row_id, original_path, archive_path,
                PRIMARY KEY(message_row_id,kind,media_row_id));
            CREATE TABLE offline_attachment_paths (identity PRIMARY KEY, archive_path, size);
        """)
        for mid, slots in [(2, 2), (3, 1), (4, 1)]:
            db.execute(
                "INSERT INTO message (_id,chat_row_id,timestamp,message_type,from_me,key_id) "
                "VALUES (?,10,20,1,1,?)",
                (mid, f"live-{mid}"),
            )
            for slot in range(slots):
                name = f"live-{mid}-{slot}.jpg"
                rid = db.execute(
                    "INSERT INTO message_media(message_row_id,file_path,media_name) VALUES (?,?,?)",
                    (mid, name, name),
                ).lastrowid
                index.execute(
                    "INSERT INTO offline_current_attachments VALUES (?,'media',?,?,?)",
                    (mid, rid, name, name),
                )
                index.execute("INSERT INTO offline_attachment_paths VALUES (?,?,1)", (name, name))
        retained.executescript(PRESERVED_SCHEMA_TABLES)
        for mid, timestamp in [(5, 20), (6, 20), (7, 20), (8, 10)]:
            retained.execute(
                """INSERT INTO preserved_messages
                    (chat_id,chat_type,stanza_id,msg_id,timestamp_ms,sender,from_me,media_type,archive_path,
                     preserved_at,preservation_reason,source_platform)
                    VALUES ('123456789','contact',?,?,?,'A',1,'image',?,'now','missing_from_backup','android')""",
                (f"old-{mid}", mid, timestamp, f"old-{mid}.jpg"),
            )
        db.commit()
        index.commit()
        retained.commit()
    with create_app(tmp_path).test_client() as client:
        query = dict(chat_id="123456789", chat_type="contact", types="all", archived=1)
        first = client.get("/api/media", query_string=query).get_json()
        assert {item["archive_path"] for item in first} == {
            "live-2-0.jpg",
            "live-2-1.jpg",
            "live-3-0.jpg",
            "live-4-0.jpg",
            "old-5.jpg",
            "old-6.jpg",
            "old-7.jpg",
        }
        rest = client.get("/api/media", query_string={**query, "before": first[-1]["timestamp_ms"]})
        assert [item["archive_path"] for item in rest.get_json()] == ["old-8.jpg"]
        assert client.get("/api/media/count", query_string=query).get_json()["archived"] == 8
