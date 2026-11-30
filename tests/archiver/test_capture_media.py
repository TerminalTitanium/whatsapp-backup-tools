"""Tests for cumulative media capture in `wab-archiver capture` (fake ADB, synthetic data)."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from unittest.mock import patch

import pytest
import wab_archiver.adb_extractor as adb
import wab_archiver.android_handler as android_handler
from tests.archiver.test_capture import FakeDevice, _files
from wab_archiver import capture, media_inventory

MSTD = adb.MEDIA_ROOTS[0][1]
MBIZ = adb.MEDIA_ROOTS[1][1]
MLEG = adb.MEDIA_ROOTS[2][1]
IMG = "WhatsApp Images/IMG-20261128-WA0001.jpg"
SENT = "WhatsApp Images/Sent/IMG-20261128-WA0001.jpg"
PTT = "WhatsApp Voice Notes/202648/PTT-20261128-WA0002.opus"
T0 = "1764300000.0"
# 'verified': rows saved by the format-1 code (device-digest checked); 'transfer': fast copies.
BASES = ["verified", "transfer"]

# Frozen copy of the format-1 inventory schema written by the previous capture code.
_FORMAT_1_FILES = """
CREATE TABLE media_files (
    root           TEXT    NOT NULL,
    rel_path       TEXT    NOT NULL,
    local_path     TEXT    NOT NULL,
    size           INTEGER NOT NULL,
    sha256         TEXT    NOT NULL,
    md5            TEXT,
    remote_size    INTEGER NOT NULL,
    remote_mtime   TEXT    NOT NULL,
    local_mtime_ns INTEGER NOT NULL,
    state          TEXT    NOT NULL,
    first_run      TEXT    NOT NULL,
    verified_run   TEXT    NOT NULL,
    PRIMARY KEY (root, rel_path)
)
"""
_FORMAT_1_SCHEMA = f"""
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
{_FORMAT_1_FILES};
CREATE TABLE media_conflicts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    root             TEXT NOT NULL,
    rel_path         TEXT NOT NULL,
    run_id           TEXT NOT NULL,
    detected_at      TEXT NOT NULL,
    kind             TEXT NOT NULL,
    local_path       TEXT,
    local_sha256     TEXT,
    remote_size      INTEGER,
    remote_mtime     TEXT,
    remote_algorithm TEXT,
    remote_digest    TEXT,
    incoming_saved   INTEGER NOT NULL DEFAULT 0,
    detail           TEXT
);
CREATE INDEX idx_media_conflicts_path ON media_conflicts(root, rel_path);
"""


def _media() -> dict[str, tuple[bytes, str]]:
    """Three roots; equal basenames under distinct roots and relative paths; equal content."""
    return {
        f"{MSTD}/{IMG}": (b"synthetic-image-std", T0),
        f"{MSTD}/{SENT}": (b"synthetic-image-sent", T0),
        f"{MSTD}/{PTT}": (b"synthetic-ptt", T0),
        f"{MSTD}/.Statuses/0123abcd.jpg": (b"synthetic-status", T0),
        f"{MSTD}/WhatsApp Images/.nomedia": (b"", T0),
        f"{MBIZ}/WhatsApp Business Images/IMG-20261128-WA0001.jpg": (b"synthetic-image-biz", T0),
        f"{MLEG}/{IMG}": (b"synthetic-image-std", "1600000000.0"),
    }


def _device(media=None) -> FakeDevice:
    return FakeDevice({**_files(), **(_media() if media is None else media)})


def _is_media(path: str) -> bool:
    return any(path.startswith(root + "/") for _, root in adb.MEDIA_ROOTS)


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "archive-root"
    path.mkdir()
    return path


class Run:
    """Result of one capture: exit status, manifest, log and counted media work."""

    def __init__(self, root, device, verify=False, label="phone-a"):
        real_hash = capture._hash_file
        self.local_hashes: list[str] = []

        def counting_hash(path, algorithms):
            self.local_hashes.append(path)
            return real_hash(path, algorithms)

        with (
            patch("wab_archiver.adb_extractor.subprocess.run", side_effect=device.run),
            patch("wab_archiver.adb_extractor.shutil.which", return_value="/usr/bin/adb"),
            patch("wab_archiver.adb_extractor.time.sleep"),
            patch("wab_archiver.capture._hash_file", side_effect=counting_hash),
        ):
            self.rc = capture.run_capture(
                str(root), label, tool_version="test", verify_media=verify
            )
        self.device_dir = root / "sources" / label
        snapshots = sorted((self.device_dir / "snapshots").iterdir())
        self.snapshot = snapshots[-1]
        self.manifest = json.loads((self.snapshot / "manifest.json").read_text("utf-8"))
        self.media = self.manifest["media"]
        self.counts = self.media["counts"]
        self.log = (self.device_dir / "logs" / self.snapshot.name / "run.log").read_text("utf-8")
        self.media_pulls = [p for p in device.pulled if _is_media(p)]
        self.media_digests = [p for p in device.digested if _is_media(p)]
        media_dir = str(self.device_dir / "media")
        self.media_local_hashes = [p for p in self.local_hashes if p.startswith(media_dir)]
        # Hashes of a just-transferred media file before publication.
        self.transfer_hashes = [p for p in self.local_hashes if p.endswith("media.part")]
        # Every adb command naming a media root or file other than adb pull (listings, digests).
        self.media_other_calls = [
            c
            for c in device.calls
            if c[:2] != ["adb", "pull"] and any(r in " ".join(c) for _, r in adb.MEDIA_ROOTS)
        ]
        self._check_agreement()

    def _check_agreement(self):
        """Exit status, manifest status and log result line must agree."""
        complete = self.manifest["status"] in ("complete", "complete-with-conflicts")
        assert (self.rc == 0) == complete
        assert ("Result: COMPLETE" in self.log) == complete
        assert f"Media: {self.media['status'].upper()}" in self.log
        assert self.media["device_digests"] == len(self.media_digests)
        assert self.media["local_rehashes"] == len(self.media_local_hashes)
        assert self.media["pulls"] == len(self.media_pulls)
        assert not (self.snapshot / ".partial").exists()


def _local(run_or_dir, root_id, rel) -> str:
    device_dir = getattr(run_or_dir, "device_dir", run_or_dir)
    return os.path.join(device_dir, "media", root_id, "Media", *rel.split("/"))


def _inventory(device_dir) -> dict[tuple[str, str], dict]:
    conn = media_inventory.open_inventory(str(device_dir))
    try:
        return media_inventory.load_files(conn)
    finally:
        conn.close()


def _raw(device_dir, sql) -> list[dict]:
    """Query the inventory without opening (and so upgrading) it."""
    conn = sqlite3.connect(os.path.join(device_dir, media_inventory.INVENTORY_NAME))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def _conflicts(device_dir) -> list[dict]:
    return _raw(device_dir, "SELECT * FROM media_conflicts ORDER BY id")


def _media_tree(device_dir) -> dict[str, str]:
    base = device_dir / "media"
    return {
        str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in base.rglob("*")
        if p.is_file()
    }


def _root_rel(remote: str) -> tuple[str, str]:
    for root_id, root_path in adb.MEDIA_ROOTS:
        if remote.startswith(root_path + "/"):
            return root_id, remote[len(root_path) + 1 :]
    raise AssertionError(remote)


def _make_format_1(device_dir) -> None:
    """Rewrite the file rows as the format-1 code saved them: each with its verified SHA-256.

    Conflict history is left as it is (its table did not change).
    """
    path = os.path.join(device_dir, media_inventory.INVENTORY_NAME)
    conn = sqlite3.connect(path)
    rows = conn.execute(
        "SELECT root, rel_path, local_path, size, remote_size, remote_mtime, "
        "local_mtime_ns, state, first_run FROM media_files"
    ).fetchall()
    conn.execute("DROP TABLE media_files")
    conn.execute(_FORMAT_1_FILES)
    for root_id, rel, local_path, size, *rest in rows:
        with open(os.path.join(device_dir, *local_path.split("/")), "rb") as f:
            sha256 = hashlib.sha256(f.read()).hexdigest()
        conn.execute(
            "INSERT INTO media_files VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
            (root_id, rel, local_path, size, sha256, *rest, rest[-1]),
        )
    conn.execute("UPDATE meta SET value = '1' WHERE key = 'format'")
    conn.commit()
    conn.close()


def _first(root, basis, media=None) -> Run:
    """First capture; with basis 'verified' its rows become format-1 (verified) records."""
    run = Run(root, _device(media))
    if basis == "verified":
        _make_format_1(run.device_dir)
    return run


class TestFirstCapture:
    def test_one_capture_saves_snapshot_and_all_media(self, root, logger):
        run = Run(root, _device())
        assert run.rc == 0
        assert run.manifest["database_snapshot_status"] == "complete"
        assert run.manifest["summary"]["saved"] == len(_files())
        assert run.media["status"] == "complete" and run.media["mode"] == "fast"
        assert run.counts["discovered"] == run.counts["copied"] == len(_media())
        assert run.media["bytes_transferred"] == sum(len(c) for c, _ in _media().values())

        rows = _inventory(run.device_dir)
        assert len(rows) == len(_media())
        for remote, (content, mtime) in _media().items():
            root_id, rel = _root_rel(remote)
            with open(_local(run, root_id, rel), "rb") as f:
                assert f.read() == content
            row = rows[(root_id, rel)]
            # A fast copy records its transfer evidence only; no digest is claimed.
            assert (row["basis"], row["sha256"], row["md5"]) == ("transfer", None, None)
            assert (row["size"], row["remote_size"], row["remote_mtime"], row["state"]) == (
                len(content),
                len(content),
                mtime,
                "ok",
            )
            assert row["local_path"] == f"media/{root_id}/Media/{rel}"
            assert (row["first_run"], row["verified_run"]) == (run.snapshot.name, None)

        roots = {r["id"]: r["status"] for r in run.media["roots"]}
        assert roots["whatsapp"] == roots["whatsapp-business"] == roots["legacy-whatsapp"]
        assert roots["legacy-whatsapp-business"] == "absent"
        # Each root folder is usable as an upstream --wa-root.
        android_handler.validate_wa_root([str(run.device_dir / "media" / "whatsapp")], logger)
        assert "7 copied" in run.log

    def test_new_media_costs_one_adb_pull_each_and_no_digest(self, root):
        run = Run(root, _device())
        assert sorted(run.media_pulls) == sorted(_media())
        assert run.media["pulls"] == len(_media())
        # Beyond the pulls, only the one listing per media root touches the device.
        assert len(run.media_other_calls) == len(adb.MEDIA_ROOTS)
        assert all("find" in c[2] for c in run.media_other_calls)
        assert run.media_digests == [] and run.media["device_digests"] == 0
        assert run.transfer_hashes == [] and run.media_local_hashes == []
        assert run.media["inventory_basis"] == {"verified": 0, "transfer": len(_media())}
        comparison = run.media["comparison"]
        assert "fast copies" in comparison and "not detected" in comparison
        assert f"0 content-verified, {len(_media())} fast copies" in run.log
        # Database transfers keep their strict device-digest verification.
        assert all(r["transfer"]["device_digest"] for r in run.manifest["databases"])

    def test_new_media_needs_no_device_digest_tool(self, root):
        device = _device()
        device.digest_tools = set()
        run = Run(root, device)
        assert run.rc == 1  # databases cannot be verified without a digest tool
        assert run.manifest["summary"]["failed"] == len(_files())
        assert run.counts["copied"] == len(_media()) and run.counts["errors"] == 0
        assert run.media["status"] == "complete"

    def test_case_colliding_media_names_stay_distinct(self, root):
        media = {
            f"{MSTD}/WhatsApp Images/A.jpg": (b"upper", T0),
            f"{MSTD}/WhatsApp Images/a.jpg": (b"lower", T0),
        }
        run = Run(root, _device(media))
        assert run.rc == 0
        rows = _inventory(run.device_dir)
        paths = {row["local_path"] for row in rows.values()}
        assert len(paths) == 2
        for (root_id, rel), row in rows.items():
            expected = media[f"{MSTD}/{rel}"][0]
            with open(os.path.join(run.device_dir, *row["local_path"].split("/")), "rb") as f:
                assert f.read() == expected


class TestFastRepeat:
    @pytest.mark.parametrize("basis", BASES)
    def test_unchanged_repeat_transfers_and_hashes_no_media(self, root, basis):
        first = _first(root, basis)
        before = _media_tree(first.device_dir)
        recorded = _raw(first.device_dir, "SELECT * FROM media_files")

        second = Run(root, _device())
        assert second.rc == 0
        assert second.snapshot != first.snapshot
        assert second.manifest["summary"]["saved"] == len(_files())
        assert second.media_pulls == [] and second.media_digests == []
        assert second.media_local_hashes == []
        assert len(second.media_other_calls) == len(adb.MEDIA_ROOTS)  # listings only
        assert second.counts["skipped"] == second.counts["discovered"] == len(_media())
        assert second.counts["copied"] == 0
        assert second.media["bytes_transferred"] == 0
        assert "metadata" in second.media["comparison"]
        assert _media_tree(second.device_dir) == before
        assert second.manifest["connection_recheck"] is None  # zero new media is normal
        # Existing records are kept as they were, in either basis.
        rows = _inventory(second.device_dir)
        for old in recorded:
            assert rows[(old["root"], old["rel_path"])] == {"basis": basis, **old}
        assert second.media["inventory_basis"][basis] == len(_media())

    @pytest.mark.parametrize("basis", BASES)
    def test_new_files_added_and_removed_files_kept(self, root, basis):
        first = _first(root, basis)
        recorded = _raw(first.device_dir, "SELECT * FROM media_files")
        removed = f"{MSTD}/.Statuses/0123abcd.jpg"
        media = _media()
        del media[removed]
        new = "WhatsApp Images/IMG-20261129-WA0003.jpg"
        media[f"{MSTD}/{new}"] = (b"synthetic-new", T0)

        run = Run(root, _device(media))
        assert run.rc == 0
        assert (run.counts["copied"], run.counts["retained"]) == (1, 1)
        assert run.counts["skipped"] == len(_media()) - 1
        assert run.media_pulls == [f"{MSTD}/{new}"]
        assert run.media_digests == [] and run.transfer_hashes == []
        assert run.media_local_hashes == []
        with open(_local(run, "whatsapp", ".Statuses/0123abcd.jpg"), "rb") as f:
            assert f.read() == b"synthetic-status"
        rows = _inventory(run.device_dir)
        assert ("whatsapp", ".Statuses/0123abcd.jpg") in rows
        assert rows[("whatsapp", new)]["basis"] == "transfer"
        for old in recorded:
            assert rows[(old["root"], old["rel_path"])] == {"basis": basis, **old}

    @pytest.mark.parametrize("basis", BASES)
    def test_touched_local_copy_is_checked_once(self, root, basis):
        first = _first(root, basis)
        local = _local(first, "whatsapp", IMG)
        st = os.stat(local)
        os.utime(local, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

        second = Run(root, _device())
        assert second.rc == 0
        assert second.media_local_hashes == [local]
        if basis == "verified":  # compared with the recorded digest; no device work
            assert second.media_digests == []
            assert second.counts["skipped"] == len(_media())
        else:  # no recorded digest: one targeted device comparison
            assert second.media_digests == [f"{MSTD}/{IMG}"]
            assert (second.counts["skipped"], second.counts["rechecked"]) == (len(_media()) - 1, 1)
        row = _inventory(second.device_dir)[("whatsapp", IMG)]
        assert (row["basis"], row["sha256"]) == (
            "verified",
            hashlib.sha256(b"synthetic-image-std").hexdigest(),
        )
        third = Run(root, _device())
        assert third.media_local_hashes == [] and third.media_digests == []

    @pytest.mark.parametrize("basis", BASES)
    def test_remote_metadata_change_with_same_content_is_rechecked(self, root, basis):
        first = _first(root, basis)
        media = _media()
        content, _ = media[f"{MSTD}/{IMG}"]
        media[f"{MSTD}/{IMG}"] = (content, "1764399999.0")

        run = Run(root, _device(media))
        assert run.rc == 0
        assert run.counts["rechecked"] == 1
        assert run.media_digests == [f"{MSTD}/{IMG}"] and run.media_pulls == []
        # Only a fast copy needs its local bytes hashed: it has no recorded digest.
        hashed = [] if basis == "verified" else [_local(first, "whatsapp", IMG)]
        assert run.media_local_hashes == hashed
        again = Run(root, _device(media))
        assert again.media_digests == [] and again.media_local_hashes == []


class TestResumedCapture:
    def test_format_1_records_are_kept_and_remaining_media_fast_copied(self, root):
        """As on the real archive: an earlier run saved part of the media with verified digests."""
        media = _media()
        early = dict(list(media.items())[:3])
        first = Run(root, _device(early))
        _make_format_1(first.device_dir)
        legacy = _raw(first.device_dir, "SELECT * FROM media_files")
        conn = sqlite3.connect(os.path.join(first.device_dir, media_inventory.INVENTORY_NAME))
        conn.execute(
            "INSERT INTO media_conflicts (root, rel_path, run_id, detected_at, kind, detail) "
            "VALUES ('whatsapp', 'old.jpg', 'r0', '2026-11-29T00:00:00Z', 'device-differs', 'x')"
        )
        conn.commit()
        conn.close()
        history = _conflicts(first.device_dir)
        before = _media_tree(first.device_dir)

        run = Run(root, _device())
        assert run.rc == 0
        assert (run.counts["skipped"], run.counts["copied"]) == (len(early), len(media) - 3)
        assert sorted(run.media_pulls) == sorted(set(media) - set(early))
        assert run.media_digests == [] and run.media_local_hashes == []
        assert run.transfer_hashes == []
        rows = _inventory(run.device_dir)
        for old in legacy:
            assert rows[(old["root"], old["rel_path"])] == {"basis": "verified", **old}
        assert sum(row["basis"] == "transfer" for row in rows.values()) == len(media) - 3
        assert run.media["inventory_basis"] == {"verified": 3, "transfer": len(media) - 3}
        assert _conflicts(run.device_dir) == history
        tree = _media_tree(run.device_dir)
        assert {k: tree[k] for k in before} == before
        assert _raw(run.device_dir, "SELECT value FROM meta WHERE key = 'format'") == [
            {"value": "2"}
        ]


class TestMediaProblems:
    @pytest.mark.parametrize("invalid", ['quoted "name".jpg', "CON.jpg", "C:stream", "name."])
    def test_unrepresentable_windows_media_reported_without_silent_rename(self, root, invalid):
        rel = f"WhatsApp Images/{invalid}"
        media = _media()
        media[f"{MSTD}/{rel}"] = (b"unsupported name", T0)
        # Exercise the same validation on POSIX runners as on Windows.
        check = capture._capture_path_problem
        with patch(
            "wab_archiver.capture._capture_path_problem",
            side_effect=lambda p: check(p, windows=True),
        ):
            run = Run(root, _device(media))
        assert run.rc == 1 and run.counts["errors"] == 1
        assert run.manifest["status"] == "incomplete"
        assert (f"{MSTD}/{rel}") not in run.media_pulls
        assert ("whatsapp", rel) not in _inventory(run.device_dir)
        assert "source name cannot be represented on Windows" in run.log

    @pytest.mark.parametrize("basis", BASES)
    def test_changed_remote_file_is_conflict_and_previous_bytes_kept(self, root, basis):
        first = _first(root, basis)
        media = _media()
        media[f"{MSTD}/{IMG}"] = (b"synthetic-image-new-version", "1764399999.0")

        run = Run(root, _device(media))
        assert run.rc == 0
        assert run.manifest["database_snapshot_status"] == "complete"
        assert run.media["status"] == "complete-with-conflicts"
        assert run.counts["conflicts"] == 1 and run.media_pulls == []
        with open(_local(run, "whatsapp", IMG), "rb") as f:
            assert f.read() == b"synthetic-image-std"
        assert _inventory(run.device_dir)[("whatsapp", IMG)]["state"] == "conflict"
        (conflict,) = _conflicts(run.device_dir)
        assert conflict["kind"] == "device-differs"
        assert conflict["run_id"] == run.snapshot.name != first.snapshot.name
        assert (
            conflict["remote_digest"] == hashlib.sha256(b"synthetic-image-new-version").hexdigest()
        )
        assert conflict["incoming_saved"] == 0
        assert "CONFLICT whatsapp/" in run.log and "device version not saved" in run.log
        assert run.media["problems"][0]["kind"] == "device-differs"

        again = Run(root, _device(media))  # never silently skipped afterwards
        assert again.rc == 0 and again.counts["conflicts"] == 1
        assert len(_conflicts(run.device_dir)) == 2

    @pytest.mark.parametrize("basis", BASES)
    def test_locally_modified_copy_is_conflict_and_left_alone(self, root, basis):
        first = _first(root, basis)
        local = _local(first, "whatsapp", IMG)
        with open(local, "wb") as f:
            f.write(b"edited locally")

        run = Run(root, _device())
        assert run.rc == 1
        assert run.counts["conflicts"] == 1 and run.media_pulls == []
        assert run.media_digests == []  # the recorded digest or size shows it locally
        with open(local, "rb") as f:
            assert f.read() == b"edited locally"
        assert _conflicts(run.device_dir)[0]["kind"] == "local-modified"

    @pytest.mark.parametrize("basis", BASES)
    def test_missing_local_copy_is_restored_when_device_matches(self, root, basis):
        first = _first(root, basis)
        local = _local(first, "whatsapp", IMG)
        os.remove(local)

        run = Run(root, _device())
        assert run.rc == 0
        assert run.counts["restored"] == 1
        assert run.media_pulls == [f"{MSTD}/{IMG}"]
        with open(local, "rb") as f:
            assert f.read() == b"synthetic-image-std"
        row = _inventory(run.device_dir)[("whatsapp", IMG)]
        assert row["basis"] == basis
        if basis == "verified":  # restored only with the recorded content
            assert run.media_digests == [f"{MSTD}/{IMG}"]
            assert row["verified_run"] == run.snapshot.name
        else:  # a fast copy again
            assert run.media_digests == [] and run.transfer_hashes == []
            assert (row["sha256"], row["verified_run"]) == (None, None)

    @pytest.mark.parametrize("basis", BASES)
    def test_missing_local_copy_with_same_metadata_but_other_content(self, root, basis):
        first = _first(root, basis)
        local = _local(first, "whatsapp", IMG)
        os.remove(local)
        media = _media()
        media[f"{MSTD}/{IMG}"] = (b"synthetic-image-xxx", T0)  # same size and mtime

        run = Run(root, _device(media))
        if basis == "verified":  # the recorded digest shows the difference
            assert run.rc == 1
            assert run.counts["restored"] == 0 and run.counts["conflicts"] == 1
            assert not os.path.exists(local)
            assert _conflicts(run.device_dir)[0]["kind"] == "missing-local-differs"
        else:  # a fast copy only has metadata: restored as an unverified fast copy again
            assert run.rc == 0 and run.counts["restored"] == 1
            row = _inventory(run.device_dir)[("whatsapp", IMG)]
            assert (row["basis"], row["sha256"]) == ("transfer", None)

    def test_missing_fast_copy_is_not_restored_from_changed_device_file(self, root):
        first = Run(root, _device())
        local = _local(first, "whatsapp", IMG)
        os.remove(local)
        media = _media()
        media[f"{MSTD}/{IMG}"] = (b"synthetic-image-std", "1764399999.0")  # new mtime

        run = Run(root, _device(media))
        assert run.rc == 1
        assert run.counts["restored"] == 0 and run.counts["conflicts"] == 1
        assert run.media_pulls == [] and run.media_digests == []
        assert not os.path.exists(local)
        assert _conflicts(run.device_dir)[0]["kind"] == "missing-local-differs"

    @pytest.mark.parametrize("gone", ["absent-from-phone", "listing-failed"])
    def test_conflicting_fast_copy_without_device_file_stays_reported(self, root, gone):
        first = Run(root, _device())
        media = _media()
        media[f"{MSTD}/{IMG}"] = (b"synthetic-image-new-version", "1764399999.0")
        assert Run(root, _device(media)).counts["conflicts"] == 1
        del media[f"{MSTD}/{IMG}"]
        device = _device(media)
        if gone == "listing-failed":
            device.fail_listing = {MSTD}

        run = Run(root, device)
        assert run.rc == 1
        assert run.counts["unverified"] == 1 and run.counts["conflicts"] == 0
        (problem,) = [p for p in run.media["problems"] if p["kind"] == "unverified"]
        assert problem["relative_path"] == IMG
        assert "earlier conflict unresolved" in problem["detail"]
        assert any("fast-copied" in r for r in run.manifest["incomplete_reasons"])
        assert run.media_local_hashes == [] and run.media_digests == []  # no mass hashing
        assert _inventory(run.device_dir)[("whatsapp", IMG)]["state"] == "conflict"
        assert len(_conflicts(run.device_dir)) == 1  # history kept, nothing new invented
        with open(_local(first, "whatsapp", IMG), "rb") as f:
            assert f.read() == b"synthetic-image-std"

    def test_inventory_basis_counts_only_persisted_rows(self, root):
        real_save = media_inventory.save_file

        def failing_save(conn, row):
            if row["rel_path"] == PTT:
                raise sqlite3.OperationalError("disk I/O error")
            real_save(conn, row)

        with patch("wab_archiver.media_inventory.save_file", side_effect=failing_save):
            run = Run(root, _device())
        assert run.rc == 1 and run.counts["errors"] == 1
        assert os.path.exists(_local(run, "whatsapp", PTT))  # published bytes are kept
        rows = _inventory(run.device_dir)
        assert ("whatsapp", PTT) not in rows and len(rows) == len(_media()) - 1
        assert run.media["inventory_basis"] == {"verified": 0, "transfer": len(rows)}

        again = Run(root, _device())  # the unindexed copy is adopted by a targeted check
        assert again.rc == 0 and again.counts["adopted"] == 1 and again.media_pulls == []

    def test_missing_local_copy_absent_from_device_is_an_error(self, root):
        first = Run(root, _device())
        os.remove(_local(first, "whatsapp", IMG))
        media = _media()
        del media[f"{MSTD}/{IMG}"]

        run = Run(root, _device(media))
        assert run.rc == 1
        assert run.counts["errors"] == 1 and run.counts["retained"] == 1
        assert ("whatsapp", IMG) in _inventory(run.device_dir)

    @pytest.mark.parametrize("failure", ["inaccessible", "failed"])
    def test_unavailable_media_listing_is_incomplete_and_keeps_files(self, root, failure):
        first = Run(root, _device())
        before = _media_tree(first.device_dir)
        device = _device()
        if failure == "inaccessible":
            device.denied = {MSTD}
        else:
            device.fail_listing = {MSTD}

        run = Run(root, device)
        assert run.rc == 1
        assert run.manifest["database_snapshot_status"] == "complete"
        status = {r["id"]: r["status"] for r in run.media["roots"]}["whatsapp"]
        assert status == failure
        # The whatsapp root's files are kept but not compared: absence is not confirmed.
        assert (run.counts["unlisted"], run.counts["retained"]) == (5, 0)
        assert any(
            r.startswith("media whatsapp: listing") for r in run.manifest["incomplete_reasons"]
        )
        assert _media_tree(run.device_dir) == before

    @pytest.mark.parametrize(
        "hook",
        [
            lambda data: (data[:3], 1, b"adb: error: protocol fault"),
            lambda data: (data[:3], 0, b""),
        ],
        ids=["interrupted", "truncated-reported-success"],
    )
    def test_bad_media_transfer_is_not_saved_and_recovers_later(self, root, hook):
        target = f"{MSTD}/{PTT}"
        device = _device()
        device.pull_hook = lambda remote, data: hook(data) if remote == target else None

        run = Run(root, device)
        assert run.rc == 1
        assert run.manifest["database_snapshot_status"] == "complete"
        assert run.counts["errors"] == 1 and run.counts["copied"] == len(_media()) - 1
        assert not os.path.exists(_local(run, "whatsapp", PTT))
        assert ("whatsapp", PTT) not in _inventory(run.device_dir)
        assert run.media["bytes_transferred"] > sum(len(c) for c, _ in _media().values()) - 13
        assert run.media_digests == []

        again = Run(root, _device())
        assert again.rc == 0 and again.media_pulls == [target]

    def test_same_size_transfer_corruption_is_found_only_by_verify_media(self, root):
        target = f"{MSTD}/{PTT}"
        device = _device()
        device.pull_hook = lambda remote, data: (
            (bytes([data[0] ^ 1]) + data[1:], 0, b"") if remote == target else None
        )

        run = Run(root, device)
        # Accepted on transfer success and size, and recorded as exactly that.
        assert run.rc == 0 and run.counts["copied"] == len(_media())
        row = _inventory(run.device_dir)[("whatsapp", PTT)]
        assert (row["basis"], row["sha256"]) == ("transfer", None)

        verify = Run(root, _device(), verify=True)
        assert verify.rc == 0
        assert verify.counts["conflicts"] == 1 and verify.counts["verified"] == len(_media()) - 1
        assert _conflicts(verify.device_dir)[-1]["kind"] == "device-differs"
        with open(_local(verify, "whatsapp", PTT), "rb") as f:
            assert f.read() == bytes([b"s"[0] ^ 1]) + b"ynthetic-ptt"  # kept, not replaced
        assert verify.media["inventory_basis"] == {"verified": len(_media()) - 1, "transfer": 1}

    def test_unindexed_local_file_is_adopted_only_if_equal(self, root):
        device_dir = root / "sources" / "phone-a"
        same = _local(device_dir, "whatsapp", IMG)
        other = _local(device_dir, "whatsapp", SENT)
        for path, content in ((same, b"synthetic-image-std"), (other, b"unrelated bytes")):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(content)

        run = Run(root, _device())
        assert run.rc == 0
        assert (run.counts["adopted"], run.counts["conflicts"]) == (1, 1)
        assert f"{MSTD}/{IMG}" not in run.media_pulls
        with open(other, "rb") as f:
            assert f.read() == b"unrelated bytes"
        rows = _inventory(run.device_dir)
        assert ("whatsapp", IMG) in rows and ("whatsapp", SENT) not in rows
        assert rows[("whatsapp", IMG)]["basis"] == "verified"  # by its targeted comparison
        assert _conflicts(run.device_dir)[0]["kind"] == "unindexed-local-differs"

    def test_keyboard_interrupt_keeps_snapshot_and_saved_media(self, root):
        pulls = []

        def hook(remote, data):
            if remote.startswith(MSTD):
                pulls.append(remote)
                if len(pulls) == 2:
                    raise KeyboardInterrupt
            return None

        device = _device()
        device.pull_hook = hook
        run = Run(root, device)
        assert run.rc == 130
        assert run.manifest["database_snapshot_status"] == "complete"
        assert run.manifest["contacts"]["status"] == "saved"
        assert run.media["status"] == "incomplete"
        assert run.counts["copied"] == 1
        assert run.counts["not_processed"] == len(_media()) - 1
        assert len(_inventory(run.device_dir)) == 1

        again = Run(root, _device())  # the resumed capture uses the fast transfer too
        assert again.rc == 0 and again.counts["copied"] == len(_media()) - 1
        assert again.counts["skipped"] == 1
        assert again.media_digests == [] and again.transfer_hashes == []

    def test_lost_device_stops_media_pass(self, root):
        calls = []

        def hook(remote, data):
            if remote.startswith(MSTD):
                calls.append(remote)
                if len(calls) == 2:
                    return b"", 1, b"adb: no devices/emulators found"
            return None

        device = _device()
        device.pull_hook = hook
        run = Run(root, device)
        assert run.rc == 1
        assert run.counts["copied"] == 1
        assert run.counts["not_processed"] == len(_media()) - 1
        assert any("device lost" in (p["detail"] or "") for p in run.media["problems"])


class TestVerifyMedia:
    @pytest.mark.parametrize("basis", BASES)
    def test_verify_detects_device_change_that_fast_mode_misses(self, root, basis):
        _first(root, basis)
        media = _media()
        media[f"{MSTD}/{IMG}"] = (b"synthetic-image-XYZ", T0)  # same size, same mtime

        fast = Run(root, _device(media))
        assert fast.rc == 0 and fast.counts["skipped"] == len(_media())

        verify = Run(root, _device(media), verify=True)
        assert verify.rc == 0
        assert verify.media["mode"] == "verify" and "content" in verify.media["comparison"]
        assert verify.counts["conflicts"] == 1
        assert verify.counts["verified"] == len(_media()) - 1
        assert len(verify.media_digests) == len(_media()) and verify.media_pulls == []
        assert len(verify.media_local_hashes) == len(_media())
        with open(_local(verify, "whatsapp", IMG), "rb") as f:
            assert f.read() == b"synthetic-image-std"
        assert "full content verification" in verify.log
        # Fast copies that matched the device are now verified records.
        unverified = 0 if basis == "verified" else 1
        assert verify.media["inventory_basis"] == {
            "verified": len(_media()) - unverified,
            "transfer": unverified,
        }

        after = Run(root, _device(media))  # the found conflict is not skipped on metadata
        assert after.rc == 0 and after.counts["conflicts"] == 1
        assert after.media_digests == [f"{MSTD}/{IMG}"]

    @pytest.mark.parametrize("prior", ["none", *BASES])
    def test_verify_mode_accepts_new_media_only_after_device_verification(self, root, prior):
        media = _media()
        early = dict(list(media.items())[:3]) if prior != "none" else {}
        if early:
            _first(root, prior, early)
        corrupt = f"{MBIZ}/WhatsApp Business Images/IMG-20261128-WA0001.jpg"  # always new
        device = _device()
        device.pull_hook = lambda remote, data: (
            (bytes([data[0] ^ 1]) + data[1:], 0, b"") if remote == corrupt else None
        )

        verify = Run(root, device, verify=True)
        new = set(media) - set(early)
        assert verify.rc == 1
        assert sorted(verify.media_pulls) == sorted(new)
        assert verify.counts["copied"] == len(new) - 1 and verify.counts["errors"] == 1
        assert sorted(verify.media_digests) == sorted(media)  # each file compared once
        assert len(verify.transfer_hashes) == len(new)
        rows = _inventory(verify.device_dir)
        assert _root_rel(corrupt) not in rows
        assert not os.path.exists(_local(verify, *_root_rel(corrupt)))
        for remote, (content, _) in media.items():
            if remote != corrupt:
                row = rows[_root_rel(remote)]
                assert (row["basis"], row["sha256"]) == (
                    "verified",
                    hashlib.sha256(content).hexdigest(),
                )
        assert verify.media["inventory_basis"] == {"verified": len(media) - 1, "transfer": 0}

        again = Run(root, _device())  # an ordinary run fast-copies the rejected file
        assert again.rc == 0 and again.media_pulls == [corrupt] and again.media_digests == []

    def test_verify_mode_without_digest_tool_saves_no_unverified_new_media(self, root):
        device = _device()
        device.digest_tools = set()
        verify = Run(root, device, verify=True)
        assert verify.rc == 1
        assert verify.counts["copied"] == 0 and verify.counts["errors"] == len(_media())
        assert verify.media_pulls == [] and _inventory(verify.device_dir) == {}

    @pytest.mark.parametrize("corrupt", [False, True], ids=["intact", "same-size-corrupt"])
    def test_verify_mode_restores_fast_copy_only_after_device_verification(self, root, corrupt):
        first = Run(root, _device())
        local = _local(first, "whatsapp", IMG)
        os.remove(local)
        device = _device()
        if corrupt:
            device.pull_hook = lambda remote, data: (
                (bytes([data[0] ^ 1]) + data[1:], 0, b"") if remote == f"{MSTD}/{IMG}" else None
            )

        verify = Run(root, device, verify=True)
        assert verify.media_pulls == [f"{MSTD}/{IMG}"]
        assert f"{MSTD}/{IMG}" in verify.media_digests
        row = _inventory(verify.device_dir)[("whatsapp", IMG)]
        if corrupt:
            assert verify.rc == 1
            assert verify.counts["restored"] == 0 and verify.counts["errors"] == 1
            assert not os.path.exists(local)
            assert (row["basis"], row["sha256"], row["state"]) == ("transfer", None, "ok")
        else:
            assert verify.rc == 0 and verify.counts["restored"] == 1
            assert (row["basis"], row["sha256"], row["verified_run"]) == (
                "verified",
                hashlib.sha256(b"synthetic-image-std").hexdigest(),
                verify.snapshot.name,
            )
            with open(local, "rb") as f:
                assert f.read() == b"synthetic-image-std"

    @pytest.mark.parametrize("basis", BASES)
    def test_verify_detects_local_corruption_with_preserved_metadata(self, root, basis):
        first = _first(root, basis)
        local = _local(first, "whatsapp", IMG)
        st = os.stat(local)
        with open(local, "r+b") as f:
            f.write(b"X")
        os.utime(local, ns=(st.st_atime_ns, st.st_mtime_ns))
        # Without a recorded digest a mismatch cannot be attributed to either side.
        kind = "local-modified" if basis == "verified" else "device-differs"

        assert Run(root, _device()).rc == 0  # metadata comparison cannot see it
        verify = Run(root, _device(), verify=True)
        assert verify.rc == (1 if basis == "verified" else 0)
        assert _conflicts(verify.device_dir)[-1]["kind"] == kind
        with open(local, "rb") as f:
            assert f.read().startswith(b"X")

        # A later fast run must not clear it just because the device still matches.
        after = Run(root, _device())
        assert after.rc == (1 if basis == "verified" else 0)
        assert after.media_local_hashes == [local]
        assert after.media_digests == ([] if basis == "verified" else [f"{MSTD}/{IMG}"])
        assert _conflicts(after.device_dir)[-1]["kind"] == kind
        assert _inventory(after.device_dir)[("whatsapp", IMG)]["state"] == "conflict"

    @pytest.mark.parametrize("basis", BASES)
    def test_verify_checks_retained_files_locally_only(self, root, basis):
        _first(root, basis)
        media = _media()
        del media[f"{MLEG}/{IMG}"]

        verify = Run(root, _device(media), verify=True)
        retained = _local(verify, "legacy-whatsapp", IMG)
        assert verify.counts["verified"] == len(media)
        assert f"{MLEG}/{IMG}" not in verify.media_digests
        if basis == "verified":
            assert verify.rc == 0
            assert (verify.counts["retained"], verify.counts["local_only_checked"]) == (1, 1)
            assert retained in verify.media_local_hashes
        else:  # a fast copy without a digest cannot be checked without its device file
            assert verify.rc == 1
            assert (verify.counts["retained"], verify.counts["unverified"]) == (1, 1)
            assert verify.counts["local_only_checked"] == 0
            assert retained not in verify.media_local_hashes
            (problem,) = [p for p in verify.media["problems"] if p["kind"] == "unverified"]
            assert problem["relative_path"] == IMG and "not on the device" in problem["detail"]
            assert any("fast-copied" in r for r in verify.manifest["incomplete_reasons"])
            with open(retained, "rb") as f:
                assert f.read() == b"synthetic-image-std"

        fast = Run(root, _device(media))
        assert fast.rc == 0 and fast.media_digests == [] and fast.media_local_hashes == []

    @pytest.mark.parametrize("unavailable", ["digest-fails", "no-digest-tool"])
    def test_local_corruption_is_kept_when_device_digest_unavailable(self, root, unavailable):
        first = _first(root, "verified")
        local = _local(first, "whatsapp", IMG)
        st = os.stat(local)
        with open(local, "r+b") as f:
            f.write(b"X")
        os.utime(local, ns=(st.st_atime_ns, st.st_mtime_ns))

        device = _device()
        if unavailable == "digest-fails":
            device.digest_fail = {f"{MSTD}/{IMG}"}
        else:
            device.digest_tools = set()
        verify = Run(root, device, verify=True)
        assert verify.rc == 1
        assert _conflicts(verify.device_dir)[-1]["kind"] == "local-modified"
        assert _inventory(verify.device_dir)[("whatsapp", IMG)]["state"] == "conflict"

        after = Run(root, _device())  # fast repeat: not skipped on metadata
        assert after.rc == 1
        assert after.media_local_hashes == [local]
        assert after.counts["conflicts"] == 1
        with open(local, "rb") as f:
            assert f.read().startswith(b"X")

    @pytest.mark.parametrize("unavailable", ["digest-fails", "no-digest-tool"])
    def test_fast_copy_without_device_evidence_is_not_declared_verified(self, root, unavailable):
        first = Run(root, _device())
        damaged = _local(first, "whatsapp", IMG)
        st = os.stat(damaged)
        with open(damaged, "r+b") as f:
            f.write(b"X")
        os.utime(damaged, ns=(st.st_atime_ns, st.st_mtime_ns))
        with open(_local(first, "whatsapp", SENT), "r+b") as f:
            f.truncate(3)

        device = _device()
        if unavailable == "digest-fails":
            device.digest_fail = {f"{MSTD}/{IMG}"}
        else:
            device.digest_tools = set()
        verify = Run(root, device, verify=True)
        assert verify.rc == 1
        rows = _inventory(verify.device_dir)
        # A changed size is a known local failure, even without the device.
        (conflict,) = _conflicts(verify.device_dir)
        assert (conflict["rel_path"], conflict["kind"]) == (SENT, "local-modified")
        assert rows[("whatsapp", SENT)]["state"] == "conflict"
        # Same-size damage needs device evidence: reported, but neither verified nor cleared.
        assert (rows[("whatsapp", IMG)]["basis"], rows[("whatsapp", IMG)]["state"]) == (
            "transfer",
            "ok",
        )
        assert any(
            p["kind"] == "error" and p["relative_path"] == IMG for p in verify.media["problems"]
        )
        expected_verified = len(_media()) - 2 if unavailable == "digest-fails" else 0
        assert verify.counts["verified"] == expected_verified

    @pytest.mark.parametrize("listing", ["absent-from-phone", "listing-failed"])
    def test_verify_reports_unindexed_retained_file(self, root, listing):
        first = Run(root, _device())
        rel = ".Statuses/0123abcd.jpg"
        local = _local(first, "whatsapp", rel)
        # As if the inventory write had failed after publication.
        conn = sqlite3.connect(os.path.join(first.device_dir, media_inventory.INVENTORY_NAME))
        conn.execute("DELETE FROM media_files WHERE root = 'whatsapp' AND rel_path = ?", (rel,))
        conn.commit()
        conn.close()
        with open(os.path.join(os.path.dirname(local), ".DS_Store"), "wb") as f:
            f.write(b"finder")
        media = _media()
        del media[f"{MSTD}/{rel}"]
        device = _device(media)
        if listing == "listing-failed":
            device.fail_listing = {MSTD}

        fast = Run(root, _device(media))  # fast mode does no local tree scan
        assert fast.rc == 0 and fast.counts["unindexed"] == 0
        assert fast.media_local_hashes == []

        verify = Run(root, device, verify=True)
        assert verify.rc == 1
        assert verify.counts["unindexed"] == 1
        (problem,) = [p for p in verify.media["problems"] if p["kind"] == "unindexed"]
        assert problem["relative_path"] == f"media/whatsapp/Media/{rel}"
        if listing == "absent-from-phone":
            assert "no matching device file" in problem["detail"]
            assert verify.counts["unverified"] == 0
        else:
            assert "device listing failed" in problem["detail"]
            unlisted = len([m for m in media if m.startswith(MSTD)])
            assert verify.counts["unlisted"] == unlisted
            # Unlisted fast copies have neither a digest nor a device file to compare.
            assert verify.counts["unverified"] == unlisted
        assert any("not verified" in r for r in verify.manifest["incomplete_reasons"])
        with open(local, "rb") as f:
            assert f.read() == b"synthetic-status"


class TestInventory:
    _ROW = {
        "root": "whatsapp",
        "rel_path": "a.jpg",
        "local_path": "media/whatsapp/Media/a.jpg",
        "size": 1,
        "sha256": "0" * 64,
        "md5": None,
        "remote_size": 1,
        "remote_mtime": T0,
        "local_mtime_ns": 1,
        "state": "ok",
        "first_run": "r1",
        "verified_run": "r1",
    }

    def test_reopen_keeps_rows_and_rejects_unknown_format(self, tmp_path):
        conn = media_inventory.open_inventory(str(tmp_path))
        media_inventory.save_file(conn, {**self._ROW, "basis": "verified"})
        conn.commit()
        conn.execute("UPDATE meta SET value = '99' WHERE key = 'format'")
        conn.commit()
        conn.close()
        with pytest.raises(RuntimeError, match="Unsupported media inventory format"):
            media_inventory.open_inventory(str(tmp_path))

    def test_format_1_is_upgraded_in_place_keeping_rows_and_conflicts(self, tmp_path):
        conn = sqlite3.connect(tmp_path / media_inventory.INVENTORY_NAME)
        conn.executescript(_FORMAT_1_SCHEMA)
        conn.execute("INSERT INTO meta VALUES ('format', '1')")
        conn.execute(
            "INSERT INTO media_files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(self._ROW[c] for c in self._ROW),
        )
        conn.execute(
            "INSERT INTO media_conflicts (root, rel_path, run_id, detected_at, kind) "
            "VALUES ('whatsapp', 'a.jpg', 'r1', 't', 'device-differs')"
        )
        conn.commit()
        conn.close()

        conn = media_inventory.open_inventory(str(tmp_path))
        assert media_inventory.load_files(conn) == {
            ("whatsapp", "a.jpg"): {**self._ROW, "basis": "verified"}
        }
        fast = {
            **self._ROW,
            "rel_path": "b.jpg",
            "local_path": "media/whatsapp/Media/b.jpg",
            "sha256": None,
            "basis": "transfer",
            "verified_run": None,
        }
        media_inventory.save_file(conn, fast)
        conn.commit()
        conn.close()

        conn = media_inventory.open_inventory(str(tmp_path))  # reopening is a no-op
        assert media_inventory.load_files(conn)[("whatsapp", "b.jpg")] == fast
        assert len(media_inventory.load_files(conn)) == 2
        conn.close()
        assert _raw(tmp_path, "SELECT value FROM meta") == [{"value": "2"}]
        assert len(_conflicts(tmp_path)) == 1
        tables = _raw(tmp_path, "SELECT name FROM sqlite_master WHERE type = 'table'")
        assert {t["name"] for t in tables} == {
            "meta",
            "media_files",
            "media_conflicts",
            "sqlite_sequence",
        }
