"""Publish a confirmed base to a managed account archive and record its import receipt."""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from wab_archiver import capture, offline_account
from wab_archiver import offline_selection as selection
from wab_archiver.avatar_store import AVATAR_MANIFEST
from wab_archiver.offline_avatars import apply_saved_avatars
from wab_archiver.offline_chat_paths import CURRENT_CONTACT_PATH_FORMAT, contact_path_format
from wab_archiver.offline_forward import MediaProcessingError, check_account_match, import_prepared
from wab_archiver.offline_publication import rollback_new_media

_STATE = ".wab-import/state.json"
_RECOVERY = ".wab-import/recovery"
_WORKING_DB = "Whatsapp Databases/msgstore.db"
_INDEX = ".wa_media_archiver.db"
_DATABASES = (_WORKING_DB, _INDEX, "Whatsapp Databases/preserved_messages.db")
_SIDECARS = ("-wal", "-shm", "-journal")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _read(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"Invalid import metadata: {path.name}")
    return value


def _write(path: Path, value: dict) -> None:
    capture._write_json(str(path), value)


def _time_stage(receipt: dict, started: float) -> float:
    elapsed = time.monotonic() - started
    durations = receipt["stage_seconds"]
    previous = sum(
        value
        for stage, value in durations.items()
        if stage != receipt["stage"] and value is not None
    )
    durations[receipt["stage"]] = round(max(0.0, elapsed - previous), 3)
    return round(elapsed, 3)


def _load_state(target: Path, device: str, account: str) -> dict:
    path = selection._safe_child(target, _STATE)
    if not path.is_file():
        raise ValueError(f"Existing archive has no managed import state: {target}")
    state = _read(path)
    if (state.get("format"), state.get("device"), state.get("account")) != (1, device, account):
        raise ValueError("Existing archive has a conflicting device or account")
    history = state.get("history")
    if not isinstance(history, list) or not all(
        isinstance(h, dict)
        and isinstance(h.get("base"), dict)
        and h["base"].get("sha256")
        and h["base"].get("device") == device
        and h.get("receipt")
        for h in history
    ):
        raise ValueError("Invalid ordered import history")
    return state


def _create_target(target: Path, device: str) -> dict:
    state = {"format": 1, "device": device, "account": target.name, "history": [], "pending": None}
    target.parent.mkdir(exist_ok=True)
    # Publish the directory and its ownership record together, including on a first-run crash.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".wab-account-") as temp:
        staged = Path(temp) / "account"
        (staged / ".wab-import").mkdir(parents=True)
        _write(staged / _STATE, state)
        staged.rename(target)
    return state


def _applied(record: dict) -> list[tuple[str, str]]:
    """The exact files in validated sequence order, independent of CLI option order."""
    items = record.get("selected_increments", [])
    order = record.get("applied_order", [])
    identities = {item["local_path"]: item["sha256"] for item in items}
    if len(identities) != len(items) or len(order) != len(items) or set(order) != set(identities):
        raise ValueError("Increment selection differs from the recorded applied sequence")
    return [(path, identities[path]) for path in order]


def _history_entry(record: dict, run: str) -> dict:
    return {
        "base": record["base"],
        "media_roots": record["media_roots"],
        "key_ref": record["key_ref"],
        "selected_increments": record["selected_increments"],
        "applied_order": record["applied_order"],
        "receipt": run,
        "contact_path_format": contact_path_format(record),
    }


def _needs_repair(device_dir: Path, state: dict) -> bool:
    """Consult only the active publication, including receipts written by T06."""
    if not state["history"]:
        return False
    run = state["history"][-1]["receipt"]
    if not isinstance(run, str) or not run.startswith("import-") or "/" in run:
        raise ValueError("Invalid current import receipt reference")
    last = _read(selection._safe_child(device_dir, f"logs/{run}/receipt.json"))
    if (
        (last.get("run"), last.get("device"), last.get("account"))
        != (run, state["device"], state["account"])
        or last.get("published") is not True
        or last.get("status") not in ("incomplete", "complete", "complete-with-conflicts")
    ):
        raise ValueError("The current publication disagrees with its import receipt")
    return last["status"] == "incomplete"


