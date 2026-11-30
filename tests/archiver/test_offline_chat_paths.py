"""Managed Android folder assignments, including evidence from older account indexes."""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.conftest import make_android_db
from wab_archiver import archive_db, main
from wab_archiver.offline_chat_paths import ChatPaths, chat_jids


def _source(path, chats):
    with closing(make_android_db(path)) as db:
        db.execute("ALTER TABLE jid ADD COLUMN server TEXT")
        for row, user, server, subject in chats:
            db.execute("INSERT INTO jid (_id,user,server) VALUES (?,?,?)", (row, user, server))
            db.execute(
                "INSERT INTO chat (_id,jid_row_id,subject) VALUES (?,?,?)", (row, row, subject)
            )
        db.commit()


def _bind(target, source, index, logger, contacts=None):
    base = SimpleNamespace(sha256=source.name, snapshot="snap")
    routes = ChatPaths(
        SimpleNamespace(database=source, base=base, selection=None), target.parent, target, logger
    )
    people = archive_db.load_contacts_from_db(index)
    groups = archive_db.load_groups_from_db(index)
    routes.bind(index, contacts or {}, {}, people, groups)
    archive_db.save_contacts_to_db(index, people)
    archive_db.save_groups_to_db(index, groups)
    index.commit()
    return routes


def test_native_chat_identity_requires_domain_and_keeps_lid_separate(tmp_path):
    with closing(make_android_db(tmp_path / "source")) as db:
        db.executemany(
            "INSERT INTO jid (_id,user,raw_string) VALUES (?,?,?)",
            [
                (1, "123", "123@lid"),
                (2, "123", "123@s.whatsapp.net"),
                (3, "123", None),
                (4, "456", "567@g.us"),
            ],
        )
        db.executemany(
            "INSERT INTO chat (_id,jid_row_id) VALUES (?,?)", [(1, 1), (2, 2), (3, 3), (4, 4)]
        )
        assert chat_jids(db) == {1: "123@lid", 2: "123@s.whatsapp.net"}


def test_named_folders_survive_renumbering_collisions_and_contact_changes(tmp_path, logger):
    target = tmp_path / "account"
    target.mkdir()
    frozen = tmp_path / "snapshots/snap/contacts"
    frozen.mkdir(parents=True)
    (frozen / "wa_contacts").write_text("12345,Captured Name\n54321,Original Sender\n")
    _source(
        tmp_path / "old",
        [
            (10, "group", "g.us", "Café"),
            (20, "other", "g.us", "Cafe\N{COMBINING ACUTE ACCENT}"),
            (30, "12345", "s.whatsapp.net", None),
            (40, "12345", "lid", None),
        ],
    )
    _source(
        tmp_path / "new",
        [
            (70, "group", "g.us", "New name"),
            (10, "new", "g.us", "Café"),
            (30, "12345", "s.whatsapp.net", None),
            (40, "12345", "lid", None),
        ],
    )
    with closing(archive_db.open_archive_db(target)) as index:
        initial = _bind(target, tmp_path / "old", index, logger)
        assert initial.folder(10, None) == ("Groups", "Café")
        assert initial.folder(20, None)[1].endswith("~2")
        assert initial.folder(30, None) == ("Contacts", "Captured Name (0012345)")
        assert initial.folder(40, None) == ("Contacts", "12345@lid")
        first = main._route_managed(initial, 10, "Café", "54321", 0, "photo.jpg", "2026")
        assert first[1] == "photo_Original Sender.jpg"
        current = _bind(
            target,
            tmp_path / "new",
            index,
            logger,
            {"12345": "Updated Contact", "54321": "Updated Sender"},
        )
        assert current.folder(70, None) == ("Groups", "Café")
        assert current.folder(10, None)[1].endswith("~3")
        assert current.folder(30, None) == initial.folder(30, None)
        assert (
            main._route_managed(current, 70, "New name", "54321", 0, "photo.jpg", "2026") == first
        )
        assert archive_db.load_groups_from_db(index)["70"] == {
            "folder": "Café",
            "subject": "New name",
        }
        assert archive_db.load_contacts_from_db(index)["54321"][1] == "Updated Sender"


def test_migration_links_old_folder_using_previous_database_before_row_id_reuse(tmp_path, logger):
    target = tmp_path / "account"
    (target / "Whatsapp Databases").mkdir(parents=True)
    prior = target / "Whatsapp Databases/msgstore.db"
    _source(prior, [(1, "one", "g.us", "old display")])
    _source(
        tmp_path / "new",
        [(1, "different", "g.us", "Used folder"), (9, "one", "g.us", "new display")],
    )
    path = "Media/WhatsApp Images/a.jpg"
    with closing(sqlite3.connect(prior)) as db:
        db.execute("INSERT INTO message_media (chat_row_id,file_path) VALUES (1,?)", (path,))
        db.commit()
    with closing(archive_db.open_archive_db(target)) as index:
        archive_db.record_file_archived(
            index.cursor(), path, b"1" * 16, "Groups/Used folder/2026/a.jpg", 1, 0, None
        )
        archive_db.save_groups_to_db(
            index, {"1": {"folder": "Used folder", "subject": "old display"}}
        )
        index.commit()
        routes = _bind(target, tmp_path / "new", index, logger)
        assert routes.folder(9, None) == ("Groups", "Used folder")
        assert routes.folder(1, None) == ("Groups", "Used folder~2")


