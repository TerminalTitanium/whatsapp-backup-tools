"""Unversioned T08 and strict T09 contact paths can coexist in one offline recovery chain."""

import json

from tests.archiver.test_capture import STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MBIZ, MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, RELATIVE, SECOND, _database


def test_replay_retains_legacy_sender_filename_and_strict_names_on_next_input(
    tmp_path, monkeypatch
):
    device = FakeDevice({f"{MSTD}/{RELATIVE}": (FIRST, T0), f"{MBIZ}/{RELATIVE}": (SECOND, T0)})
    device.contacts = (
        0,
        "Row: 0 display_name=Historical label, data1=10000000001@lid, "
        "data4=NULL, mimetype=vnd.android.cursor.item/vnd.com.whatsapp.profile\n",
    )
    args = (
        "--base",
        "databases/whatsapp/msgstore.db",
        "--account",
        PRIMARY_PHONE,
        "--media-root",
        "whatsapp",
        "--media-root",
        "whatsapp-business",
    )
    first_message = (20, "first", 1700000000000, "photo.jpg", FIRST)
    device.files[f"{STD}/msgstore.db"] = (_database(10, "Group", [first_message]), T0)
    assert _capture(tmp_path, device) == 0
    (first,) = _snapshots(tmp_path)
    with monkeypatch.context() as legacy:
        legacy.setattr("wab_archiver.offline_import.CURRENT_CONTACT_PATH_FORMAT", 1)
        assert _import(tmp_path, first, *args) == 0

    target = tmp_path / "wab" / PRIMARY_PHONE
    state_path = target / ".wab-import/state.json"
    state = json.loads(state_path.read_bytes())
    history = state["history"][0]
    receipt_path = tmp_path / "sources/phone-a/logs" / history["receipt"] / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    del receipt["selection"]["contact_path_format"]
    del history["contact_path_format"]
    receipt_path.write_text(json.dumps(receipt))
    state_path.write_text(json.dumps(state))
    (historical,) = target.rglob("*.jpg")
    assert "Historical label" in historical.name
    assert _replay(tmp_path, tmp_path / "legacy-replay") == 0
    assert (tmp_path / "legacy-replay" / historical.relative_to(target)).read_bytes() == FIRST

    assert _import(tmp_path, first, *args) == 0
    device.files[f"{STD}/msgstore.db"] = (
        _database(10, "Group", [first_message, (21, "next", 1700000000100, "new.jpg", SECOND)]),
        T0,
    )
    assert _capture(tmp_path, device) == 0
    (second,) = set(_snapshots(tmp_path)) - {first}
    assert _import(tmp_path, second, *args, "--confirm-next") == 0
    history = json.loads(state_path.read_bytes())["history"]
    assert [h["contact_path_format"] for h in history] == [1, 2]
    physical = {p.relative_to(target): p.read_bytes() for p in target.rglob("*.jpg")}
    assert len(physical) == 2
    (strict_file,) = [p for p, data in physical.items() if data == SECOND]
    assert "Historical label" not in strict_file.name
    rebuilt = tmp_path / "mixed-replay"
    assert _replay(tmp_path, rebuilt) == 0
    assert {p.relative_to(rebuilt): p.read_bytes() for p in rebuilt.rglob("*.jpg")} == physical

    newest = tmp_path / "sources/phone-a/logs" / history[-1]["receipt"] / "receipt.json"
    record = json.loads(newest.read_bytes())
    record["selection"]["contact_path_format"] = 999
    newest.write_text(json.dumps(record))
    assert _replay(tmp_path, tmp_path / "unsupported") == 1
    assert not (tmp_path / "unsupported").exists()
