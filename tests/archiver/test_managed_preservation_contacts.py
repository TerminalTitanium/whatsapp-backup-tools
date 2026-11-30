"""Incremental deletions and database diffs identify a stanza within its native conversation."""

from contextlib import closing

from tests.conftest import make_android_db
from wab_archiver import archive_db, preservation


def _messages(path, contacts, aliases=()):
    db = make_android_db(path)
    db.execute("ALTER TABLE jid ADD COLUMN server TEXT")
    for mid, digits, domain in contacts:
        db.execute(
            "INSERT INTO jid(_id,user,server,raw_string) VALUES (?,?,?,?)",
            (mid, digits, domain, digits + "@" + domain),
        )
        db.execute("INSERT INTO chat(_id,jid_row_id) VALUES (?,?)", (mid, mid))
        db.execute(
            "INSERT INTO message(_id,chat_row_id,from_me,sender_jid_row_id,timestamp,text_data,message_type,key_id) "
            "VALUES (?,?,0,?,1000,'retained',0,'shared-stanza')",
            (mid, mid, mid),
        )
    db.executemany("INSERT INTO jid_map VALUES (?,?)", aliases)
    db.commit()
    return db


def test_managed_diff_keeps_an_explicit_lid_to_phone_alias(tmp_path, logger):
    old = tmp_path / "old.db"
    current = tmp_path / "current.db"
    pn = "12025550111"
    with closing(
        _messages(old, [(11, pn, "s.whatsapp.net"), (12, "9000002", "lid")], [(12, 11)])
    ) as previous:
        previous.execute("DELETE FROM message WHERE _id=11")
        previous.commit()
    _messages(current, [(23, pn, "s.whatsapp.net")]).close()
    archive_db.open_archive_db(tmp_path).close()
    assert not preservation.diff_and_extract_android(
        str(old), str(current), str(tmp_path / ".wa_media_archiver.db"), logger, managed=True
    )


def test_incremental_deletion_preserves_distinct_native_contacts_and_reuses_legacy_keys(
    tmp_path, logger
):
    user = "12025550111"
    with closing(
        _messages(tmp_path / "live.db", [(11, user, "s.whatsapp.net"), (12, user, "lid")])
    ) as db:
        assert (
            preservation.preserve_incremental_deletions(
                db, [11, 12], str(tmp_path), logger, managed=True
            )
            == 2
        )
        with closing(preservation.open_preservation_db(str(tmp_path))) as retained:
            retained.execute(
                "UPDATE preserved_messages SET chat_id=? WHERE chat_jid=?", (user, user + "@lid")
            )
            retained.commit()
        assert (
            preservation.preserve_incremental_deletions(
                db, [11, 12], str(tmp_path), logger, managed=True
            )
            == 0
        )
        with closing(preservation.open_preservation_db(str(tmp_path))) as retained:
            assert {
                tuple(row)
                for row in retained.execute("SELECT chat_id,chat_jid FROM preserved_messages")
            } == {
                (user, user + "@lid"),
                (user + "@s.whatsapp.net", user + "@s.whatsapp.net"),
            }
