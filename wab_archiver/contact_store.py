"""The cumulative Android address book and the observation time of each saved name."""

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import android_handler

_HEADER = "# WAB contacts "
_REPEAT = "wa_contacts.observations.json"
_MAX_REVISION = (1 << 63) - 1


@dataclass
class _Book:
    text: str
    signature: str
    revision: int
    names: dict[str, tuple[str, int]]
    legacy_aliases: set[tuple[str, str, str]]


def _observation_times(metadata, names) -> tuple[int, dict[str, int]]:
    if not isinstance(metadata, dict):
        raise ValueError("Invalid cumulative contacts observation metadata")
    revision, observations = metadata.get("revision"), metadata.get("names")
    if (
        type(revision) is not int
        or not 0 < revision <= _MAX_REVISION
        or not isinstance(observations, dict)
        or observations.keys() != names.keys()
        or any(type(ns) is not int or not 0 <= ns <= revision for ns in observations.values())
    ):
        raise ValueError("Cumulative contacts have invalid observation times")
    return revision, observations


def _legacy_provider_alias(fields: dict[str, str]) -> tuple[str, str, str] | None:
    """Recognize a provider row whose untyped numeric alias older importers also indexed."""
    name = android_handler.meaningful_contact_name(fields["display_name"])
    if not name:
        return None
    raw = fields.get("data1", "").strip()
    if raw.endswith("@lid") and "vnd.com.whatsapp" in fields.get("mimetype", ""):
        user = raw.removesuffix("@lid")
        if user.isascii() and user.isdecimal():
            return "lid", user, name
    if fields.get("mimetype") == "vnd.android.cursor.item/phone_v2":
        national = android_handler._clean_phone_number(raw)
        canonical = android_handler._clean_phone_number(fields.get("data4", ""))
        if national and canonical and national.isascii() and canonical != national:
            return "national", national, name
    return None


def _read_book(path: Path) -> _Book:
    repeated = path.with_name(_REPEAT)
    if path.parent.is_symlink() or path.is_symlink() or repeated.is_symlink():
        raise ValueError("Symlink in cumulative contacts path")
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return _Book("", "", 0, {}, set())
    signature = ""
    if text.startswith(_HEADER):
        header, _, data = text.partition("\n")
        signature = hashlib.sha256(data.encode("utf-8")).hexdigest()
        if header != f"{_HEADER}v1 {signature}":
            raise ValueError("Invalid cumulative contacts version or checksum")
        meta_line, _, text = data.partition("\n")
        if not meta_line.startswith("# "):
            raise ValueError("Missing cumulative contacts observation metadata")
        metadata = json.loads(meta_line[2:])
    legacy_aliases = set()
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = android_handler._parse_adb_row(line)
        if not android_handler._is_contact_row(fields):
            if not android_handler._parse_delimited_contact(line):
                raise ValueError("Invalid row in cumulative address book")
            continue
        if not signature and (alias := _legacy_provider_alias(fields)):
            legacy_aliases.add(alias)
    names = android_handler.contact_names_from_text(text)
    revision, times = 0, {}
    if signature:
        revision, times = _observation_times(metadata, names)
        for item in metadata.get("legacy_aliases", []):
            if not (
                isinstance(item, list)
                and len(item) == 3
                and item[0] in ("lid", "national")
                and isinstance(item[1], str)
                and item[1].isascii()
                and item[1].isdecimal()
                and isinstance(item[2], str)
            ):
                raise ValueError("Invalid legacy contact alias evidence")
            legacy_aliases.add(tuple(item))
        # A successful repeat can reconfirm names without rewriting the cumulative file.
        # Either order of concurrent reads yields evidence for this exact book.
        try:
            repeat = json.loads(repeated.read_bytes())
        except FileNotFoundError:
            repeat = None
        if repeat is not None:
            if not isinstance(repeat, dict) or not isinstance(repeat.get("book_sha256"), str):
                raise ValueError("Invalid repeated contacts observation")
            if repeat["book_sha256"] == signature:
                newer, updates = _observation_times(repeat, names)
                if newer <= revision or any(updates[n] < old for n, old in times.items()):
                    raise ValueError("Repeated contact observations predate their address book")
                revision, times = newer, updates
    return _Book(
        text,
        signature,
        revision,
        {n: (name, times.get(n, 0)) for n, name in names.items()},
        legacy_aliases,
    )


def read_cumulative_contacts(device_dir: Path) -> tuple[int, dict[str, tuple[str, int]]]:
    """Read meaningful names with capture-time evidence. Legacy text has unknown time (0)."""
    book = _read_book(device_dir / "contacts" / "wa_contacts")
    return book.revision, book.names


def read_contact_evidence(
    device_dir: Path,
) -> tuple[int, dict[str, tuple[str, int]], set[tuple[str, str, str]]]:
    """Include explicit legacy provider aliases alongside verified phone observations."""
    book = _read_book(device_dir / "contacts" / "wa_contacts")
    return book.revision, book.names, book.legacy_aliases


def _publish(path: Path, data: bytes) -> None:
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            staged = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def merge_cumulative_contacts(path: Path, new_text: str) -> tuple[str, dict[str, int]]:
    """Merge a valid, just-observed export under the device's contacts directory lock."""
    book = _read_book(path)
    merged, counts = android_handler.merge_contact_exports(book.text, new_text)
    fresh = android_handler.contact_names_from_text(new_text)
    if merged == book.text and not fresh:
        return "unchanged", counts
    revision = max(time.time_ns(), book.revision + 1)
    if revision > _MAX_REVISION:
        raise ValueError("Cumulative contacts observation time exhausted")
    times = {}
    for number, name in android_handler.contact_names_from_text(merged).items():
        if fresh.get(number) == name:
            times[number] = revision
        else:
            times[number] = book.names.get(number, (None, 0))[1]
    metadata = {"revision": revision, "names": times}
    if book.signature and merged == book.text:
        metadata["book_sha256"] = book.signature
        _publish(path.with_name(_REPEAT), json.dumps(metadata, separators=(",", ":")).encode())
        return "unchanged", counts

    path.parent.mkdir(exist_ok=True)
    if book.legacy_aliases:
        metadata["legacy_aliases"] = sorted(book.legacy_aliases)
    observation = json.dumps(metadata, separators=(",", ":"))
    payload = f"# {observation}\n{merged}".encode()
    header = f"{_HEADER}v1 {hashlib.sha256(payload).hexdigest()}\n".encode()
    _publish(path, header + payload)
    return "updated", counts
