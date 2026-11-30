"""Select a saved Android message database and prepare an offline working copy."""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from pathlib import Path

from wab_archiver import capture, offline_account, offline_increments
from wab_archiver.adb_extractor import DATABASE_ROOTS
from wab_archiver.offline_database import prepare_database

_DATABASE_ROOTS = dict(DATABASE_ROOTS)
# Older Windows descriptor stats expose creation time in place of change time.
_REHASH_AFTER_PREVIEW = sys.platform == "win32" and sys.version_info < (3, 12)


@dataclass(frozen=True)
class SavedBase:
    device: str
    snapshot: str
    root: str
    relative_path: str
    local_path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class PreparedBase:
    base: SavedBase
    database: Path
    account: str
    media_roots: tuple[str, ...]
    key_ref: str | None
    increments: tuple[str, ...] = ()
    selection: dict | None = None
    preservation: Path | None = None
    # None selects current saved Mac bindings. Replay supplies just those applied by
    # this historical receipt, including an empty set for receipts predating Mac inputs.
    replay_mac_attachments: dict | None = None
    replay_conflicts: dict | None = None


def selection_digests(base_sha256: str, record: dict | None) -> tuple[str, ...]:
    """Identify the exact prepared input when a native row has no stable identity."""
    record = record or {}
    by_path = {item["local_path"]: item["sha256"] for item in record.get("selected_increments", ())}
    return (base_sha256, *(by_path[path] for path in record.get("applied_order", ())))


def _safe_child(directory: Path, relative: str) -> Path:
    """Stay in the selected tree even when a saved path contains a symlink."""
    if (
        not isinstance(relative, str)
        or not capture._is_safe_relative(relative)
        or "\\" in relative
        or "\0" in relative
    ):
        raise ValueError("Unsafe snapshot-relative path")
    path = directory
    for component in relative.split("/"):
        if os.name == "nt" and (
            ":" in component or component.endswith((" ", ".")) or Path(component).is_reserved()
        ):
            raise ValueError("Unsafe component in archive path")
        path = path / component
        if path.is_symlink():
            raise ValueError(f"Symlink in archive path: {relative}")
    return path


def _snapshot_dir(root: Path, device: str, snapshot: str) -> Path:
    try:
        capture._resolve_device_dir(str(root), device)
    except capture.CaptureError as exc:
        raise ValueError(str(exc)) from exc
    if "/" in snapshot:
        raise ValueError("Invalid snapshot identifier")
    directory = _safe_child(Path(root).resolve(), f"sources/{device}/snapshots/{snapshot}")
    if not directory.is_dir():
        raise ValueError("Snapshot directory does not exist")
    return directory


def _read_manifest(directory: Path, device: str, snapshot: str) -> dict:
    path = _safe_child(directory, "manifest.json")
    with path.open(encoding="utf-8") as stream:
        manifest = json.load(stream)
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != 1
        or manifest.get("kind") != "wab-device-capture"
        or manifest.get("snapshot") != snapshot
        or not isinstance(manifest.get("device"), dict)
        or manifest["device"].get("label") != device
        or manifest.get("status") not in ("complete", "complete-with-conflicts", "incomplete")
        or not manifest.get("finished_at")
        or not isinstance(manifest.get("databases"), list)
    ):
        raise ValueError(
            "Expected a finalized capture manifest for the selected device and snapshot"
        )
    return manifest


