"""A captured pair of same-named account bases can be prepared after disconnect."""

import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest
from tests.archiver.conftest import _create_synthetic_crypt15, _requires_wa_crypt_tools
from tests.archiver.test_capture import BIZ, STD, FakeDevice, _capture, _manifest, _snapshots
from tests.conftest import make_android_db
from wab_archiver.offline_selection import list_bases, prepare_base


def _encrypted_account(account_id: int, key: str) -> bytes:
    with closing(make_android_db(":memory:")) as db:
        db.execute("INSERT INTO chat (_id, subject) VALUES (?, ?)", (account_id, "Synthetic"))
        db.commit()
        return _create_synthetic_crypt15(db.serialize(), key)


@_requires_wa_crypt_tools
def test_two_captured_accounts_and_offline_key_retry(tmp_path):
    first_key = "13" * 32
    second_key = "8e" * 32
    source_name = "msgstore.db.crypt15"
    remote = {
        f"{STD}/{source_name}": (_encrypted_account(17, first_key), "1700000000"),
        f"{BIZ}/{source_name}": (_encrypted_account(32, second_key), "1700000000"),
        f"{STD}/msgstore-increment-1.db.crypt15": (b"unused synthetic increment", "1700000000"),
    }
    root = tmp_path / "archive-root"
    root.mkdir()
    phone = FakeDevice(remote)
    assert _capture(root, phone) == 0
    (snapshot,) = _snapshots(root)
    capture_manifest = _manifest(snapshot)
    first, second = (
        next(r["local_path"] for r in capture_manifest["databases"] if r["original_path"] == path)
        for path in (f"{STD}/{source_name}", f"{BIZ}/{source_name}")
    )
    key_path = tmp_path / "provided-key"
    snapshot_arg = (root, "phone-a", snapshot.name)

    with patch(
        "wab_archiver.adb_extractor._run_adb",
        side_effect=AssertionError("Unexpected ADB request during offline preparation"),
    ):
        assert {base.local_path for base in list_bases(*snapshot_arg)} == {first, second}
        for base, folder, key, expected in (
            (first, "+12025550124", first_key, 17),
            (second, "+12025550125", second_key, 32),
        ):
            key_path.write_text(key)
            with prepare_base(*snapshot_arg, base, account=folder, key_file=key_path) as result:
                with closing(sqlite3.connect(result.database)) as db:
                    assert db.execute("SELECT _id FROM chat").fetchall() == [(expected,)]
                assert not result.increments
            assert not result.database.exists()

        accepted_manifest = (snapshot / "manifest.json").read_bytes()
        with pytest.raises(ValueError), prepare_base(*snapshot_arg, first, key_file=key_path):
            pytest.fail("A key for a different account was accepted")
        assert (snapshot / "manifest.json").read_bytes() == accepted_manifest
        key_path.unlink()
        with prepare_base(*snapshot_arg, first) as previous:
            assert previous.account == "+12025550124"
            with closing(sqlite3.connect(previous.database)) as db:
                assert db.execute("SELECT _id FROM chat").fetchall() == [(17,)]

    assert not (root / "wab").exists()
    final_manifest = _manifest(snapshot)
    for capture_field, value in capture_manifest.items():
        assert final_manifest[capture_field] == value
    for record in capture_manifest["databases"]:
        assert (snapshot / record["local_path"]).read_bytes() == remote[record["original_path"]][0]
