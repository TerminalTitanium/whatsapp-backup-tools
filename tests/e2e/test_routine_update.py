"""Run routine capture, update and historical conflict replay through the public CLI."""

import csv
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.archiver.test_capture import BIZ, STD, FakeDevice, _snapshots
from tests.archiver.test_capture_media import MBIZ, MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, SECOND_PHONE, _import
from tests.e2e.test_offline_increment_replay import _replay
from tests.e2e.test_stable_android_paths import FIRST, RELATIVE, SECOND, _database, _open_photos
from wab_archiver.main import main

BASE = "databases/whatsapp/msgstore.db"
BUSINESS = "databases/whatsapp-business/msgstore.db"


def update(root, device, *flags):
    with (
        patch.object(
            sys,
            "argv",
            ["wab-archiver", "update", "--root", str(root), "--device", "phone-a", *flags],
        ),
        patch("wab_archiver.adb_extractor.subprocess.run", side_effect=device.run),
        patch("wab_archiver.adb_extractor.shutil.which", return_value="/usr/bin/adb"),
        patch("wab_archiver.adb_extractor.time.sleep"),
        pytest.raises(SystemExit) as result,
    ):
        main()
    directory = root / "sources/phone-a/logs" / _snapshots(root)[-1].name
    return result.value.code, json.loads((directory / "update-summary.json").read_bytes())


def test_successive_update_conflicts_replay_and_tampered_report(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    first_row = (20, "kept", 1700000000000, "a.jpg", FIRST)
    dispute = (21, "omitted", 1700000000500, "b.jpg", SECOND)
    device = FakeDevice(
        {
            f"{STD}/msgstore.db": (_database(10, "Primary", [first_row, dispute]), T0),
            f"{BIZ}/msgstore.db": (_database(12, "Other", [first_row]), T0),
            f"{MSTD}/{RELATIVE}": (FIRST, T0),
            f"{MBIZ}/{RELATIVE}": (FIRST, T0),
        }
    )
    flags = ["--base", BASE, "--base", BUSINESS]
    code, report = update(
        root, device, *flags, "--account", BASE, PRIMARY_PHONE, "--account", BUSINESS, SECOND_PHONE
    )
    assert (code, report["status"]) == (0, "complete-with-conflicts")
    assert [item["status"] for item in report["accounts"]] == [
        "complete-with-conflicts",
        "complete",
    ]
    receipt_path = Path(report["accounts"][0]["receipt"])
    snapshot = _snapshots(root)[-1]
    first_receipt = json.loads(receipt_path.read_bytes())
    stored = receipt_path.read_bytes()
    assert first_receipt["summary"]["errors"] == 0
    assert _open_photos(root / "wab" / PRIMARY_PHONE, "Primary", {"kept": FIRST})
    with closing(sqlite3.connect(root / "wab" / PRIMARY_PHONE / ".wa_media_archiver.db")) as db:
        assert db.execute(
            "SELECT archive_path FROM offline_current_attachments WHERE message_row_id=21"
        ).fetchone() == (None,)
    # The original receipt and report remain immutable when a later snapshot advances.
    new_row = (22, "another", 1700000001000, "a.jpg", FIRST)
    device.files[f"{STD}/msgstore.db"] = (
        _database(10, "Primary", [first_row, dispute, new_row]),
        T0,
    )
    code, report = update(root, device, *flags, "--account", BASE, PRIMARY_PHONE, "--confirm-next")
    assert code == 0 and report["capture"]["media_counts"]["copied"] == 0
    assert [item["account"] for item in report["accounts"]] == [PRIMARY_PHONE, SECOND_PHONE]
    target = tmp_path / "rebuilt"
    assert _replay(root, target) == 0
    assert _open_photos(target, "Primary", {"kept": FIRST, "another": FIRST})
    assert receipt_path.read_bytes() == stored
    # An altered historical CSV or a pre-policy incomplete receipt cannot be replayed.
    missing = receipt_path.parent / "missing_media_report.csv"
    original = missing.read_bytes()
    with missing.open(newline="") as stream:
        assert [r["outcome"] for r in csv.DictReader(stream)] == ["conflict"]
    missing.write_bytes(original.replace(b"mismatched", b"changed"))
    assert _replay(root, tmp_path / "bad-report") == 1
    assert not (tmp_path / "bad-report").exists()
    missing.write_bytes(original)
    first_receipt["status"] = "incomplete"
    receipt_path.write_text(json.dumps(first_receipt))
    assert _replay(root, tmp_path / "legacy") == 1
    assert not (tmp_path / "legacy").exists()
    assert (snapshot / BASE).is_file()


def test_account_failure_and_capture_failure_are_visible(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    row = (20, "one", 1700000000000, "a.jpg", FIRST)
    device = FakeDevice(
        {
            f"{STD}/msgstore.db": (_database(10, "Primary", [row]), T0),
            f"{BIZ}/msgstore.db": (b"not a database", T0),
        }
    )
    code, report = update(
        root,
        device,
        "--base",
        BUSINESS,
        "--base",
        BASE,
        "--account",
        BASE,
        PRIMARY_PHONE,
        "--account",
        BUSINESS,
        SECOND_PHONE,
    )
    assert code and report["status"] == "incomplete"
    assert [a["status"] for a in report["accounts"]] == ["incomplete", "complete"]
    assert report["accounts"][0]["problem"]
    assert (root / "wab" / PRIMARY_PHONE).is_dir() and not (root / "wab" / SECOND_PHONE).exists()
    device.fail_listing.add(STD)
    code, report = update(root, device, "--base", BASE)
    assert code and report["capture"]["problems"] and not report["accounts"]


def test_legacy_incomplete_receipt_needs_a_new_checked_publication(tmp_path):
    root = tmp_path / "collection"
    root.mkdir()
    native = _database(10, "Archive", [(20, "unavailable", 1700000000000, "a.jpg", FIRST)])
    device = FakeDevice({f"{STD}/msgstore.db": (native, T0), f"{MSTD}/{RELATIVE}": (SECOND, T0)})
    code, summary = update(root, device, "--account", BASE, PRIMARY_PHONE)
    assert code == 0
    original = Path(summary["accounts"][0]["receipt"])
    receipt = json.loads(original.read_bytes())
    receipt["status"] = "incomplete"
    del receipt["summary"]["conflict_report_sha256"]
    original.write_text(json.dumps(receipt))
    initial_bytes = original.read_bytes()
    assert _replay(root, tmp_path / "legacy-rebuild") == 1
    code, incomplete = update(root, device)
    assert code == 1 and incomplete["accounts"][0]["status"] == "incomplete"
    first_snapshot = original.parents[2] / "snapshots" / receipt["snapshot"]
    assert _import(root, first_snapshot, "--base", BASE) == 0
    assert original.read_bytes() == initial_bytes
    code, checked = update(root, device)
    assert code == 0 and checked["accounts"][0]["status"] == "complete-with-conflicts"
    rebuilt = tmp_path / "rebuild"
    assert _replay(root, rebuilt) == 0
    assert not list(rebuilt.rglob("*.jpg"))
