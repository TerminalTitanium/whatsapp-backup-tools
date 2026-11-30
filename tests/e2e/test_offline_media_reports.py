"""User-facing media reports on normal two-account import and receipt replay."""

import csv
import json

from tests.archiver.test_capture import BIZ, STD, FakeDevice, _capture, _snapshots
from tests.archiver.test_capture_media import MBIZ, MSTD, T0
from tests.e2e.test_offline_account_import import PRIMARY_PHONE, SECOND_PHONE, _base, _import
from tests.e2e.test_offline_increment_replay import _replay

MISSING = "missing_media_report.csv"
UNREFERENCED = "unreferenced_media_report.csv"
BASE = "databases/whatsapp/msgstore.db"
BUSINESS = "databases/whatsapp-business/msgstore.db"
FILENAME = 'WhatsApp Images/Музыкa, "live".jpg'


def _rows(run, filename):
    with (run / filename).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames
        return list(reader)


def _latest(root, account):
    target = root / "wab" / account
    history = json.loads((target / ".wab-import/state.json").read_bytes())["history"]
    return root / "sources/phone-a/logs" / history[-1]["receipt"]


def test_account_update_preserves_peer_reference_and_prior_reports(tmp_path):
    # The capture keeps exact remote names, so materialized media must be a
    # valid filename on every runner. The missing-only report below still
    # exercises escaped double quotes, commas and Unicode in CSV.
    filename = "WhatsApp Images/Музыкa, 'live'.jpg"
    source = "Media/" + filename
    unused = "WhatsApp Images/unused.jpg"
    inputs = {
        f"{STD}/msgstore.db": (_base("15550000001", {1: "Photo A"}, source), T0),
        f"{BIZ}/msgstore.db": (_base("15550000002", {1: "Photo B"}, source), T0),
        f"{MBIZ}/{filename}": (b"business only", T0),
        f"{MSTD}/{unused}": (b"unused", T0),
    }
    assert _capture(tmp_path, FakeDevice(inputs)) == 0
    (snapshot,) = _snapshots(tmp_path)
    assert _import(tmp_path, snapshot, "--base", BUSINESS, "--account", SECOND_PHONE) == 0
    assert _import(tmp_path, snapshot, "--base", BASE, "--account", PRIMARY_PHONE) == 0
    initial = _latest(tmp_path, PRIMARY_PHONE)
    (missing,) = _rows(initial, MISSING)
    assert missing["file_path"] == source and missing["account"] == PRIMARY_PHONE
    assert missing["outcome"] == "missing" and missing["attachment_identity"]
    (orphan,) = _rows(initial, UNREFERENCED)
    assert unused in orphan.values() or any(v.endswith("/" + unused) for v in orphan.values())
    saved = [(initial / f).read_bytes() for f in (MISSING, UNREFERENCED)]

    inputs[f"{MSTD}/{filename}"] = (b"now available to A", T0)
    assert _capture(tmp_path, FakeDevice(inputs)) == 0
    assert _import(tmp_path, snapshot, "--base", BASE) == 0
    repeat = _latest(tmp_path, PRIMARY_PHONE)
    assert repeat != initial and _rows(repeat, MISSING) == []
    assert _rows(repeat, UNREFERENCED) == [orphan]
    assert [(initial / f).read_bytes() for f in (MISSING, UNREFERENCED)] == saved
    assert _replay(tmp_path, tmp_path / "rebuilt") == 0
    (replay,) = (tmp_path / "sources/phone-a/logs").glob("replay-*")
    assert _rows(replay, MISSING) == [] and _rows(replay, UNREFERENCED) == [orphan]


def test_replay_distinguishes_attachment_identity_and_reads_legacy_receipts(tmp_path):
    source = "Media/" + FILENAME
    database = _base("15550001111", {1: "Photo"}, source)
    assert _capture(tmp_path, FakeDevice({f"{STD}/msgstore.db": (database, T0)})) == 0
    (snapshot,) = _snapshots(tmp_path)
    assert _import(tmp_path, snapshot, "--base", BASE, "--account", PRIMARY_PHONE) == 0
    run = _latest(tmp_path, PRIMARY_PHONE)
    (row,) = _rows(run, MISSING)
    assert row["file_path"] == source

    def write_row(fields):
        with (run / MISSING).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, list(fields))
            writer.writeheader()
            writer.writerow(fields)

    write_row({**row, "attachment_identity": '["different-attachment"]'})
    assert _replay(tmp_path, tmp_path / "wrong") == 1
    assert not (tmp_path / "wrong").exists()
    receipt_path = run / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    del receipt["summary"]["report_format"]
    receipt_path.write_text(json.dumps(receipt))
    write_row({k: row[k] for k in ("message_id", "file_path")})
    assert _replay(tmp_path, tmp_path / "legacy-rebuilt") == 0
