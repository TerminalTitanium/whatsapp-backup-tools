"""Match saved Android attachment requirements to verified, replayable Mac files."""

import csv
import hashlib
import json
import os
import re
import stat
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from . import capture, offline_attachments
from . import offline_selection as selection

_MAP = "confirmed-attachments.tsv"
_LOCATOR = "device account snapshot database database_sha256 applied_sha256 message_id kind media_row_id attachment_identity".split()
_EVIDENCE = "file_path sha256 chat_jid stanza_id from_me sender_jid".split()
_FIELDS = _LOCATOR + _EVIDENCE + "mac_file saved_file saved_sha256 saved_size basis".split()
_WRITE_FIELDS = [*_FIELDS, "unique_native_slot"]


@dataclass(frozen=True)
class MacFile:
    path: Path
    source_id: str
    sha256: str
    size: int
    filename: str


def _read_table(path, fields, delimiter):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        if not set(fields) <= set(reader.fieldnames or ()):
            raise ValueError(f"Missing required columns in {Path(path).name}")
        rows = list(reader)
        if any(None in row or any(value is None for value in row.values()) for row in rows):
            raise ValueError(f"Malformed row in {Path(path).name}")
        return rows


def _scope(row):
    return (
        row["snapshot"],
        row["database"],
        row["database_sha256"],
        tuple(json.loads(row["applied_sha256"])),
    )


def _selection_scope(base, record):
    return (
        base["snapshot"],
        base["local_path"],
        base["sha256"],
        selection.selection_digests(base["sha256"], record)[1:],
    )


def _location(row):
    return int(row["message_id"]), row["kind"], int(row["media_row_id"])


def _key(row):
    return row["device"], row["account"], _scope(row), _location(row), row["attachment_identity"]


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _tables(device_dir):
    sources = device_dir.parent
    if sources.name != "sources" or not sources.is_dir():
        return
    for source in sorted(sources.iterdir()):
        if source.is_symlink() or not source.is_dir():
            continue
        media = source / "media"
        path = media / _MAP
        if path.is_file():
            yield selection._safe_child(sources, f"{source.name}/media/{_MAP}")


def _saved_files(device_dir, account):
    for table in _tables(device_dir):
        for row in _read_table(table, _FIELDS, "\t"):
            if (row["device"], row["account"]) != (device_dir.name, account):
                continue
            sha = row["saved_sha256"]
            if not re.fullmatch("[0-9a-f]{64}", sha) or row["saved_file"] != f"files/{sha}":
                raise ValueError("Invalid Mac media package file reference")
            if row["basis"] not in ("operator", "operator_sha256", "sha256") or (
                not row["sha256"] and row["basis"] != "operator"
            ):
                raise ValueError("Invalid Mac attachment match evidence")
            if row["sha256"] and row["sha256"] != sha:
                raise ValueError("Saved Mac file differs from the recorded native SHA-256")
            path = selection._safe_child(table.parent, row["saved_file"])
            yield (
                row,
                MacFile(
                    path,
                    path.relative_to(device_dir.parent.parent).as_posix(),
                    sha,
                    int(row["saved_size"]),
                    Path(row["mac_file"]).name,
                ),
            )


def _bind(matches, key, file):
    prior = matches.get(key)
    if prior is not None and prior.sha256 != file.sha256:
        raise ValueError("Contradictory confirmed Mac files for the same attachment")
    if prior is None or (not prior.path.is_file() and file.path.is_file()):
        matches[key] = file


def _native_slot(jid, outgoing, stanza, sender, kind, digest):
    if not jid or not stanza or not digest or str(outgoing) not in ("0", "1"):
        return None
    participant = sender if jid.endswith("@g.us") and str(outgoing) == "0" else ""
    if jid.endswith("@g.us") and str(outgoing) == "0" and not participant:
        return None
    return jid, str(outgoing), stanza, participant, kind, digest


