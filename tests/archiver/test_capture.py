"""Tests for `wab-archiver capture` against a fake ADB device (synthetic data only)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
import subprocess
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
import wab_archiver.adb_extractor as adb
from wab_archiver import android_handler, capture

STD = adb.DATABASE_ROOTS[0][1]
BIZ = adb.DATABASE_ROOTS[1][1]
LEGACY = adb.DATABASE_ROOTS[2][1]

IDENTITY = ("SYNTH-SERIAL-0001", "Acme", "Phone One")
CONTACTS_OK = (
    "Row: 0 display_name=Test Person A, data1=10000000001@s.whatsapp.net, data4=NULL, "
    "mimetype=vnd.android.cursor.item/vnd.com.whatsapp.profile\n"
    "Row: 1 display_name=Test Person B, data1=+10000000002, data4=+10000000002, "
    "mimetype=vnd.android.cursor.item/phone_v2\n"
)
SAME = b"synthetic-base-bytes"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files() -> dict[str, tuple[bytes, str]]:
    """Two roots, varied names, equal contents and colliding basenames."""
    return {
        f"{STD}/msgstore.db.crypt15": (SAME, "1764300000.0"),
        f"{STD}/msgstore-2026-11-27.1.db.crypt15": (b"synthetic-rotated", "1764200000.0"),
        f"{STD}/msgstore-increment-1-2026-11-28.db.crypt15": (b"synthetic-inc", "1764300100.5"),
        f"{STD}/wa.db.crypt15": (b"synthetic-wa", "1764300000.0"),
        f"{STD}/chatsettingsbackup.db.crypt14": (b"synthetic-settings", "1764300000.0"),
        f"{STD}/copy of base.db.crypt15": (SAME, "1764300000.0"),
        f"{LEGACY}/msgstore.db.crypt15": (SAME, "1600000000.0"),
        f"{LEGACY}/msgstore.db.crypt14": (b"synthetic-legacy", "1600000000.0"),
        f"{LEGACY}/old/msgstore-2020-01-01.1.db.crypt12": (b"synthetic-old", "1577836800.0"),
    }


class FakeDevice:
    """Replacement for subprocess.run that emulates adb and the phone's shared storage."""

    def __init__(self, files=None):
        self.files = dict(_files() if files is None else files)
        self.roots: set[str] = set()  # roots that exist even when empty
        self.denied: set[str] = set()
        self.fail_listing: set[str] = set()
        self.digest_tools = {"sha256sum", "md5sum"}
        self.identity = IDENTITY
        self.devices = "List of devices attached\nSYNTHDEV\tdevice\n"
        self.contacts = (0, CONTACTS_OK)  # (returncode, stdout[, stderr])
        self.offline = False  # every command but `adb devices` fails as after a disconnect
        self.digest_fail: set[str] = set()  # remote paths whose device digest fails
        self.pull_hook = None  # (remote, content) -> (data, returncode, stderr) | None
        self.on_listing = None  # (device, root, call_number) -> None
        self.listing_calls: dict[str, int] = {}
        self.pulled: list[str] = []  # remote paths passed to adb pull
        self.digested: list[str] = []  # remote paths hashed on the device
        self.calls: list[list[str]] = []  # every adb command, in order

    def run(self, cmd, capture_output=False, check=False, timeout=None, stderr=None, **_):
        self.calls.append(list(cmd))
        rc, out, err = self._dispatch(cmd)
        if check and rc != 0:
            raise subprocess.CalledProcessError(rc, cmd, out, err)
        return subprocess.CompletedProcess(cmd, rc, out, err)

    def _dispatch(self, cmd):
        if cmd == ["adb", "devices"]:
            return 0, self.devices.encode(), b""
        if self.offline:
            return 1, b"", b"adb: no devices/emulators found"
        if cmd[:2] == ["adb", "pull"]:
            return self._pull(cmd[2], cmd[3])
        if cmd[:3] == ["adb", "shell", "content"]:
            rc, out, *err = self.contacts
            stderr = err[0] if err else ("" if rc == 0 else "content query failed")
            return rc, out.encode(), stderr.encode()
        if cmd[:2] == ["adb", "shell"] and len(cmd) == 3:
            script = cmd[2]
            if script.startswith("getprop"):
                return 0, ("\n".join(self.identity) + "\n").encode(), b""
            tokens = shlex.split(script)
            if "find" in tokens:
                return self._list(tokens[tokens.index("find") + 1])
            if tokens[0] in ("sha256sum", "md5sum"):
                return self._digest(tokens)
        raise AssertionError(f"unexpected adb command: {cmd}")

    def _list(self, root):
        n = self.listing_calls[root] = self.listing_calls.get(root, 0) + 1
        if self.on_listing:
            self.on_listing(self, root, n)
        if root in self.fail_listing:
            return 0, b"find: bad option -printf\n", b""
        if root in self.denied:
            return 0, b"WAB_ROOT_DENIED\n", b""
        under = sorted(p for p in self.files if p.startswith(root + "/"))
        if not under and root not in self.roots:
            return 0, b"WAB_ROOT_ABSENT\n", b""
        lines = [f"{len(self.files[p][0])}\t{self.files[p][1]}\t{p}" for p in under]
        return 0, ("\n".join([*lines, "WAB_LISTING_END"]) + "\n").encode(), b""

    def _digest(self, tokens):
        tool = tokens[0]
        if tool not in self.digest_tools:
            return 127, b"", f"/system/bin/sh: {tool}: not found".encode()
        algorithm = "sha256" if tool == "sha256sum" else "md5"
        if tokens[1] == "<":
            return 0, f"{hashlib.new(algorithm, b'').hexdigest()}  -\n".encode(), b""
        path = tokens[1]
        self.digested.append(path)
        if path in self.digest_fail:
            return 1, b"", f"{tool}: {path}: I/O error".encode()
        if path not in self.files:
            return 1, b"", f"{tool}: {path}: No such file or directory".encode()
        digest = hashlib.new(algorithm, self.files[path][0]).hexdigest()
        return 0, f"{digest}  {path}\n".encode(), b""

    def _pull(self, remote, local):
        self.pulled.append(remote)
        if remote not in self.files:
            return 1, b"", b"adb: error: failed to stat remote object: No such file or directory"
        data, rc, err = self.files[remote][0], 0, b""
        if self.pull_hook:
            hooked = self.pull_hook(remote, data)
            if hooked is not None:
                data, rc, err = hooked
        with open(local, "wb") as f:
            f.write(data)
        return rc, b"", err


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "archive-root"
    path.mkdir()
    return path


