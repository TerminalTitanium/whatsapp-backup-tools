"""Independent capture of an Android device's backups, contacts and media (WAB-01/02).

`wab-archiver capture --root <root> --device <label>` saves every accessible
file from the WhatsApp database directories in shared storage, plus the
available contacts, into a new UTC-named snapshot under <root>/sources/<label>/.
In the same session it brings the device's cumulative media collection
(sources/<label>/media/<root-id>/Media/...) up to date. No key, account choice
or archive is involved, and the device is only read.

Database entry statuses in manifest.json:
  saved        size and same-algorithm device/local digests matched, and the
               device directory was unchanged after the capture
  unconfirmed  bytes verified at transfer and kept, but the device file changed
               or disappeared during the capture, or the after-capture check
               could not run
  failed       transfer failed or could not be verified; nothing is kept
  missed       seen on the device but never transferred
Any status other than `saved`, a failed or inaccessible listing, or a missing
contacts export makes the database snapshot `incomplete`.

Media is tracked in media-inventory.db (see media_inventory). New media is
copied with the fast transfer (adb pull, then the expected size) and recorded
with basis 'transfer': no digest is taken, so equal content is not claimed.
Fast mode skips a file whose remote and local metadata still match its
inventory record and compares only suspect files by digest; --verify-media
compares content instead. Media conflicts, errors, unverifiable files or failed
listings make the run `incomplete` but leave the database snapshot usable.
"""

import hashlib
import json
import logging
import logging.handlers
import os
import posixpath
import re
import shutil
import stat
import sys
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

from . import adb_extractor as adb
from . import contact_store
from . import media_inventory as inventory
from .progress import ProgressReporter

_LOGGER_NAME = "wab_archiver.capture"
_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_MANIFEST_FORMAT = 1
_OK_ROOT_STATES = ("listed", "absent")
_EXIT_INTERRUPTED = 130


class CaptureError(Exception):
    """A problem that prevents a capture from starting."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: str, data: dict) -> None:
    """Write JSON through a temporary file so readers never see a partial document."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _hash_file(path: str, algorithms: set[str]) -> dict[str, str]:
    """Hash a file once for all requested algorithms."""
    hashers = {name: hashlib.new(name) for name in algorithms}
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            for h in hashers.values():
                h.update(chunk)
    return {name: h.hexdigest() for name, h in hashers.items()}


def _path_key(path: str) -> str:
    """Comparison key matching macOS case- and normalization-insensitive file names."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", path).casefold())


def _unique_path(base: str, taken: set[str]) -> str:
    """Return base, or base~N if its _path_key is already taken."""
    candidate, n = base, 2
    while _path_key(candidate) in taken:
        candidate, n = f"{base}~{n}", n + 1
    return candidate


def _is_safe_relative(rel: str) -> bool:
    return not any(part in ("", ".", "..") for part in rel.split("/"))


def _capture_path_problem(rel: str, *, windows: bool = os.name == "nt") -> str | None:
    """Reject names the destination cannot represent rather than silently renaming."""
    if not _is_safe_relative(rel):
        return "unsafe relative path"
    if windows and any(
        part.endswith((" ", "."))
        or PureWindowsPath(part).is_reserved()
        or any(c in '<>:"\\|?*' or ord(c) < 32 for c in part)
        for part in rel.split("/")
    ):
        return "source name cannot be represented on Windows"
    return None


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    size = n / 1024
    for unit in ("KB", "MB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _is_within(path: str, parent: str) -> bool:
    path, parent = os.path.realpath(path), os.path.realpath(parent)
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:  # different drives on Windows
        return False


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _start_logging(debug: bool) -> tuple[logging.Logger, logging.handlers.MemoryHandler]:
    """Log to the console now; buffer records until the run's log file exists."""
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter(_LOG_FORMAT)
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(formatter)
    buffer = logging.handlers.MemoryHandler(capacity=100_000, flushLevel=logging.CRITICAL + 1)
    logger.addHandler(console)
    logger.addHandler(buffer)
    return logger, buffer


def _attach_log_file(logger, buffer, log_path: str) -> None:
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logger.level)
    fh.setFormatter(logging.Formatter(_LOG_FORMAT))
    buffer.setTarget(fh)
    buffer.flush()
    logger.removeHandler(buffer)
    logger.addHandler(fh)


