"""Contacts-only publications share the same freshness rules as managed import and replay."""

import json
import sqlite3
from contextlib import closing

import pytest
from wab_archiver import archive_db, offline_contacts


def _observe(monkeypatch, revision, names):
    monkeypatch.setattr(
        offline_contacts, "read_contact_evidence", lambda device: (revision, names, set())
    )


def test_names_retain_folder_and_most_recent_meaningful_observation(tmp_path, monkeypatch):
    primary = "10000000001"
    other = "10000000002"
    with closing(archive_db.open_archive_db(tmp_path)) as db:
        archive_db.save_contacts_to_db(db, {primary: ("Original folder", "Initial name")})
        db.commit()
        _observe(monkeypatch, 0, {primary: ("Unordered name", 0)})
        assert offline_contacts.update_display_names(db, tmp_path) == 0
        _observe(monkeypatch, 20, {primary: ("Latest name", 20)})
        assert offline_contacts.update_display_names(db, tmp_path) == 1
        assert offline_contacts.update_display_names(db, tmp_path) == 0
        _observe(monkeypatch, 30, {primary: ("Old name", 10), other: ("Other name", 30)})
        assert offline_contacts.update_display_names(db, tmp_path) == 1
        _observe(monkeypatch, 40, {})
        assert offline_contacts.update_display_names(db, tmp_path) == 0
        _observe(monkeypatch, 40, {primary: ("Latest name", 40)})
        assert offline_contacts.update_display_names(db, tmp_path) == 0
        _observe(monkeypatch, 40, {primary: ("Conflicting observation", 40)})
        assert offline_contacts.update_display_names(db, tmp_path) == 0
        assert archive_db.load_contacts_from_db(db) == {
            primary: ("Original folder", "Latest name"),
            other: ("", "Other name"),
        }
        assert db.execute("SELECT observed_ns, revision FROM offline_contact_state").fetchone() == (
            40,
            3,
        )