def load_mappings(device_dir, prepared, items):
    """Verify exact slots; native cross-selection matches also need the same content digest."""
    saved = list(_saved_files(device_dir, prepared.account))
    if not saved:
        return {}
    scope = (
        prepared.base.snapshot,
        prepared.base.local_path,
        prepared.base.sha256,
        selection.selection_digests(prepared.base.sha256, prepared.selection)[1:],
    )
    native = defaultdict(list)
    by_identity = {it.identity: key for key, it in items.items() if it.native}
    for key, item in items.items():
        slot = _native_slot(
            item.chat_jid, item.from_me, item.stanza_id, item.sender_jid, item.kind, item.digest
        )
        if slot is not None:
            native[slot].append(key)
    result = {}
    for row, file in saved:
        if _scope(row) == scope:
            key = _location(row)
            item = items.get(key)
            if (
                item
                and item.identity == row["attachment_identity"]
                and item.digest == (row["sha256"] or None)
            ):
                _bind(result, key, file)
            continue
        slot = _native_slot(
            row["chat_jid"],
            row["from_me"],
            row["stanza_id"],
            row["sender_jid"],
            row["kind"],
            row["sha256"],
        )
        if slot and row.get("unique_native_slot") == "1" and len(native[slot]) == 1:
            _bind(result, native[slot][0], file)
        elif (
            row["basis"] == "operator"
            and row["file_path"]
            and row["attachment_identity"] in by_identity
        ):
            key = by_identity[row["attachment_identity"]]
            item = items[key]
            size_matches = not item.size or item.size == file.size
            if size_matches and (not item.digest or item.digest == file.sha256):
                _bind(result, key, file)
    return result


def load_retained_mappings(device_dir, prepared, rows):
    """Resolve retained gaps through the exact earlier selection stored by the report."""
    saved = {}
    for row, file in _saved_files(device_dir, prepared.account):
        _bind(saved, _key(row), file)
    result = {}
    for row in rows:
        if (
            not row.get("snapshot")
            or row.get("device") != device_dir.name
            or row.get("account") != prepared.account
        ):
            continue
        row = dict(row)
        if not isinstance(row["applied_sha256"], str):
            row["applied_sha256"] = json.dumps(row["applied_sha256"])
        file = saved.get(_key(row))
        if file and (not row.get("sha256") or file.sha256 == row["sha256"]):
            _bind(result, row["attachment_identity"], file)
    return result


def _walk(roots):
    def failed(exc):
        raise exc

    for root in roots:
        for parent, dirs, files in os.walk(root, onerror=failed):
            dirs.sort()
            for name in sorted(files):
                p = Path(parent, name)
                if stat.S_ISREG(p.lstat().st_mode):
                    yield p


def _choices(path, rows, roots):
    explicit, hints = {}, []
    if path is None:
        return explicit, hints
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        table = csv.DictReader(stream, delimiter="\t")
        fields = set(table.fieldnames or ())
        operator = {"attachment_identity", "source_file"} <= fields
        if operator:
            columns = ("source_file",)
        elif {"archive_input_path", "sha256"} <= fields:
            columns = ("archive_input_path",)
        elif set(_FIELDS) <= fields:
            columns = ("saved_file", "mac_file")
        else:
            raise ValueError("Unknown attachment mapping columns")
        for row in table:
            for column in columns:
                name = row.get(column)
                if not name and not operator:
                    continue
                if not name:
                    raise ValueError("Explicit attachment choice requires a source file")
                candidate = (path.parent / name).resolve()
                if (
                    not any(candidate.is_relative_to(root) for root in roots)
                    or not candidate.is_file()
                ):
                    if operator:
                        raise ValueError(
                            "Explicit attachment source must be a file in the selected directories"
                        )
                    continue
                if not operator:
                    hints.append(candidate)
                    continue
                identity = row["attachment_identity"]
                if identity not in rows or identity in explicit:
                    raise ValueError(
                        "Explicit attachment choice is unknown or duplicated in the selected report"
                    )
                original = rows[identity]
                if any(row[k] != original[k] for k in _LOCATOR if k in row):
                    raise ValueError("Explicit choice belongs to a different report selection")
                explicit[identity] = candidate
    return explicit, hints