def _stop_logging(logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


# ---------------------------------------------------------------------------
# Device folder and association
# ---------------------------------------------------------------------------


def _resolve_device_dir(root: str, label: str) -> str:
    if not _LABEL_RE.match(label):
        raise CaptureError(
            f"Invalid device label {label!r}: use 1-64 letters, digits, '.', '_' or '-', "
            "starting with a letter or digit."
        )
    if not os.path.isdir(root):
        raise CaptureError(f"Archive root does not exist or is not a directory: {root}")
    root = os.path.abspath(root)
    if _is_within(root, _APP_DIR):
        raise CaptureError(
            f"Archive root {root} is inside the application directory {_APP_DIR}; "
            "keep captured data outside the code checkout."
        )
    sources = os.path.join(root, "sources")
    if os.path.isdir(sources):
        for name in os.listdir(sources):
            if name != label and _path_key(name) == _path_key(label):
                raise CaptureError(
                    f"Device label {label!r} differs only in case from existing folder "
                    f"{name!r}; use the existing label or a distinct one."
                )
    return os.path.join(sources, label)


def _ensure_device_association(
    device_dir: str, label: str, identity: dict, now: datetime, logger
) -> str:
    """Create device.json for a new label, or refuse a known contradictory identity.

    Returns the basis of the association: 'serial' when the persistent serial was
    compared and matched, otherwise 'confirmed-label' (the operator-confirmed
    --device label is relied on; device.json is not changed).
    """
    path = os.path.join(device_dir, "device.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
        except (OSError, ValueError) as e:
            raise CaptureError(f"Cannot read {path}: {e}") from e
        stored_identity = stored.get("identity") or {}
        known = [k for k, v in stored_identity.items() if v and identity.get(k)]
        differing = sorted(k for k in known if identity[k] != stored_identity[k])
        if stored.get("label") != label or differing:
            raise CaptureError(
                f"Device label {label!r} is associated with a different device "
                f"(differs: {', '.join(differing) or 'label'}). "
                "Use another --device label for this phone."
            )
        if "serialno" in known:
            logger.info(f"Device label {label!r}: serial number matches the recorded device.")
            return "serial"
        logger.warning(
            f"Device serial number not available for comparison; relying on the "
            f"operator-confirmed label {label!r} (compared: {', '.join(sorted(known)) or 'none'})."
        )
        return "confirmed-label"

    snapshots = os.path.join(device_dir, "snapshots")
    if os.path.isdir(snapshots) and os.listdir(snapshots):
        raise CaptureError(
            f"{path} is missing but {snapshots} is not empty; restore device.json "
            "before capturing into this folder."
        )
    _warn_identity_reused(os.path.dirname(device_dir), label, identity, logger)
    os.makedirs(device_dir, exist_ok=True)
    _write_json(
        path,
        {
            "format": _MANIFEST_FORMAT,
            "label": label,
            "identity": identity,
            "created_at": _iso(now),
        },
    )
    logger.info(f"Registered new device folder {device_dir}")
    if identity.get("serialno"):
        return "serial"
    logger.warning(f"Device serial number unavailable; relying on the confirmed label {label!r}.")
    return "confirmed-label"


def _warn_identity_reused(sources: str, label: str, identity: dict, logger) -> None:
    serial = identity.get("serialno")
    if not serial or not os.path.isdir(sources):
        return
    for name in sorted(os.listdir(sources)):
        if name == label:
            continue
        try:
            with open(os.path.join(sources, name, "device.json"), encoding="utf-8") as f:
                other = json.load(f)
        except (OSError, ValueError):
            continue
        if (other.get("identity") or {}).get("serialno") == serial:
            logger.warning(
                f"This phone is already registered as device {name!r}; "
                f"captures under {label!r} will be kept separately."
            )


def _allocate_run(device_dir: str, now: datetime) -> str:
    """Create a unique snapshot directory and matching log directory; return the run id."""
    snapshots = os.path.join(device_dir, "snapshots")
    logs = os.path.join(device_dir, "logs")
    os.makedirs(snapshots, exist_ok=True)
    os.makedirs(logs, exist_ok=True)
    base = now.strftime("%Y-%m-%dT%H%M%SZ")
    for n in range(1, 1000):
        name = base if n == 1 else f"{base}-{n}"
        if os.path.lexists(os.path.join(logs, name)):
            continue
        try:
            os.mkdir(os.path.join(snapshots, name))
        except FileExistsError:
            continue
        os.mkdir(os.path.join(logs, name))
        return name
    raise CaptureError(f"Could not allocate a unique snapshot name for {base}")


# ---------------------------------------------------------------------------
# Verified transfer (shared by databases and media)
# ---------------------------------------------------------------------------


class _TransferError(Exception):
    """A transfer that must not be published; carries any evidence collected."""

    def __init__(self, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.evidence = evidence


def _pull_verified(
    remote: str,
    expected_size: int,
    tmp: str,
    digest_tool: tuple[str, str] | None,
    logger,
    counters: dict | None = None,
) -> tuple[int, dict[str, str], dict]:
    """Pull remote to tmp and check size and same-algorithm device/local digests.

    Returns (size, local digests incl. sha256, evidence). tmp is left for the
    caller to publish or remove. counters["pulls"] and ["device_digests"] are
    incremented if given.
    """
    if digest_tool is None:
        raise _TransferError("no device digest tool; cannot verify transfer")
    algorithm, binary = digest_tool
    timeout = adb.transfer_timeout(expected_size)
    if counters is not None:
        counters["pulls"] += 1
    adb.pull_remote_file(remote, tmp, logger, timeout)
    size = os.path.getsize(tmp)
    digests = _hash_file(tmp, {"sha256", algorithm})
    if counters is not None:
        counters["device_digests"] += 1
    device_digest = adb.remote_file_digest(remote, binary, logger, timeout)
    evidence = {
        "algorithm": algorithm,
        "device_tool": binary,
        "device_digest": device_digest,
        "local_digest": digests[algorithm],
        "verified_at": _iso(_utcnow()),
    }
    if size != expected_size:
        raise _TransferError(f"size mismatch: device {expected_size} B, local {size} B", evidence)
    if device_digest != digests[algorithm]:
        raise _TransferError(f"{algorithm} mismatch between device and local copy", evidence)
    return size, digests, evidence


def _pull_checked(
    remote: str, expected_size: int, tmp: str, logger, counters: dict | None = None
) -> int:
    """Fast transfer, as in upstream pull_media: adb pull must succeed with the expected size.

    No digest is taken on either side, so same-size corruption is not detected.
    counters["pulls"] is incremented if given.
    """
    if counters is not None:
        counters["pulls"] += 1
    adb.pull_remote_file(remote, tmp, logger, adb.transfer_timeout(expected_size))
    if not os.path.isfile(tmp):
        raise _TransferError("adb pull reported success but wrote no file")
    size = os.path.getsize(tmp)
    if size != expected_size:
        raise _TransferError(f"size mismatch: device {expected_size} B, local {size} B")
    return size


def _publish(tmp: str, final: str, label: str) -> None:
    """Move a verified temporary file into place; never replace an existing path."""
    if os.path.lexists(final):
        raise _TransferError(f"local path already exists: {label}")
    os.makedirs(os.path.dirname(final), exist_ok=True)
    os.replace(tmp, final)


def _failure_reason(e: Exception) -> str:
    stderr = getattr(e, "stderr", None)
    reason = adb._classify_adb_error(stderr.decode(errors="replace")) if stderr else ""
    return reason or str(e) or type(e).__name__


# ---------------------------------------------------------------------------
# Database transfer
# ---------------------------------------------------------------------------


def _new_record(root_id: str, remote_dir: str, remote_path: str, size: int, mtime: str) -> dict:
    return {
        "root": root_id,
        "original_path": remote_path,
        "relative_path": remote_path[len(remote_dir.rstrip("/")) + 1 :],
        "local_path": None,
        "remote": {"size": size, "mtime": mtime},
        "size": None,
        "sha256": None,
        "transfer": None,
        "status": "pending",
        "reason": None,
    }


def _assign_local_paths(records: list[dict]) -> None:
    """Give each file a distinct snapshot path, suffixing names that collide on macOS."""
    taken = set()
    for rec in records:
        problem = _capture_path_problem(rec["relative_path"])
        if problem:
            rec["status"], rec["reason"] = "failed", problem
            continue
        base = posixpath.join("databases", rec["root"], rec["relative_path"])
        rec["local_path"] = _unique_path(base, taken)
        taken.add(_path_key(rec["local_path"]))


def _transfer(
    rec: dict, snapshot_dir: str, tmp: str, digest_tool: tuple[str, str] | None, logger
) -> None:
    """Pull one database file to tmp, verify it against the device, then publish it."""
    final = os.path.join(snapshot_dir, *rec["local_path"].split("/"))
    try:
        size, digests, rec["transfer"] = _pull_verified(
            rec["original_path"], rec["remote"]["size"], tmp, digest_tool, logger
        )
        _publish(tmp, final, rec["local_path"])
    except Exception as e:
        rec["transfer"] = getattr(e, "evidence", None) or rec["transfer"]
        rec["status"], rec["reason"] = "failed", _failure_reason(e)
        logger.error(f"Not saved: {rec['root']}/{rec['relative_path']}: {rec['reason']}")
        return
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)
    rec["size"], rec["sha256"], rec["status"] = size, digests["sha256"], "verified"
    algorithm = rec["transfer"]["algorithm"]
    logger.info(f"Verified {rec['root']}/{rec['relative_path']} ({_human_size(size)}, {algorithm})")


def _post_check(roots: list[dict], records: list[dict], logger) -> None:
    """Re-list every root and mark files that changed, vanished or appeared meanwhile."""
    by_root: dict[str, dict[str, dict]] = {}
    for rec in records:
        by_root.setdefault(rec["root"], {})[rec["original_path"]] = rec
    for root in roots:
        state, entries, error = adb.list_remote_tree(root["path"], logger)
        root["post_status"], root["post_error"] = state, error
        known = by_root.get(root["id"], {})
        if state != "listed":
            for rec in known.values():
                if rec["status"] == "verified":
                    rec["status"] = "unconfirmed"
                    rec["reason"] = f"after-capture listing {state}: {error or 'no details'}"
            continue
        after = {path: (size, mtime) for path, size, mtime in entries}
        for path, rec in known.items():
            if rec["status"] != "verified":
                continue
            observed = after.get(path)
            if observed is None:
                rec["status"], rec["reason"] = "unconfirmed", "removed from device during capture"
            elif observed != (rec["remote"]["size"], rec["remote"]["mtime"]):
                rec["status"], rec["reason"] = "unconfirmed", "changed on device during capture"
            else:
                rec["status"] = "saved"
        for path, size, mtime in entries:
            if path not in known:
                rec = _new_record(root["id"], root["path"], path, size, mtime)
                rec["status"] = "missed"
                rec["reason"] = (
                    "appeared on device during capture"
                    if root["status"] in _OK_ROOT_STATES
                    else f"not transferred: initial listing {root['status']}"
                )
                records.append(rec)
                logger.warning(
                    f"Not captured: {root['id']}/{rec['relative_path']} ({rec['reason']})"
                )


# ---------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------


def _capture_contacts(device_dir: str, snapshot_dir: str, partial_dir: str, logger) -> dict:
    # Serialize the actual observation and its merge across captures of this device.
    from .offline_selection import _publication_lock, _safe_child

    contacts_dir = _safe_child(Path(device_dir), "contacts")
    contacts_dir.mkdir(exist_ok=True)
    with _publication_lock(contacts_dir):
        return _capture_contacts_locked(device_dir, snapshot_dir, partial_dir, logger)


def _capture_contacts_locked(device_dir: str, snapshot_dir: str, partial_dir: str, logger) -> dict:
    """Save this run's valid export in the snapshot, then merge it into the cumulative copy."""
    result = {
        "status": "failed",
        "path": None,
        "size": None,
        "sha256": None,
        "rows": None,
        "cumulative": {"status": "not-updated", "reason": "no valid export"},
        "reason": None,
    }
    try:
        pulled = adb.pull_contacts(partial_dir, logger, strict=True)
        contacts_dir = os.path.join(snapshot_dir, "contacts")
        os.makedirs(contacts_dir, exist_ok=True)
        saved = os.path.join(contacts_dir, "wa_contacts")
        os.replace(pulled, saved)
    except Exception as e:
        stderr = getattr(e, "stderr", None)
        detail = stderr.decode(errors="replace").strip() if stderr else str(e)
        result["reason"] = detail[:200] or type(e).__name__
        logger.error(f"Contacts not saved: {result['reason']}")
        return result

    with open(saved, encoding="utf-8") as f:
        rows = sum(1 for line in f if line.startswith("Row:"))
    result.update(
        status="saved",
        path="contacts/wa_contacts",
        size=os.path.getsize(saved),
        sha256=_hash_file(saved, {"sha256"})["sha256"],
        rows=rows,
    )
    logger.info(f"Contacts saved in the snapshot ({rows} row(s)).")
    result["cumulative"] = _update_cumulative_contacts(device_dir, saved, logger)
    return result


def _update_cumulative_contacts(device_dir: str, export_path: str, logger) -> dict:
    """Merge a valid export into sources/<device>/contacts/wa_contacts without losing entries."""
    path = os.path.join(device_dir, "contacts", "wa_contacts")
    result = {"status": "failed", "path": "contacts/wa_contacts", "reason": None}
    try:
        with open(export_path, encoding="utf-8") as f:
            new_text = f.read()
        status, counts = contact_store.merge_cumulative_contacts(Path(path), new_text)
        result.update(counts, contacts=sum(counts.values()), status=status)
    except (OSError, ValueError) as e:
        result["reason"] = str(e)[:200]
        logger.error(f"Cumulative address book not updated; previous copy kept: {e}")
        return result
    logger.info(
        f"Cumulative address book {result['status']}: {result['added']} added, "
        f"{result['updated']} updated, {result['unchanged']} unchanged, "
        f"{result['retained']} kept from earlier exports."
    )
    return result


# ---------------------------------------------------------------------------
# Media
# ---------------------------------------------------------------------------

_MEDIA_LIST_TIMEOUT = 5 * adb._ADB_TIMEOUT  # large Media/ trees (retried by _run_adb)
_MEDIA_COMMIT_EVERY = 200
_MAX_REPORTED_PROBLEMS = 200
_MEDIA_COUNTS = (
    "discovered",  # files listed on the device
    "copied",  # new files published: fast copies (size only), digest-verified in verify mode
    "restored",  # missing local copies re-transferred (verified rows: recorded content)
    "adopted",  # unindexed local files that matched the device content
    "skipped",  # fast mode: remote and local metadata matched the inventory record
    "rechecked",  # fast mode: changed or suspect file whose digest comparison matched
    "verified",  # verify mode: local rehash and device digest both matched
    "retained",  # indexed files confirmed absent from the device; kept locally
    "unlisted",  # indexed files under a root whose listing was unavailable; not compared
    "local_only_checked",  # verify mode: retained/unlisted files whose local rehash matched
    "unindexed",  # verify mode: local files outside the inventory, no verification evidence
    "unverified",  # kept fast copies with no digest and no device file to compare with
    "conflicts",
    "damaged_local",
    "errors",
    "not_processed",
)
_MEDIA_COMPARISON = {
    "fast": (
        "metadata: an indexed file is skipped when its remote size and modification "
        "time and the local copy's size and modification time match the inventory "
        "record (not proof of equal content); new files are fast copies accepted on "
        "adb pull success and expected size, without a digest (inventory basis "
        "'transfer'; same-size corruption is not detected); changed or suspect files "
        "are compared by digest"
    ),
    "verify": (
        "content: every local copy is rehashed and every file on the device is "
        "compared by device digest, against the inventory digest where one was "
        "recorded; new and restored files are accepted only after a device-digest "
        "verified transfer; indexed files absent from the device (or under an unavailable "
        "listing) get a local-only integrity check, or are reported as unverified when "
        "only a fast copy without a digest exists; local files outside the inventory "
        "are reported as unverified"
    ),
}


_CONFLICT_TEXT = {
    "device-differs": "device file differs from the saved copy",
    "local-modified": "local copy differs from its recorded size or content",
    "missing-local-differs": "local copy missing and the device file does not match the "
    "saved record; not restored",
    "unindexed-local-differs": "an unindexed local file at the path differs from the device file",
}


class _DeviceLost(Exception):
    pass


def _new_media_section(verify: bool) -> dict:
    mode = "verify" if verify else "fast"
    return {
        "status": "pending",
        "mode": mode,
        "comparison": _MEDIA_COMPARISON[mode],
        "inventory": inventory.INVENTORY_NAME,
        "inventory_basis": None,  # rows per basis ('verified'/'transfer') after the run
        "roots": [],
        "counts": dict.fromkeys(_MEDIA_COUNTS, 0),
        "pulls": 0,  # adb pull calls, including failed ones
        "bytes_transferred": 0,
        "device_digests": 0,  # all device-side digests, including transfer checks
        "local_rehashes": 0,  # full rehashes of already saved local copies
        "elapsed_seconds": None,
        "problems": [],
        "problems_total": 0,
    }


def _lstat(path: str) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _reliable_mtime(mtime: str) -> bool:
    try:
        return float(mtime) > 0
    except ValueError:
        return False


class _MediaCapture:
    """One pass over the device's Media/ roots that updates the device inventory."""

    def __init__(self, media, device_dir, run_id, digest_tool, verify, partial_dir, logger):
        self.media, self.counts = media, media["counts"]
        self.device_dir, self.run_id = device_dir, run_id
        self.digest_tool, self.verify = digest_tool, verify
        self.tmp = os.path.join(partial_dir, "media.part")
        self.logger = logger
        self.conn = None
        self.rows: dict[tuple[str, str], dict] = {}
        self.taken: set[str] = set()
        self.unsaved = 0
        self.done = 0
        self.root_states: dict[str, str] = {}
        self.flagged_local: set[str] = set()  # _path_key of local paths already reported

    # --- driver -----------------------------------------------------------

    def run(self) -> None:
        t0 = time.monotonic()
        self.media["status"] = "in-progress"
        self.conn = inventory.open_inventory(self.device_dir)
        try:
            self.rows = inventory.load_files(self.conn)
            self.taken = {_path_key(r["local_path"]) for r in self.rows.values()}
            listings = []
            for root_id, remote_dir in adb.MEDIA_ROOTS:
                state, entries, error = adb.list_remote_tree(
                    remote_dir, self.logger, _MEDIA_LIST_TIMEOUT
                )
                self.media["roots"].append(
                    {
                        "id": root_id,
                        "path": remote_dir,
                        "status": state,
                        "error": error,
                        "files": len(entries),
                    }
                )
                self.logger.info(
                    f"Media root {root_id}: {state}"
                    + (f", {len(entries)} file(s)" if state == "listed" else "")
                    + (f" ({error})" if error else "")
                )
                listings.append((root_id, remote_dir, entries))
                self.root_states[root_id] = state
            total = sum(len(entries) for _, _, entries in listings)
            self.counts["discovered"] = total
            self.logger.info(
                f"Media: {total} file(s) on the device, {len(self.rows)} in the inventory "
                f"({self.media['mode']} mode)."
            )
            self._process_all(listings, total)
        finally:
            try:
                self.conn.commit()
                self.media["inventory_basis"] = inventory.count_by_basis(self.conn)  # persisted
            finally:
                self.conn.close()
                self.media["elapsed_seconds"] = round(time.monotonic() - t0, 3)

    def _process_all(self, listings, total: int) -> None:
        progress = ProgressReporter("Capturing media", total, self.logger, sys.stderr, 0.2)
        seen = set()
        try:
            for root_id, remote_dir, entries in listings:
                for remote, size, mtime in entries:
                    rel = remote[len(remote_dir) + 1 :]
                    seen.add((root_id, rel))
                    self._guarded(
                        root_id, rel, self._entry, root_id, remote_dir, remote, rel, size, mtime
                    )
                    self.done += 1
                    progress.update(self.done, self._stats())
                    if self.unsaved >= _MEDIA_COMMIT_EVERY:
                        self.conn.commit()
                        self.unsaved = 0
            for key, row in list(self.rows.items()):
                if key not in seen:
                    self._guarded(row["root"], row["rel_path"], self._retained, row)
            if self.verify:
                self._report_unindexed()
        except _DeviceLost as e:
            self.counts["not_processed"] = total - self.done
            self._error(None, None, f"device lost; media pass stopped: {e}")
        except KeyboardInterrupt:
            self.counts["not_processed"] = total - self.done
            raise
        finally:
            progress.finish(self._stats())

    def _guarded(self, root_id, rel, func, *args) -> None:
        """Run one file's step; turn failures into errors, keep going unless the device is gone."""
        try:
            func(*args)
        except Exception as e:
            reason = _failure_reason(e)
            if "Device disconnected" in reason or "no devices" in reason:
                raise _DeviceLost(reason) from e
            self._error(root_id, rel, reason)
        finally:
            if os.path.lexists(self.tmp):
                self.media["bytes_transferred"] += os.path.getsize(self.tmp)
                os.remove(self.tmp)

    # --- per-file decisions ----------------------------------------------

    def _entry(self, root_id, remote_dir, remote, rel, size, mtime) -> None:
        problem = _capture_path_problem(rel)
        if problem:
            raise RuntimeError(problem)
        row = self.rows.get((root_id, rel))
        if row is None:
            self._new_file(root_id, remote_dir, remote, rel, size, mtime)
            return
        st = _lstat(self._abs(row["local_path"]))
        if st is None or not stat.S_ISREG(st.st_mode):
            self._restore(row, remote, size, mtime)
        elif self.verify:
            self._verify_present(row, remote, size, mtime, st)
        else:
            self._fast_check(row, remote, size, mtime, st)

    def _fast_check(self, row, remote, size, mtime, st) -> None:
        local_changed = (st.st_size, st.st_mtime_ns) != (row["size"], row["local_mtime_ns"])
        recorded = (row["remote_size"], row["remote_mtime"])
        remote_unchanged = _reliable_mtime(mtime) and (size, mtime) == recorded
        if row["basis"] == "transfer":
            if local_changed or row["state"] != "ok" or not remote_unchanged:
                self._compare_unverified(row, remote, size, mtime, st, "rechecked")
            else:
                self.counts["skipped"] += 1
            return
        if local_changed or row["state"] != "ok":
            # Changed local metadata or an earlier conflict: the copy is suspect until rehashed.
            local_sha256 = self._hash_local(row["local_path"], {"sha256"})["sha256"]
            if local_sha256 != row["sha256"]:
                self._conflict(row, "local-modified", local_sha256=local_sha256)
                return
            if local_changed:
                row["local_mtime_ns"] = st.st_mtime_ns
                self._save(row)
        if row["state"] == "ok" and remote_unchanged:
            self.counts["skipped"] += 1
            return
        device_digest = self._device_digest(remote, size)
        expected = self._inventory_digest(row)
        if expected is None:
            self._conflict(row, "local-modified", remote_size=size, remote_mtime=mtime)
        elif device_digest == expected:
            row.update(remote_size=size, remote_mtime=mtime, state="ok", verified_run=self.run_id)
            self._save(row)
            self.counts["rechecked"] += 1
        else:
            self._conflict(
                row, "device-differs", remote_size=size, remote_mtime=mtime, digest=device_digest
            )

    def _verify_present(self, row, remote, size, mtime, st) -> None:
        if row["basis"] == "transfer":
            self._compare_unverified(row, remote, size, mtime, st, "verified")
            return
        # Settle local integrity first: a failing device digest must not hide it.
        algorithms = {"sha256"} | ({self.digest_tool[0]} if self.digest_tool else set())
        local = self._hash_local(row["local_path"], algorithms)
        if local["sha256"] != row["sha256"]:
            self._conflict(
                row,
                "local-modified",
                local_sha256=local["sha256"],
                remote_size=size,
                remote_mtime=mtime,
            )
            return
        algorithm = self._algorithm()
        device_digest = self._device_digest(remote, size)
        if device_digest != local[algorithm]:
            self._conflict(
                row, "device-differs", remote_size=size, remote_mtime=mtime, digest=device_digest
            )
            return
        row.update(
            md5=row["md5"] or local.get("md5"),
            remote_size=size,
            remote_mtime=mtime,
            local_mtime_ns=st.st_mtime_ns,
            state="ok",
            verified_run=self.run_id,
        )
        self._save(row)
        self.counts["verified"] += 1

    def _compare_unverified(self, row, remote, size, mtime, st, count: str) -> None:
        """Targeted check of a fast copy (no recorded digest) against the device file.

        A changed local size is a known local failure. Otherwise matching local and
        device digests upgrade the row to 'verified'; a mismatch cannot tell which
        side changed and is recorded as device-differs.
        """
        if st.st_size != row["size"]:
            self._conflict(row, "local-modified", remote_size=size, remote_mtime=mtime)
            return
        algorithm = self._algorithm()
        local = self._hash_local(row["local_path"], {"sha256", algorithm})
        device_digest = self._device_digest(remote, size)
        if device_digest != local[algorithm]:
            self._conflict(
                row,
                "device-differs",
                local_sha256=local["sha256"],
                remote_size=size,
                remote_mtime=mtime,
                digest=device_digest,
            )
            return
        row.update(
            sha256=local["sha256"],
            md5=local.get("md5"),
            basis="verified",
            remote_size=size,
            remote_mtime=mtime,
            local_mtime_ns=st.st_mtime_ns,
            state="ok",
            verified_run=self.run_id,
        )
        self._save(row)
        self.counts[count] += 1

    def _new_file(self, root_id, remote_dir, remote, rel, size, mtime) -> None:
        default = adb._staging_path(
            remote, remote_dir, os.path.join(self.device_dir, "media", root_id)
        )
        local_rel = os.path.relpath(default, self.device_dir).replace(os.sep, "/")
        local_rel = _unique_path(local_rel, self.taken)
        local_abs = self._abs(local_rel)
        row = {
            "root": root_id,
            "rel_path": rel,
            "local_path": local_rel,
            "remote_size": size,
            "remote_mtime": mtime,
            "state": "ok",
            "first_run": self.run_id,
        }
        st = _lstat(local_abs)
        if st is not None:
            # An unindexed file already occupies the path (e.g. an interrupted earlier run).
            if not stat.S_ISREG(st.st_mode):
                raise RuntimeError(f"local path is occupied by a non-file: {local_rel}")
            device_digest = self._device_digest(remote, size)
            local = self._hash_local(local_rel, {"sha256", self._algorithm()})
            if st.st_size != size or device_digest != local[self._algorithm()]:
                self._conflict(
                    None,
                    "unindexed-local-differs",
                    root=root_id,
                    rel=rel,
                    local_path=local_rel,
                    local_sha256=local["sha256"],
                    remote_size=size,
                    remote_mtime=mtime,
                    digest=device_digest,
                )
                return
            row.update(size=size, sha256=local["sha256"], md5=local.get("md5"))
            row.update(basis="verified", verified_run=self.run_id, local_mtime_ns=st.st_mtime_ns)
            self.counts["adopted"] += 1
        else:
            copied, digests = self._pull(remote, size)
            _publish(self.tmp, local_abs, local_rel)
            self.media["bytes_transferred"] += copied
            row.update(
                size=copied,
                sha256=digests.get("sha256"),  # None for a fast copy
                md5=digests.get("md5"),
                basis="verified" if digests else "transfer",
                verified_run=self.run_id if digests else None,
                local_mtime_ns=os.stat(local_abs).st_mtime_ns,
            )
            self.counts["copied"] += 1
            self.logger.debug(f"Copied media {root_id}/{rel}")
        self.rows[(root_id, rel)] = row
        self.taken.add(_path_key(local_rel))
        self._save(row)

    def _restore(self, row, remote, size, mtime) -> None:
        """Re-transfer a missing local copy, but only if the device still has the recorded file.

        A verified row needs the recorded content. A fast copy has only its recorded
        metadata: it is restored only from an unchanged device file, as a fast copy
        again (verified against the device in verify mode).
        """
        if size != row["size"]:
            self._conflict(row, "missing-local-differs", remote_size=size, remote_mtime=mtime)
            return
        if row["basis"] == "transfer":
            if row["state"] != "ok" or not _reliable_mtime(mtime) or mtime != row["remote_mtime"]:
                self._conflict(row, "missing-local-differs", remote_size=size, remote_mtime=mtime)
                return
            restored_size, digests = self._pull(remote, size)
        else:
            restored_size, digests, evidence = _pull_verified(
                remote, size, self.tmp, self.digest_tool, self.logger, self.media
            )
            if digests["sha256"] != row["sha256"]:
                self._conflict(
                    row,
                    "missing-local-differs",
                    remote_size=size,
                    remote_mtime=mtime,
                    digest=evidence["device_digest"],
                )
                return
        local_abs = self._abs(row["local_path"])
        _publish(self.tmp, local_abs, row["local_path"])
        self.media["bytes_transferred"] += restored_size
        row.update(
            md5=row["md5"] or digests.get("md5"),
            remote_size=size,
            remote_mtime=mtime,
            local_mtime_ns=os.stat(local_abs).st_mtime_ns,
            state="ok",
        )
        if digests:  # verified row, or a fast copy restored in verify mode
            row.update(sha256=digests["sha256"], basis="verified", verified_run=self.run_id)
        self._save(row)
        self.counts["restored"] += 1
        self.logger.warning(f"Restored missing local copy {row['local_path']}")

    def _retained(self, row) -> None:
        """An indexed file not in this run's device listing: keep it, check it locally.

        'retained' means its root was listed (or is absent), so the file is confirmed
        absent from the device; 'unlisted' means the root listing was unavailable.
        """
        listed = self.root_states.get(row["root"]) in _OK_ROOT_STATES
        self.counts["retained" if listed else "unlisted"] += 1
        st = _lstat(self._abs(row["local_path"]))
        if st is None or not stat.S_ISREG(st.st_mode):
            where = "not on the device" if listed else "device listing unavailable"
            raise RuntimeError(f"local copy missing ({where}); cannot restore")
        local_changed = (st.st_size, st.st_mtime_ns) != (row["size"], row["local_mtime_ns"])
        if row["basis"] == "transfer":
            # No recorded digest and no device file to compare: only the size can be checked.
            if st.st_size != row["size"]:
                self._conflict(row, "local-modified")
            elif self.verify or local_changed or row["state"] != "ok":
                where = "not on the device" if listed else "device listing unavailable"
                detail = f"fast copy without a digest, {where}; content not verified, kept"
                if row["state"] != "ok":
                    detail = f"earlier conflict unresolved: {detail}"
                self.counts["unverified"] += 1
                self._problem(row["root"], row["rel_path"], "unverified", detail)
                self.logger.warning(f"Unverified media {row['local_path']}: {detail}")
            return
        if not (self.verify or local_changed or row["state"] != "ok"):
            return
        local_sha256 = self._hash_local(row["local_path"], {"sha256"})["sha256"]
        if local_sha256 != row["sha256"]:
            self._conflict(row, "local-modified", local_sha256=local_sha256)
            return
        if local_changed:
            row["local_mtime_ns"] = st.st_mtime_ns
            self._save(row)
        if self.verify:
            self.counts["local_only_checked"] += 1

    def _report_unindexed(self) -> None:
        """Verify mode: report local media files the inventory does not cover.

        Such a file (e.g. published just before an inventory write failed) has no
        recorded verification evidence. Its bytes are kept; it is not adopted here.
        """
        indexed = {_path_key(r["local_path"]) for r in self.rows.values()} | self.flagged_local
        base = os.path.join(self.device_dir, "media")
        for dirpath, _dirnames, filenames in os.walk(base):
            for name in sorted(filenames):
                if name == ".DS_Store" or name.startswith("._"):  # macOS Finder metadata
                    continue
                local_rel = os.path.relpath(os.path.join(dirpath, name), self.device_dir)
                local_rel = local_rel.replace(os.sep, "/")
                if _path_key(local_rel) in indexed:
                    continue
                parts = local_rel.split("/")
                root_id = parts[1] if len(parts) > 2 else None
                state = self.root_states.get(root_id)
                if state in _OK_ROOT_STATES:
                    detail = "no inventory record and no matching device file"
                else:
                    detail = f"no inventory record; device listing {state or 'not attempted'}"
                self.counts["unindexed"] += 1
                self._problem(root_id, local_rel, "unindexed", f"{detail}; not verified, kept")
                self.logger.warning(f"Unverified local media file {local_rel}: {detail}; kept")

    # --- helpers ----------------------------------------------------------

    def _abs(self, local_rel: str) -> str:
        return os.path.join(self.device_dir, *local_rel.split("/"))

    def _pull(self, remote: str, size: int) -> tuple[int, dict[str, str]]:
        """Transfer to self.tmp: a fast copy, or digest-verified in verify mode.

        Returns (size, local digests); the digests are empty for a fast copy.
        """
        if not self.verify:
            return _pull_checked(remote, size, self.tmp, self.logger, self.media), {}
        verified_size, digests, _ = _pull_verified(
            remote, size, self.tmp, self.digest_tool, self.logger, self.media
        )
        return verified_size, digests

    def _algorithm(self) -> str:
        if self.digest_tool is None:
            raise RuntimeError("no device digest tool; cannot compare with the device")
        return self.digest_tool[0]

    def _device_digest(self, remote: str, size: int) -> str:
        algorithm = self._algorithm()
        self.media["device_digests"] += 1
        binary = self.digest_tool[1]
        digest = adb.remote_file_digest(remote, binary, self.logger, adb.transfer_timeout(size))
        self.logger.debug(f"Device {algorithm} of {remote}: {digest}")
        return digest

    def _hash_local(self, local_rel: str, algorithms: set[str]) -> dict[str, str]:
        self.media["local_rehashes"] += 1
        return _hash_file(self._abs(local_rel), algorithms)

    def _inventory_digest(self, row) -> str | None:
        """Recorded digest in the device tool's algorithm (MD5 computed once if missing)."""
        if self._algorithm() == "sha256":
            return row["sha256"]
        if row["md5"] is None:
            local = self._hash_local(row["local_path"], {"sha256", "md5"})
            if local["sha256"] != row["sha256"]:
                return None
            row["md5"] = local["md5"]
            self._save(row)
        return row["md5"]

    def _save(self, row) -> None:
        inventory.save_file(self.conn, row)
        self.unsaved += 1

    def _conflict(self, row, kind, *, root=None, rel=None, local_path=None, digest=None, **f):
        """Keep the local bytes, persist the conflict, and report the incoming version unsaved."""
        if row is not None:
            root, rel, local_path = row["root"], row["rel_path"], row["local_path"]
            row["state"] = "conflict"
            self._save(row)
        inventory.record_conflict(
            self.conn,
            {
                "root": root,
                "rel_path": rel,
                "run_id": self.run_id,
                "detected_at": _iso(_utcnow()),
                "kind": kind,
                "local_path": local_path,
                "local_sha256": f.get("local_sha256") or (row["sha256"] if row else None),
                "remote_size": f.get("remote_size"),
                "remote_mtime": f.get("remote_mtime"),
                "remote_algorithm": self.digest_tool[0] if digest else None,
                "remote_digest": digest,
                "detail": f"{_CONFLICT_TEXT[kind]}; local bytes kept, device version not saved",
            },
        )
        self.conn.commit()  # conflicts are rare; persist them before anything else can fail
        self.unsaved = 0
        if local_path:
            self.flagged_local.add(_path_key(local_path))
        self.counts["conflicts"] += 1
        if kind in ("local-modified", "missing-local-differs"):
            self.counts["damaged_local"] += 1
        self._problem(root, rel, kind, _CONFLICT_TEXT[kind])
        self.logger.warning(
            f"CONFLICT {root}/{rel}: {_CONFLICT_TEXT[kind]}; local copy kept, "
            "device version not saved"
        )

    def _error(self, root, rel, detail: str) -> None:
        self.counts["errors"] += 1
        self._problem(root, rel, "error", detail)
        where = f"{root}/{rel}: " if root else ""
        self.logger.error(f"Media error: {where}{detail}")

    def _problem(self, root, rel, kind, detail=None) -> None:
        self.media["problems_total"] += 1
        if len(self.media["problems"]) < _MAX_REPORTED_PROBLEMS:
            self.media["problems"].append(
                {"root": root, "relative_path": rel, "kind": kind, "detail": detail}
            )

    def _stats(self) -> dict[str, int]:
        c = self.counts
        return {
            "Copied": c["copied"] + c["restored"],
            "Skipped": c["skipped"],
            "Conflicts": c["conflicts"],
            "Errors": c["errors"],
        }


def _media_reasons(media: dict) -> list[str]:
    reasons = []
    for root in media["roots"]:
        if root["status"] not in _OK_ROOT_STATES:
            reasons.append(f"media {root['id']}: listing {root['status']} ({root['error']})")
    c = media["counts"]
    if c["damaged_local"]:
        reasons.append(
            f"media: {c['damaged_local']} previously saved local file(s) damaged or lost"
        )
    if c["errors"]:
        reasons.append(f"media: {c['errors']} error(s)")
    if c["not_processed"]:
        reasons.append(f"media: {c['not_processed']} file(s) not processed")
    if c["unindexed"]:
        reasons.append(
            f"media: {c['unindexed']} local file(s) outside the inventory not verified (kept)"
        )
    if c["unverified"]:
        reasons.append(
            f"media: {c['unverified']} fast-copied file(s) without a digest or device file "
            "to verify against (kept)"
        )
    return reasons


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


def run_capture(
    root: str,
    label: str,
    debug: bool = False,
    tool_version: str = "",
    verify_media: bool = False,
    *,
    on_snapshot=None,
) -> int:
    """Capture databases, contacts and media of the connected device; return the exit status."""
    t0 = time.monotonic()
    logger, buffer = _start_logging(debug)
    try:
        return _run(root, label, tool_version, verify_media, logger, buffer, t0, on_snapshot)
    finally:
        _stop_logging(logger)


def _run(root, label, tool_version, verify_media, logger, buffer, t0, on_snapshot) -> int:
    started = _utcnow()
    logger.info(f"=== WhatsApp Backup Tools - Device capture v{tool_version} ===")
    try:
        device_dir = _resolve_device_dir(root, label)
        if not adb.check_adb(logger) or not adb.check_device_connected(logger):
            return 1
        identity = adb.get_device_identity(logger)
        association = _ensure_device_association(device_dir, label, identity, started, logger)
        run_id = _allocate_run(device_dir, started)
    except CaptureError as e:
        logger.error(str(e))
        return 1
    except Exception as e:
        logger.error(f"Capture could not start: {e}")
        return 1

    snapshot_dir = os.path.join(device_dir, "snapshots", run_id)
    log_path = os.path.join(device_dir, "logs", run_id, "run.log")
    _attach_log_file(logger, buffer, log_path)
    manifest_path = os.path.join(snapshot_dir, "manifest.json")
    if on_snapshot is not None:
        on_snapshot(manifest_path)
    manifest = {
        "format": _MANIFEST_FORMAT,
        "kind": "wab-device-capture",
        "scope": ["databases", "contacts", "media"],
        "snapshot": run_id,
        "status": "in-progress",
        "database_snapshot_status": "in-progress",
        "device": {
            "label": label,
            "manufacturer": identity.get("manufacturer", ""),
            "model": identity.get("model", ""),
            "association": association,  # 'serial' or 'confirmed-label'
        },
        "connection_recheck": None,
        "tool": {"name": "wab-archiver", "version": tool_version},
        "started_at": _iso(started),
        "finished_at": None,
        "elapsed_seconds": None,
        "transfer_check": None,
        "roots": [],
        "databases": [],
        "contacts": None,
        "summary": None,
        "media": _new_media_section(verify_media),
        "incomplete_reasons": [],
    }
    _write_json(manifest_path, manifest)
    logger.info(f"Snapshot {snapshot_dir}")

    roots, records = manifest["roots"], manifest["databases"]
    partial_dir = os.path.join(snapshot_dir, ".partial")
    os.makedirs(partial_dir)
    interrupted = False
    progress = None
    db_reasons = None
    try:
        digest_tool = adb.probe_digest_tool(logger)
        if digest_tool is None:
            logger.error("No working sha256sum or md5sum on the device.")
        else:
            manifest["transfer_check"] = {
                "algorithm": digest_tool[0],
                "device_tool": digest_tool[1],
                "local_tool": "python hashlib",
            }
        for root_id, remote_dir in adb.DATABASE_ROOTS:
            state, entries, error = adb.list_remote_tree(remote_dir, logger)
            roots.append({"id": root_id, "path": remote_dir, "status": state, "error": error})
            logger.info(f"Database root {root_id}: {state}" + (f" ({error})" if error else ""))
            records.extend(_new_record(root_id, remote_dir, *entry) for entry in entries)
        _assign_local_paths(records)
        logger.info(f"Discovered {len(records)} database file(s).")

        if records:
            progress = ProgressReporter(
                "Capturing databases", len(records), logger, sys.stderr, 0.2
            )
            for i, rec in enumerate(records, 1):
                if rec["status"] == "pending":
                    tmp = os.path.join(partial_dir, f"{i}.part")
                    _transfer(rec, snapshot_dir, tmp, digest_tool, logger)
                progress.update(i, _progress_stats(records))
            progress.finish(_progress_stats(records))

        _post_check(roots, records, logger)
        manifest["contacts"] = _capture_contacts(device_dir, snapshot_dir, partial_dir, logger)

        # The database snapshot is final and usable from here, whatever happens to media.
        db_reasons = _finalize_snapshot(manifest, interrupted=False)
        _write_json(manifest_path, manifest)
        logger.info(f"Database snapshot {manifest['database_snapshot_status']}; capturing media.")
        _capture_media_phase(
            manifest["media"], device_dir, run_id, digest_tool, verify_media, partial_dir, logger
        )
    except KeyboardInterrupt:
        interrupted = True
        if progress is not None:
            progress.finish(_progress_stats(records))
        logger.error("Capture interrupted.")
    finally:
        shutil.rmtree(partial_dir, ignore_errors=True)

    if db_reasons is None:
        db_reasons = _finalize_snapshot(manifest, interrupted=True)
    if not interrupted and _cause_uncertain(manifest):
        manifest["connection_recheck"] = _connection_state(logger)
        logger.info(
            f"Connection recheck after failed discovery/transfer: {manifest['connection_recheck']}"
        )
    _finalize(manifest, db_reasons, interrupted, t0)
    _write_json(manifest_path, manifest)
    _log_summary(manifest, snapshot_dir, log_path, logger)
    if interrupted:
        return _EXIT_INTERRUPTED
    return 1 if manifest["status"] == "incomplete" else 0


def _capture_media_phase(media, device_dir, run_id, digest_tool, verify, partial_dir, logger):
    """Run the media pass; an unexpected failure ends the phase, not the capture."""
    try:
        _MediaCapture(media, device_dir, run_id, digest_tool, verify, partial_dir, logger).run()
    except Exception as e:
        media["counts"]["errors"] += 1
        media["problems_total"] += 1
        media["problems"].append(
            {"root": None, "relative_path": None, "kind": "error", "detail": str(e)}
        )
        logger.error(f"Media phase failed: {e}")


def _cause_uncertain(manifest: dict) -> bool:
    """Whether a failed or empty discovery/transfer could be a lost or unauthorized phone."""
    roots = manifest["roots"] + manifest["media"]["roots"]
    if any(
        r.get(k) not in (None, *_OK_ROOT_STATES) for r in roots for k in ("status", "post_status")
    ):
        return True
    summary, contacts = manifest["summary"], manifest["contacts"]
    if summary["saved"] == 0 or contacts["status"] != "saved":
        return True
    return any("device lost" in (p["detail"] or "") for p in manifest["media"]["problems"])


def _connection_state(logger) -> str:
    """Re-run the authorized-device query once: 'connected' or what is wrong."""
    devices = adb._query_adb_devices(logger)
    if devices is None:
        return "adb devices failed"
    if not devices:
        return "no device connected"
    if len(devices) > 1:
        return "multiple devices connected"
    state = devices[0][1]
    return "connected" if state == "device" else f"device {state}"


def _progress_stats(records: list[dict]) -> dict[str, int]:
    done = sum(1 for r in records if r["status"] == "verified")
    return {"Verified": done, "Failed": sum(1 for r in records if r["status"] == "failed")}


def _finalize_snapshot(manifest: dict, interrupted: bool) -> list[str]:
    """Settle database and contact results; return the reasons the snapshot is incomplete."""
    records, reasons = manifest["databases"], []
    for rec in records:
        if rec["status"] == "verified":
            rec["status"], rec["reason"] = "unconfirmed", "capture interrupted before final check"
        elif rec["status"] == "pending":
            rec["status"], rec["reason"] = "missed", "not transferred: capture interrupted"
    if manifest["contacts"] is None:
        manifest["contacts"] = {
            "status": "skipped",
            "cumulative": {"status": "not-updated"},
            "reason": "capture interrupted",
        }

    for root in manifest["roots"]:
        if root["status"] not in _OK_ROOT_STATES:
            reasons.append(f"{root['id']}: listing {root['status']} ({root['error']})")
        post = root.get("post_status")
        if post is not None and post not in _OK_ROOT_STATES:
            reasons.append(f"{root['id']}: after-capture listing {post} ({root['post_error']})")
    if not records:
        reasons.append("no database files found on the device")
    elif not any(rec["status"] == "saved" for rec in records):
        reasons.append("no database files saved")
    for rec in records:
        if rec["status"] != "saved":
            reasons.append(
                f"{rec['root']}/{rec['relative_path']}: {rec['status']} ({rec['reason']})"
            )
    contacts = manifest["contacts"]
    if contacts["status"] != "saved":
        reasons.append(f"contacts: {contacts['status']} ({contacts.get('reason')})")
    elif contacts["cumulative"]["status"] not in ("updated", "unchanged"):
        reasons.append(
            f"contacts: cumulative address book not updated ({contacts['cumulative']['reason']})"
        )

    counts = {s: 0 for s in ("saved", "unconfirmed", "failed", "missed")}
    for rec in records:
        counts[rec["status"]] += 1
    manifest["summary"] = {
        "discovered": len(records),
        **counts,
        "bytes_saved": sum(r["size"] or 0 for r in records if r["status"] == "saved"),
    }
    complete = not reasons and not interrupted
    manifest["database_snapshot_status"] = "complete" if complete else "incomplete"
    manifest["incomplete_reasons"] = list(reasons)
    return reasons


def _finalize(manifest: dict, db_reasons: list[str], interrupted: bool, t0: float) -> None:
    media = manifest["media"]
    media_reasons = _media_reasons(media)
    result = "complete-with-conflicts" if media["counts"]["conflicts"] else "complete"
    if media["status"] == "pending":
        media["status"] = "skipped"
        media_reasons.append("media: not captured (capture interrupted)")
    else:
        media["status"] = "incomplete" if media_reasons or interrupted else result
    reasons = (["capture interrupted"] if interrupted else []) + db_reasons + media_reasons
    recheck = manifest["connection_recheck"]
    if recheck not in (None, "connected"):
        reasons.insert(
            0,
            f"device not connected and authorized after the capture ({recheck}); "
            "the failures below may be caused by the disconnection",
        )
    manifest["incomplete_reasons"] = reasons
    manifest["status"] = "incomplete" if reasons else result
    manifest["finished_at"] = _iso(_utcnow())
    manifest["elapsed_seconds"] = round(time.monotonic() - t0, 3)


def _log_media_summary(media: dict, logger) -> None:
    c = media["counts"]
    if media["mode"] == "fast":
        basis = "metadata comparison; new files fast-copied with a size check, no digest"
    else:
        basis = "full content verification"
    roots = ", ".join(f"{r['id']}={r['status']}" for r in media["roots"]) or "not listed"
    logger.info(f"Media roots: {roots}")
    logger.info(
        f"Media ({media['mode']} mode, {basis}): {c['discovered']} discovered, "
        f"{c['copied']} copied, {c['restored']} restored, {c['adopted']} adopted, "
        f"{c['skipped']} skipped, {c['rechecked']} rechecked, {c['verified']} verified, "
        f"{c['retained']} retained (absent from device), "
        f"{c['unlisted']} not compared (listing unavailable), "
        f"{c['local_only_checked']} local-only checked, {c['unindexed']} unindexed unverified, "
        f"{c['unverified']} fast copies unverifiable, "
        f"{c['conflicts']} conflicts, {c['errors']} errors, {c['not_processed']} not processed"
    )
    logger.info(
        f"Media transfer: {media['pulls']} pull(s), "
        f"{_human_size(media['bytes_transferred'])} transferred, "
        f"{media['device_digests']} device digest(s), "
        f"{media['local_rehashes']} local rehash(es) of saved copies, "
        f"{media['elapsed_seconds'] or 0:.1f}s"
    )
    if media["inventory_basis"]:
        b = media["inventory_basis"]
        logger.info(
            f"Media inventory: {b['verified']} content-verified, {b['transfer']} fast "
            "copies (transfer and size only, not content-verified)"
        )
    logger.info(f"Media: {media['status'].upper()}")


def _log_summary(manifest: dict, snapshot_dir: str, log_path: str, logger) -> None:
    s, contacts = manifest["summary"], manifest["contacts"]
    roots = ", ".join(f"{r['id']}={r['status']}" for r in manifest["roots"]) or "not listed"
    contacts_text = contacts["status"]
    cumulative = contacts["cumulative"]
    if contacts["status"] == "saved":
        contacts_text += f" ({contacts['rows']} row(s)) in the snapshot; cumulative address book "
        if cumulative["status"] in ("updated", "unchanged"):
            contacts_text += (
                f"{cumulative['status']} ({cumulative['added']} added, "
                f"{cumulative['updated']} updated, {cumulative['retained']} kept from earlier)"
            )
        else:
            contacts_text += f"NOT updated ({cumulative['reason']}); previous copy kept"
    else:
        contacts_text += f" ({contacts.get('reason')}); cumulative address book kept unchanged"

    logger.info("=== Capture summary ===")
    logger.info(f"Database roots: {roots}")
    logger.info(
        f"Database files: {s['discovered']} discovered, {s['saved']} saved "
        f"({_human_size(s['bytes_saved'])}), {s['unconfirmed']} unconfirmed, "
        f"{s['failed']} failed, {s['missed']} missed"
    )
    logger.info(f"Contacts: {contacts_text}")
    logger.info(f"Device association: {manifest['device']['association']}")
    if manifest["connection_recheck"] is not None:
        logger.info(f"Connection recheck: {manifest['connection_recheck']}")
    logger.info(f"Database snapshot: {manifest['database_snapshot_status'].upper()}")
    _log_media_summary(manifest["media"], logger)
    logger.info(f"Snapshot: {snapshot_dir}")
    logger.info(f"Log: {log_path}")
    logger.info(f"Elapsed: {manifest['elapsed_seconds']:.1f}s")
    if manifest["status"] == "complete":
        logger.info("Result: COMPLETE (databases, contacts and media)")
        return
    if manifest["status"] == "complete-with-conflicts":
        logger.warning("Result: COMPLETE WITH CONFLICTS (incoming conflicting files omitted)")
        return
    logger.error(f"Result: INCOMPLETE ({len(manifest['incomplete_reasons'])} problem(s))")
    for reason in manifest["incomplete_reasons"]:
        logger.error(f"  - {reason}")