def _bases(
    manifest: dict, requested: str | None = None, *, increments: bool = False
) -> dict[str, SavedBase]:
    """Recognize msgstore names. An explicit selection can validate a renamed full backup."""
    results = {}
    local_paths = set()
    roots = manifest.get("roots")
    if not isinstance(roots, list) or not all(
        isinstance(row, dict)
        and isinstance(row.get("id"), str)
        and isinstance(row.get("path"), str)
        for row in roots
    ):
        raise ValueError("Missing database root evidence in capture manifest")
    listed = {row["id"]: row["path"] for row in roots}
    if len(listed) != len(roots):
        raise ValueError("Ambiguous database roots in capture manifest")
    for entry in manifest["databases"]:
        if not isinstance(entry, dict):
            raise ValueError("Invalid database record in capture manifest")
        if entry.get("status") != "saved":
            continue
        relative = entry.get("relative_path")
        if not isinstance(relative, str) or not capture._is_safe_relative(relative):
            raise ValueError("Invalid relative path in saved database record")
        name = relative.rsplit("/", 1)[-1].lower()
        is_increment = offline_increments.package_number(name) is not None
        if increments:
            if not is_increment:
                continue
        elif name.startswith("msgstore-increment") or not name.endswith(
            (".db", ".db.crypt14", ".db.crypt15")
        ):
            continue
        local = entry.get("local_path")
        # Check every candidate for aliases even when only one specific file was requested.
        if not isinstance(local, str) or capture._path_key(local) in local_paths:
            raise ValueError("Missing or ambiguous saved database path")
        local_paths.add(capture._path_key(local))
        if (
            not increments
            and not name.startswith(("msgstore.", "msgstore-"))
            and local != requested
        ):
            continue
        root = entry.get("root")
        expected = f"databases/{root}/{relative}"
        if (
            not isinstance(root, str)
            or root not in _DATABASE_ROOTS
            or listed.get(root) != _DATABASE_ROOTS[root]
            or entry.get("original_path") != f"{listed[root]}/{relative}"
            or not (local == expected or re.fullmatch(re.escape(expected) + r"~[1-9]\d*", local))
            or type(entry.get("size")) is not int
            or entry["size"] < 0
            or not isinstance(entry.get("sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"])
        ):
            raise ValueError("Inconsistent saved database identity in capture manifest")
        results[local] = SavedBase(
            manifest["device"]["label"],
            manifest["snapshot"],
            root,
            relative,
            local,
            entry["size"],
            entry["sha256"],
        )
    return results


def list_bases(root: Path, device: str, snapshot: str) -> tuple[SavedBase, ...]:
    """List saved msgstore candidates from a finalized manifest without reading their payloads."""
    directory = _snapshot_dir(root, device, snapshot)
    return tuple(_bases(_read_manifest(directory, device, snapshot)).values())


def _account_name(account: str | None, confirmations: dict, root: Path) -> None:
    if (
        not isinstance(account, str)
        or not account.strip()
        or account in (".", "..")
        or any(c in "/\\:" or ord(c) < 32 for c in account)
    ):
        raise ValueError("An explicit, safe account folder name is required")
    archives = _safe_child(root, "wab")
    if archives.exists() and not archives.is_dir():
        raise ValueError("Archive directory conflicts with an existing file")
    names = [record["account"] for record in confirmations.values()]
    if archives.is_dir():
        names.extend(item.name for item in archives.iterdir())
    if any(
        name != account and capture._path_key(name) == capture._path_key(account) for name in names
    ):
        raise ValueError("Account folder name conflicts with an existing spelling")
    target = _safe_child(archives, account)
    if target.exists() and not target.is_dir():
        raise ValueError("Account folder conflicts with an existing file")


def _same_open_file(before: os.stat_result, after: os.stat_result) -> bool:
    """Compare two descriptor stats, not a path stat with a descriptor stat.

    On Windows CPython 3.12, path st_ctime is creation time while descriptor
    st_ctime is the metadata change time. Comparing those APIs rejects valid files.
    """
    return os.path.samestat(before, after) and (
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    ) == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)


def _checked_copy(source: Path, destination: Path, base: SavedBase) -> os.stat_result:
    if not source.is_file():
        raise ValueError("Selected saved database file is missing")
    digest = hashlib.sha256()
    with source.open("rb") as reader, destination.open("xb") as writer:
        before = os.fstat(reader.fileno())
        for chunk in iter(lambda: reader.read(1024 * 1024), b""):
            writer.write(chunk)
            digest.update(chunk)
        if writer.tell() != base.size or digest.hexdigest() != base.sha256:
            raise ValueError("Selected database differs from its recorded size or SHA-256")
        after = os.fstat(reader.fileno())
        if not _same_open_file(before, after):
            raise ValueError("Selected database changed during copying")
        return after


