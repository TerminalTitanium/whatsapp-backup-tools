"""Publish account-scoped, independently refreshable avatar images and their observations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterable
from pathlib import Path

from .offline_account import normalize_phone
from .offline_avatar_packages import canonical_jid
from .offline_selection import _safe_child

AVATAR_MANIFEST = "Avatars/manifest.json"
AVATAR_EXTENSIONS = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _account(target: Path) -> str | None:
    path = _safe_child(target, ".wab-import/state.json")
    if not path.is_file():
        return None
    state = json.loads(path.read_bytes())
    account = state.get("account") if isinstance(state, dict) else None
    if (
        not isinstance(state, dict)
        or state.get("format") != 1
        or normalize_phone(account) != account
    ):
        raise ValueError("Invalid managed archive owner")
    return account


def archive_account(target: Path) -> str | None:
    """The managed archive owner, not a phone number guessed from its folder name."""
    if target.is_symlink():
        raise ValueError("Symlink in avatar archive root")
    return _account(target)


def avatar_filename(row: dict) -> str:
    return row["sha256"] + "." + row["extension"]


def _validate_row(jid, row):
    if (
        not isinstance(jid, str)
        or canonical_jid(jid) != jid
        or not isinstance(row, dict)
        or type(row.get("observed_ns")) is not int
        or not 0 < row["observed_ns"] <= (1 << 63) - 1
        or type(row.get("size")) is not int
        or not 0 < row["size"] <= 20 * 1024 * 1024
        or not isinstance(row.get("sha256"), str)
        or not _SHA256.fullmatch(row["sha256"])
        or not isinstance(row.get("extension"), str)
        or row["extension"] not in AVATAR_EXTENSIONS
        or not isinstance(row.get("package_path"), str)
    ):
        raise ValueError("Invalid archive avatar observation")


def _latest_confirmed(timestamps):
    """Return the latest timestamp with exactly one observed digest."""
    for ns in sorted(timestamps, reverse=True):
        if len(timestamps[ns]) == 1:
            return next(iter(timestamps[ns].values()))
    return None


def _read_manifest(target: Path, account: str):
    if target.is_symlink():
        raise ValueError("Symlink in avatar archive root")
    path = _safe_child(target, AVATAR_MANIFEST)
    try:
        manifest = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}, {}
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != 1
        or manifest.get("account") != account
        or not isinstance(manifest.get("avatars"), dict)
    ):
        raise ValueError("Invalid archive avatar manifest or account mismatch")
    current = manifest["avatars"]
    for jid, row in current.items():
        _validate_row(jid, row)
    # Older manifests have only their then-current observation. Keep their
    # evidence and gradually accumulate history as new packages are applied.
    observations = manifest.get("observations", {jid: [row] for jid, row in current.items()})
    if not isinstance(observations, dict):
        raise ValueError("Invalid archive avatar history")
    history = {}
    for jid, rows in observations.items():
        if not isinstance(rows, list) or not rows:
            raise ValueError("Invalid archive avatar history")
        timelines = history.setdefault(jid, {})
        for row in rows:
            _validate_row(jid, row)
            choices = timelines.setdefault(row["observed_ns"], {})
            if row["sha256"] in choices:
                raise ValueError("Duplicate archive avatar observation")
            choices[row["sha256"]] = row
    expected = {
        jid: row for jid, timelines in history.items() if (row := _latest_confirmed(timelines))
    }
    if expected != current:
        raise ValueError("Current avatar disagrees with confirmed observation history")
    return current, history


def read_avatar_manifest(target: Path, account: str) -> dict:
    """Return only the current unambiguous images, never historical or disputed ones."""
    return _read_manifest(target, account)[0]


def avatar_image_path(target: Path, filename: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}\.(?:jpg|png|webp)", filename):
        raise ValueError("Invalid avatar image filename")
    return _safe_child(target, "Avatars/images/" + filename)


def _verified_image(path: Path, row: dict) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != row["size"]:
        raise ValueError("Missing or invalid avatar image")
    data = path.read_bytes()
    if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise ValueError("Avatar image checksum mismatch")
    return data


def read_avatar_image(target: Path, row: dict) -> bytes:
    return _verified_image(avatar_image_path(target, avatar_filename(row)), row)


def _publish(path: Path, data: bytes) -> None:
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            staged = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def apply_avatar_observations(
    target: Path, account: str, observations: Iterable, *, allow_unpublished: bool = False
) -> dict[str, int]:
    """Apply the latest confirmed per-JID images under the caller's account writer lock.

    The manifest is the publication boundary. Images use immutable content-addressed
    names, so an interrupted write leaves the previous manifest usable and is retryable.
    New staged targets may not have their final account state yet.
    """
    result = {"updated": 0, "unchanged": 0, "stale": 0, "images_copied": 0, "ambiguous": 0}
    observations = list(observations)
    if not observations:
        return result
    target = Path(target)
    if normalize_phone(account) != account:
        raise ValueError("Invalid avatar account")
    owner = archive_account(target)
    if owner != account and not (owner is None and allow_unpublished):
        raise ValueError("Avatar observations do not belong to this managed archive")
    old, history = _read_manifest(target, account)
    incoming = {}
    sources = {}
    changed = False
    for observation in observations:
        if observation.account != account:
            raise ValueError("Avatar observation belongs to another account")
        row = {
            "observed_ns": observation.observed_ns,
            "sha256": observation.sha256,
            "size": observation.size,
            "extension": observation.extension,
            "package_path": observation.package_path,
        }
        _validate_row(observation.jid, row)
        # A reader's earlier verification cannot establish that the source still exists.
        _verified_image(observation.path, row)
        jid = observation.jid
        ns, digest = row["observed_ns"], row["sha256"]
        choices = history.setdefault(jid, {}).setdefault(ns, {})
        prior = choices.get(digest)
        if not prior or row["package_path"] < prior["package_path"]:
            choices[digest] = row
            changed = True
        incoming.setdefault(jid, set()).add((ns, digest))
        sources.setdefault(avatar_filename(row), observation.path)

    current = dict(old)
    for jid, seen in incoming.items():
        previous = old.get(jid)
        timestamps = history[jid]
        winner = _latest_confirmed(timestamps)
        if any(
            len(choices) > 1 and (winner is None or ns > winner["observed_ns"])
            for ns, choices in timestamps.items()
        ):
            result["ambiguous"] += 1
        if winner is None:
            if previous:
                current.pop(jid)
                result["updated"] += 1
        else:
            current[jid] = winner
            if previous and winner["sha256"] == previous["sha256"]:
                key = (winner["observed_ns"], winner["sha256"])
                if key in seen:
                    result["unchanged"] += 1
                else:
                    result["stale"] += 1
            else:
                result["updated"] += 1

        # Keep the bytes of every unambiguous observation encountered, not just
        # the newest: if a disconnected collection later contradicts that
        # newest timestamp, an earlier confirmed image can still be restored.
        # Disputed timestamps keep both digests as evidence, but need no image.
        for choices in timestamps.values():
            if len(choices) != 1:
                continue
            row = next(iter(choices.values()))
            filename = avatar_filename(row)
            source = sources.get(filename)
            if source is None:
                continue
            destination = avatar_image_path(target, filename)
            if destination.is_file():
                _verified_image(destination, row)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                _publish(destination, _verified_image(source, row))
                result["images_copied"] += 1

    if changed or current != old:
        manifest = _safe_child(target, AVATAR_MANIFEST)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        saved_history = {
            jid: [
                choices[digest]
                for _, choices in sorted(timelines.items())
                for digest in sorted(choices)
            ]
            for jid, timelines in history.items()
        }
        _publish(
            manifest,
            json.dumps(
                {
                    "format": 1,
                    "account": account,
                    "avatars": current,
                    "observations": saved_history,
                },
                sort_keys=True,
            ).encode(),
        )
    return result
