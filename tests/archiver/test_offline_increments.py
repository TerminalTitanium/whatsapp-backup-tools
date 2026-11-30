"""Verified, explicitly selected increments from synthetic captured snapshots."""

import io
import json
import sqlite3
import zipfile
from contextlib import closing

import pytest
from tests.archiver.conftest import _create_synthetic_crypt15
from tests.archiver.test_capture import BIZ, STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_offline_database import _encrypted
from tests.e2e.test_increment_multi_cycle import _create_ground_truth_base_db
from tests.fixtures.protobuf_factory import build_history_sync_frame, build_text_wmi, encode_varint
from wab_archiver.offline_increments import prepare_package
from wab_archiver.offline_selection import prepare_base

PHONE = "+12025550124"
OTHER_PHONE = "+12025550125"


def _zip(**members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in members.items():
            package.writestr(name, data if isinstance(data, bytes) else json.dumps(data))
    return stream.getvalue()


def _messages(text):
    frame = build_text_wmi("5550101@s.whatsapp.net", text, text, 0, 1729000999)
    return encode_varint(len(frame)) + frame


def _delta(text):
    return _zip(**{"header.json": {"format": "protobuf"}, "messages.bin": _messages(text)})


@pytest.fixture
def snapshot(tmp_path, request):
    base = tmp_path / "seed.db"
    _create_ground_truth_base_db(str(base))
    with closing(sqlite3.connect(base)) as db:
        db.execute("ALTER TABLE message_media ADD COLUMN message_url TEXT")
        db.commit()
    keys = []
    for i in (8, 9):
        key = tmp_path / f"synthetic-key-{i}"
        key.write_text(f"{i:02x}" * 32)
        keys.append(key)
    base_bytes = base.read_bytes()
    db = _create_synthetic_crypt15(base_bytes, keys[0].read_text())
    deltas = getattr(request, "param", (_delta("delta-one"), _delta("delta-two")))
    first = _create_synthetic_crypt15(deltas[0], keys[0].read_text())
    second = _create_synthetic_crypt15(deltas[1], keys[1].read_text())
    captured = {
        f"{STD}/msgstore.db.crypt15": db,
        f"{BIZ}/msgstore.db": base_bytes,
        f"{STD}/msgstore-increment-1-2026-11-28.db.crypt15": first,
        f"{STD}/msgstore-increment-2-2026-11-29.db.crypt15": second,
        f"{STD}/msgstore-increment-3.zip": _delta("delta-three"),
        f"{BIZ}/msgstore-increment-1.zip": _delta("other-account-one"),
    }
    root = tmp_path / "sources-root"
    root.mkdir()
    assert (
        _capture(root, FakeDevice({name: (data, "1700000000") for name, data in captured.items()}))
        == 0
    )
    (directory,) = _snapshots(root)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    entries = {entry["original_path"]: entry["local_path"] for entry in manifest["databases"]}
    return (
        (root, "phone-a", directory.name),
        directory,
        [entries[p] for p in captured],
        keys,
        captured,
    )


def _delta_text(prepared):
    with closing(sqlite3.connect(prepared.database)) as db:
        return [
            row[0]
            for row in db.execute(
                "SELECT text_data FROM message WHERE key_id LIKE 'delta-%' ORDER BY _id"
            )
        ]


def test_per_file_authentication_order_exact_repeat_and_historical_preparation(snapshot):
    args, directory, (base, business, one, two, three, other), keys, original = snapshot
    with prepare_base(
        *args,
        base,
        account=PHONE,
        key_file=keys[0],
        increments=[two, one],
        increment_keys={two: keys[1]},
    ) as prepared:
        assert _delta_text(prepared) == ["delta-one", "delta-two"]
        assert prepared.increments == (one, two)
        record = prepared.selection
        assert [r["local_path"] for r in record["selected_increments"]] == [two, one]
        assert record["applied_order"] == [one, two]
        refs = [r["key_ref"] for r in record["selected_increments"]]
        assert len(set([record["key_ref"], *refs])) == 3
        assert [(directory / ref).read_bytes() for ref in refs] == [
            keys[1].read_bytes(),
            keys[0].read_bytes(),
        ]
    before = (directory / "manifest.json").read_bytes()
    with prepare_base(*args, base) as repeat:
        assert _delta_text(repeat) == ["delta-one", "delta-two"]
    with prepare_base(*args, base, increments=[one], remember=False) as prefix:
        assert _delta_text(prefix) == ["delta-one"]
    with prepare_base(*args, base, increments=[], remember=False) as historical:
        assert _delta_text(historical) == []
    assert (directory / "manifest.json").read_bytes() == before
    with prepare_base(*args, base, increments=[one, two, three]) as full:
        assert _delta_text(full) == ["delta-one", "delta-two", "delta-three"]
    with prepare_base(*args, business, account=OTHER_PHONE, increments=[other]) as other_selection:
        assert other_selection.increments == (other,)
    for entry in json.loads(before)["databases"]:
        assert (directory / entry["local_path"]).read_bytes() == original[entry["original_path"]]


def test_rejected_selection_preserves_previous_manifest_and_keys(snapshot):
    args, directory, (base, business, one, two, three, other), keys, _ = snapshot
    with prepare_base(*args, base, account=PHONE, key_file=keys[0], increments=[one]):
        pass
    with prepare_base(*args, base, increments=[]):
        pass
    before = (directory / "manifest.json").read_bytes()
    refs = {p: p.read_bytes() for p in directory.glob("keys/*/key.txt")}
    for chosen, options in [
        (base, dict(increments=[two])),
        (base, dict(increments=[one, three])),
        (base, dict(increments=[one, one])),
        (base, dict(increments=[one, other])),
        (base, dict(increments=[one, two], increment_keys={two: keys[0]})),
        (base, dict(increments=[], increment_keys={one: keys[0]})),
        (business, dict(account=OTHER_PHONE, increments=[one])),
    ]:
        with pytest.raises(ValueError), prepare_base(*args, chosen, **options):
            pytest.fail("Unexpected prepared selection")
        assert (directory / "manifest.json").read_bytes() == before
        assert {p: p.read_bytes() for p in directory.glob("keys/*/key.txt")} == refs
    raw = (directory / one).read_bytes()
    (directory / one).write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with pytest.raises(ValueError, match="SHA-256"), prepare_base(*args, base, increments=[one]):
        pass


@pytest.mark.parametrize(
    "members",
    [
        {"header.json": {}, "messages.bin": b"\x15x"},
        {"header.json": {"sequences": "absent.json"}, "messages.bin": b""},
        {"header.json": {}, "sequences.json": {"sequences": [{"name": "message"}]}},
        {"unknown.json": []},
        {"header.json": {}, "something.bin": b""},
        {"header.json": {}, "chat_deleted_1.json": [None]},
        {
            "header.json": {
                "deleted_message_ids_files": [],
                "deleted_messages": {"deleted_message_ids_files": ["missing.json"]},
            },
            "messages.bin": b"",
        },
        {"header.json": {}, "chat_modified_1.json": [{}]},
        {
            "header.json": {},
            "messages.bin": build_history_sync_frame(
                "5550101@s.whatsapp.net",
                [build_text_wmi("5550101@s.whatsapp.net", "ok", "ok", 0, 1729000999), b"\x08"],
            ),
        },
    ],
)
def test_invalid_package_does_not_reach_merger(tmp_path, members):
    path = tmp_path / "msgstore-increment-1.zip"
    path.write_bytes(_zip(**members))
    with pytest.raises(ValueError):
        prepare_package(path, tmp_path / "checked.zip", None)


def test_crypt_extension_requires_authenticated_contents(tmp_path):
    raw = _delta("insert")
    key = tmp_path / "key.txt"
    key.write_text("1e" * 32)
    path = tmp_path / "msgstore-increment-1.db.crypt15"
    for payload in (raw, _create_synthetic_crypt15(raw, key.read_text())[:-2]):
        path.write_bytes(payload)
        with pytest.raises(ValueError):
            prepare_package(path, tmp_path / "checked.zip", key)


@pytest.mark.parametrize("version,compress", [(14, True), (15, False)])
def test_native_encrypted_increment_keys(tmp_path, version, compress):
    key = tmp_path / "key.txt"
    source = tmp_path / f"package.crypt{version}"
    raw = _delta("authenticated ZIP")
    source.write_bytes(_encrypted(raw, key, version, compress=compress))
    destination = tmp_path / "checked.zip"
    prepare_package(source, destination, key)
    assert destination.read_bytes() == raw


def _dated(when):
    return _zip(**{"header.json": {"creation_date": when}, "messages.bin": b""})


@pytest.mark.parametrize("snapshot", [(_dated(1729001000), _dated(1729000000000))], indirect=True)
def test_contradictory_package_dates_fail_before_confirmation(snapshot):
    args, directory, (base, _, one, two, *_), keys, _ = snapshot
    with (
        pytest.raises(ValueError, match="creation dates"),
        prepare_base(
            *args,
            base,
            account=PHONE,
            key_file=keys[0],
            increments=[one, two],
            increment_keys={two: keys[1]},
        ),
    ):
        pass
    assert not (directory / "keys").exists()
    assert "base_confirmations" not in json.loads((directory / "manifest.json").read_bytes())


@pytest.mark.parametrize(
    "snapshot",
    [
        (
            _delta("before-deletion"),
            _zip(
                **{"header.json": {"creation_date": 1729002000000}, "deletedMessages_2.json": [10]}
            ),
        )
    ],
    indirect=True,
)
def test_increment_deletion_preservation_is_disposable(snapshot):
    args, directory, (base, _, one, two, *_), keys, _ = snapshot
    with prepare_base(
        *args,
        base,
        account=PHONE,
        key_file=keys[0],
        increments=[one, two],
        increment_keys={two: keys[1]},
    ) as prepared:
        saved = prepared.preservation
        assert saved.is_file()
        with closing(sqlite3.connect(saved)) as db:
            assert db.execute("SELECT stanza_id FROM preserved_messages").fetchall() == [
                ("BASE_010",)
            ]
        with closing(sqlite3.connect(prepared.database)) as db:
            assert (
                db.execute("SELECT _id FROM message WHERE key_id = 'BASE_010'").fetchone() is None
            )
    assert not saved.exists()
    assert not (args[0] / "wab").exists()
