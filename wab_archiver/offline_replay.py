"""Rebuild one standard WAB account from its ordered successful import receipts."""

from __future__ import annotations

import csv
import hashlib
import logging
import os
import re
import shutil
import tempfile
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from wab_archiver import capture
from wab_archiver import offline_import as importer
from wab_archiver import offline_selection as selection


def _destination(root: Path, account: str, output) -> Path:
    requested = Path(output).expanduser()
    if requested.is_symlink():
        raise ValueError("Replay output must be a fresh directory")
    dest = requested.resolve()
    if (
        dest == root
        or dest.is_relative_to(root / "sources")
        or dest.is_relative_to(Path(capture._APP_DIR))
        or (dest.is_relative_to(root / "wab") and dest != root / "wab" / account)
        or any((p / ".wab-import").exists() or (p / importer._INDEX).exists() for p in dest.parents)
    ):
        raise ValueError(
            "Choose a fresh working directory outside existing archives and source data"
        )
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError("Replay output must be a fresh directory")
    return dest


def _confirmed_receipts(device_dir: Path, device: str, account: str, runs):
    previous_run = None
    previous_time = None
    seen = set()
    for run in runs:
        if not isinstance(run, str) or not re.fullmatch(r"import-[\w-]+", run) or run in seen:
            raise ValueError("Invalid or duplicate import receipt ID")
        receipt = importer._read(selection._safe_child(device_dir, f"logs/{run}/receipt.json"))
        record = receipt.get("selection")
        if (
            receipt.get("kind") != "wab-account-import"
            or receipt.get("format") != 1
            or receipt.get("run") != run
            or receipt.get("device") != device
            or receipt.get("account") != account
            or receipt.get("status") not in ("complete", "complete-with-conflicts")
            or receipt.get("published") is not True
            or (receipt["status"] == "complete" and receipt["summary"]["conflicts"])
            or receipt["summary"]["errors"]
            or not isinstance(record, dict)
            or record.get("account") != account
            or record.get("basis") != "operator"
            or record["base"]["device"] != device
            or record["base"]["snapshot"] != receipt["snapshot"]
            or record["base"]["local_path"] != receipt["base"]
        ):
            raise ValueError(
                f"Receipt {run} is not a successful selection for this device and account"
            )
        # T07 records the exact predecessor. For older T06 records the supplied order
        # can still be checked against their actual publication/receipt completion times.
        finished = receipt.get("finished_at") or receipt.get("recovered_at")
        when = datetime.fromisoformat(finished) if finished else None
        if "previous_receipt" in receipt:
            if receipt["previous_receipt"] != previous_run:
                raise ValueError(
                    "The replay chain is missing or reorders an earlier successful selection"
                )
        elif previous_time and when and when < previous_time:
            raise ValueError("Legacy import receipts are in reverse publication order")
        importer.contact_path_format(record)
        importer._applied(record)
        seen.add(run)
        previous_run, previous_time = run, when
        yield receipt


def _saved_key(directory: Path, ref):
    if ref is None:
        return None
    if not isinstance(ref, str) or not re.fullmatch(r"keys/[^/]+/key\.txt", ref):
        raise ValueError("Invalid key reference in import receipt")
    key = selection._safe_child(directory, ref)
    if not key.is_file():
        raise ValueError("A key referenced by an import receipt is missing")
    return key


def _unkeyed(record: dict) -> list[dict]:
    return [
        {k: v for k, v in item.items() if k != "key_ref"} for item in record["selected_increments"]
    ]


def _missing(directory: Path, summary: dict, *, legacy_keys: bool) -> Counter:
    """Compare the same attachment variants on replay, including unversioned receipts."""
    version = summary.get("report_format", 0)
    if type(version) is not int or version not in (0, 1):
        raise ValueError("Unsupported attachment report format")
    if not version and not summary["missing"]:
        return Counter()
    report = selection._safe_child(directory, "missing_media_report.csv")
    with report.open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream)
        if not version:
            missing = Counter((row["message_id"], row["file_path"]) for row in rows)
            counted = missing.total()
        else:
            outcomes = Counter()
            missing = Counter()
            counted = 0
            for row in rows:
                outcomes[row["outcome"]] += 1
                originally_counted = row["counted_missing"].lower() in ("true", "1")
                counted += originally_counted
                if legacy_keys and originally_counted:
                    missing[row["message_id"], row["file_path"]] += 1
                elif not legacy_keys:
                    identity = row["attachment_identity"]
                    if not identity:
                        raise ValueError("Missing stable attachment identity in report")
                    missing[identity] += 1
            if outcomes != Counter(summary["report_outcomes"]):
                raise ValueError("Attachment report outcomes disagree with the receipt")
    if counted != summary["missing"]:
        raise ValueError("Missing-attachment report disagrees with its receipt")
    return missing