def _record_confirmation(
    directory: Path, manifest: dict, record: dict, keys: dict[str, Path]
) -> None:
    """Publish validated keys first, then atomically link them to their exact captured files."""
    records = manifest.setdefault("base_confirmations", {})
    local = record["base"]["local_path"]
    previous = records.get(local)
    created = []
    tmp_path = None
    try:
        for item in [record, *record["selected_increments"]]:
            path = local if item is record else item["local_path"]
            key = keys.get(path)
            if key is not None:
                ref = item["key_ref"]
                old = _safe_child(directory, ref) if ref else None
                if old is None or not old.is_file() or old.read_bytes() != key.read_bytes():
                    store = _safe_child(directory, "keys")
                    store.mkdir(mode=0o700, exist_ok=True)
                    key_dir = Path(tempfile.mkdtemp(dir=store))
                    created.append(key_dir)
                    published = key_dir / "key.txt"
                    fd = os.open(published, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    with os.fdopen(fd, "wb") as output, key.open("rb") as source:
                        shutil.copyfileobj(source, output)
                        output.flush()
                        os.fsync(output.fileno())
                    item["key_ref"] = published.relative_to(directory).as_posix()
            if item is not record:
                manifest.setdefault("increment_confirmations", {})[path] = {
                    "base": record["base"],
                    "account": record["account"],
                    "increment": item,
                }
        if previous == record:
            return
        records[local] = record
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, delete=False
        ) as stream:
            tmp_path = Path(stream.name)
            json.dump(manifest, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, directory / "manifest.json")
    except Exception:
        for key_dir in created:
            shutil.rmtree(key_dir)
        raise
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@contextmanager
def _publication_lock(directory: Path) -> Iterator[None]:
    # Lock a stable object because manifest.json is replaced on publication.
    if os.name == "nt":
        import msvcrt

        with _safe_child(directory, ".base-confirmations.lock").open("a+b") as stream:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                # Retain this stable lock object: removing it can allow two
                # processes to lock distinct objects named by the same path.
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fd = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def _confirmations(manifest: dict) -> dict:
    records = manifest.get("base_confirmations", {})
    if not isinstance(records, dict) or not all(
        isinstance(r, dict) and isinstance(r.get("account"), str) for r in records.values()
    ):
        raise ValueError("Invalid base confirmations in capture manifest")
    return records


def _selection(
    root: Path,
    selected: SavedBase,
    records: dict,
    account: str | None,
    media_roots: Sequence[str] | None,
) -> dict:
    previous = records.get(selected.local_path)
    if previous is not None:
        if previous.get("base") != asdict(selected) or previous.get("basis") != "operator":
            raise ValueError("Stored confirmation conflicts with the selected database")
        # An existing confirmation can refer to a legacy folder. Exact repeats and replay
        # keep that historic identity. New attributions always use a canonical phone number.
        if account is not None and account != previous["account"]:
            if offline_account.normalize_phone(account) != previous["account"]:
                raise ValueError("Account conflicts with the confirmed folder for this database")
        account = previous["account"]
    else:
        account = offline_account.normalize_phone(account)
    _account_name(account, records, root)
    if media_roots is None:
        media_roots = previous.get("media_roots") if previous else [selected.root]
    if (
        not isinstance(media_roots, (list, tuple))
        or any(not isinstance(r, str) or r not in _DATABASE_ROOTS for r in media_roots)
        or len(set(media_roots)) != len(media_roots)
    ):
        raise ValueError("Invalid media root selection")
    return {
        "base": asdict(selected),
        "basis": "operator",
        "account": account,
        "media_roots": list(media_roots),
        "key_ref": previous.get("key_ref") if previous else None,
        "selected_increments": [],
        "applied_order": [],
    }