def _guard_order(
    state: dict, selection_record: dict, confirm_next: bool, *, explicit_scope: bool
) -> None:
    history = state["history"]
    base = selection_record["base"]
    roots = selection_record["media_roots"]
    if not history:
        return
    if history[-1]["base"]["sha256"] == base["sha256"]:
        previous = _applied(history[-1])
        selected = _applied(selection_record)
        if [digest for _, digest in selected[: len(previous)]] != [
            digest for _, digest in previous
        ]:
            raise ValueError(
                "The increment selection would drop or replace previously applied inputs"
            )
    if history[-1]["base"] == base:
        # For the same exact base, preserve the identity of every already-applied file.
        if selected[: len(previous)] != previous:
            raise ValueError("Previously applied increments have a conflicting selection")
        if history[-1]["media_roots"] == roots or explicit_scope or confirm_next:
            return
        raise ValueError("Confirm the changed media scope with --media-root or --confirm-next")
    if any(entry["base"] == base for entry in history[:-1]) or (
        base["sha256"] != history[-1]["base"]["sha256"]
        and any(entry["base"]["sha256"] == base["sha256"] for entry in history[:-1])
    ):
        raise ValueError("This base was already applied before the current one")
    if not confirm_next:
        raise ValueError("Confirm the next base with --confirm-next")


def _database_files(target: Path) -> None:
    # An externally replaced DB/sidecar must not redirect writes out of a managed archive.
    for name in (*_DATABASES, _WORKING_DB + ".old"):
        for suffix in ("", *_SIDECARS):
            path = selection._safe_child(target, name + suffix)
            if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
                raise ValueError(f"Unsafe working database file: {name + suffix}")


def _checkpoint(target: Path, state: dict, run: str) -> None:
    directory = selection._safe_child(target, _RECOVERY)
    if directory.exists():
        raise ValueError("Unrecognized existing recovery directory; inspect account import state")
    pending = {"run": run, "phase": "checkpoint", "present": []}
    state["pending"] = pending
    _write(target / _STATE, state)
    directory.mkdir(mode=0o700)
    for index, name in enumerate(_DATABASES):
        db = target / name
        if db.is_file():
            # SQLite's backup API includes committed WAL pages and discards uncommitted work.
            with (
                closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as incoming,
                closing(sqlite3.connect(directory / f"{index}.db")) as saved,
            ):
                incoming.backup(saved)
            pending["present"].append(name)
    # The images are immutable. Only the small manifest selects the visible avatars.
    avatar_manifest = selection._safe_child(target, AVATAR_MANIFEST)
    pending["had_avatar_manifest"] = avatar_manifest.is_file()
    if pending["had_avatar_manifest"]:
        shutil.copyfile(avatar_manifest, directory / "avatars.json")
    pending["phase"] = "writing"
    _write(target / _STATE, state)