def _capture(root, device, label="phone-a"):
    with (
        patch("wab_archiver.adb_extractor.subprocess.run", side_effect=device.run),
        patch("wab_archiver.adb_extractor.shutil.which", return_value="/usr/bin/adb"),
        patch("wab_archiver.adb_extractor.time.sleep"),
    ):
        return capture.run_capture(str(root), label, tool_version="test")


def _snapshots(root, label="phone-a"):
    snaps = root / "sources" / label / "snapshots"
    return sorted(snaps.iterdir()) if snaps.is_dir() else []


def _manifest(snapshot):
    return json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))


def _record(manifest, original_path):
    matches = [r for r in manifest["databases"] if r["original_path"] == original_path]
    assert len(matches) == 1, original_path
    return matches[0]


def _run_log(root, snapshot, label="phone-a"):
    return (root / "sources" / label / "logs" / snapshot.name / "run.log").read_text("utf-8")


def _read_contacts(path):
    return android_handler.load_contacts(str(path), logging.getLogger("wab_test_contacts"))


def _tree_digests(path):
    return {
        str(p.relative_to(path)): _sha256(p.read_bytes()) for p in path.rglob("*") if p.is_file()
    }


class TestSuccessfulCapture:
    def test_every_distinct_file_is_saved_with_contacts_manifest_and_log(self, root):
        device = FakeDevice()
        assert _capture(root, device) == 0

        (snapshot,) = _snapshots(root)
        manifest = _manifest(snapshot)
        assert manifest["status"] == "complete"
        assert manifest["incomplete_reasons"] == []
        assert manifest["transfer_check"]["algorithm"] == "sha256"

        local_paths = set()
        for remote, (content, mtime) in _files().items():
            rec = _record(manifest, remote)
            assert rec["status"] == "saved"
            assert rec["size"] == len(content)
            assert rec["sha256"] == _sha256(content)
            assert rec["remote"] == {"size": len(content), "mtime": mtime}
            assert rec["transfer"]["device_digest"] == rec["transfer"]["local_digest"]
            assert (snapshot / rec["local_path"]).read_bytes() == content
            local_paths.add(rec["local_path"])
        assert len(local_paths) == len(_files())
        assert "databases/whatsapp/msgstore.db.crypt15" in local_paths
        assert "databases/legacy-whatsapp/msgstore.db.crypt15" in local_paths
        assert "databases/legacy-whatsapp/old/msgstore-2020-01-01.1.db.crypt12" in local_paths
        assert manifest["summary"]["discovered"] == manifest["summary"]["saved"] == 9

        roots = {r["id"]: r["status"] for r in manifest["roots"]}
        assert roots == {
            "whatsapp": "listed",
            "whatsapp-business": "absent",
            "legacy-whatsapp": "listed",
            "legacy-whatsapp-business": "absent",
        }

        contacts = manifest["contacts"]
        assert contacts["status"] == "saved" and contacts["rows"] == 2
        assert contacts["cumulative"]["status"] == "updated"
        assert contacts["cumulative"]["added"] == 2
        saved_contacts = (snapshot / "contacts" / "wa_contacts").read_bytes()
        assert contacts["sha256"] == _sha256(saved_contacts)
        assert saved_contacts.decode() == CONTACTS_OK  # the snapshot keeps the export as is
        cumulative = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        assert _read_contacts(cumulative) == _read_contacts(snapshot / "contacts" / "wa_contacts")
        assert manifest["device"]["association"] == "serial"
        assert manifest["connection_recheck"] is None

        device_json = json.loads((root / "sources" / "phone-a" / "device.json").read_text())
        assert device_json["label"] == "phone-a"
        assert device_json["identity"] == dict(zip(("serialno", "manufacturer", "model"), IDENTITY))

        log = _run_log(root, snapshot)
        assert "Android device connected and authorized" in log  # buffered before the log existed
        assert "9 discovered, 9 saved" in log
        assert "Result: COMPLETE" in log
        assert IDENTITY[0] not in log  # persistent serial stays in device.json only
        assert "Test Person" not in log

        assert not (snapshot / ".partial").exists()
        assert [p.name for p in root.iterdir()] == ["sources"]
        assert [p.name for p in (root / "sources").iterdir()] == ["phone-a"]

    def test_case_colliding_names_are_stored_separately(self, root):
        device = FakeDevice(
            {
                f"{STD}/msgstore.db.crypt15": (b"lower", "1"),
                f"{STD}/MSGSTORE.db.crypt15": (b"upper", "1"),
            }
        )
        assert _capture(root, device) == 0
        (snapshot,) = _snapshots(root)
        manifest = _manifest(snapshot)
        paths = {r["local_path"] for r in manifest["databases"]}
        assert len(paths) == 2
        for remote, (content, _) in device.files.items():
            rec = _record(manifest, remote)
            assert (snapshot / rec["local_path"]).read_bytes() == content

    def test_md5_fallback_still_records_sha256(self, root):
        device = FakeDevice()
        device.digest_tools = {"md5sum"}
        assert _capture(root, device) == 0
        manifest = _manifest(_snapshots(root)[0])
        assert manifest["transfer_check"]["algorithm"] == "md5"
        rec = _record(manifest, f"{STD}/wa.db.crypt15")
        assert rec["transfer"]["device_digest"] == hashlib.md5(b"synthetic-wa").hexdigest()
        assert rec["sha256"] == _sha256(b"synthetic-wa")