def _verified_items(root, device, account, history, selected_rows):
    from .offline_forward import _increment_deletions, _message_digest
    from .offline_replay import _saved_key

    result = {}
    groups = defaultdict(list)
    for row in selected_rows:
        groups[_scope(row)].append(row)
    for scope, rows in groups.items():
        record = next(
            (r for r in reversed(history) if _selection_scope(r["base"], r) == scope), None
        )
        if not record:
            raise ValueError("Missing report selection in the confirmed account history")
        snapshot, base, sha, applied = scope
        directory = selection._snapshot_dir(root, device, snapshot)
        manifest = selection._read_manifest(directory, device, snapshot)
        owner = selection._confirmations(manifest).get(base)
        if not owner or owner["account"] != account or owner["base"] != record["base"]:
            raise ValueError("Missing report database owner confirmation")
        keys = {
            i["local_path"]: _saved_key(directory, i["key_ref"])
            for i in record["selected_increments"]
            if i.get("key_ref")
        }
        with selection.prepare_base(
            root,
            device,
            snapshot,
            base,
            account=account,
            key_file=_saved_key(directory, record["key_ref"]),
            media_roots=record["media_roots"],
            increments=record["applied_order"],
            increment_keys=keys,
            remember=False,
        ) as prepared:
            if selection.selection_digests(prepared.base.sha256, prepared.selection) != (
                sha,
                *applied,
            ):
                raise ValueError("Selected media report inputs failed integrity verification")
            items = offline_attachments.read_attachments(
                prepared.database, (sha, *applied), _message_digest
            )
            if any(r["kind"] == "deleted" for r in rows):
                for i, deletion in enumerate(_increment_deletions(prepared.preservation)):
                    item = offline_attachments.deleted_attachment(deletion, i, (sha, *applied))
                    if item:
                        items[item.message_id, item.kind, item.media_id] = item

            def slot(it):
                return _native_slot(
                    it.chat_jid, it.from_me, it.stanza_id, it.sender_jid, it.kind, it.digest
                )

            slots = Counter(slot(it) for it in items.values())
            for row in rows:
                item = items.get(_location(row))
                if item is None or (item.identity, item.original, item.digest or "") != (
                    row["attachment_identity"],
                    row["file_path"],
                    row["sha256"],
                ):
                    raise ValueError("Attachment report differs from its original message database")
                result[row["attachment_identity"]] = (
                    item,
                    slot(item) is not None and slots[slot(item)] == 1,
                )
    return result


def _store(source, folder, digest):
    path = selection._safe_child(folder, f"files/{digest}")
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.exists():
        if not path.is_file() or _digest(path) != digest:
            raise ValueError("Saved Mac attachment failed its content check")
        return path.stat().st_size
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        temp = Path(staged.name)
        try:
            sha = hashlib.sha256()
            with source.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    sha.update(block)
                    staged.write(block)
            if sha.hexdigest() != digest:
                raise ValueError("Mac source changed while saving the attachment")
            staged.flush()
            os.fsync(staged.fileno())
            staged.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return path.stat().st_size


