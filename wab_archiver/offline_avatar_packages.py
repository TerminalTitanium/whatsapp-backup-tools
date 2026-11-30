"""Capture confirmed local avatar observations independently of message media."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import plistlib
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import warnings
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from . import capture, offline_account
from . import offline_selection as selection

_EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
_MAX_IMAGE_SIZE = 20 * 1024 * 1024
_MAX_NS = (1 << 63) - 1
_COCOA_EPOCH = 978307200
_JID = re.compile(
    r"(?:[1-9][0-9]{1,14}@(?:s\.whatsapp\.net|c\.us)|[1-9][0-9]{0,19}@lid|[0-9]{1,20}(?:-[0-9]{1,20})?@g\.us)"
)
_PICTURE = re.compile(r"[A-Za-z0-9_-]{1,160}")
_SHA = re.compile(r"[0-9a-f]{64}")
_PACKAGE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z(?:-[0-9]+)?")
_KIND = "wab-avatar-package"


@dataclass(frozen=True)
class AvatarObservation:
    account: str
    jid: str
    observed_ns: int
    sha256: str
    size: int
    extension: str
    path: Path
    package_path: str


def canonical_jid(value: str) -> str:
    """Require a complete person/group identity; never infer one from a file name."""
    if not isinstance(value, str) or not _JID.fullmatch(value):
        raise ValueError("Expected a full contact or group JID")
    # iOS uses c.us for the phone-addressed person represented by s.whatsapp.net in Android.
    return value.removesuffix("@c.us") + "@s.whatsapp.net" if value.endswith("@c.us") else value


def _timestamp(value=None) -> int:
    if value is None:
        value = datetime.now(UTC)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Avatar observation time requires a timezone-aware ISO datetime")
    delta = value.astimezone(UTC) - datetime(1970, 1, 1, tzinfo=UTC)
    ns = (delta.days * 86400 + delta.seconds) * 10**9 + delta.microseconds * 1000
    if not 0 < ns <= _MAX_NS:
        raise ValueError("Invalid avatar observation time")
    return ns


def _request_timestamp(value, captured_ns) -> int | None:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        return None
    if value > _MAX_NS // 10**9:
        return None
    ns = round(value * 10**9) + _COCOA_EPOCH * 10**9
    return ns if 0 < ns <= captured_ns else None


def _image(path: Path) -> tuple[bytes, str]:
    """Read a stable regular image, recognize and decode bytes, not its extension."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= _MAX_IMAGE_SIZE:
        raise ValueError("Expected a regular, nonempty avatar file no larger than 20 MiB")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        # Path and descriptor ctime have different semantics on Windows.
        # Compare identity/size at open and use descriptor-only stats for changes.
        if not os.path.samestat(before, opened) or opened.st_size != before.st_size:
            raise ValueError("Avatar source changed while opening")
        data = stream.read(_MAX_IMAGE_SIZE + 1)
        after = os.fstat(stream.fileno())
        current = path.lstat()
        if (
            len(data) != opened.st_size
            or not selection._same_open_file(opened, after)
            or not stat.S_ISREG(current.st_mode)
            or not os.path.samestat(current, after)
        ):
            raise ValueError("Avatar source changed while reading")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                extension = _EXTENSIONS.get(probe.format)
                if extension is None or getattr(probe, "n_frames", 1) != 1:
                    raise ValueError("Expected a static JPEG, PNG or WebP avatar")
                if probe.width * probe.height > 16_777_216:
                    raise ValueError("Avatar pixel dimensions are too large")
                probe.verify()
            # verify() checks the container; load() also checks decoding the pixels.
            with Image.open(io.BytesIO(data)) as decoded:
                decoded.load()
    except (
        OSError,
        SyntaxError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError("Invalid or undecodable avatar bytes") from exc
    return data, extension


def _label(root: Path, label: str) -> Path:
    return selection._safe_child(
        root, Path(capture._resolve_device_dir(str(root), label)).relative_to(root).as_posix()
    )


def _owner_confirmed(account, confirmed_owner):
    """Owner evidence cannot be inferred from the participants in a picture table."""
    if confirmed_owner is None:
        raise ValueError(
            "Confirm the owning Mac account explicitly with its international phone number"
        )
    if offline_account.normalize_phone(confirmed_owner) != account:
        raise ValueError("Confirmed Mac owner differs from the selected account")
    return "operator"


def _native_owner(database: Path, profile: Path, account: str, confirmed_owner):
    """Only pair native owner metadata with the media and DB in the same group root."""
    group = database.parent
    expected = selection._safe_child(group, "Media/Profile")
    if profile != expected or database.name != "ChatStorage.sqlite":
        raise ValueError(
            "Native avatar input must pair ChatStorage.sqlite with its sibling Media/Profile; use TSV mappings for other folders"
        )
    prefs = selection._safe_child(
        group, "Library/Preferences/group.net.whatsapp.WhatsApp.shared.plist"
    )
    if not prefs.exists():
        return _owner_confirmed(account, confirmed_owner), None
    if not prefs.is_file():
        raise ValueError("Invalid native owner preferences file")
    try:
        with prefs.open("rb") as stream:
            values = plistlib.load(stream)
        if not isinstance(values, dict):
            raise ValueError("Invalid native owner preferences")
        own = values.get("OwnJabberID")
        last = values.get("LastOwnJabberID")
    except (plistlib.InvalidFileException, OverflowError, OSError) as exc:
        # Some live macOS preference files contain unrelated dates that Python's
        # datetime cannot represent. plutil reads only the named owner fields.
        if sys.platform != "darwin":
            raise ValueError("Cannot read native owner preferences") from exc

        def get_field(field):
            output = subprocess.run(
                ["/usr/bin/plutil", "-extract", field, "raw", "-o", "-", str(prefs)],
                capture_output=True,
                check=False,
                text=True,
            )
            return output.stdout.rstrip("\n") if output.returncode == 0 else None

        own, last = get_field("OwnJabberID"), get_field("LastOwnJabberID")
        if own is None:
            raise ValueError("Cannot verify native owner preferences") from exc
    if own is None:
        if last and last != account[1:] + "@s.whatsapp.net":
            raise ValueError("Previous native owner differs from the selected account")
        return _owner_confirmed(account, confirmed_owner), None
    if not isinstance(own, str) or not re.fullmatch(r"[1-9][0-9]{1,14}@s\.whatsapp\.net", own):
        raise ValueError("Native OwnJabberID is not a verified international phone JID")
    phone = "+" + own.split("@")[0]
    if phone != account or (
        confirmed_owner is not None and offline_account.normalize_phone(confirmed_owner) != phone
    ):
        raise ValueError("Native Mac owner differs from the selected/confirmed account")
    if last and last != own:
        raise ValueError("Native owner preferences disagree")
    return "native", {
        "own_jid": own,
        "preferences": "Library/Preferences/group.net.whatsapp.WhatsApp.shared.plist",
    }


def _native_items(
    database: Path, profile: Path, account: str, confirmed_owner, captured_ns, issues
):
    # A read transaction includes any live WAL. Do not use immutable=1, which can silently
    # ignore the latest committed picture rows in a running WhatsApp installation.
    if not database.is_file():
        raise ValueError("ChatStorage.sqlite is missing")
    owner_basis, owner_evidence = _native_owner(database, profile, account, confirmed_owner)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        columns = {r[1] for r in db.execute("PRAGMA table_info(ZWAPROFILEPICTUREITEM)")}
        if not {"ZJID", "ZPICTUREID", "ZREQUESTDATE"} <= columns:
            raise ValueError(
                "Unsupported ChatStorage.sqlite profile picture schema; use confirmed mappings"
            )
        rows = list(db.execute("SELECT ZJID, ZPICTUREID, ZREQUESTDATE FROM ZWAPROFILEPICTUREITEM"))

    # Exact full JID and picture ID from the database jointly identify the cache file.
    # Distinct JIDs can share a local part; those that would share a cache file are ambiguous.
    grouped = defaultdict(list)
    claims = defaultdict(set)
    for raw_jid, picture, stamp in rows:
        try:
            jid = canonical_jid(raw_jid)
        except ValueError:
            issues.append({"reason": "unsupported_jid"})
            # An unsupported native JID can still claim the same physical file.
            if (
                isinstance(raw_jid, str)
                and "@" in raw_jid
                and isinstance(picture, str)
                and _PICTURE.fullmatch(picture)
            ):
                claims[f"{raw_jid.split('@')[0]}-{picture}".casefold()].add(raw_jid)
            continue
        grouped[jid].append((picture, stamp))
        if isinstance(picture, str) and _PICTURE.fullmatch(picture):
            claims[f"{raw_jid.split('@')[0]}-{picture}".casefold()].add(jid)
    result = []
    for jid, observations in sorted(grouped.items()):
        latest = [
            (picture, _request_timestamp(stamp, captured_ns), stamp)
            for picture, stamp in observations
        ]
        known = [ns for _, ns, _ in latest if ns is not None]
        # A newer record without a picture ID is a gap; don't fall back to older files.
        # A missing date cannot establish chronology between different picture IDs.
        if len({picture for picture, _, _ in latest}) > 1 and len(known) != len(latest):
            issues.append({"jid": jid, "reason": "ambiguous_picture_date"})
            continue
        best = max(known, default=None)
        chosen = {picture for picture, ns, _ in latest if ns == best}
        if len(chosen) != 1:
            issues.append({"jid": jid, "reason": "ambiguous_picture_id"})
            continue
        picture = next(iter(chosen))
        if not isinstance(picture, str) or not _PICTURE.fullmatch(picture):
            issues.append({"jid": jid, "reason": "missing_picture_id"})
            continue
        if any(
            stamp is not None and stamp != 0 and ns is None
            for p, ns, stamp in latest
            if p == picture
        ):
            issues.append({"jid": jid, "reason": "invalid_picture_date"})
            continue
        stem = f"{jid.split('@')[0]}-{picture}"
        if claims[stem.casefold()] != {jid}:
            issues.append({"jid": jid, "reason": "ambiguous_cache_file"})
            continue
        candidates = [f"{stem}.jpg", f"{stem}.thumb"]
        result.append(
            (
                jid,
                candidates,
                best or captured_ns,
                {
                    "basis": "native_jid_picture_id",
                    "picture_id": picture,
                    "observation_basis": "native_request_date" if best else "capture_time",
                },
            )
        )
    return owner_basis, owner_evidence, result


def _mapped_items(mappings: Path, captured_ns: int):
    with mappings.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not {"jid", "file"} <= set(reader.fieldnames or ()) or len(
            set(reader.fieldnames or ())
        ) != len(reader.fieldnames or ()):
            raise ValueError("Avatar mappings require unique TSV columns jid and file")
        result = []
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError("Invalid row in confirmed avatar mappings")
            stamp = _timestamp(row["observed_at"]) if row.get("observed_at") else captured_ns
            if stamp > captured_ns:
                raise ValueError("Avatar observation cannot postdate package capture")
            result.append(
                (
                    canonical_jid(row["jid"]),
                    [row["file"]],
                    stamp,
                    {
                        "basis": "operator",
                        "observation_basis": "operator_time"
                        if row.get("observed_at")
                        else "capture_time",
                    },
                )
            )
    return result


def _sync_directory(path: Path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write(path: Path, data: bytes):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _manifest(directory: Path, scope=None) -> dict | None:
    path = selection._safe_child(directory, "manifest.json")
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream)
    if (
        not isinstance(value, dict)
        or value.get("kind") != _KIND
        or value.get("format") != 1
        or value.get("package") != directory.name
        or not _PACKAGE.fullmatch(directory.name)
        or value.get("mac_device") != directory.parent.parent.name
        or not isinstance(value.get("android_device"), str)
        or not isinstance(value.get("account"), str)
    ):
        raise ValueError("Invalid avatar package header")
    if scope and (value["android_device"], value["account"]) != scope:
        return None
    if (
        value.get("owner_basis") not in ("operator", "native")
        or type(value.get("captured_ns")) is not int
        or not 0 < value["captured_ns"] <= _MAX_NS
        or not isinstance(value.get("images"), list)
        or value.get("source_kind") not in ("native", "mapped")
    ):
        raise ValueError("Invalid avatar package manifest")
    account = value["account"]
    source = value.get("source")
    if (
        not re.fullmatch(r"\+[1-9][0-9]{1,14}", account)
        or not isinstance(source, dict)
        or source.get("confirmed_account") != account
    ):
        raise ValueError("Invalid avatar package account attribution")
    if value["owner_basis"] == "native":
        owner = source.get("owner")
        if (
            value["source_kind"] != "native"
            or not isinstance(owner, dict)
            or owner.get("own_jid") != account[1:] + "@s.whatsapp.net"
        ):
            raise ValueError("Native avatar package account differs from owner evidence")
    return value


def _packages(parent: Path, scope=None):
    if not parent.is_dir():
        return
    for folder in sorted(parent.iterdir()):
        if not _PACKAGE.fullmatch(folder.name):
            continue  # Ignore unfinished staging directories.
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Invalid avatar package directory")
        manifest = _manifest(folder, scope)
        if manifest is not None:
            yield folder, manifest


def _all_packages(sources: Path, scope=None):
    if not sources.is_dir():
        return
    for source in sorted(sources.iterdir()):
        if source.is_symlink() or not source.is_dir():
            continue
        yield from _packages(selection._safe_child(source, "avatars"), scope)


def capture_avatars(
    root,
    mac_device,
    android_device,
    account,
    *,
    profile_dir=None,
    chat_database=None,
    mappings=None,
    confirmed_owner=None,
    observed_at=None,
) -> Path:
    """Save only verified avatar images and their explicit account/JID attribution.

    Native inputs require the observed ChatStorage profile-picture schema and verified own
    phone metadata (or explicit owner confirmation when unavailable). Portable exports use a confirmed TSV of exact JID and relative file.
    A successful empty capture is intentionally a package with no image observations.
    """
    root = Path(root).expanduser().resolve()
    mac_dir = _label(root, mac_device)
    _label(root, android_device)
    if mac_device.casefold() == android_device.casefold():
        raise ValueError("Use distinct Mac avatar and Android source labels")
    account = offline_account.normalize_phone(account)
    selection._account_name(account, {}, root)
    if profile_dir is None or (chat_database is None) == (mappings is None):
        raise ValueError(
            "Provide a profile directory and either ChatStorage.sqlite or confirmed TSV mappings"
        )
    profile = Path(profile_dir).expanduser().resolve(strict=True)
    if not profile.is_dir():
        raise ValueError("Avatar profile directory does not exist")
    captured_ns = _timestamp(observed_at)
    issues = []
    if mappings is not None:
        if confirmed_owner is not None:
            _owner_confirmed(account, confirmed_owner)
        source_kind, owner_basis = "mapped", "operator"
        items = _mapped_items(Path(mappings).expanduser(), captured_ns)
        source_evidence = {
            "profile_directory": str(profile),
            "mapping_file": str(Path(mappings).expanduser().resolve()),
        }
    else:
        database = Path(chat_database).expanduser().resolve(strict=True)
        source_kind = "native"
        owner_basis, owner_evidence, items = _native_items(
            database, profile, account, confirmed_owner, captured_ns, issues
        )
        source_evidence = {
            "profile_directory": str(profile),
            "chat_database": str(database),
            "owner": owner_evidence,
        }

    source_evidence["confirmed_account"] = account
    # Native lookup is restricted to exact cache filenames, even on a case-insensitive filesystem.
    native_names = {p.name for p in profile.iterdir()} if source_kind == "native" else None
    parent = selection._safe_child(mac_dir, "avatars")
    with selection._publication_lock(root):
        parent.mkdir(parents=True, exist_ok=True)
        if source_kind == "native" and owner_basis == "operator":
            for _, prior in _all_packages(mac_dir.parent):
                if (
                    prior["source_kind"] == "native"
                    and prior["account"] != account
                    and prior.get("source", {}).get("profile_directory") == str(profile)
                ):
                    raise ValueError(
                        "Mac profile source already attributed to another account; native self evidence is required to change it"
                    )
        stamp = datetime.fromtimestamp(captured_ns // 10**9, UTC).strftime("%Y-%m-%dT%H%M%SZ")
        name, n = stamp, 2
        while (parent / name).exists() or (parent / name).is_symlink():
            name, n = f"{stamp}-{n}", n + 1
        final = parent / name
        staged = Path(tempfile.mkdtemp(prefix=".avatar-", dir=parent))
        try:
            images = staged / "images"
            images.mkdir()
            entries = []
            attempted = defaultdict(int)
            for jid, candidates, ns, evidence in items:
                attempted[(jid, ns)] += 1
                for candidate in candidates:
                    if native_names is not None and candidate not in native_names:
                        continue
                    path = selection._safe_child(profile, candidate)
                    try:
                        data, extension = _image(path)
                    except (FileNotFoundError, OSError, ValueError):
                        continue
                    digest = hashlib.sha256(data).hexdigest()
                    relative = f"images/{digest}.{extension}"
                    output = staged / relative
                    if not output.exists():
                        _write(output, data)
                    entries.append(
                        {
                            "jid": jid,
                            "observed_ns": ns,
                            "sha256": digest,
                            "size": len(data),
                            "extension": extension,
                            "file": relative,
                            "source_file": candidate,
                            **evidence,
                        }
                    )
                    break
                else:
                    issues.append({"jid": jid, "reason": "missing_or_invalid_image"})
            # Multiple contradictory explicit observations at the same time are not confirmed.
            by_identity = defaultdict(list)
            for row in entries:
                by_identity[(row["jid"], row["observed_ns"])].append(row)
            accepted = []
            for (jid, ns), rows in sorted(by_identity.items()):
                if len(rows) != attempted[(jid, ns)] or len({r["sha256"] for r in rows}) != 1:
                    issues.append(
                        {"jid": jid, "reason": "ambiguous_mapped_image", "observed_ns": ns}
                    )
                else:
                    accepted.append(rows[0])
            retained = {r["file"] for r in accepted}
            for file in images.iterdir():
                if f"images/{file.name}" not in retained:
                    file.unlink()
            manifest = {
                "format": 1,
                "kind": _KIND,
                "package": name,
                "captured_ns": captured_ns,
                "mac_device": mac_device,
                "android_device": android_device,
                "account": account,
                "owner_basis": owner_basis,
                "source_kind": source_kind,
                "source": source_evidence,
                "images": accepted,
                "issues": issues,
            }
            if source_kind == "native" and _native_owner(
                database, profile, account, confirmed_owner
            ) != (owner_basis, owner_evidence):
                raise ValueError("Mac owner attribution changed during avatar capture")
            _write(
                staged / "manifest.json",
                (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
            )
            _sync_directory(images)
            _sync_directory(staged)
            staged.rename(final)
            _sync_directory(parent)
        finally:
            if staged.exists():
                shutil.rmtree(staged)
    return final


def load_avatar_packages(device_dir: Path, account: str) -> list[AvatarObservation]:
    """Load and validate only the explicitly selected account's saved avatar observations."""
    if not isinstance(account, str) or not re.fullmatch(r"\+[1-9][0-9]{1,14}", account):
        return []
    device_dir = Path(device_dir)
    sources = device_dir.parent
    if sources.name != "sources" or not sources.is_dir():
        return []
    result = []
    for folder, manifest in _all_packages(sources, (device_dir.name, account)):
        seen = set()
        for row in manifest["images"]:
            if not isinstance(row, dict):
                raise ValueError("Invalid saved avatar observation")
            jid = canonical_jid(row.get("jid"))
            ns, sha, size, extension = (
                row.get(k) for k in ("observed_ns", "sha256", "size", "extension")
            )
            if (
                jid != row["jid"]
                or type(ns) is not int
                or not 0 < ns <= manifest["captured_ns"]
                or not isinstance(sha, str)
                or not _SHA.fullmatch(sha)
                or type(size) is not int
                or not 0 < size <= _MAX_IMAGE_SIZE
                or extension not in _EXTENSIONS.values()
                or row.get("file") != f"images/{sha}.{extension}"
                or row.get("basis")
                != ("operator" if manifest["source_kind"] == "mapped" else "native_jid_picture_id")
                or (jid, ns) in seen
            ):
                raise ValueError("Invalid saved avatar observation")
            seen.add((jid, ns))
            if manifest["source_kind"] == "native":
                picture = row.get("picture_id")
                stem = f"{jid.split('@')[0]}-{picture}"
                if (
                    not isinstance(picture, str)
                    or not _PICTURE.fullmatch(picture)
                    or row.get("source_file") not in (f"{stem}.jpg", f"{stem}.thumb")
                ):
                    raise ValueError(
                        "Native avatar observation disagrees with JID and picture ID evidence"
                    )
            path = selection._safe_child(folder, row["file"])
            data, actual = _image(path)
            if actual != extension or len(data) != size or hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("Saved avatar differs from recorded image bytes")
            result.append(
                AvatarObservation(
                    account,
                    jid,
                    ns,
                    sha,
                    size,
                    extension,
                    path,
                    folder.relative_to(sources.parent).as_posix(),
                )
            )
    return result