class TestRepeatCapture:
    def test_same_second_creates_new_snapshot_and_keeps_previous_data(self, root):
        fixed = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
        latest = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        with patch("wab_archiver.capture._utcnow", return_value=fixed):
            assert _capture(root, FakeDevice()) == 0
            (first,) = _snapshots(root)
            before = _tree_digests(first)
            latest_before = latest.read_bytes()

            failing = FakeDevice()
            failing.contacts = (1, "")
            failing.pull_hook = lambda remote, data: (bytes(len(data)), 0, b"")
            assert _capture(root, failing) == 1

        first, second = _snapshots(root)
        assert first.name == "2026-11-29T120000Z"
        assert second.name == "2026-11-29T120000Z-2"
        assert _tree_digests(first) == before
        assert latest.read_bytes() == latest_before
        manifest = _manifest(second)
        assert manifest["status"] == "incomplete"
        assert manifest["summary"]["saved"] == 0
        assert manifest["contacts"]["status"] == "failed"
        assert not (second / "databases").exists()
        assert (root / "sources" / "phone-a" / "logs" / second.name / "run.log").is_file()


class TestFailures:
    def _assert_incomplete(self, root, rc):
        assert rc == 1
        (snapshot,) = _snapshots(root)
        manifest = _manifest(snapshot)
        assert manifest["status"] == "incomplete"
        assert manifest["incomplete_reasons"]
        log = _run_log(root, snapshot)
        assert "Result: INCOMPLETE" in log
        assert not (snapshot / ".partial").exists()
        return snapshot, manifest

    def test_failed_listing_is_explicit_and_other_root_is_saved(self, root):
        device = FakeDevice()
        device.fail_listing = {LEGACY}
        snapshot, manifest = self._assert_incomplete(root, _capture(root, device))
        legacy = next(r for r in manifest["roots"] if r["path"] == LEGACY)
        assert legacy["status"] == "failed"
        assert any("legacy-whatsapp: listing failed" in r for r in manifest["incomplete_reasons"])
        rec = _record(manifest, f"{STD}/msgstore.db.crypt15")
        assert rec["status"] == "saved"
        assert (snapshot / rec["local_path"]).read_bytes() == SAME
        assert not any(r["root"] == "legacy-whatsapp" for r in manifest["databases"])

    def test_inaccessible_root_is_distinguished_from_absent(self, root):
        device = FakeDevice()
        device.roots.add(BIZ)
        device.denied = {BIZ}
        _, manifest = self._assert_incomplete(root, _capture(root, device))
        states = {r["id"]: r["status"] for r in manifest["roots"]}
        assert states["whatsapp-business"] == "inaccessible"
        assert states["legacy-whatsapp-business"] == "absent"

    @pytest.mark.parametrize(
        ("hook", "reason"),
        [
            (lambda data: (data[: len(data) // 2], 1, b"adb: error: protocol fault"), "protocol"),
            (lambda data: (data[: len(data) // 2], 0, b""), "size mismatch"),
            (lambda data: (bytes([data[0] ^ 1]) + data[1:], 0, b""), "sha256 mismatch"),
        ],
        ids=["interrupted", "truncated", "same-size-corruption"],
    )
    def test_bad_transfer_is_not_saved(self, root, hook, reason):
        target = f"{STD}/msgstore-increment-1-2026-11-28.db.crypt15"
        device = FakeDevice()
        device.pull_hook = lambda remote, data: hook(data) if remote == target else None
        snapshot, manifest = self._assert_incomplete(root, _capture(root, device))
        rec = _record(manifest, target)
        assert rec["status"] == "failed"
        assert reason in rec["reason"]
        assert rec["sha256"] is None
        assert not (
            snapshot / "databases/whatsapp/msgstore-increment-1-2026-11-28.db.crypt15"
        ).exists()
        assert manifest["summary"]["saved"] == len(_files()) - 1
        other = _record(manifest, f"{STD}/wa.db.crypt15")
        assert (snapshot / other["local_path"]).read_bytes() == b"synthetic-wa"
        assert manifest["contacts"]["status"] == "saved"

    def test_changing_inventory_marks_files_unconfirmed_or_missed(self, root):
        def mutate(dev, listed_root, call):
            if listed_root == STD and call == 2:  # after all transfers
                content, _ = dev.files[f"{STD}/wa.db.crypt15"]
                dev.files[f"{STD}/wa.db.crypt15"] = (content, "1764399999.0")
                del dev.files[f"{STD}/chatsettingsbackup.db.crypt14"]
                dev.files[f"{STD}/msgstore-increment-2.db.crypt15"] = (b"late", "1764400000.0")

        device = FakeDevice()
        device.on_listing = mutate
        snapshot, manifest = self._assert_incomplete(root, _capture(root, device))

        changed = _record(manifest, f"{STD}/wa.db.crypt15")
        assert changed["status"] == "unconfirmed"
        assert "changed" in changed["reason"]
        assert (snapshot / changed["local_path"]).read_bytes() == b"synthetic-wa"
        removed = _record(manifest, f"{STD}/chatsettingsbackup.db.crypt14")
        assert removed["status"] == "unconfirmed"
        assert "removed" in removed["reason"]
        late = _record(manifest, f"{STD}/msgstore-increment-2.db.crypt15")
        assert late["status"] == "missed"
        assert late["local_path"] is None or not (snapshot / late["local_path"]).exists()
        assert _record(manifest, f"{STD}/msgstore.db.crypt15")["status"] == "saved"
        summary = manifest["summary"]
        assert (summary["unconfirmed"], summary["missed"]) == (2, 1)
        assert summary["discovered"] == len(_files()) + 1

    @pytest.mark.parametrize(
        "contacts",
        [
            (1, ""),
            (
                0,
                "Error while accessing provider:com.android.contacts\n"
                "java.lang.SecurityException: Permission Denial\n",
            ),
            (0, "No result found.\n"),
        ],
        ids=["command-failed", "provider-error-exit-0", "no-rows"],
    )
    def test_failed_contacts_keep_cumulative_copy(self, root, contacts):
        assert _capture(root, FakeDevice()) == 0
        latest = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        latest_before = latest.read_bytes()

        device = FakeDevice()
        device.contacts = contacts
        assert _capture(root, device) == 1
        second = _snapshots(root)[-1]
        manifest = _manifest(second)
        assert manifest["status"] == "incomplete"
        assert manifest["contacts"]["status"] == "failed"
        assert manifest["contacts"]["cumulative"]["status"] == "not-updated"
        assert not (second / "contacts" / "wa_contacts").exists()
        assert latest.read_bytes() == latest_before
        assert manifest["summary"]["saved"] == len(_files())
        assert manifest["connection_recheck"] == "connected"
        assert "cumulative address book kept unchanged" in _run_log(root, second)

    def test_partial_contacts_with_stderr_error_and_exit_0_are_rejected(self, root):
        assert _capture(root, FakeDevice()) == 0
        latest = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        latest_before = latest.read_bytes()

        device = FakeDevice()
        partial = CONTACTS_OK.splitlines()[0] + "\n"
        device.contacts = (0, partial, "java.lang.IllegalStateException: cursor window full\n")
        assert _capture(root, device) == 1
        second = _snapshots(root)[-1]
        manifest = _manifest(second)
        assert manifest["contacts"]["status"] == "failed"
        assert "stderr" in manifest["contacts"]["reason"]
        assert not (second / "contacts" / "wa_contacts").exists()
        assert latest.read_bytes() == latest_before

    def test_no_digest_tool_saves_nothing(self, root):
        device = FakeDevice()
        device.digest_tools = set()
        snapshot, manifest = self._assert_incomplete(root, _capture(root, device))
        assert manifest["summary"]["failed"] == len(_files())
        assert not (snapshot / "databases").exists()

    def test_no_database_files_is_incomplete(self, root):
        device = FakeDevice(files={})
        _, manifest = self._assert_incomplete(root, _capture(root, device))
        assert "no database files found on the device" in manifest["incomplete_reasons"]
        assert manifest["connection_recheck"] == "connected"
        assert not manifest["incomplete_reasons"][0].startswith("device not connected")

    def test_disconnect_during_capture_is_reported_as_such(self, root):
        def disconnect(dev, listed_root, call):
            if listed_root == LEGACY:
                dev.offline = True
                dev.devices = "List of devices attached\n"

        device = FakeDevice()
        device.on_listing = disconnect
        _, manifest = self._assert_incomplete(root, _capture(root, device))
        assert manifest["connection_recheck"] == "no device connected"
        assert manifest["incomplete_reasons"][0].startswith(
            "device not connected and authorized after the capture (no device connected)"
        )

    def test_keyboard_interrupt_finalizes_manifest(self, root):
        pulls = []

        def hook(remote, data):
            pulls.append(remote)
            if len(pulls) == 2:
                raise KeyboardInterrupt
            return None

        device = FakeDevice()
        device.pull_hook = hook
        assert _capture(root, device) == 130
        (snapshot,) = _snapshots(root)
        manifest = _manifest(snapshot)
        assert manifest["status"] == "incomplete"
        assert "capture interrupted" in manifest["incomplete_reasons"]
        statuses = [r["status"] for r in manifest["databases"]]
        assert statuses[0] == "unconfirmed"
        assert set(statuses[1:]) == {"missed"}
        assert "saved" not in statuses
        assert manifest["contacts"]["status"] == "skipped"
        assert not (snapshot / ".partial").exists()


class TestDeviceAssociation:
    def test_label_of_other_device_is_refused(self, root):
        assert _capture(root, FakeDevice()) == 0
        device_json = root / "sources" / "phone-a" / "device.json"
        before = device_json.read_bytes()

        other = FakeDevice()
        other.identity = ("SYNTH-SERIAL-0002", "Acme", "Phone One")
        assert _capture(root, other) == 1
        assert len(_snapshots(root)) == 1
        assert device_json.read_bytes() == before

    def test_same_device_reuses_label(self, root):
        assert _capture(root, FakeDevice()) == 0
        assert _capture(root, FakeDevice()) == 0
        assert len(_snapshots(root)) == 2

    def test_case_variant_of_existing_label_is_refused(self, root):
        (root / "sources" / "Phone-A").mkdir(parents=True)
        assert _capture(root, FakeDevice(), label="phone-a") == 1
        assert [p.name for p in (root / "sources").iterdir()] == ["Phone-A"]

    @pytest.mark.parametrize("label", ["../escape", ".hidden", "a/b", ""])
    def test_unsafe_label_is_refused(self, root, label):
        assert _capture(root, FakeDevice(), label=label) == 1
        assert list(root.iterdir()) == []

    def test_missing_root_is_not_created(self, tmp_path):
        missing = tmp_path / "not-mounted"
        assert _capture(missing, FakeDevice()) == 1
        assert not missing.exists()

    def test_no_authorized_device_creates_nothing(self, root):
        device = FakeDevice()
        device.devices = "List of devices attached\n"
        assert _capture(root, device) == 1
        assert list(root.iterdir()) == []

    def test_missing_device_json_with_snapshots_is_refused(self, root):
        assert _capture(root, FakeDevice()) == 0
        (root / "sources" / "phone-a" / "device.json").unlink()
        assert _capture(root, FakeDevice()) == 1
        assert len(_snapshots(root)) == 1


class TestLocalPaths:
    def test_unicode_and_case_variants_get_distinct_paths(self):
        records = [
            capture._new_record("whatsapp", STD, f"{STD}/{name}", 1, "0")
            for name in ("café.db", "café.db", "CAFÉ.db", "other.db")
        ]
        capture._assign_local_paths(records)
        keys = {capture._path_key(r["local_path"]) for r in records}
        assert len(keys) == 4
        assert records[0]["local_path"] == "databases/whatsapp/café.db"
        assert records[1]["local_path"].endswith("~2")
        assert records[2]["local_path"].endswith("~3")
        assert all(r["status"] == "pending" for r in records)

    def test_inside_app_dir_is_refused(self):
        with pytest.raises(capture.CaptureError, match="inside the application"):
            capture._resolve_device_dir(os.path.join(capture._APP_DIR, "wab_archiver"), "x")


def _wa_row(i, name, number):
    return (
        f"Row: {i} display_name={name}, data1={number}@s.whatsapp.net, data4=NULL, "
        "mimetype=vnd.android.cursor.item/vnd.com.whatsapp.profile\n"
    )


def _phone_row(i, name, number):
    return (
        f"Row: {i} display_name={name}, data1={number}, data4={number}, "
        "mimetype=vnd.android.cursor.item/phone_v2\n"
    )


class TestCumulativeContacts:
    FIRST = (
        _wa_row(0, "Test Person A", "10000000001")
        + _phone_row(1, "Test Person B", "+10000000002")
        + _wa_row(2, "Test Person C", "10000000003")
        + _phone_row(3, "Test Person E", "+10000000005")
    )
    SECOND = (
        _wa_row(0, "Test Person A2", "10000000001")  # renamed
        # B omitted (deleted on the phone)
        + _wa_row(1, "", "10000000003")  # blank name
        + _wa_row(2, "Test Person D", "10000000004")  # new
        + _phone_row(3, "+10000000005", "+10000000005")  # number shown as placeholder name
    )

    def test_repeat_merges_cumulative_copy_and_keeps_snapshots(self, root):
        first_device = FakeDevice()
        first_device.contacts = (0, self.FIRST)
        assert _capture(root, first_device) == 0
        (first,) = _snapshots(root)
        first_bytes = (first / "contacts" / "wa_contacts").read_bytes()

        second_device = FakeDevice()
        second_device.contacts = (0, self.SECOND)
        assert _capture(root, second_device) == 0
        _, second = _snapshots(root)
        assert (first / "contacts" / "wa_contacts").read_bytes() == first_bytes
        assert (second / "contacts" / "wa_contacts").read_text("utf-8") == self.SECOND

        cumulative = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        assert _read_contacts(cumulative) == {
            "10000000001": "Test Person A2",
            "10000000002": "Test Person B",
            "10000000003": "Test Person C",
            "10000000004": "Test Person D",
            "10000000005": "Test Person E",
            "0": "WhatsApp",
        }
        merge = _manifest(second)["contacts"]["cumulative"]
        assert merge["status"] == "updated"
        counts = (merge["added"], merge["updated"], merge["unchanged"], merge["retained"])
        assert counts == (1, 1, 2, 1)

        # The same valid export again: no change, still a successful capture.
        before = cumulative.read_bytes()
        third_device = FakeDevice()
        third_device.contacts = (0, self.SECOND)
        assert _capture(root, third_device) == 0
        assert _manifest(_snapshots(root)[-1])["contacts"]["cumulative"]["status"] == "unchanged"
        assert cumulative.read_bytes() == before

    def test_effective_name_across_whatsapp_and_phone_rows_of_one_number(self, root):
        first = _phone_row(0, "Test Person P", "+10000000006") + _wa_row(
            1, "Test Person W", "10000000007"
        )
        second = (
            _phone_row(0, "Test Person P", "+10000000006")
            + _wa_row(1, "10000000006", "10000000006")  # WhatsApp row, number as name
            + _phone_row(2, "Test Person W2", "+10000000007")  # newer phone name, no WA row
        )
        for export in (first, second, second):  # the last run must be a stable no-op
            device = FakeDevice()
            device.contacts = (0, export)
            assert _capture(root, device) == 0

        snapshots = _snapshots(root)
        assert (snapshots[1] / "contacts" / "wa_contacts").read_text("utf-8") == second
        cumulative = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        names = _read_contacts(cumulative)
        assert names["10000000006"] == "Test Person P"  # placeholder does not mask it
        assert names["10000000007"] == "Test Person W2"  # newer meaningful name wins
        merge = _manifest(snapshots[2])["contacts"]["cumulative"]
        assert merge["status"] == "unchanged"

    def test_unreadable_cumulative_copy_is_not_replaced(self, root):
        assert _capture(root, FakeDevice()) == 0
        cumulative = root / "sources" / "phone-a" / "contacts" / "wa_contacts"
        cumulative.write_bytes(b"\xff\xfe garbled")
        assert _capture(root, FakeDevice()) == 1
        manifest = _manifest(_snapshots(root)[-1])
        assert manifest["contacts"]["status"] == "saved"
        assert manifest["contacts"]["cumulative"]["status"] == "failed"
        assert cumulative.read_bytes() == b"\xff\xfe garbled"


class TestConfirmedLabel:
    def test_unavailable_serial_relies_on_confirmed_label(self, root):
        assert _capture(root, FakeDevice()) == 0
        device_json = root / "sources" / "phone-a" / "device.json"
        before = device_json.read_bytes()

        device = FakeDevice()
        device.identity = ("", IDENTITY[1], IDENTITY[2])
        assert _capture(root, device) == 0
        snapshot = _snapshots(root)[-1]
        assert _manifest(snapshot)["device"]["association"] == "confirmed-label"
        assert "relying on the operator-confirmed label 'phone-a'" in _run_log(root, snapshot)
        assert device_json.read_bytes() == before

    def test_label_registered_without_serial_is_not_reassociated(self, root):
        device = FakeDevice()
        device.identity = ("", IDENTITY[1], IDENTITY[2])
        assert _capture(root, device) == 0
        device_json = root / "sources" / "phone-a" / "device.json"
        before = device_json.read_bytes()
        assert _manifest(_snapshots(root)[-1])["device"]["association"] == "confirmed-label"

        assert _capture(root, FakeDevice()) == 0
        assert _manifest(_snapshots(root)[-1])["device"]["association"] == "confirmed-label"
        assert device_json.read_bytes() == before

        other_model = FakeDevice()
        other_model.identity = ("", IDENTITY[1], "Other Phone")
        assert _capture(root, other_model) == 1  # known contradictory identity

    def test_unauthorized_device_is_refused_before_anything_is_written(self, root):
        device = FakeDevice()
        device.devices = "List of devices attached\nSYNTHDEV\tunauthorized\n"
        assert _capture(root, device) == 1
        assert list(root.iterdir()) == []