def _write_map(path, rows):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", newline="", delete=False
    ) as stage:
        tmp = Path(stage.name)
        try:
            writer = csv.DictWriter(stage, _WRITE_FIELDS, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
            stage.flush()
            os.fsync(stage.fileno())
            stage.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def recover_media(root, device, account, report, sources, *, mac_device="mac", choices=None):
    """Save verified report matches in the Mac source without changing an account archive."""
    from . import offline_import

    root = Path(root).expanduser().resolve()
    capture._resolve_device_dir(str(root), mac_device)
    capture._resolve_device_dir(str(root), device)
    selection._account_name(account, {}, root)
    device_dir = selection._safe_child(root, f"sources/{device}")
    package = selection._safe_child(root, f"sources/{mac_device}/media")
    if (
        mac_device == device
        or (package.parent / "snapshots").exists()
        or (package.parent / "device.json").exists()
    ):
        raise ValueError("Use a separate Mac source label from the Android device")
    selected = {Path(p).expanduser().resolve(strict=True) for p in sources}
    if not selected or not all(p.is_dir() for p in selected):
        raise ValueError("Select at least one Mac source directory")
    roots = sorted(p for p in selected if not any(ancestor in selected for ancestor in p.parents))
    raw = _read_table(Path(report), _LOCATOR + ["file_path", "sha256", "outcome"], ",")
    if any((r["device"], r["account"]) != (device, account) for r in raw):
        raise ValueError("The media report belongs to another account or device")
    rows = {r["attachment_identity"]: r for r in raw if r.get("snapshot")}
    if len(rows) != sum(bool(r.get("snapshot")) for r in raw):
        raise ValueError("Ambiguous duplicate attachment identity in report")
    explicit, hints = _choices(choices, rows, roots)
    with selection._publication_lock(root):
        state = offline_import._load_state(
            selection._safe_child(root, f"wab/{account}"), device, account
        )
        if state["pending"]:
            raise ValueError("Finish the pending account publication before matching Mac media")
        saved = {}
        saved_evidence = {}
        for r, file in _saved_files(device_dir, account):
            _bind(saved, _key(r), file)
            saved_evidence[_key(r)] = (r["file_path"], r["sha256"])
        reused = set()
        verified_files = {}
        for identity, r in rows.items():
            f = saved.get(_key(r))
            if f and (r["file_path"], r["sha256"]) != saved_evidence[_key(r)]:
                raise ValueError("Media report contradicts the saved attachment evidence")
            if f and identity not in explicit and f.path.is_file():
                if f.path not in verified_files:
                    verified_files[f.path] = _digest(f.path)
                if verified_files[f.path] != f.sha256:
                    raise ValueError("Saved Mac attachment failed its content check")
                reused.add(identity)
        wanted = {
            r["sha256"]
            for i, r in rows.items()
            if i not in explicit and i not in reused and r["sha256"]
        }
        found = {}
        scanned = 0
        hinted = dict.fromkeys(hints)
        scan = (path for path in _walk(roots) if path not in hinted) if wanted else ()
        for path in chain(hinted, scan) if wanted else ():
            digest = _digest(path)
            scanned += 1
            if digest in wanted:
                found.setdefault(digest, path)
                if len(found) == len(wanted):
                    break
        chosen = {
            i: found[r["sha256"]]
            for i, r in rows.items()
            if r["sha256"] in found and i not in reused
        }
        chosen.update(explicit)
        verified = _verified_items(
            root, device, account, state["history"], [rows[i] for i in chosen]
        )
        table = selection._safe_child(root, f"sources/{mac_device}/media/{_MAP}")
        existing = {_key(r): r for r in _read_table(table, _FIELDS, "\t")} if table.exists() else {}
        changed = False
        stored_sizes = {}
        for identity, source in chosen.items():
            r = rows[identity]
            item, unique_slot = verified[identity]
            sha = _digest(source) if identity in explicit else item.digest
            if (
                not item.digest
                and item.size
                and int(item.size) > 0
                and source.stat().st_size != int(item.size)
            ):
                raise ValueError("Selected Mac file differs from the size in the message database")
            if item.digest and sha != item.digest:
                raise ValueError("Selected Mac file does not match the attachment's native SHA-256")
            key = _key(r)
            previous = saved.get(key)
            if previous:
                if previous.sha256 != sha:
                    raise ValueError(
                        "A different Mac file was already confirmed for this attachment"
                    )
                if previous.path.is_file():
                    if previous.path not in verified_files:
                        verified_files[previous.path] = _digest(previous.path)
                    if verified_files[previous.path] != sha:
                        raise ValueError("Saved Mac attachment failed its content check")
                    reused.add(identity)
                    continue
            package.mkdir(mode=0o700, parents=True, exist_ok=True)
            if sha not in stored_sizes:
                stored_sizes[sha] = _store(source, package, sha)
            size = stored_sizes[sha]
            row = {k: r[k] for k in _LOCATOR}
            row.update(
                file_path=item.original,
                sha256=item.digest or "",
                chat_jid=item.chat_jid or "",
                stanza_id=item.stanza_id or "",
                from_me="" if item.from_me is None else str(item.from_me),
                sender_jid=item.sender_jid or "",
                unique_native_slot="1" if unique_slot else "0",
                mac_file=str(source),
                saved_file=f"files/{sha}",
                saved_sha256=sha,
                saved_size=str(size),
                basis="sha256"
                if identity not in explicit
                else ("operator_sha256" if item.digest else "operator"),
            )
            existing[key] = row
            changed = True
        if changed:
            _write_map(table, existing.values())
        matched = len(reused | chosen.keys())
        return dict(
            matched=matched,
            added=matched - len(reused),
            already_saved=len(reused),
            unmatched=len(raw) - matched,
            files_scanned=scanned,
        )
