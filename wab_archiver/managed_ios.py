"""Attach a completed local iPhone capture to a confirmed Android account."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import plistlib
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from . import backup_reader, capture, ios_preflight, offline_account, offline_import
from .offline_publication import _rename_new
from .offline_selection import _publication_lock, _safe_child, _same_open_file

HISTORY = ".wab-import/ios"
_SAVED = "sources/.ios-captures"
_CONFIRMATIONS = "sources/.ios-confirmations"
_HASH = re.compile(r"[0-9a-f]{64}")
_DATABASES = {"ChatStorage.sqlite", "ContactsV2.sqlite"} | {
    path for candidates, _ in backup_reader._IOS_AUXILIARY_DATABASES for path in candidates
}


def _domain(business):
    return backup_reader._WA_BUSINESS_DOMAIN if business else backup_reader._WA_DOMAIN


def _fingerprint(domain, files):
    encoded = json.dumps([domain, files], separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_receipt(directory):
    receipt = offline_import._read(_safe_child(directory, "receipt.json"))
    if (
        receipt.get("format") != 1
        or receipt.get("kind") != "wab-ios-capture"
        or receipt.get("id") != directory.name
        or not _HASH.fullmatch(directory.name)
        or not isinstance(receipt.get("device"), str)
        or not capture._LABEL_RE.fullmatch(receipt["device"])
        or receipt.get("account") != offline_account.normalize_phone(receipt.get("account"))
        or receipt.get("app") not in ("WhatsApp", "WhatsApp Business")
        or receipt.get("owner_basis") not in ("operator", "native-and-operator")
        or not isinstance(receipt.get("imported_at"), str)
        or not _HASH.fullmatch(str(receipt.get("chat_sha256", "")))
    ):
        raise ValueError("Invalid iPhone capture receipt")
    return receipt


def _receipts(parent):
    if parent.exists():
        for folder in sorted(parent.iterdir()):
            if not folder.name.startswith("."):
                yield _read_receipt(_safe_child(parent, folder.name))


def source_history(target):
    """Discover only atomically published source archives owned by this account."""
    records = list(_receipts(_safe_child(target, HISTORY)))
    if records:
        account = offline_import._read(_safe_child(target, offline_import._STATE)).get("account")
        if any(record["account"] != account for record in records):
            raise ValueError("iPhone source owner conflicts with the managed account")
    return sorted(records, key=lambda record: (record["imported_at"], record["id"]))


def _owner_from_plist(path, account):
    try:
        with path.open("rb") as stream:
            values = plistlib.load(stream)
        if not isinstance(values, dict):
            raise ValueError()
    except Exception as exc:
        raise ValueError("Cannot read the selected app's owner preferences") from exc
    expected = account[1:] + "@s.whatsapp.net"
    for key in ("OwnJabberID", "LastOwnJabberID"):
        if values.get(key) not in (None, "", expected):
            raise ValueError("The selected app's native owner conflicts with the confirmed account")
    return "native-and-operator" if values.get("OwnJabberID") else "operator"


def _files(backup, domain, *, saved=False):
    """Read selected native database/media entries only, in a stable order."""
    manifest = ios_preflight._regular_file(backup, Path("Manifest.db"))
    with closing(ios_preflight._connect_readonly(manifest)) as db:
        if (
            saved
            and db.execute(
                "SELECT 1 FROM Files WHERE domain IS NOT ? OR flags IS NOT 1 LIMIT 1", (domain,)
            ).fetchone()
        ):
            raise ValueError("Unexpected entry in the saved iPhone manifest")
        if db.execute(
            "SELECT 1 FROM Files a JOIN Files b ON b.fileID=a.fileID "
            "WHERE a.domain=? AND b.domain=? LIMIT 1",
            (domain, _domain(domain == backup_reader._WA_DOMAIN)),
        ).fetchone():
            raise ValueError("The backup shares a physical file between WhatsApp app domains")
        rows = db.execute(
            "SELECT relativePath,fileID FROM Files WHERE domain=? AND flags=1 ORDER BY relativePath",
            (domain,),
        )
        previous = None
        prefs = "Library/Preferences/" + domain.removeprefix("AppDomainGroup-") + ".plist"
        for name, file_id in rows:
            if not isinstance(name, str):
                raise ValueError("Invalid iPhone manifest path")
            if (
                name != prefs
                and name not in _DATABASES
                and not name.startswith(("Message/", "Media/"))
            ):
                if saved:
                    raise ValueError("Unexpected path in the saved iPhone manifest")
                continue
            if not capture._is_safe_relative(name) or "\\" in name or "\0" in name:
                raise ValueError("Unsafe path in the iPhone manifest")
            if saved and name == prefs:
                raise ValueError("Unexpected owner preferences in a saved capture")
            if name == previous:
                raise ValueError("Duplicate path in the selected WhatsApp app")
            previous = name
            if not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{40}", file_id):
                raise ValueError("Invalid iPhone manifest file identifier")
            path = _safe_child(backup, f"{file_id[:2]}/{file_id}")
            if path.exists() and not path.is_file():
                raise ValueError("Invalid iPhone backup file")
            yield name, file_id, path, name == prefs


def _source_stamp(backup, domain):
    """Notice replaced, added, removed or edited inputs across prompting and copying."""
    checksum = hashlib.sha256()

    def observe(path):
        try:
            st = path.lstat()
        except FileNotFoundError:
            stamp = None
        else:
            stamp = (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        checksum.update(json.dumps([path.relative_to(backup).as_posix(), stamp]).encode())

    for name in (
        "Status.plist",
        "Manifest.plist",
        "Manifest.db",
        "Manifest.db-wal",
        "Manifest.db-journal",
    ):
        observe(backup / name)
    for _, _, path, _ in _files(backup, domain):
        observe(path)
    return checksum.digest()


def _save_source(backup, staged, domain, account):
    """Save a restricted, replayable backup without other apps or preference files."""
    (staged / "Manifest.plist").write_bytes(plistlib.dumps({"IsEncrypted": False}))
    basis = "operator"
    files = []
    chat_hash = None
    with closing(sqlite3.connect(staged / "Manifest.db")) as db:
        db.execute(
            "CREATE TABLE Files(relativePath TEXT PRIMARY KEY, fileID TEXT UNIQUE, domain TEXT, flags INTEGER)"
        )
        for name, file_id, source, prefs in _files(backup, domain):
            if prefs:
                basis = _owner_from_plist(source, account)
                continue
            # Missing optional files stay absent for native missing-media reporting.
            if not source.exists():
                continue
            destination = staged / file_id[:2] / file_id
            destination.parent.mkdir(exist_ok=True)
            with source.open("rb") as incoming, destination.open("xb") as output:
                before = os.fstat(incoming.fileno())
                checksum = hashlib.sha256()
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    output.write(block)
                    checksum.update(block)
                if not _same_open_file(before, os.fstat(incoming.fileno())) or not os.path.samestat(
                    before, source.stat()
                ):
                    raise ValueError(
                        "Selected backup changed during import; use a completed local copy"
                    )
            digest = checksum.hexdigest()
            files.append((name, digest))
            if name == "ChatStorage.sqlite":
                chat_hash = digest
            db.execute("INSERT INTO Files VALUES(?,?,?,1)", (name, file_id, domain))
        db.commit()
    if chat_hash is None:
        raise ValueError("Missing selected iPhone chat database")
    return _fingerprint(domain, files), chat_hash, basis


def _verify_saved(saved, receipt):
    domain = _domain(receipt["app"] == "WhatsApp Business")
    files = [(name, _digest(path)) for name, _, path, _ in _files(saved, domain, saved=True)]
    if (
        _fingerprint(domain, files) != receipt["id"]
        or dict(files).get("ChatStorage.sqlite") != receipt["chat_sha256"]
    ):
        raise ValueError("Saved iPhone source differs from its receipt")


def _build(saved, target, receipt, tool_version):
    from .main import run_forward_mode

    business = receipt["app"] == "WhatsApp Business"
    ios_preflight._check(saved, business, tool_version)
    args = argparse.Namespace(
        command="import-ios",
        ios_backup=str(saved),
        output=str(target),
        business=business,
        from_adb=False,
        contacts=None,
        ios_contacts=None,
        ios_password=None,
        wa_roots=[],
        since=None,
        limit=None,
        dry_run=False,
        timezone=None,
        log=None,
    )
    logger = logging.getLogger("wab-managed-ios")
    counts = run_forward_mode(args, logger)
    if counts["errors"]:
        raise ValueError("iPhone archive processing reported errors; inspect the selected backup")
    offline_import._write(target / "receipt.json", receipt)
    return counts


def _bind_source(saved, retain_as, receipt_path, receipt):
    if retain_as is not None:
        _rename_new(saved, retain_as)
    if receipt_path is not None:
        if receipt_path.exists():
            if offline_import._read(receipt_path) != receipt:
                raise ValueError(
                    "Saved iPhone owner confirmation conflicts with the source receipt"
                )
        else:
            receipt_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                dir=receipt_path.parent, prefix=".confirming-"
            ) as temp:
                staged = Path(temp) / "receipt.json"
                offline_import._write(staged, receipt)
                _rename_new(staged, receipt_path)


def _publish(saved, target, receipt, tool_version, *, retain_as=None, receipt_path=None):
    parent = _safe_child(target, HISTORY)
    parent.mkdir(exist_ok=True, parents=True)
    destination = _safe_child(parent, receipt["id"])
    if destination.exists():
        if _read_receipt(destination) != receipt or not all(
            _safe_child(destination, path).is_file()
            for path in (".wa_media_archiver.db", "Whatsapp Databases/ChatStorage.sqlite")
        ):
            raise ValueError(
                "The existing iPhone capture is incomplete or conflicts with its receipt"
            )
        _bind_source(saved, retain_as, receipt_path, receipt)
        return False
    with tempfile.TemporaryDirectory(dir=parent, prefix=".building-") as temp:
        stage = Path(temp) / "archive"
        stage.mkdir(mode=0o700)
        counts = _build(saved, stage, receipt, tool_version)
        # A durable receipt implies the native archive was built successfully.
        # If interrupted between renames, retry or replay can finish publication.
        _bind_source(saved, retain_as, receipt_path, receipt)
        _rename_new(stage, destination)
        print(
            f"iPhone capture published. Media copied: {counts['copied']}. Missing: {counts['missing']}."
        )
    return True


def _confirmations(root):
    parent = _safe_child(root, _CONFIRMATIONS)
    if parent.is_dir():
        for owner in parent.iterdir():
            if offline_account.normalize_phone(owner.name) != owner.name:
                raise ValueError("Invalid owner in iPhone source confirmations")
            folder = _safe_child(parent, owner.name)
            for filename in folder.glob("*.json"):
                record = offline_import._read(_safe_child(folder, filename.name))
                if record.get("account") != owner.name or record.get("id") != filename.stem:
                    raise ValueError("Invalid saved iPhone source confirmation")
                yield record


def replay_sources(root, target, account, version, *, original=None, require_ios=False):
    """Cross-check source bytes, account confirmations and surviving archive receipts."""
    saved = _safe_child(root, _SAVED)
    confirmed = {r["id"]: r for r in _confirmations(root) if r["account"] == account}
    retained = {r["id"]: r for r in _receipts(saved) if r["account"] == account}
    if confirmed != retained:
        raise ValueError("Retained iPhone captures disagree with the account's saved confirmations")
    if require_ios and not confirmed:
        raise ValueError("No saved iPhone capture confirmations for this account")
    if original is not None:
        for record in source_history(original):
            if confirmed.get(record["id"]) != record:
                raise ValueError("A published iPhone capture is missing from saved confirmations")
    for digest, receipt in sorted(confirmed.items()):
        source = _safe_child(saved, digest)
        _verify_saved(source, receipt)
        _publish(source, target, receipt, version)
    return list(confirmed)


def _select_account(root, value):
    if value is None:
        offline_account.ensure_interactive()
        numbers = offline_account._known_numbers(root)
        if not numbers:
            raise ValueError("No existing managed phone-number account is available")
        print("Existing accounts: " + ", ".join(numbers), file=sys.stderr)
        value = offline_account._read_line(
            "Enter the owner's number shown in the selected iPhone app's Settings:"
        )
    return offline_account.normalize_phone(value)


def run_import_ios(args, tool_version):
    try:
        root = Path(args.root).expanduser().resolve()
        backup = Path(args.ios_backup).expanduser().resolve()
        capture._resolve_device_dir(str(root), args.device)
        if (
            root.is_relative_to(backup)
            or backup.is_relative_to(root / "wab")
            or backup.is_relative_to(root / _SAVED)
        ):
            raise ValueError(
                "Select a separate local backup outside managed archive and iPhone capture folders"
            )
        ios_preflight._check(backup, args.business, tool_version)
        domain = _domain(args.business)
        initial = _source_stamp(backup, domain)
        account = _select_account(root, args.account)
        target = _safe_child(root, "wab/" + account)
        if not target.is_dir() or not _safe_child(target, offline_import._STATE).is_file():
            raise ValueError("No existing managed Android archive for the confirmed number")
        with _publication_lock(root), _publication_lock(target):
            ios_preflight._check(backup, args.business, tool_version)
            state = offline_import._read(_safe_child(target, offline_import._STATE))
            state = offline_import._load_state(target, state.get("device"), account)
            device = state.get("device")
            if not isinstance(device, str) or not capture._LABEL_RE.fullmatch(device):
                raise ValueError("Invalid device in the managed Android account")
            android_dir = _safe_child(root, "sources/" + device)
            if (
                not state["history"]
                or state["pending"]
                or not _safe_child(target, offline_import._WORKING_DB).is_file()
                or not _safe_child(target, offline_import._INDEX).is_file()
                or offline_import._needs_repair(android_dir, state)
            ):
                raise ValueError(
                    "Finish the existing account's Android import before adding an iPhone capture"
                )
            store = _safe_child(root, _SAVED)
            store.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=store, prefix=".saving-") as temp:
                staged = Path(temp) / "backup"
                staged.mkdir(mode=0o700)
                digest, chat_hash, basis = _save_source(backup, staged, domain, account)
                if _source_stamp(backup, domain) != initial:
                    raise ValueError(
                        "The selected iPhone backup changed during import; retry with a completed backup"
                    )
                ios_preflight._check(backup, args.business, tool_version)
                app = "WhatsApp Business" if args.business else "WhatsApp"
                previous_records = {r["id"]: r for r in _confirmations(root)}
                for previous in _receipts(store):
                    if previous_records.setdefault(previous["id"], previous) != previous:
                        raise ValueError("Saved iPhone capture and ownership confirmation disagree")
                for previous in previous_records.values():
                    if (
                        previous["app"] == app
                        and previous["chat_sha256"] == chat_hash
                        and previous["account"] != account
                    ):
                        raise ValueError(
                            "This iPhone chat database is already attributed to a different account"
                        )
                saved = _safe_child(store, digest)
                retain_as = None
                if saved.exists():
                    receipt = _read_receipt(saved)
                    _verify_saved(saved, receipt)
                else:
                    receipt = {
                        "kind": "wab-ios-capture",
                        "format": 1,
                        "id": digest,
                        "account": account,
                        "device": args.device,
                        "owner_basis": basis,
                        "chat_sha256": chat_hash,
                        "app": app,
                        "imported_at": offline_import._now(),
                    }
                    # A surviving confirmation also permits repairing a lost saved
                    # capture from the identical original bytes and attribution.
                    receipt = previous_records.get(digest, receipt)
                    offline_import._write(staged / "receipt.json", receipt)
                    ios_preflight._check(staged, args.business, tool_version)
                    retain_as, saved = saved, staged
                if receipt["account"] != account or receipt["app"] != app:
                    raise ValueError("Existing iPhone capture attribution conflicts")
                receipt_path = _safe_child(root, f"{_CONFIRMATIONS}/{account}/{digest}.json")
                if not _publish(
                    saved,
                    target,
                    receipt,
                    tool_version,
                    retain_as=retain_as,
                    receipt_path=receipt_path,
                ):
                    print("This iPhone capture is already in the account history.")
                print(
                    f"Account {account} · {app} · source {receipt['device']} · owner evidence: {basis}"
                )
        return 0
    except (
        OSError,
        ValueError,
        RuntimeError,
        sqlite3.Error,
        SystemExit,
        capture.CaptureError,
    ) as exc:
        print(f"iPhone import failed: {exc}", file=sys.stderr)
        return 1