def plan_increments(
    manifest: dict, base: SavedBase, record: dict, increments: Sequence[str] | None
) -> None:
    """Resolve explicit choices or the previous exact selection against finalized capture evidence."""
    previous = _confirmations(manifest).get(base.local_path)
    bindings = manifest.get("increment_confirmations", {})
    if not isinstance(bindings, dict):
        raise ValueError("Invalid increment confirmation metadata")
    remembered = previous.get("selected_increments") if previous else []
    if not isinstance(remembered, list) or not all(
        isinstance(r, dict) and isinstance(r.get("local_path"), str) for r in remembered
    ):
        raise ValueError("Invalid remembered increment selection")
    if increments is None and previous is None:
        candidates = [
            row.get("local_path") or row["relative_path"]
            for row in manifest["databases"]
            if row.get("status") == "saved"
            and row.get("root") == base.root
            and Path(row["relative_path"]).name.lower().startswith("msgstore-increment")
        ]
        if candidates:
            raise ValueError(
                "Select the exact increments or confirm a base-only import with --no-increments. "
                "Saved candidates: " + ", ".join(candidates)
            )
    paths = [r["local_path"] for r in remembered] if increments is None else increments
    if not isinstance(paths, (list, tuple)) or not all(isinstance(path, str) for path in paths):
        raise ValueError("Invalid increment selection")
    if len(paths) != len(set(paths)):
        raise ValueError("Duplicate incremental file selection")
    candidates = _bases(manifest, increments=True) if paths else {}
    selected = []
    names = {}
    for path in paths:
        inc = candidates.get(path)
        if inc is None:
            raise ValueError("Select an exact saved increment from this snapshot")
        item = asdict(inc)
        binding = bindings.get(path)
        if binding is not None and (
            not isinstance(binding, dict)
            or binding.get("base") != record["base"]
            or binding.get("account") != record["account"]
        ):
            raise ValueError("Increment already belongs to a different base or account")
        stored = binding.get("increment") if binding is not None else None
        if binding is not None and (
            not isinstance(stored, dict) or {k: stored.get(k) for k in item} != item
        ):
            raise ValueError("Increment differs from its confirmed capture evidence")
        item["key_ref"] = stored.get("key_ref") if stored else None
        selected.append(item)
        names[path] = inc.relative_path
    if increments is None and previous and selected != remembered:
        raise ValueError("Remembered increment identity or key reference has changed")
    order = offline_increments.applied_order(names)
    if increments is None and previous and order != previous.get("applied_order"):
        raise ValueError("Remembered increment order differs from the supported sequence")
    record.update(selected_increments=selected, applied_order=order)


def _stage_key(
    directory: Path, key_ref: str | None, key_file: Path | None, staged: Path, work: Path
) -> Path | None:
    if key_ref is not None:
        if not isinstance(key_ref, str) or not re.fullmatch(r"keys/[^/]+/key\.txt", key_ref):
            raise ValueError("Invalid stored key reference")
        remembered_key = _safe_child(directory, key_ref)
        if key_file is None:
            key_file = remembered_key
    if key_file is None:
        return None
    if staged.suffix not in (".crypt14", ".crypt15"):
        raise ValueError("A plaintext database does not require a key")
    if not Path(key_file).is_file():
        raise ValueError("Selected key file is missing")
    key = work / "key.txt"
    shutil.copyfile(key_file, key)
    return key


@dataclass(frozen=True)
class _OpenedBase:
    base: SavedBase
    database: Path
    key: Path | None
    source_stat: os.stat_result


@contextmanager
def _open_base(
    directory: Path, selected: SavedBase, key_ref: str | None, key_file: Path | None
) -> Iterator[_OpenedBase]:
    """Keep one authenticated base available for both terminal preview and final preparation."""
    with tempfile.TemporaryDirectory(prefix="wab-prepare-") as temp:
        work = Path(temp)
        source = _safe_child(directory, selected.local_path)
        staged = work / f"source{Path(selected.relative_path.lower()).suffix}"
        before = _checked_copy(source, staged, selected)
        key = _stage_key(directory, key_ref, key_file, staged, work)
        database = work / "msgstore.db"
        prepare_database(staged, database, key)
        staged.unlink()
        yield _OpenedBase(selected, database, key, before)


