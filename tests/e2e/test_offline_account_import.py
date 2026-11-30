"""Exercise account import from a captured device through the CLI and Viewer."""

import io
import json
import sqlite3
import sys
from contextlib import closing
from unittest.mock import patch

import pytest
from tests.archiver.conftest import _create_synthetic_crypt15, _requires_wa_crypt_tools
from tests.archiver.test_capture import BIZ, STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import IMG, MBIZ, MSTD, T0
from tests.conftest import make_android_db
from wab_archiver.main import main
from wab_viewer.main import create_app

PRIMARY_PHONE = "+12025550126"
SECOND_PHONE = "+12025550132"


def _base(chat_number, texts, attachment=None):
    with closing(make_android_db(":memory:")) as db:
        db.execute("INSERT INTO jid (_id, user) VALUES (1, ?)", (chat_number,))
        db.execute(
            "INSERT INTO chat (_id, jid_row_id, sort_timestamp, display_message_row_id)"
            " VALUES (10, 1, 1700000000000, ?)",
            (max(texts),),
        )
        for message_id, text in texts.items():
            db.execute(
                "INSERT INTO message (_id, chat_row_id, from_me, sender_jid_row_id, "
                "timestamp, text_data, key_id) VALUES (?, 10, 0, 1, ?, ?, ?)",
                (message_id, 1700000000000 + message_id, text, f"synthetic-{message_id}"),
            )
        if attachment:
            db.execute(
                "INSERT INTO message_media (_id, message_row_id, chat_row_id, file_path, mime_type)"
                " VALUES (1, 1, 10, ?, 'image/jpeg')",
                (attachment,),
            )
        db.commit()
        return db.serialize()


def _import(root, snapshot, *options):
    argv = [
        "wab-archiver",
        "import",
        "--root",
        str(root),
        "--device",
        "phone-a",
        "--snapshot",
        snapshot.name,
        *options,
    ]
    with (
        patch.object(sys, "argv", argv),
        patch("wab_archiver.adb_extractor._run_adb", side_effect=AssertionError("unexpected ADB")),
        pytest.raises(SystemExit) as result,
    ):
        main()
    return result.value.code


def _archived_media(target):
    with closing(sqlite3.connect(target / ".wa_media_archiver.db")) as index:
        return [target / row[0] for row in index.execute("SELECT archive_path FROM archive_copies")]


class _Terminal(io.StringIO):
    def isatty(self):
        return True


