"""Run-scoped media reports for a saved device and its managed account archives."""

import csv
import hashlib
import json
import os
import sqlite3
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from . import offline_selection as selection
from .media_inventory import INVENTORY_NAME

MISSING = "missing_media_report.csv"
UNREFERENCED = "unreferenced_media_report.csv"
_INDEX = ".wa_media_archiver.db"
_PRESERVED = "Whatsapp Databases/preserved_messages.db"
_GAP_FIELDS = (
    "device account snapshot database database_sha256 applied_sha256 scope "
    "message_id chat_jid stanza_id from_me sender_jid kind media_row_id attachment_identity file_path sha256 "
    "outcome reason counted_missing local_path candidate_local_paths "
    "timestamp timestamp_human original_filename mime_type sender chat_name direction message_url "
    "media_name size"
).split()
_SOURCE_FIELDS = (
    "device root rel_path local_path size sha256 inventory_state reason coverage".split()
)


def _readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def _write_csv(path, columns, rows):
    """Never expose a half-written CSV in a run directory."""
    with tempfile.NamedTemporaryFile(
        mode="w", newline="", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        tmp = Path(stream.name)
        try:
            writer = csv.DictWriter(stream, columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _selected_sources(inventory, paths):
    if not paths:
        return
    if inventory is None:
        for path in paths:
            yield path, None, None, None
        return
    for row in inventory.execute("SELECT local_path,size,local_mtime_ns,sha256 FROM media_files"):
        if row[0] in paths:
            yield tuple(row)


def remember_references(db, local_paths, inventory=None):
    """Save confirmed alternative sources and matches which have no successful archive copy."""
    db.execute("""CREATE TABLE IF NOT EXISTS offline_report_references (
        local_path TEXT NOT NULL, size INTEGER, source_mtime INTEGER, sha256 TEXT,
        UNIQUE(local_path,size,source_mtime))""")
    if not local_paths:
        return
    # Actual copies already retain their more precise hash and source metadata in the archive index.
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    indexed = defaultdict(set)
    if "offline_attachment_paths" in tables:
        for local, size, mtime, sha in db.execute(
            "SELECT DISTINCT local_path,size,source_mtime,sha256 FROM offline_attachment_paths WHERE local_path<>''"
        ):
            indexed[local].add((size, mtime, sha))
    extra = (
        (local, size, mtime, sha)
        for local, size, mtime, sha in _selected_sources(inventory, set(local_paths))
        if not any(_matches(e, size, mtime, sha) for e in indexed.get(local, ()))
    )
    db.executemany("INSERT OR IGNORE INTO offline_report_references VALUES (?,?,?,?)", extra)


def _source_references(target, refs, candidates):
    path = selection._safe_child(target, _INDEX)
    with _readonly(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        available = tables & {
            "offline_attachment_paths",
            "offline_media_sources",
            "offline_report_references",
        }
        if not available:
            raise ValueError("Index has no managed source references")
        for table in available:
            values = db.execute(
                f"SELECT DISTINCT local_path,size,source_mtime,sha256 FROM {table} WHERE local_path<>''"
            )
            for local, size, mtime, sha in values:
                refs[local].add((size, mtime, sha))
        if "offline_report_gaps" in tables:
            for (value,) in db.execute("SELECT details FROM offline_report_gaps"):
                candidates.update(json.loads(value).get("candidate_local_paths") or ())
        if "offline_legacy_report_candidates" in tables:
            for (local,) in db.execute("SELECT local_path FROM offline_legacy_report_candidates"):
                candidates.add(("legacy_unverified", local))
        return "offline_report_references" not in tables


def _legacy_equivalents(device, target, state, refs, candidates, scope):
    """Use the successful copy, selected roots and saved hash comparisons from pre-T10 imports."""
    alternatives = defaultdict(set)
    for step in state["history"]:
        roots = set(step["media_roots"])
        for root in roots:
            alternatives[root].update(roots - {root})
    if not any(alternatives.values()):
        return
    with _readonly(selection._safe_child(target, _INDEX)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = defaultdict(set)
        for table in tables & {"offline_attachment_paths", "offline_media_sources"}:
            for original, local, sha in db.execute(
                f"SELECT DISTINCT original_path,local_path,sha256 FROM {table}"
            ):
                if not original.startswith("Media/") or not local.startswith("media/"):
                    continue
                source_root = local.split("/", 2)[1]
                for other in alternatives.get(source_root, ()):
                    expected[other, original.removeprefix("Media/")].add(sha)
        if not expected:
            return
        cache = {}
        if "offline_media_hashes" in tables:
            cache = {
                (local, size, mtime): sha
                for local, size, mtime, sha in db.execute(
                    "SELECT local_path,size,mtime,sha256 FROM offline_media_hashes"
                )
            }
    uncertain = False
    with _readonly(selection._safe_child(device, INVENTORY_NAME)) as db:
        for root, relative, local, size, mtime, sha in db.execute(
            "SELECT root,rel_path,local_path,size,local_mtime_ns,sha256 FROM media_files"
        ):
            hashes = expected.get((root, relative))
            if not hashes:
                continue
            actual = sha or cache.get((local, size, mtime))
            if actual and actual in hashes:
                refs[local].add((size, mtime, actual))
            elif not actual or None in hashes:
                candidates.add(local)
                uncertain = True
    if uncertain:
        scope["issues"].append(
            f"{state['account']}: some candidate sources lack a comparable historical digest"
        )


def _seed_legacy_sources(db, device_dir, target, record, scope):
    """Before a repeat replaces an earlier receipt, retain its proven alternative sources."""
    from . import offline_import

    state_path = selection._safe_child(target, offline_import._STATE)
    if not state_path.is_file():
        return
    state = offline_import._load_state(target, record["base"]["device"], record["account"])
    if not state["history"]:
        return
    historical = defaultdict(set)
    candidates = set()
    _legacy_equivalents(device_dir, target, state, historical, candidates, scope)
    if historical:
        remember_references(db, ())
        db.executemany(
            "INSERT OR IGNORE INTO offline_report_references VALUES (?,?,?,?)",
            (
                (local, size, mtime, sha)
                for local, observations in historical.items()
                for size, mtime, sha in observations
            ),
        )
    if candidates:
        db.execute(
            "CREATE TABLE IF NOT EXISTS offline_legacy_report_candidates (local_path TEXT PRIMARY KEY)"
        )
        db.executemany(
            "INSERT OR IGNORE INTO offline_legacy_report_candidates VALUES (?)",
            ((local,) for local in candidates),
        )


def _legacy_scope(device, account, state, candidates, scope):
    """Earlier managed indexes record successful copies, and their last receipt records conflicts."""
    from . import offline_import

    entry = state["history"][-1]
    run = entry["receipt"]
    if not isinstance(run, str) or not run.startswith("import-") or "/" in run:
        raise ValueError("Invalid legacy receipt reference")
    folder = selection._safe_child(device, f"logs/{run}")
    result = offline_import._read(selection._safe_child(folder, "receipt.json"))
    if (
        result.get("device"),
        result.get("account"),
        result.get("run"),
        result.get("published"),
    ) != (state["device"], account, run, True):
        raise ValueError("Legacy receipt disagrees with the account publication")
    counts = result["summary"]
    scope["legacy_accounts"][account] = {
        "missing": counts["missing"],
        "conflicts": counts["conflicts"],
    }
    if counts["missing"] or counts["conflicts"]:
        scope["issues"].append(
            f"{account}: earlier reports have limited evidence for unresolved sources"
        )
    if counts["conflicts"]:
        roots = entry["media_roots"]
        with selection._safe_child(folder, "source_conflicts_report.csv").open(
            encoding="utf-8", newline=""
        ) as stream:
            records = list(csv.DictReader(stream))
        if len(records) != counts["conflicts"]:
            raise ValueError("Legacy source conflict report disagrees with its receipt")
        for row in records:
            path = row["file_path"]
            if path.startswith("Media/"):
                candidates.update((root, path.removeprefix("Media/")) for root in roots)


def _capture_scope(device_dir, selected, scope):
    """Only read capture manifests. Database payloads are never opened to discover owners."""
    owners = set()
    snapshots = selection._safe_child(device_dir, "snapshots")
    if not snapshots.is_dir():
        scope["issues"].append("No saved snapshot manifests available to verify account coverage")
        return owners
    confirmed_digests = set()
    unassigned = []
    for path in sorted(snapshots.iterdir()):
        if path.name.startswith("."):
            continue
        try:
            path = selection._safe_child(snapshots, path.name)
            if not path.is_dir():
                continue
            manifest = selection._read_manifest(path, selected["device"], path.name)
            records = selection._confirmations(manifest)
            owners.update(row["account"] for row in records.values())
            bases = selection._bases(manifest)
            for local, base in bases.items():
                if local in records:
                    confirmed_digests.add(base.sha256)
                else:
                    unassigned.append((base.sha256, path.name + "/" + local))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            scope["issues"].append(f"Snapshot {path.name}: {exc}")
    scope["unassigned_bases"] = [p for digest, p in unassigned if digest not in confirmed_digests]
    return owners


def _read_archives(device_dir, target, account, selected, refs, candidates, scope):
    from . import offline_import

    owners = _capture_scope(device_dir, selected, scope)
    checked = set()
    unavailable = scope["unavailable_accounts"]
    archives = selection._safe_child(device_dir.parent.parent, "wab")
    locations = [(account, target, None)]
    managed_layout = device_dir.parent.name == "sources" and device_dir.name == selected["device"]
    for path in sorted(archives.iterdir()) if managed_layout and archives.is_dir() else ():
        if path.name.startswith(".") or path == target:
            continue
        try:
            path = selection._safe_child(archives, path.name)
            state_path = selection._safe_child(path, offline_import._STATE)
            if not state_path.is_file():
                continue
            state = offline_import._read(state_path)
            if state.get("device") != selected["device"]:
                continue
            owners.add(path.name)
            state = offline_import._load_state(path, selected["device"], path.name)
            if state.get("pending") or not state["history"]:
                raise ValueError("Archive has no settled publication")
            locations.append((path.name, path, state))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            unavailable[path.name] = str(exc)
    for name, path, state in locations:
        try:
            legacy = _source_references(path, refs, candidates)
            checked.add(name)
            if legacy and state:
                try:
                    _legacy_equivalents(device_dir, path, state, refs, candidates, scope)
                    _legacy_scope(device_dir, name, state, candidates, scope)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    scope["issues"].append(
                        f"{name}: legacy publication evidence unavailable ({exc})"
                    )
        except (OSError, ValueError, sqlite3.Error, TypeError) as exc:
            unavailable[name] = str(exc)
    for name in owners - checked:
        unavailable.setdefault(name, "Confirmed account archive is unavailable")
    scope["checked_accounts"] = sorted(checked)


def _retained_messages(target):
    path = selection._safe_child(target, _PRESERVED)
    if not path.is_file():
        return
    with _readonly(path) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT rowid,chat_jid,chat_id,stanza_id,from_me,sender_jid,original_path,
                      archive_path,media_name,media_size,timestamp_ms,service_metadata
               FROM preserved_messages WHERE
                 (COALESCE(archive_path,'')='' AND (COALESCE(original_path,'')<>'' OR media_type IN
                   ('image','video','audio','document','sticker','gif')))
                 OR service_metadata LIKE '%"attachments"%'
               ORDER BY rowid"""
        )
        for row in rows:
            saved = dict(row)
            metadata = json.loads(saved.pop("service_metadata") or "{}")
            album = metadata.get("attachments")
            if album:
                for part in album:
                    if not part.get("archive_path"):
                        yield {**saved, **part}
            elif not saved["archive_path"]:
                yield saved


def _same_slot(gap, saved):
    if saved.get("kind") and (gap.get("kind"), gap.get("media_row_id")) != (
        saved["kind"],
        saved.get("media_row_id"),
    ):
        return False
    return (gap.get("file_path") or "") == (saved.get("original_path") or "")


def _retained_key(row):
    jid, stanza, outgoing = row.get("chat_jid"), row.get("stanza_id"), row.get("from_me")
    if not jid or not stanza or outgoing not in (0, 1):
        return None
    participant = row.get("sender_jid") if jid.endswith("@g.us") and not outgoing else ""
    if participant is not None:
        return jid, outgoing, stanza, participant
    return None


def _update_gaps(device_dir, target, selection_record, current_rows, scope, processing_complete):
    """Preserve the original selection for an unresolved attachment in a retained message."""
    source = selection_record["base"]
    dbpath = selection._safe_child(target, _INDEX)
    context = dict(
        device=source["device"],
        account=selection_record["account"],
        snapshot=source["snapshot"],
        database=source["local_path"],
        database_sha256=source["sha256"],
        applied_sha256=list(selection.selection_digests(source["sha256"], selection_record)[1:]),
    )
    rows = [{**row, **context, "scope": "current"} for row in current_rows]
    if not processing_complete:
        scope["issues"].append("Current attachment processing did not finish")
        return rows
    index_uri = dbpath.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(index_uri, uri=True)) as db, db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='offline_report_gaps'"
        ).fetchone():
            _seed_legacy_sources(db, device_dir, target, selection_record, scope)
        db.execute(
            "CREATE TABLE IF NOT EXISTS offline_report_gaps "
            "(attachment_identity TEXT PRIMARY KEY, details TEXT NOT NULL)"
        )
        previous = defaultdict(list)
        for (value,) in db.execute("SELECT details FROM offline_report_gaps"):
            old = json.loads(value)
            previous[_retained_key(old)].append(old)
        current_ids = {row["attachment_identity"] for row in rows}
        current_messages = defaultdict(list)
        for row in rows:
            current_messages[_retained_key(row)].append(row)
        resolved = {}
        for saved in _retained_messages(target):
            key = _retained_key(dict(saved))
            old_rows = [r for r in previous.get(key, ()) if _same_slot(r, saved)] if key else ()
            for old in old_rows:
                if old["attachment_identity"] in current_ids:
                    continue
                if db.execute(
                    "SELECT 1 FROM offline_attachment_paths WHERE identity=?",
                    (old["attachment_identity"],),
                ).fetchone():
                    resolved[old["attachment_identity"]] = old
                    continue
                rows.append({**old, "scope": "retained", "counted_missing": False})
                current_ids.add(old["attachment_identity"])
            if old_rows or (
                key and any(_same_slot(r, saved) for r in current_messages.get(key, ()))
            ):
                continue
            # Retained rows written before T10 can lack an authoritative source selection.
            # Use their actual preserved DB row ID instead of attributing it to the incoming base.
            identity = json.dumps(
                [
                    "preserved",
                    saved["chat_id"],
                    saved["stanza_id"],
                    saved.get("kind"),
                    saved.get("media_row_id"),
                    saved["original_path"],
                ],
                separators=(",", ":"),
            )
            rows.append(
                dict(
                    device=source["device"],
                    account=context["account"],
                    snapshot="",
                    database=_PRESERVED,
                    database_sha256="",
                    applied_sha256=[],
                    scope="retained",
                    message_id=saved["rowid"],
                    kind=saved.get("kind") or "preserved",
                    media_row_id=saved.get("media_row_id"),
                    attachment_identity=identity,
                    chat_jid=saved["chat_jid"],
                    stanza_id=saved["stanza_id"],
                    from_me=saved["from_me"],
                    sender_jid=saved["sender_jid"],
                    file_path=saved["original_path"] or "",
                    outcome="missing",
                    reason="Original source selection unavailable for retained attachment",
                    counted_missing=False,
                    timestamp=saved["timestamp_ms"],
                    media_name=saved["media_name"],
                    size=saved["media_size"],
                )
            )
        if any(row["scope"] == "retained" and not row["snapshot"] for row in rows):
            scope["issues"].append("Some retained attachments lack their original source selection")
        db.execute("DELETE FROM offline_report_gaps")
        db.executemany(
            "INSERT INTO offline_report_gaps VALUES (?,?)",
            (
                (r["attachment_identity"], json.dumps(r, ensure_ascii=False, separators=(",", ":")))
                for r in (*rows, *resolved.values())
            ),
        )
    return rows


def _failed_copies(device_dir, directory, account, rows, scope, refs, confirmed):
    """Retain positive source evidence from a copy failure even after publication rolls back."""
    logs = selection._safe_child(device_dir, "logs")
    ledger = selection._safe_child(logs, "media-report-copy-errors.db")
    failed = {r["local_path"] for r in rows if r["outcome"] == "copy_error" and r.get("local_path")}
    if failed:
        # Publication rolls back the whole index, including other successful matches and
        # equal-content candidates from the same selection. These matches still have evidence.
        failed.update(confirmed)
    if failed and directory.parent == logs and directory.name.startswith("import-"):
        for suffix in ("", "-journal", "-wal", "-shm"):
            path = selection._safe_child(logs, ledger.name + suffix)
            if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
                raise ValueError("Unsafe copy-error evidence database")
        with _readonly(selection._safe_child(device_dir, INVENTORY_NAME)) as inventory:
            evidence = list(_selected_sources(inventory, failed))
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS failed_sources "
                "(account TEXT,local_path TEXT,run TEXT,size INTEGER,source_mtime INTEGER,sha256 TEXT,"
                "PRIMARY KEY(account,local_path))"
            )
            db.executemany(
                "INSERT OR REPLACE INTO failed_sources VALUES (?,?,?,?,?,?)",
                (
                    (account, local, directory.name, size, mtime, sha)
                    for local, size, mtime, sha in evidence
                ),
            )
    owners = set()
    if ledger.is_file():
        with _readonly(ledger) as db:
            for owner, local, size, mtime, sha in db.execute(
                "SELECT account,local_path,size,source_mtime,sha256 FROM failed_sources"
            ):
                owners.add(owner)
                refs[local].add((size, mtime, sha))
    scope["copy_error_accounts"] = sorted(owners)


def _matches(saved, size, mtime, sha):
    old_size, old_time, old_sha = saved
    if old_size is not None and old_size != size:
        return False
    if sha and old_sha:
        return sha == old_sha
    return mtime == old_time


def _inventory_rows(device_dir, device, current, refs, candidates, scope):
    inventory = selection._safe_child(device_dir, INVENTORY_NAME)
    unmatched = []
    uncertain_legacy = False
    if not inventory.is_file():
        scope["issues"].append("Device media inventory unavailable")
        return unmatched
    with _readonly(inventory) as db:
        version = db.execute("SELECT value FROM meta WHERE key='format'").fetchone()
        if not version or version[0] not in ("1", "2"):
            raise ValueError("Unsupported media inventory format")
        for root, rel, local, size, sha, state, mtime in db.execute(
            "SELECT root,rel_path,local_path,size,sha256,state,local_mtime_ns FROM media_files ORDER BY root,rel_path"
        ):
            if local not in current and not any(
                _matches(r, size, mtime, sha) for r in refs.get(local, ())
            ):
                if ("legacy_unverified", local) in candidates:
                    reason = "unconfirmed_candidate"
                    uncertain_legacy = True
                elif local in candidates or (root, rel) in candidates:
                    reason = "unconfirmed_candidate"
                elif local in refs:
                    reason = "source_metadata_changed"
                else:
                    reason = "no_confirmed_reference"
                unmatched.append(
                    dict(
                        device=device,
                        root=root,
                        rel_path=rel,
                        local_path=local,
                        size=size,
                        sha256=sha,
                        inventory_state=state,
                        reason=reason,
                    )
                )
    if uncertain_legacy:
        scope["issues"].append("Some historical source candidates lack a comparable digest")
    return unmatched


def _csv_value(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def write_media_reports(
    directory,
    device_dir,
    target,
    account,
    selection_record,
    rows,
    referenced_local_paths,
    *,
    processing_complete=True,
):
    """Write both CSVs for this processing step, including header-only results."""
    directory, device_dir, target = Path(directory), Path(device_dir), Path(target)
    source = selection_record["base"]
    scope = {
        "checked_accounts": [],
        "unavailable_accounts": {},
        "unassigned_bases": [],
        "issues": [],
        "legacy_accounts": {},
    }
    rows = _update_gaps(device_dir, target, selection_record, rows, scope, processing_complete)
    refs = defaultdict(set)
    candidates = set()
    for row in rows:
        candidates.update(row.get("candidate_local_paths") or ())
    _failed_copies(device_dir, directory, account, rows, scope, refs, referenced_local_paths)
    _read_archives(device_dir, target, account, source, refs, candidates, scope)
    try:
        sources = _inventory_rows(
            device_dir, source["device"], referenced_local_paths, refs, candidates, scope
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        scope["issues"].append(f"Cannot read device inventory: {exc}")
        sources = []
    partial = scope["issues"] or scope["unassigned_bases"] or scope["unavailable_accounts"]
    scope["status"] = "partial" if partial else "complete"
    missing_path = selection._safe_child(directory, MISSING)
    unreferenced_path = selection._safe_child(directory, UNREFERENCED)
    _write_csv(missing_path, _GAP_FIELDS, ({k: _csv_value(v) for k, v in r.items()} for r in rows))
    _write_csv(
        unreferenced_path, _SOURCE_FIELDS, ({**r, "coverage": scope["status"]} for r in sources)
    )
    outcomes = Counter(r["outcome"] for r in rows)
    evidence = {}
    if outcomes["conflict"]:
        with missing_path.open("rb") as report:
            evidence["conflict_report_sha256"] = hashlib.file_digest(report, "sha256").hexdigest()
    return dict(
        **evidence,
        report_format=1,
        reports=[str(missing_path), str(unreferenced_path)],
        unreferenced=len(sources),
        report_scope=scope,
        report_outcomes=dict(outcomes),
    )
