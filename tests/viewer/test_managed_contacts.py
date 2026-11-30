"""A contact refresh must agree across normal Android Viewer APIs and their warm caches."""

import sqlite3
from contextlib import closing

from tests.conftest import make_android_db, make_archive_db, seed_android_db
from wab_viewer.fts import _build_fts_chat
from wab_viewer.main import create_app


def test_managed_contact_identity_warm_cache_and_search(tmp_path):
    (tmp_path / ".wab-import").mkdir()
    (tmp_path / ".wab-import/state.json").write_text("{}")
    path = tmp_path / "msgstore.db"
    index = tmp_path / ".wa_media_archiver.db"
    with closing(make_android_db(path)) as db, closing(make_archive_db(index)) as arc:
        seed_android_db(db, arc)
        db.executescript("""
            UPDATE jid SET raw_string='123456789@s.whatsapp.net';
            INSERT INTO jid VALUES (2,'123456789','123456789@lid'),(3,'700','700@g.us'),
                (4,'12025550199','12025550199@s.whatsapp.net'),(5,'88888888','88888888@lid'),
                (6,'1123456789','1123456789@s.whatsapp.net');
            CREATE TABLE IF NOT EXISTS jid_map(lid_row_id INTEGER,jid_row_id INTEGER);
            INSERT INTO jid_map(lid_row_id,jid_row_id) VALUES (5,1);
            INSERT INTO chat (_id,jid_row_id,subject,hidden,sort_timestamp,display_message_row_id)
                VALUES (20,2,NULL,0,200,2),(30,3,'Group',0,203,4),(40,4,NULL,0,204,5),
                    (60,6,NULL,0,206,6);
            INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,text_data,message_type)
                VALUES (2,20,0,2,200,'lid body',0),(3,30,0,2,202,'hidden sender',0),
                    (4,30,0,5,203,'needle freetext',0),(5,40,0,NULL,204,'unnamed',0),
                    (6,60,0,6,206,'suffix match',0);
        """)
        arc.execute("INSERT INTO contacts VALUES (?,?,?)", ("12025550199", "Stale folder", ""))
        arc.execute("CREATE TABLE offline_contact_state (id INTEGER PRIMARY KEY,revision INTEGER)")
        arc.execute("INSERT INTO offline_contact_state VALUES (1,1)")
        db.commit()
        arc.commit()

    app = create_app(tmp_path)
    app.config["TESTING"] = True
    ctx = app.extensions["viewer"]
    _build_fts_chat(ctx.get_cache(), "android", str(path), "30", "group")

    def assert_views(client, name):
        chats = {r["id"]: r for r in client.get("/api/chats").get_json()}
        assert chats["123456789"]["display_name"] == name
        assert chats["123456789@lid"]["display_name"] == "Unknown Contact"
        assert chats["123456789@lid"]["phone_number"] == ""
        assert chats["12025550199"]["display_name"] == "+12025550199"
        assert chats["1123456789"]["display_name"] == "+1123456789"
        for chat in ["123456789", "123456789@lid"]:
            query = {"chat_id": chat, "chat_type": "contact"}
            info = client.get("/api/chat-info", query_string=query).get_json()
            assert info["display_name"] == chats[chat]["display_name"]
            messages = client.get("/api/messages", query_string=query).get_json()
            assert [r["msg_id"] for r in messages] == ([1] if chat == "123456789" else [2])
        q = {"chat_id": "30", "chat_type": "group"}
        timeline = {
            r["msg_id"]: r["sender"] for r in client.get("/api/messages", query_string=q).get_json()
        }
        assert timeline == {3: "Unknown Contact", 4: name}
        results = client.get("/api/search", query_string={"q": "needle"}).get_json()
        assert [r["sender"] for r in results["results"]] == [name]
        members = client.get("/api/chat-info", query_string=q).get_json()["members"]
        assert {r["name"] for r in members} == {name, "Unknown Contact"}

    with app.test_client() as client:
        assert_views(client, "Alice")
        # Simulate the importer performing only a metadata transaction.
        with closing(sqlite3.connect(index)) as arc:
            arc.execute("UPDATE contacts SET display_name='New Alice' WHERE number='123456789'")
            arc.execute("UPDATE offline_contact_state SET revision=2")
            arc.execute("""INSERT OR REPLACE INTO recent_messages
                (chat_id,chat_type,msg_id,timestamp_ms,sender,from_me,text_body,media_type)
                VALUES ('30','group',4,203,'Old cache',0,'needle freetext','text'),
                       ('30','group',3,202,'Wrong phone',0,'hidden sender','text')""")
            arc.commit()
        assert_views(client, "New Alice")
    with create_app(tmp_path).test_client() as reopened:
        assert_views(reopened, "New Alice")


