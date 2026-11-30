"""Capture evidence for address-book refreshes, with synthetic provider results."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from tests.archiver.test_capture import (
    FakeDevice,
    _capture,
    _manifest,
    _phone_row,
    _snapshots,
    _wa_row,
)
from wab_archiver import android_handler, capture
from wab_archiver.contact_store import merge_cumulative_contacts, read_cumulative_contacts


def test_name_evidence_survives_restore_and_fresh_reobservation(tmp_path, monkeypatch):
    path = tmp_path / "contacts/wa_contacts"
    account = "12025550101"
    other = "12025550102"
    old = _wa_row(0, "Original", account)
    extra = _wa_row(1, "Other", other)
    tick = iter((10, 20, 30, 40, 50))
    monkeypatch.setattr("wab_archiver.contact_store.time.time_ns", lambda: next(tick))
    merge_cumulative_contacts(path, old)
    historical = path.read_bytes()
    merge_cumulative_contacts(path, _wa_row(0, "Renamed", account))
    renamed = path.read_bytes()
    merge_cumulative_contacts(path, _wa_row(0, "Renamed", account))
    assert path.read_bytes() == renamed
    assert read_cumulative_contacts(tmp_path) == (30, {account: ("Renamed", 30)})

    # Restoring just a previous book leaves a sidecar for a different checksum.
    path.write_bytes(historical)
    os.utime(path, (2000000000, 2000000000))
    assert read_cumulative_contacts(tmp_path) == (10, {account: ("Original", 10)})
    merge_cumulative_contacts(path, extra)
    assert read_cumulative_contacts(tmp_path) == (
        40,
        {account: ("Original", 10), other: ("Other", 40)},
    )
    current = path.read_bytes()
    merge_cumulative_contacts(path, old + extra)
    assert path.read_bytes() == current
    assert read_cumulative_contacts(tmp_path) == (
        50,
        {account: ("Original", 50), other: ("Other", 50)},
    )


def test_legacy_source_only_dates_meaningful_confirmed_changes(tmp_path, monkeypatch):
    path = tmp_path / "contacts/wa_contacts"
    path.parent.mkdir()
    path.write_text(
        _wa_row(0, "Established", "10000000001") + _wa_row(1, "Retained", "10000000002")
    )
    assert read_cumulative_contacts(tmp_path) == (
        0,
        {"10000000001": ("Established", 0), "10000000002": ("Retained", 0)},
    )
    monkeypatch.setattr("wab_archiver.contact_store.time.time_ns", lambda: 100)
    merge_cumulative_contacts(
        path,
        _wa_row(0, "Unknown Contact", "10000000001") + _phone_row(1, "Current", "+10000000003"),
    )
    assert read_cumulative_contacts(tmp_path) == (
        100,
        {
            "10000000001": ("Established", 0),
            "10000000002": ("Retained", 0),
            "10000000003": ("Current", 100),
        },
    )


@pytest.mark.parametrize(
    "placeholder",
    [
        "UNKNOWN",
        "Unknown Contact",
        "NULL",
        "+1 •••• 0101",
        "12025550101@lid",
        "+1 ∙∙∙ ∙∙∙ 1234",
        "+1 xxx xxx 1234",
        "•••",
    ],
)
def test_reader_ignores_placeholders_lids_and_national_dialing_aliases(placeholder):
    normal = _phone_row(0, "Confirmed", "+12025550101").replace(
        "data1=+12025550101", "data1=(202) 555-0101"
    )
    lid = _wa_row(1, "Private relay", "12025550101").replace("@s.whatsapp.net", "@lid")
    assert android_handler.contact_names_from_text(
        normal + lid + _wa_row(2, placeholder, "12025550102")
    ) == {"12025550101": "Confirmed"}


def test_rejects_corrupt_or_redirected_observation_records(tmp_path):
    path = tmp_path / "contacts/wa_contacts"
    contacts = _wa_row(0, "First", "10000000001")
    merge_cumulative_contacts(path, contacts)
    merge_cumulative_contacts(path, contacts)
    record = path.with_name("wa_contacts.observations.json")
    record.write_text("{")
    with pytest.raises(ValueError):
        read_cumulative_contacts(tmp_path)
    record.unlink()
    record.symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="Symlink"):
        read_cumulative_contacts(tmp_path)
    record.unlink()
    path.write_bytes(path.read_bytes().replace(b"First", b"Other"))
    with pytest.raises(ValueError, match="checksum"):
        read_cumulative_contacts(tmp_path)


@pytest.mark.parametrize(
    "truncated", ["Row: 1 display_name=partial\n", "Row: 1 display_name=partial, data1=123\n"]
)
def test_partial_provider_export_does_not_advance_previous_book(tmp_path, truncated):
    device = FakeDevice()
    assert _capture(tmp_path, device) == 0
    device_dir = tmp_path / "sources/phone-a"
    before = read_cumulative_contacts(device_dir)
    device.contacts = (0, _wa_row(0, "Unverified rename", "10000000001") + truncated)
    assert _capture(tmp_path, device) == 1
    latest = _manifest(_snapshots(tmp_path)[-1])["contacts"]
    assert latest["status"] == "failed" and latest["cumulative"]["status"] == "not-updated"
    assert read_cumulative_contacts(device_dir) == before


def test_device_contacts_are_pulled_and_merged_under_one_lock(tmp_path, monkeypatch):
    device = tmp_path / "device"
    device.mkdir()
    first_observed, allow_merge, second_started, second_observed = (Event() for _ in range(4))
    logger = logging.getLogger("contact-store")

    def retrieve(partial, logger, strict):
        if partial.name == "one":
            first_observed.set()
            assert allow_merge.wait(5)
            rows = _wa_row(0, "One", "10000000001") + _wa_row(1, "Former", "10000000002")
        else:
            second_observed.set()
            rows = _wa_row(0, "Latest", "10000000002")
        path = partial / "wa_contacts"
        path.write_text(rows)
        return path

    def collect(name):
        snapshot = device / "snapshots" / name
        partial = device / "staging" / name
        snapshot.mkdir(parents=True)
        partial.mkdir(parents=True)
        if name == "two":
            second_started.set()
        return capture._capture_contacts(device, snapshot, partial, logger)

    monkeypatch.setattr(capture.adb, "pull_contacts", retrieve)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(collect, "one")
        assert first_observed.wait(5)
        second = pool.submit(collect, "two")
        try:
            assert second_started.wait(5)
            assert not second_observed.wait(0.1)
        finally:
            allow_merge.set()
        assert first.result(timeout=5)["status"] == second.result(timeout=5)["status"] == "saved"
    _, names = read_cumulative_contacts(device)
    assert names["10000000001"][0] == "One"
    assert names["10000000002"][0] == "Latest"
    assert names["10000000001"][1] < names["10000000002"][1]


def test_national_alias_does_not_rename_a_different_whatsapp_number(tmp_path):
    path = tmp_path / "contacts/wa_contacts"
    national = "2025550101"
    merge_cumulative_contacts(path, _wa_row(0, "International contact", national))
    us = _phone_row(0, "US contact", "+12025550101").replace(
        "data1=+12025550101", "data1=2025550101"
    )
    merge_cumulative_contacts(path, us)
    _, names = read_cumulative_contacts(tmp_path)
    assert names[national][0] == "International contact"
    assert names["12025550101"][0] == "US contact"


def test_strict_capture_rejects_invalid_utf8_before_publishing(tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    output = _wa_row(0, "Invalid byte", "10000000001").encode().replace(b"byte", b"\xff")
    monkeypatch.setattr(
        capture.adb.subprocess,
        "run",
        lambda *a, **kw: CompletedProcess([], 0, stdout=output, stderr=b""),
    )
    with pytest.raises(UnicodeDecodeError):
        capture.adb.pull_contacts(tmp_path, strict=True)
    assert not (tmp_path / "wa_contacts").exists()