def test_cli_asks_who_owns_each_base_and_remembers_the_answer(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    inputs = {
        f"{STD}/msgstore.db": (_base("15550001001", {1: "Earlier", 2: "First preview"}), T0),
        f"{BIZ}/msgstore.db": (_base("15550001002", {1: "Second preview"}), T0),
    }
    assert _capture(root, FakeDevice(inputs)) == 0
    (snap,) = _snapshots(root)
    manifest = snap / "manifest.json"
    original = manifest.read_bytes()
    first = "databases/whatsapp/msgstore.db"
    second = "databases/whatsapp-business/msgstore.db"

    assert _import(root, snap, "--base", first, "--account", "arbitrary-label") == 1
    assert _import(root, snap, "--base", first) == 1
    assert manifest.read_bytes() == original and not (root / "wab").exists()

    def enter(base, answer):
        console = _Terminal()
        with patch.object(sys, "stdin", _Terminal(answer)), patch.object(sys, "stderr", console):
            status = _import(root, snap, "--base", base)
        return status, console.getvalue()

    success, first_prompt = enter(first, "+1 (202) 555-0126\n")
    assert success == 0 and "First preview" in first_prompt
    assert "Earlier" not in first_prompt
    success, second_prompt = enter(second, SECOND_PHONE + "\n")
    assert success == 0 and "Second preview" in second_prompt and PRIMARY_PHONE in second_prompt
    confirmed = json.loads(manifest.read_bytes())["base_confirmations"]
    assert {path: row["account"] for path, row in confirmed.items()} == {
        first: PRIMARY_PHONE,
        second: SECOND_PHONE,
    }
    assert sorted(p.name for p in (root / "wab").iterdir()) == [PRIMARY_PHONE, SECOND_PHONE]
    assert _import(root, snap, "--base", first) == 0
    assert _import(root, snap, "--base", first, "--account", SECOND_PHONE) == 1
    for artifact in (root / "sources/phone-a/logs").glob("import-*/*"):
        data = artifact.read_bytes()
        assert b"First preview" not in data and b"Second preview" not in data


def test_two_accounts_open_in_viewer_and_repeat_keeps_attachment(tmp_path, monkeypatch, capsys):
    path = "Media/" + IMG
    inputs = {
        f"{STD}/msgstore.db": (_base("15550001001", {1: "Home"}, path), T0),
        f"{BIZ}/msgstore.db": (_base("15550001002", {1: "Work"}, path), T0),
        f"{STD}/msgstore-increment-1.db.crypt15": (b"unused increment", T0),
        f"{MSTD}/{IMG}": (b"synthetic home photo", T0),
        f"{MBIZ}/{IMG}": (b"synthetic work photo", T0),
    }
    root = tmp_path / "collection"
    root.mkdir()
    assert _capture(root, FakeDevice(inputs)) == 0
    (snapshot,) = _snapshots(root)
    manifest = snapshot / "manifest.json"
    initial = manifest.read_bytes()
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text("not a valid archive config")
    assert _import(root, snapshot) == 0
    listed = capsys.readouterr().out
    standard = "databases/whatsapp/msgstore.db"
    business = "databases/whatsapp-business/msgstore.db"
    assert standard in listed and business in listed
    assert manifest.read_bytes() == initial
    assert not (root / "wab").exists()
    assert _import(root, snapshot, "--base", standard, "--account", PRIMARY_PHONE) != 0
    assert manifest.read_bytes() == initial
    assert (
        _import(root, snapshot, "--base", standard, "--account", PRIMARY_PHONE, "--no-increments")
        == 0
    )
    assert _import(root, snapshot, "--base", business, "--account", SECOND_PHONE) == 0

    (home_copy,) = _archived_media(root / "wab" / PRIMARY_PHONE)
    before = home_copy.stat()
    assert _import(root, snapshot, "--base", standard) == 0
    assert _archived_media(root / "wab" / PRIMARY_PHONE) == [home_copy]
    assert (home_copy.stat().st_ino, home_copy.stat().st_mtime_ns) == (
        before.st_ino,
        before.st_mtime_ns,
    )
    device = root / "sources" / "phone-a"
    for folder, chat_number, media_root in (
        (PRIMARY_PHONE, "15550001001", MSTD),
        (SECOND_PHONE, "15550001002", MBIZ),
    ):
        target = root / "wab" / folder
        (copy,) = _archived_media(target)
        assert copy.read_bytes() == inputs[f"{media_root}/{IMG}"][0]
        app = create_app(target)
        assert app.config["SCHEMA_ALERT"] is None
        with closing(app.extensions["viewer"]), app.test_client() as viewer:
            chats = viewer.get("/api/chats").get_json()
            assert [chat["id"] for chat in chats] == [chat_number]
            response = viewer.get("/media/" + copy.relative_to(target).as_posix())
            assert response.status_code == 200
            assert response.data == copy.read_bytes()
    for entry in json.loads(initial)["databases"]:
        assert (snapshot / entry["local_path"]).read_bytes() == inputs[entry["original_path"]][0]
    with closing(sqlite3.connect(device / "media-inventory.db")) as inventory:
        for root_id, relative, local in inventory.execute(
            "SELECT root,rel_path,local_path FROM media_files"
        ):
            (archive,) = _archived_media(
                root / "wab" / (PRIMARY_PHONE if root_id == "whatsapp" else SECOND_PHONE)
            )
            source = device / local
            assert (
                source.read_bytes()
                == inputs[f"{MSTD if root_id == 'whatsapp' else MBIZ}/{relative}"][0]
            )
            assert not archive.samefile(source)


def test_confirm_next_retains_deleted_history_and_refuses_rewind(tmp_path):
    first = _base("15550001111", {1: "Carry forward", 2: "Previously known"})
    second = _base("15550001111", {1: "Carry forward", 3: "New message"})
    root = tmp_path / "collection"
    root.mkdir()
    source = "databases/whatsapp/msgstore.db"
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db": (first, T0)})) == 0
    (earlier,) = _snapshots(root)
    assert _import(root, earlier, "--base", source, "--account", PRIMARY_PHONE) == 0
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db": (second, T0)})) == 0
    (later,) = [snapshot for snapshot in _snapshots(root) if snapshot != earlier]
    assert _import(root, later, "--base", source, "--account", PRIMARY_PHONE) != 0
    assert _import(root, later, "--base", source, "--account", PRIMARY_PHONE, "--confirm-next") == 0
    assert _import(root, earlier, "--base", source, "--confirm-next") != 0
    dbs = root / "wab" / PRIMARY_PHONE / "Whatsapp Databases"
    with closing(sqlite3.connect(dbs / "msgstore.db")) as current:
        assert current.execute("SELECT text_data FROM message ORDER BY _id").fetchall() == [
            ("Carry forward",),
            ("New message",),
        ]
    with closing(sqlite3.connect(dbs / "preserved_messages.db")) as retained:
        assert retained.execute("SELECT text_body FROM preserved_messages").fetchall() == [
            ("Previously known",)
        ]


def test_missing_attachment_becomes_available_on_same_snapshot_repeat(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    remote = {f"{STD}/msgstore.db": (_base("15550001200", {1: "Photo"}, "Media/" + IMG), T0)}
    assert _capture(root, FakeDevice(remote)) == 0
    (selected,) = _snapshots(root)
    base = "databases/whatsapp/msgstore.db"
    logs = root / "sources" / "phone-a" / "logs"
    assert _import(root, selected, "--base", base, "--account", PRIMARY_PHONE) == 0
    (first_receipt,) = logs.glob("import-*/receipt.json")
    first = json.loads(first_receipt.read_bytes())
    assert first["status"] == "complete" and first["summary"]["missing"] == 1
    assert (first_receipt.parent / "missing_media_report.csv").is_file()
    assert _archived_media(root / "wab" / PRIMARY_PHONE) == []

    remote[f"{MSTD}/{IMG}"] = (b"synthetic recovered image", T0)
    assert _capture(root, FakeDevice(remote)) == 0
    assert _import(root, selected, "--base", base) == 0
    (next_receipt,) = set(logs.glob("import-*/receipt.json")) - {first_receipt}
    repeat = json.loads(next_receipt.read_bytes())
    assert repeat["status"] == "complete" and repeat["summary"]["missing"] == 0
    assert repeat["summary"]["copied_bytes"] == len(b"synthetic recovered image")
    (attachment,) = _archived_media(root / "wab" / PRIMARY_PHONE)
    assert attachment.read_bytes() == b"synthetic recovered image"


@_requires_wa_crypt_tools
def test_encrypted_cli_import_retries_with_a_correct_key_without_recapture(tmp_path):
    key = "6b" * 32
    encrypted = _create_synthetic_crypt15(_base("15550001300", {1: "Key retry"}), key)
    root = tmp_path / "collection"
    root.mkdir()
    assert _capture(root, FakeDevice({f"{STD}/msgstore.db.crypt15": (encrypted, T0)})) == 0
    (snapshot,) = _snapshots(root)
    base = "databases/whatsapp/msgstore.db.crypt15"
    manifest = snapshot / "manifest.json"
    original = manifest.read_bytes()
    key_file = tmp_path / "input-key.txt"
    args = ("--base", base, "--account", SECOND_PHONE, "--key-file", str(key_file))
    key_file.write_text("41" * 32)
    assert _import(root, snapshot, *args) == 1
    assert not (root / "wab").exists() and manifest.read_bytes() == original
    key_file.write_text(key)
    assert _import(root, snapshot, *args) == 0
    key_file.unlink()
    assert _import(root, snapshot, "--base", base) == 0
    with closing(
        sqlite3.connect(root / "wab" / SECOND_PHONE / "Whatsapp Databases/msgstore.db")
    ) as db:
        assert db.execute("SELECT text_data FROM message").fetchall() == [("Key retry",)]
    assert (snapshot / base).read_bytes() == encrypted
    for artifact in (root / "sources/phone-a/logs").glob("import-*/*"):
        assert key.encode() not in artifact.read_bytes()