def test_unmapped_lid_navigation_does_not_claim_absent_phone_chat(tmp_path):
    (tmp_path / ".wab-import").mkdir()
    (tmp_path / ".wab-import/state.json").write_text("{}")
    database = tmp_path / "msgstore.db"
    index = tmp_path / ".wa_media_archiver.db"
    with closing(make_android_db(database)) as db, closing(make_archive_db(index)) as archive:
        seed_android_db(db, archive)
        db.execute("UPDATE jid SET raw_string='123456789@lid'")
        db.commit()
    with create_app(tmp_path).test_client() as client:
        chats = client.get("/api/chats").get_json()
        assert [(c["id"], c["display_name"], c["phone_number"]) for c in chats] == [
            ("123456789@lid", "Unknown Contact", "")
        ]
        assert (
            client.get(
                "/api/messages", query_string={"chat_id": "123456789", "chat_type": "contact"}
            ).get_json()
            == []
        )
        own = client.get(
            "/api/messages", query_string={"chat_id": "123456789@lid", "chat_type": "contact"}
        ).get_json()
        assert [m["msg_id"] for m in own] == [1]


def test_native_label_can_follow_a_unique_lid_mapping_but_not_a_conflicting_link(tmp_path):
    path = tmp_path / "msgstore.db"
    index = tmp_path / ".wa_media_archiver.db"
    (tmp_path / ".wab-import").mkdir()
    (tmp_path / ".wab-import/state.json").write_text("{}")
    with closing(make_android_db(path)) as db, closing(make_archive_db(index)) as arc:
        seed_android_db(db, arc)
        arc.execute("DELETE FROM contacts")
        db.executescript("""
            UPDATE jid SET raw_string='123456789@s.whatsapp.net';
            INSERT INTO jid VALUES (2,'777777777','777777777@lid'),
                 (3,'888888888','888888888@lid'),(4,'12025550126','12025550126@s.whatsapp.net');
            INSERT INTO jid_map(lid_row_id,jid_row_id) VALUES (2,1),(3,1),(3,4);
            CREATE TABLE lid_display_name(lid_row_id INTEGER PRIMARY KEY, display_name,username);
            INSERT INTO lid_display_name VALUES (2,'A verified alias',NULL),(3,'+12•••526',NULL);
        """)
        db.commit()
        arc.commit()
    with create_app(tmp_path).app_context():
        from wab_viewer.context import get_viewer_context

        rows = (
            get_viewer_context()
            .get_wa()
            .execute(
                "SELECT jid_row_id,phone,display_name FROM _managed_contacts ORDER BY jid_row_id"
            )
        )
        assert [tuple(r) for r in rows] == [
            (1, "123456789", "A verified alias"),
            (2, "123456789", "A verified alias"),
            (3, None, "Unknown Contact"),
            (4, "12025550126", "+12025550126"),
        ]


def test_refresh_while_a_request_is_reading_keeps_its_connection(tmp_path):
    (tmp_path / ".wab-import").mkdir()
    (tmp_path / ".wab-import/state.json").write_text("{}")
    database = tmp_path / "msgstore.db"
    index = tmp_path / ".wa_media_archiver.db"
    with closing(make_android_db(database)) as db, closing(make_archive_db(index)) as archive:
        seed_android_db(db, archive)
        db.execute("UPDATE jid SET raw_string='123456789@s.whatsapp.net'")
        db.commit()
        archive.execute(
            "CREATE TABLE offline_contact_state (id INTEGER PRIMARY KEY,revision INTEGER)"
        )
        archive.execute("INSERT INTO offline_contact_state VALUES(1,1)")
        archive.commit()
    app = create_app(tmp_path)
    ctx = app.extensions["viewer"]
    with app.test_request_context():
        reading = ctx.get_wa()
        with closing(sqlite3.connect(index)) as writer:
            writer.execute("UPDATE contacts SET display_name='Changed'")
            writer.execute("UPDATE offline_contact_state SET revision=2")
            writer.commit()
        assert ctx.get_wa() is reading
        assert (
            reading.execute("SELECT display_name FROM _managed_contacts").fetchone()[0] == "Alice"
        )
    with app.test_request_context():
        assert (
            ctx.get_wa().execute("SELECT display_name FROM _managed_contacts").fetchone()[0]
            == "Changed"
        )