def _recorded_conflicts(device_dir, receipt):
    """Bind replay omissions to the original report and stable attachment identities."""
    summary = receipt["summary"]
    legacy_complete = receipt["status"] == "complete"
    if legacy_complete and not summary.get("report_outcomes", {}).get("conflict"):
        return {}
    path = selection._safe_child(device_dir, f"logs/{receipt['run']}/missing_media_report.csv")
    # T10 counted some report-only or retained slots separately from copy conflicts.
    # Its published complete receipts predate report digests. Their counts and slot
    # identities are still checked against the original CSV, as in the older replay.
    if not legacy_complete or "conflict_report_sha256" in summary:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != summary.get(
                "conflict_report_sha256"
            ):
                raise ValueError("Conflict report differs from the original import receipt")
    with path.open(encoding="utf-8", newline="") as stream:
        conflicts = {
            row["attachment_identity"]: row["reason"]
            for row in csv.DictReader(stream)
            if row["outcome"] == "conflict"
        }
    if not conflicts or "" in conflicts or len(conflicts) != summary["report_outcomes"]["conflict"]:
        raise ValueError("Conflict report does not identify every omitted attachment")
    return conflicts


def _replay_selection(root, device_dir, receipt, target, history, report_dir, logger):
    expected = receipt["selection"]
    device, snapshot, base = receipt["device"], receipt["snapshot"], receipt["base"]
    directory = selection._snapshot_dir(root, device, snapshot)
    # Recheck the recorded owner before decrypting. Historical sets and roots may
    # legitimately differ from the latest remembered confirmation for this base.
    manifest = selection._read_manifest(directory, device, snapshot)
    remembered = selection._confirmations(manifest).get(base)
    if (
        not remembered
        or remembered.get("base") != expected["base"]
        or remembered.get("account") != receipt["account"]
    ):
        raise ValueError("The saved base or its operator attribution differs from the receipt")
    source = selection._bases(manifest, base).get(base)
    if source is None:
        raise ValueError("The selected base is no longer a saved file in this snapshot")
    key = _saved_key(directory, expected["key_ref"])
    if source.relative_path.lower().endswith((".crypt14", ".crypt15")) and key is None:
        raise ValueError("Missing recorded base key reference")
    increments = [item["local_path"] for item in expected["selected_increments"]]
    increment_keys = {
        item["local_path"]: _saved_key(directory, item["key_ref"])
        for item in expected["selected_increments"]
        if item.get("key_ref") is not None
    }
    if any(
        item["relative_path"].lower().endswith((".crypt14", ".crypt15"))
        and item["local_path"] not in increment_keys
        for item in expected["selected_increments"]
    ):
        raise ValueError("Missing recorded increment key reference")
    importer._guard_order({"history": history}, expected, True, explicit_scope=True)
    with selection.prepare_base(
        root,
        device,
        snapshot,
        base,
        account=receipt["account"],
        key_file=key,
        media_roots=expected["media_roots"],
        increments=increments,
        increment_keys=increment_keys,
        remember=False,
        validate_target=lambda db: importer.check_account_match(db, target, logger),
    ) as prepared:
        actual = prepared.selection
        actual["contact_path_format"] = importer.contact_path_format(expected)
        if (
            actual["base"] != expected["base"]
            or actual["account"] != expected["account"]
            or actual["media_roots"] != expected["media_roots"]
            or _unkeyed(actual) != _unkeyed(expected)
            or actual["applied_order"] != expected["applied_order"]
        ):
            raise ValueError("The prepared inputs differ from their recorded selection or order")
        same = bool(
            history
            and history[-1]["base"] == actual["base"]
            and importer._applied(history[-1]) == importer._applied(actual)
        )
        bindings = receipt["summary"].get("mac_attachment_paths", {})
        if not isinstance(bindings, dict):
            raise ValueError("Invalid Mac attachment bindings in import receipt")
        summary = importer.import_prepared(
            replace(
                prepared,
                replay_mac_attachments=bindings,
                replay_conflicts=_recorded_conflicts(device_dir, receipt),
            ),
            device_dir,
            target,
            logger,
            report_dir=report_dir,
            reuse_published_database=same,
        )
        history.append(importer._history_entry(expected, receipt["run"]))
        return summary