def _restore(target: Path, present: list[str]) -> None:
    directory = selection._safe_child(target, _RECOVERY)
    if not isinstance(present, list) or not set(present).issubset(_DATABASES):
        raise ValueError("Invalid recovery database set")
    backups = {
        name: selection._safe_child(directory, f"{i}.db")
        for i, name in enumerate(_DATABASES)
        if name in present
    }
    # Validate all recovery files before replacing any current files.
    for saved in backups.values():
        if not saved.is_file() or not saved.stat().st_size:
            raise ValueError("A required recovery database is missing")
        with closing(sqlite3.connect(saved.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("A recovery database failed its integrity check")
    _database_files(target)
    rollback_new_media(target, directory)
    for name in (*_DATABASES, _WORKING_DB + ".old"):
        path = target / name
        for suffix in _SIDECARS:
            Path(str(path) + suffix).unlink(missing_ok=True)
        if name in backups:
            path.parent.mkdir(exist_ok=True)
            # Keep the checkpoint until every DB is restored; restoration itself can be retried.
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                replacement = Path(temp.name)
            try:
                shutil.copyfile(backups[name], replacement)
                os.replace(replacement, path)
            finally:
                replacement.unlink(missing_ok=True)
        else:
            path.unlink(missing_ok=True)


def _finish_pending(
    target: Path,
    device_dir: Path,
    state: dict,
    logger,
    reason: str = "Interrupted import",
    *,
    started=None,
) -> None:
    """Reconcile the account commit with its receipt and repeat any unfinished rollback."""
    pending = state["pending"]
    if pending is None:
        return
    run = pending["run"]
    if not isinstance(run, str) or not run.startswith("import-") or "/" in run:
        raise ValueError("Invalid recovery receipt reference")
    receipt_path = selection._safe_child(device_dir, f"logs/{run}/receipt.json")
    receipt = _read(receipt_path)
    if (receipt.get("run"), receipt.get("device"), receipt.get("account")) != (
        run,
        state["device"],
        state["account"],
    ):
        raise ValueError("Recovery receipt differs from its managed account or run")
    phase = pending["phase"]
    if phase == "writing":
        if state["history"] and not {_WORKING_DB, _INDEX}.issubset(pending["present"]):
            raise ValueError("Recovery checkpoint is missing previously published databases")
        logger.warning("Restoring previous working database, index and preservation state")
        _restore(target, pending["present"])
        if "had_avatar_manifest" in pending:
            avatar_manifest = selection._safe_child(target, AVATAR_MANIFEST)
            if pending["had_avatar_manifest"]:
                saved = selection._safe_child(target, _RECOVERY + "/avatars.json")
                _write(avatar_manifest, _read(saved))
            else:
                avatar_manifest.unlink(missing_ok=True)
        pending["phase"] = "restored"
        _write(target / _STATE, state)
    if phase == "committed":
        summary = receipt["summary"]
        if summary.get("conflict_report_sha256"):
            receipt["status"] = "complete-with-conflicts"
        else:
            # Finish interrupted older publications under their original policy.
            receipt["status"] = "incomplete" if summary["conflicts"] else "complete"
        receipt["published"] = True
    elif phase in ("checkpoint", "writing", "restored"):
        receipt.update(status="incomplete", published=False, problem=reason)
    else:
        raise ValueError("Unknown import recovery phase")
    if started is None:
        receipt["recovered_at"] = _now()
        # An abrupt process exit has no observed end time or processing duration.
        receipt.setdefault("elapsed_seconds", None)
    else:
        receipt["finished_at"] = _now()
        receipt["elapsed_seconds"] = _time_stage(receipt, started)
    _write(receipt_path, receipt)
    if started is None:
        log_path = selection._safe_child(receipt_path.parent, "run.log")
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(
                f"{_now()} Recovered import result: {receipt['status']}; published={receipt['published']}\n"
            )
        logger.info("Recovered import %s: %s", run, receipt["status"])
    recovery = selection._safe_child(target, _RECOVERY)
    if recovery.exists():
        shutil.rmtree(recovery)
    state["pending"] = None
    _write(target / _STATE, state)


@contextmanager
def _choose_account(root, directory, receipt, key_file, confirm_next):
    """Prompt only for a new selection, before taking the shared publication lock."""
    device, snapshot, base = receipt["device"], receipt["snapshot"], receipt["base"]
    manifest = selection._read_manifest(directory, device, snapshot)
    if receipt["account"] is not None or base in selection._confirmations(manifest):
        yield None, None
        return
    saved = selection._bases(manifest, base).get(base)
    if saved is None:
        raise ValueError("Select an exact saved full-backup path from this snapshot")
    offline_account.ensure_interactive()
    with selection._open_base(directory, saved, None, key_file) as opened:
        phone = offline_account.prompt_phone(opened.database, root, base)
        receipt["account"] = phone
        predecessor = None
        target = selection._safe_child(root, f"wab/{phone}")
        if not confirm_next and target.exists():
            history = _load_state(target, device, phone)["history"]
            if history and history[-1]["base"] != asdict(saved):
                if not offline_account.confirm_next_import(phone):
                    raise ValueError("Import cancelled before updating the existing account")
                predecessor = history[-1]["receipt"]
        yield opened, predecessor


def _import_locked(
    root,
    directory,
    receipt,
    run_dir,
    logger,
    *,
    started,
    key_file,
    media_roots,
    confirm_next,
    no_increments,
    increments,
    increment_keys,
    opened,
    predecessor,
    target_lock,
):
    device, snapshot, base = receipt["device"], receipt["snapshot"], receipt["base"]
    device_dir = directory.parent.parent
    manifest = selection._read_manifest(directory, device, snapshot)
    saved = selection._bases(manifest, base).get(base)
    if saved is None:
        raise ValueError("Select an exact saved full-backup path from this snapshot")
    records = selection._confirmations(manifest)
    record = selection._selection(root, saved, records, receipt["account"], media_roots)
    if no_increments and increments:
        raise ValueError("Choose explicit increments or --no-increments")
    increments = [] if no_increments else increments
    selection.plan_increments(manifest, saved, record, increments)
    target = selection._safe_child(root, f"wab/{record['account']}")
    receipt.update(
        account=record["account"], selection={**record, "applied_order": []}, target=str(target)
    )
    _write(run_dir / "receipt.json", receipt)
    state = None
    repairing = False
    if target.exists():
        # On Windows the persistent lock sentinel belongs only in a managed
        # archive. Reject a foreign directory before any mutation, then repeat
        # the complete validation under the lock.
        if not selection._safe_child(target, _STATE).is_file():
            raise ValueError(f"Existing archive has no managed import state: {target}")
        target_lock.enter_context(selection._publication_lock(target))
        state = _load_state(target, device, record["account"])
    if predecessor is not None:
        if not state or not state["history"] or state["history"][-1]["receipt"] != predecessor:
            raise ValueError("The selected account changed during confirmation; retry the import")
        confirm_next = True
    if state is not None:
        _finish_pending(target, device_dir, state, logger)
        _database_files(target)
        if state["history"] and not all(
            (target / path).is_file() for path in (_WORKING_DB, _INDEX)
        ):
            raise ValueError(
                "Managed database or index is missing; restore or rebuild before importing"
            )
        if not state["history"] and any((target / path).exists() for path in _DATABASES):
            raise ValueError("Account databases exist without an applied import receipt")
        _guard_order(state, record, confirm_next, explicit_scope=media_roots is not None)
        repairing = _needs_repair(device_dir, state)
        if repairing and (
            state["history"][-1]["base"] != record["base"]
            or _applied(state["history"][-1]) != _applied(record)
        ):
            raise ValueError(
                "Repeat the current incomplete import with its original base and increments before advancing to another selection"
            )
    logger.info("Preparing %s for account %s", base, record["account"])
    _time_stage(receipt, started)
    receipt["stage"] = "preparation"
    _write(run_dir / "receipt.json", receipt)
    with selection.prepare_base(
        root,
        device,
        snapshot,
        base,
        account=record["account"],
        key_file=key_file,
        media_roots=record["media_roots"],
        validate_target=lambda db: check_account_match(db, target, logger),
        increments=increments,
        increment_keys=increment_keys,
        _opened=opened,
    ) as prepared:
        record = prepared.selection
        receipt["selection"] = record
        _time_stage(receipt, started)
        receipt["stage"] = "publication"
        _write(run_dir / "receipt.json", receipt)
        if state is None:
            state = _create_target(target, device)
            target_lock.enter_context(selection._publication_lock(target))
        try:
            _checkpoint(target, state, run_dir.name)
            logger.info("Updating working database, preservation history, media and index")
            history = state["history"]
            same_input = bool(
                history
                and history[-1]["base"] == record["base"]
                and _applied(history[-1]) == _applied(record)
            )
            exact_repeat = same_input and history[-1]["media_roots"] == record["media_roots"]
            # A repeat replaces the most recent receipt. Keep its original predecessor
            # so the surviving ordered reference list is independently replayable.
            replace_current = exact_repeat or repairing
            record["contact_path_format"] = (
                contact_path_format(history[-1]) if replace_current else CURRENT_CONTACT_PATH_FORMAT
            )
            prior = history[:-1] if replace_current else history
            receipt["previous_receipt"] = prior[-1]["receipt"] if prior else None
            try:
                summary = import_prepared(
                    prepared,
                    device_dir,
                    target,
                    logger,
                    report_dir=run_dir,
                    reuse_published_database=same_input,
                )
            except MediaProcessingError as exc:
                receipt["summary"] = exc.summary
                _write(run_dir / "receipt.json", receipt)
                raise
            receipt["summary"] = summary
            _time_stage(receipt, started)
            _write(run_dir / "receipt.json", receipt)
            if summary["errors"]:
                raise ValueError(f"Archive processing reported {summary['errors']} error(s)")
            if not all((target / path).is_file() for path in (_WORKING_DB, _INDEX)):
                raise ValueError("Import did not publish both the working database and index")
            summary["avatars"] = apply_saved_avatars(target, device_dir, record["account"])
            _write(run_dir / "receipt.json", receipt)
            entry = _history_entry(record, run_dir.name)
            if replace_current:
                history[-1] = entry
            else:
                history.append(entry)
            state["pending"]["phase"] = "committed"
            _write(target / _STATE, state)
        except (Exception, SystemExit, KeyboardInterrupt) as exc:
            # Read from disk: an attempted commit may have failed before its atomic replace.
            state = _load_state(target, device, record["account"])
            _finish_pending(
                target, device_dir, state, logger, str(exc) or type(exc).__name__, started=started
            )
            raise
        _finish_pending(target, device_dir, state, logger, started=started)
        return _read(run_dir / "receipt.json")


def run_import(
    root,
    device,
    snapshot,
    base=None,
    *,
    account=None,
    key_file=None,
    media_roots=None,
    confirm_next=False,
    no_increments=False,
    increments=None,
    increment_keys=None,
    debug=False,
    on_receipt=None,
    expected_previous=None,
) -> int:
    """List saved bases or import one into its standard WAB account archive."""
    root = Path(root).expanduser().resolve()
    try:
        directory = selection._snapshot_dir(root, device, snapshot)
        if base is None:
            entries = selection.list_bases(root, device, snapshot)
            if not entries:
                print("No saved full-backup candidates in this snapshot.")
            for entry in entries:
                print(f"{entry.local_path}\t{entry.size} bytes\t{entry.sha256}")
            return 0
        logs = selection._safe_child(directory.parent.parent, "logs")
        logs.mkdir(mode=0o700, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
        run_dir = Path(tempfile.mkdtemp(dir=logs, prefix=f"import-{stamp}-"))
    except (OSError, ValueError) as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1
    started = time.monotonic()
    logger = logging.Logger("wab-offline-import", logging.DEBUG if debug else logging.INFO)
    console = logging.StreamHandler()
    logger.addHandler(console)
    receipt = {
        "format": 1,
        "kind": "wab-account-import",
        "run": run_dir.name,
        "device": device,
        "snapshot": snapshot,
        "base": base,
        "requested_increments": [] if no_increments else increments,
        "account": account,
        "started_at": _now(),
        "stage": "selection",
        "stage_seconds": {"selection": None, "preparation": None, "publication": None},
        "status": "in-progress",
        "published": False,
        "log": str(run_dir / "run.log"),
        "summary": {},
    }
    path = run_dir / "receipt.json"
    if on_receipt is not None:
        on_receipt(path)
    handler = None
    try:
        handler = logging.FileHandler(run_dir / "run.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        _write(path, receipt)
        logger.info("Selecting %s from device %s, snapshot %s", base, device, snapshot)
        # This existing root is stable before the first archive exists. Serialize publication
        # and account guards so rejected target selections cannot pin an account confirmation.
        with (
            _choose_account(root, directory, receipt, key_file, confirm_next) as (
                opened,
                predecessor,
            ),
            selection._publication_lock(root),
            ExitStack() as target_lock,
        ):
            final = _import_locked(
                root,
                directory,
                receipt,
                run_dir,
                logger,
                started=started,
                key_file=key_file,
                media_roots=media_roots,
                confirm_next=confirm_next,
                no_increments=no_increments,
                increments=increments,
                increment_keys=increment_keys,
                opened=opened,
                predecessor=predecessor or expected_previous,
                target_lock=target_lock,
            )
        logger.info(
            "Result %s in %.3f s; receipt %s; log %s; stage seconds %s; counts %s",
            final["status"],
            time.monotonic() - started,
            path,
            receipt["log"],
            final["stage_seconds"],
            {
                key: value
                for key, value in final["summary"].items()
                if key != "mac_attachment_paths"
            },
        )
        return 1 if final["status"] == "incomplete" else 0
    except (Exception, SystemExit, KeyboardInterrupt) as exc:
        reason = str(exc) or type(exc).__name__
        logger.error("Import incomplete: %s. Receipt %s; log %s", reason, path, receipt["log"])
        try:
            receipt = _read(path) if path.is_file() else receipt
            if receipt.get("status") == "in-progress":
                receipt.update(
                    status="incomplete",
                    problem=reason,
                    finished_at=_now(),
                    elapsed_seconds=_time_stage(receipt, started),
                )
                _write(path, receipt)
        except (ValueError, OSError) as write_error:
            logger.error("Could not finalize the receipt: %s", write_error)
        return 1
    finally:
        if handler is not None:
            handler.close()