@pytest.mark.parametrize(
    "shared", [False, True], ids=["one-chat-two-folders", "two-chats-one-folder"]
)
def test_ambiguous_historical_chat_folders_require_confirmation(tmp_path, logger, shared):
    target = tmp_path / "account"
    (target / "Whatsapp Databases").mkdir(parents=True)
    prior = target / "Whatsapp Databases/msgstore.db"
    _source(prior, [(1, "first", "g.us", "one"), (2, "second", "g.us", "two")])
    with closing(sqlite3.connect(prior)) as db:
        db.executemany(
            "INSERT INTO message_media (chat_row_id,file_path) VALUES (?,?)",
            [(1, "media-a"), (2 if shared else 1, "media-b")],
        )
        db.commit()
    with closing(archive_db.open_archive_db(target)) as index:
        for path, folder in [("media-a", "first"), ("media-b", "first" if shared else "second")]:
            archive_db.record_file_archived(
                index.cursor(), path, b"1" * 16, f"Groups/{folder}/2026/{path}", 1, 0, None
            )
        index.commit()
        with pytest.raises(ValueError, match="operator confirmation"):
            _bind(target, prior, index, logger)
        assert not index.execute(
            "SELECT 1 FROM sqlite_master WHERE name='offline_chat_folders'"
        ).fetchone()


@pytest.mark.parametrize("history_count", [1, 2])
def test_migrate_previous_assignment_with_no_archived_attachment(tmp_path, logger, history_count):
    target = tmp_path / "account"
    (target / "Whatsapp Databases").mkdir(parents=True)
    prior = target / "Whatsapp Databases/msgstore.db"
    _source(prior, [(5, "old-group", "g.us", "Former title"), (8, "111", "s.whatsapp.net", None)])
    (target / ".wab-import").mkdir()
    (target / ".wab-import/state.json").write_text(
        json.dumps({"history": [{"base": {"sha256": str(i) * 64}} for i in range(history_count)]})
    )
    new = tmp_path / "next"
    _source(
        new,
        [
            (5, "other", "g.us", "Assigned group"),
            (7, "old-group", "g.us", "New title"),
            (10, "111", "s.whatsapp.net", None),
        ],
    )
    with closing(archive_db.open_archive_db(target)) as index:
        archive_db.save_contacts_to_db(index, {"111": ("Assigned contact", "Old name")})
        archive_db.save_groups_to_db(
            index, {"5": {"folder": "Assigned group", "subject": "Former title"}}
        )
        index.commit()
        if history_count > 1:
            with pytest.raises(ValueError, match="operator confirmation"):
                _bind(target, new, index, logger)
            assert not index.execute(
                "SELECT 1 FROM sqlite_master WHERE name='offline_chat_folders'"
            ).fetchone()
        else:
            routes = _bind(target, new, index, logger)
            assert routes.folder(7, None) == ("Groups", "Assigned group")
            assert routes.folder(5, None) == ("Groups", "Assigned group~2")
            assert routes.folder(10, None) == ("Contacts", "Assigned contact")


@pytest.mark.parametrize("clash", ["original-path", "folder", "projected-only-folder"])
def test_legacy_folder_without_owner_is_preserved_across_selections(tmp_path, logger, clash):
    target = tmp_path / "account"
    (target / "Whatsapp Databases").mkdir(parents=True)
    prior = target / "Whatsapp Databases/msgstore.db"
    _source(prior, [(2, "different", "g.us", "Other group")])
    new = tmp_path / "returning"
    subject = "Renamed" if clash == "original-path" else "Existing"
    _source(new, [(7, "returning", "g.us", subject)])
    if clash == "original-path":
        with closing(sqlite3.connect(new)) as db, db:
            db.execute(
                "INSERT INTO message_media (chat_row_id,file_path) VALUES (7,'Media/old.jpg')"
            )
    with closing(archive_db.open_archive_db(target)) as index:
        archive_db.save_groups_to_db(index, {"1": {"folder": "Existing", "subject": "Old"}})
        if clash != "projected-only-folder":
            archive_db.record_file_archived(
                index.cursor(), "Media/old.jpg", b"1" * 16, "Groups/Existing/2023/old.jpg", 2, 0, 0
            )
        index.commit()
        # An unrelated import can finish. Its published database still cannot prove ownership.
        _bind(target, prior, index, logger)
        with pytest.raises(ValueError, match="requires operator confirmation"):
            _bind(target, new, index, logger)
        assert not index.execute(
            "SELECT 1 FROM offline_chat_folders WHERE identity='returning@g.us'"
        ).fetchone()