def run_replay(
    root, device, account, output, *, receipts=None, debug=False, include_ios=False
) -> int:
    """Replay successful selections, in order, into a fresh standalone Viewer archive."""
    root = Path(root).expanduser().resolve()
    started = time.monotonic()
    report = {
        "kind": "wab-account-replay",
        "format": 1,
        "status": "in-progress",
        "device": device,
        "account": account,
        "started_at": importer._now(),
        "steps": [],
    }
    run_dir = None
    logger = logging.Logger("wab-offline-replay", logging.DEBUG if debug else logging.INFO)
    logger.addHandler(logging.StreamHandler())
    log = None
    try:
        capture._resolve_device_dir(str(root), device)
        device_dir = selection._safe_child(root, "sources/" + device)
        selection._account_name(account, {}, root)
        dest = _destination(root, account, output)
        with selection._publication_lock(root):
            full_history = receipts is None
            original_target = None
            if full_history:
                original_target = selection._safe_child(root, f"wab/{account}")
                state = importer._load_state(original_target, device, account)
                if state["pending"]:
                    raise ValueError(
                        "The account has an unfinished import; finalize it before replay"
                    )
                receipts = [entry["receipt"] for entry in state["history"]]
            if not receipts:
                raise ValueError("Replay requires at least one successful import receipt")
            logs = selection._safe_child(device_dir, "logs")
            run_dir = Path(tempfile.mkdtemp(dir=logs, prefix="replay-"))
            log = logging.FileHandler(run_dir / "run.log", encoding="utf-8")
            log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(log)
            report.update(output=str(dest), receipts=list(receipts))
            importer._write(run_dir / "receipt.json", report)
            steps = list(_confirmed_receipts(device_dir, device, account, receipts))
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".wab-replay-") as stage:
                # Assemble the new archive directly on the destination volume, then rename it.
                target = Path(stage) / "account"
                target.mkdir(mode=0o700)
                history = []
                for index, receipt in enumerate(steps, 1):
                    logger.info("Replaying %s (%d/%d)", receipt["run"], index, len(steps))
                    reports = run_dir / str(index)
                    reports.mkdir()
                    try:
                        summary = _replay_selection(
                            root, device_dir, receipt, target, history, reports, logger
                        )
                    except importer.MediaProcessingError as exc:
                        summary = exc.summary
                    report["steps"].append({"receipt": receipt["run"], "summary": summary})
                    if summary.get("report_format"):
                        for name in ("missing_media_report.csv", "unreferenced_media_report.csv"):
                            shutil.copyfile(reports / name, run_dir / name)
                        report["media_report_step"] = index
                    importer._write(run_dir / "receipt.json", report)
                    expected_conflicts = _recorded_conflicts(device_dir, receipt)
                    actual_conflicts = set()
                    if expected_conflicts or summary.get("report_outcomes", {}).get("conflict"):
                        with (reports / "missing_media_report.csv").open(
                            encoding="utf-8", newline=""
                        ) as stream:
                            actual_conflicts = {
                                row["attachment_identity"]
                                for row in csv.DictReader(stream)
                                if row["outcome"] == "conflict"
                            }
                    if (
                        summary["errors"]
                        or actual_conflicts != expected_conflicts.keys()
                        or (summary["conflicts"] and not expected_conflicts)
                    ):
                        raise ValueError(
                            summary.get("problem")
                            or "A recorded selection could not be replayed cleanly"
                        )
                    if summary.get("mac_attachment_paths", {}) != receipt["summary"].get(
                        "mac_attachment_paths", {}
                    ):
                        raise ValueError(
                            "Replay could not reproduce the recorded Mac attachment paths"
                        )
                    expected_unlinked = receipt["summary"].get("unlinked_addon_receipts")
                    if (
                        expected_unlinked is not None
                        and summary.get("unlinked_addon_receipts", 0) > expected_unlinked
                    ):
                        raise ValueError(
                            "Replay could not link a previously resolved device receipt"
                        )
                    if summary["missing"] or summary.get("report_format"):
                        original = receipt["summary"]
                        legacy_keys = not original.get("report_format")
                        current = _missing(reports, summary, legacy_keys=legacy_keys)
                        original_dir = selection._safe_child(device_dir, "logs/" + receipt["run"])
                        if current - _missing(original_dir, original, legacy_keys=legacy_keys):
                            raise ValueError(
                                "Replay lost an attachment that was available at import"
                            )
                (target / ".wab-import").mkdir()
                importer._write(
                    target / importer._STATE,
                    {
                        "format": 1,
                        "account": account,
                        "device": device,
                        "pending": None,
                        "history": history,
                    },
                )
                report["avatars"] = importer.apply_saved_avatars(target, device_dir, account)
                if full_history or include_ios:
                    from .main import _get_version
                    from .managed_ios import replay_sources

                    report["ios_captures"] = replay_sources(
                        root,
                        target,
                        account,
                        _get_version(),
                        original=original_target,
                        require_ios=include_ios,
                    )
                _destination(root, account, output)
                if os.name == "nt" and dest.exists():
                    # Windows cannot rename a directory over an existing empty directory.
                    dest.rmdir()
                target.rename(dest)
            report["status"] = (
                "complete-with-conflicts"
                if report["steps"][-1]["summary"].get("report_outcomes", {}).get("conflict")
                else "complete"
            )
            report.update(
                finished_at=importer._now(), elapsed_seconds=round(time.monotonic() - started, 3)
            )
            importer._write(run_dir / "receipt.json", report)
            logger.info(
                "Rebuilt %s from %d selections (%s). Replay receipt: %s",
                dest,
                len(steps),
                report["status"],
                run_dir / "receipt.json",
            )
        return 0
    except (Exception, SystemExit, KeyboardInterrupt) as exc:
        report.update(status="incomplete", problem=str(exc) or type(exc).__name__)
        logger.error("Replay incomplete: %s", report["problem"])
        return 1
    finally:
        if run_dir is not None and report["status"] == "incomplete":
            report.update(
                finished_at=importer._now(), elapsed_seconds=round(time.monotonic() - started, 3)
            )
            try:
                importer._write(run_dir / "receipt.json", report)
            except OSError as exc:
                logger.error("Could not finalize replay receipt: %s", exc)
        if log is not None:
            log.close()