def test_refresh_rolls_back_names_and_provenance_together(tmp_path, monkeypatch):
    with closing(archive_db.open_archive_db(tmp_path)) as db:
        _observe(monkeypatch, 10, {"123": ("Initial", 10)})
        assert offline_contacts.update_display_names(db, tmp_path) == 1
        db.execute("""CREATE TRIGGER stop_update BEFORE UPDATE ON offline_contact_state
                      BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
        db.execute("""CREATE TRIGGER stop_insert BEFORE INSERT ON offline_contact_state
                      BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
        _observe(monkeypatch, 20, {"123": ("Updated", 20), "456": ("Additional", 20)})
        with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
            offline_contacts.update_display_names(db, tmp_path)
        assert archive_db.load_contacts_from_db(db) == {"123": ("", "Initial")}
        assert db.execute(
            "SELECT number, observed_ns FROM offline_contact_observations"
        ).fetchall() == [("123", 10)]
        assert db.execute("SELECT observed_ns, revision FROM offline_contact_state").fetchone() == (
            10,
            1,
        )


def test_refresh_validates_archive_before_reading_contacts(tmp_path, monkeypatch):
    target = tmp_path / "wab/+10000000001"
    metadata = target / ".wab-import"
    metadata.mkdir(parents=True)
    device = "phone-a"
    (tmp_path / "sources" / device).mkdir(parents=True)
    (target / "Whatsapp Databases").mkdir()
    (target / "Whatsapp Databases/msgstore.db").touch()
    state = dict(
        format=1,
        device=device,
        account=target.name,
        history=[{"base": {"device": device, "sha256": "1"}, "receipt": "example"}],
        pending=None,
    )
    path = metadata / "state.json"
    path.write_text(json.dumps(state))
    with closing(archive_db.open_archive_db(target)) as db:
        archive_db.save_contacts_to_db(db, {"123": ("Preserved folder", "Old name")})
        db.commit()
    with monkeypatch.context() as reject:
        reject.setattr(
            offline_contacts,
            "read_contact_evidence",
            lambda _: pytest.fail("unexpected source read"),
        )
        assert offline_contacts.run_refresh_contacts(tmp_path, "phone-b", target.name) == 1
        assert offline_contacts.run_refresh_contacts(tmp_path, device, "nonexistent") == 1
        assert not (target.parent / "nonexistent").exists()
        path.write_text(json.dumps({**state, "pending": {"phase": "writing"}}))
        assert offline_contacts.run_refresh_contacts(tmp_path, device, target.name) == 1
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    _observe(monkeypatch, 20, {"123": ("New name", 20)})
    assert offline_contacts.run_refresh_contacts(tmp_path, device, target.name) == 0
    assert path.read_bytes() == before
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as db:
        assert archive_db.load_contacts_from_db(db) == {"123": ("Preserved folder", "New name")}


@pytest.mark.parametrize("capture_first", [False, True])
def test_corrects_only_the_unconfirmed_legacy_lid_name(tmp_path, capture_first):
    from tests.archiver.test_capture import _wa_row
    from wab_archiver.contact_store import merge_cumulative_contacts

    device = tmp_path / "device"
    path = device / "contacts/wa_contacts"
    path.parent.mkdir(parents=True)
    numbers = ["12025550101", "12025550102", "12025550103", "12025550104", "12025550105"]
    false, real, unrelated, confirmed, missing = numbers
    lid_text = "".join(
        _wa_row(i, "Relay", n).replace("@s.whatsapp.net", "@lid")
        for i, n in enumerate(numbers[:-1])
    )
    path.write_text(lid_text + _wa_row(5, "Phone owner", real))
    index_root = tmp_path / "archive"
    index_root.mkdir()
    with closing(archive_db.open_archive_db(index_root)) as db:
        archive_db.save_contacts_to_db(
            db,
            {
                false: ("First", "Relay"),
                real: ("Second", "Relay"),
                unrelated: ("Third", "Previous owner"),
                confirmed: ("Fourth", "Relay"),
                missing: ("Fifth", "Relay"),
            },
        )
        db.commit()
        # A first, undated but valid phone observation also proves PN ownership.
        previous = path.read_bytes()
        path.write_text(_wa_row(0, "Relay", confirmed))
        assert offline_contacts.update_display_names(db, device) == 0
        path.write_bytes(previous)
        if capture_first:
            merge_cumulative_contacts(path, _wa_row(0, "Another", "12025550109"))
        assert offline_contacts.update_display_names(db, device) == (3 if capture_first else 2)
        assert offline_contacts.update_display_names(db, device) == 0
        names = archive_db.load_contacts_from_db(db)
        assert [names[n] for n in numbers] == [
            ("First", ""),
            ("Second", "Phone owner"),
            ("Third", "Previous owner"),
            ("Fourth", "Relay"),
            ("Fifth", "Relay"),
        ]


def test_explicit_native_link_can_confirm_same_digit_legacy_provider_name(tmp_path):
    from tests.archiver.test_capture import _wa_row
    from tests.conftest import make_android_db

    number = "12025550101"
    book = tmp_path / "contacts/wa_contacts"
    book.parent.mkdir()
    book.write_text(_wa_row(0, "Confirmed", number).replace("@s.whatsapp.net", "@lid"))
    native = tmp_path / "native.db"
    with closing(make_android_db(native)) as db:
        db.execute("ALTER TABLE jid ADD COLUMN server TEXT")
        db.executemany(
            "INSERT INTO jid(_id,user,server,raw_string) VALUES (?,?,?,?)",
            [
                (1, number, "lid", number + "@lid"),
                (2, number, "s.whatsapp.net", number + "@s.whatsapp.net"),
            ],
        )
        db.execute("INSERT INTO jid_map VALUES (1,2)")
        db.commit()
    with closing(archive_db.open_archive_db(tmp_path)) as index:
        assert offline_contacts.update_display_names(index, tmp_path, native) == 1
        assert offline_contacts.update_display_names(index, tmp_path, native) == 0
        assert archive_db.load_contacts_from_db(index)[number][1] == "Confirmed"


@pytest.mark.parametrize("migrate_first", [False, True])
def test_legacy_national_spelling_names_only_the_verified_number(tmp_path, migrate_first):
    from tests.archiver.test_capture import _phone_row
    from wab_archiver.contact_store import merge_cumulative_contacts

    national, canonical = "2025550126", "12025550126"
    contacts = tmp_path / "contacts/wa_contacts"
    contacts.parent.mkdir()
    provider = _phone_row(0, "US contact", "+" + canonical).replace(
        "data1=+" + canonical, "data1=(202) 555-0126"
    )
    contacts.write_text(provider)
    if migrate_first:
        merge_cumulative_contacts(contacts, provider)
    with closing(archive_db.open_archive_db(tmp_path)) as db:
        archive_db.save_contacts_to_db(
            db, {national: ("National", "US contact"), canonical: ("USA", "US contact")}
        )
        db.commit()
        assert offline_contacts.update_display_names(db, tmp_path) == 1
        assert offline_contacts.update_display_names(db, tmp_path) == 0
        assert archive_db.load_contacts_from_db(db) == {
            national: ("National", ""),
            canonical: ("USA", "US contact"),
        }
