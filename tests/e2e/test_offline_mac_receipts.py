"""Historical Mac repairs coexist with earlier and later Android filename assignments."""

import json
import sqlite3
from contextlib import closing

import pytest
from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, SECOND, _database
from tests.e2e.viewer_client import archive_client
from wab_archiver.offline_mac_media import recover_media

BASE = "databases/whatsapp/msgstore.db"
MAC = "WhatsApp Documents/from-mac/shared.jpg"
ANDROID = "WhatsApp Documents/from-android/shared.jpg"


def _native(ids):
    messages = [
        (i, f"photo-{i}", 1700000000000 + i, "shared.jpg", FIRST if i == 1 else SECOND) for i in ids
    ]
    with closing(sqlite3.connect(":memory:")) as db, db:
        db.deserialize(_database(10, "Group", messages))
        for i in ids:
            db.execute(
                "UPDATE message_media SET file_path=? WHERE message_row_id=?",
                ("Media/" + (MAC if i == 1 else ANDROID), i),
            )
        db.commit()
        return db.serialize()


def _run(root, snapshot, *options):
    assert _import(root, snapshot, "--base", BASE, "--account", PRIMARY_PHONE, *options) == 0
    account = root / "wab" / PRIMARY_PHONE
    state = json.loads((account / ".wab-import/state.json").read_bytes())
    return root / "sources/phone-a/logs" / state["history"][-1]["receipt"]


def _photos(target):
    with archive_client(target) as viewer:
        (group,) = viewer.get("/api/chats").get_json()
        messages = viewer.get(
            "/api/messages", query_string={"chat_type": "group", "chat_id": group["id"]}
        ).get_json()
        paths = {m["stanza_id"]: m["archive_path"] for m in messages}
        assert viewer.get("/media/" + paths["photo-1"]).data == FIRST
        assert viewer.get("/media/" + paths["photo-2"]).data == SECOND
        return paths


@pytest.mark.parametrize("retained", [False, True])
def test_replay_activates_a_late_mac_repair_only_at_the_receipt_that_used_it(tmp_path, retained):
    root = tmp_path / "collection"
    root.mkdir()
    device = FakeDevice(
        {f"{STD}/msgstore.db": (_native([1]), T0), f"{MSTD}/{ANDROID}": (SECOND, T0)}
    )
    assert _capture(root, device) == 0
    (first,) = _snapshots(root)
    _run(root, first)
    device.files[f"{STD}/msgstore.db"] = (_native([2] if retained else [1, 2]), T0)
    assert _capture(root, device) == 0
    (later,) = set(_snapshots(root)) - {first}
    run = _run(root, later, "--confirm-next")
    mac = tmp_path / "mac"
    mac.mkdir()
    (mac / "opaque").write_bytes(FIRST)
    assert (
        recover_media(root, "phone-a", PRIMARY_PHONE, run / "missing_media_report.csv", [mac])[
            "matched"
        ]
        == 1
    )
    _run(root, later)
    assert _replay(root, tmp_path / "rebuilt") == 0
    paths = _photos(root / "wab" / PRIMARY_PHONE)
    assert paths == _photos(tmp_path / "rebuilt")
    assert paths["photo-1"].endswith("_1.jpg") and not paths["photo-2"].endswith("_1.jpg")


def test_replay_reserves_mac_destination_when_android_appeared_on_later_exact_repeat(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    device = FakeDevice({f"{STD}/msgstore.db": (_native([1, 2]), T0)})
    assert _capture(root, device) == 0
    (first,) = _snapshots(root)
    run = _run(root, first)
    mac = tmp_path / "mac"
    mac.mkdir()
    (mac / "opaque").write_bytes(FIRST)
    assert (
        recover_media(root, "phone-a", PRIMARY_PHONE, run / "missing_media_report.csv", [mac])[
            "matched"
        ]
        == 1
    )
    _run(root, first)
    device.files[f"{MSTD}/{ANDROID}"] = (SECOND, T0)
    assert _capture(root, device) == 0
    final = _run(root, first)
    assert _replay(root, tmp_path / "rebuilt") == 0
    paths = _photos(root / "wab" / PRIMARY_PHONE)
    assert paths == _photos(tmp_path / "rebuilt")
    assert paths["photo-2"].endswith("_1.jpg") and not paths["photo-1"].endswith("_1.jpg")

    receipt = final / "receipt.json"
    record = json.loads(receipt.read_bytes())
    (binding,) = record["summary"]["mac_attachment_paths"].values()
    binding["archive_path"] = "Groups/unrelated/2023/switched.jpg"
    receipt.write_text(json.dumps(record))
    assert _replay(root, tmp_path / "foreign") == 1 and not (tmp_path / "foreign").exists()