@contextmanager
def prepare_base(
    root: Path,
    device: str,
    snapshot: str,
    base: str,
    *,
    account: str | None = None,
    key_file: Path | None = None,
    media_roots: Sequence[str] | None = None,
    validate_target: Callable[[Path], None] | None = None,
    increments: Sequence[str] | None = None,
    increment_keys: dict[str, Path] | None = None,
    remember: bool = True,
    _opened: _OpenedBase | None = None,
) -> Iterator[PreparedBase]:
    """Validate one exact selection, remember its attribution and yield a disposable working DB."""
    root = Path(root).resolve()
    directory = _snapshot_dir(root, device, snapshot)
    manifest = _read_manifest(directory, device, snapshot)
    selected = _bases(manifest, base).get(base)
    if selected is None:
        raise ValueError("Select an exact saved full-backup path from this snapshot")
    records = _confirmations(manifest)
    record = _selection(root, selected, records, account, media_roots)
    # Existing direct T05 callers explicitly prepare only the base on a first selection.
    # The import entry point requires a choice when the same root contains saved increments.
    choices = () if increments is None and base not in records else increments
    plan_increments(manifest, selected, record, choices)
    increment_keys = dict(increment_keys or {})
    if increment_keys.keys() - set(record["applied_order"]):
        raise ValueError("A key was supplied for an unselected increment")
    opening = (
        nullcontext(_opened)
        if _opened
        else _open_base(directory, selected, record["key_ref"], key_file)
    )
    with opening as opened:
        if _opened:
            # Human input can take time. Recheck the captured file and its identity before
            # reusing the exact database whose preview the operator saw.
            with _safe_child(directory, selected.local_path).open("rb") as reader:
                matches = opened.base == selected and _same_open_file(
                    opened.source_stat, os.fstat(reader.fileno())
                )
                if matches and _REHASH_AFTER_PREVIEW:
                    matches = hashlib.file_digest(reader, "sha256").hexdigest() == selected.sha256
                if not matches:
                    raise ValueError("The selected source changed during preview; retry the import")
        database, key = opened.database, opened.key
        work = database.parent
        keys = {base: key} if key is not None else {}
        packages = []
        items = {item["local_path"]: item for item in record["selected_increments"]}
        schema = offline_increments.entity_schema(database) if items else {}
        previous_date = None
        for i, path in enumerate(record["applied_order"]):
            item = items[path]
            candidate = SavedBase(**{field: item[field] for field in asdict(selected)})
            inc_work = work / str(i)
            inc_work.mkdir()
            suffix = Path(candidate.relative_path.lower()).suffix
            source = inc_work / f"source{suffix}"
            _checked_copy(_safe_child(directory, path), source, candidate)
            explicit = increment_keys.get(path)
            if explicit is None and item["key_ref"] is None and suffix in (".crypt14", ".crypt15"):
                explicit = key
            inc_key = _stage_key(directory, item["key_ref"], explicit, source, inc_work)
            if inc_key is not None:
                keys[path] = inc_key
            number = offline_increments.package_number(Path(candidate.relative_path).name)
            package = inc_work / f"msgstore-increment-{number}.zip"
            created = offline_increments.prepare_package(source, package, inc_key, schema)
            if created is not None:
                if previous_date is not None and created < previous_date:
                    raise ValueError("Increment creation dates conflict with the selected order")
                previous_date = created
            packages.append(package)
            source.unlink()
        preserved = None
        if packages:
            database, preserved = offline_increments.merge(database, packages, work)
        if validate_target is not None:
            validate_target(database)
        if remember:
            with _publication_lock(directory):
                latest = _read_manifest(directory, device, snapshot)
                latest_records = _confirmations(latest)
                if _bases(latest, base).get(base) != selected or latest_records.get(
                    base
                ) != records.get(base):
                    raise ValueError(
                        "Base or confirmation changed during preparation; retry the selection"
                    )
                checked = dict(record)
                plan_increments(latest, selected, checked, choices)
                if checked != record:
                    raise ValueError(
                        "Increment confirmation changed during preparation; retry the selection"
                    )
                _account_name(record["account"], latest_records, root)
                _record_confirmation(directory, latest, record, keys)
        for key_copy in keys.values():
            key_copy.unlink()
        yield PreparedBase(
            selected,
            database,
            record["account"],
            tuple(record["media_roots"]),
            record["key_ref"],
            tuple(record["applied_order"]),
            record,
            preserved,
        )
