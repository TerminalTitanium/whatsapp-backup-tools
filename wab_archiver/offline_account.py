"""Phone-number attribution for a newly selected, authenticated offline backup."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

_PHONE = re.compile(r"\+[1-9][0-9]{1,14}")
_FORMAT = "Enter an international phone number starting with + and the country code."
_EXCERPT_LENGTH = 120


def normalize_phone(value: str) -> str:
    """Return the canonical international form without inferring a country code."""
    if not isinstance(value, str):
        raise ValueError(_FORMAT)
    value = value.strip(" ")
    if not re.fullmatch(r"\+[1-9](?:[0-9 -]|\([0-9]+\))*", value) or "(0)" in value:
        raise ValueError(_FORMAT)
    phone = re.sub(r"[ ()-]", "", value)
    if not _PHONE.fullmatch(phone):
        raise ValueError(_FORMAT)
    return phone


def ensure_interactive() -> None:
    if not (sys.stdin and sys.stdin.isatty() and sys.stderr and sys.stderr.isatty()):
        raise ValueError(
            "Supply --account with the owner's international phone number (starting with +)."
        )


def _known_numbers(root: Path) -> list[str]:
    archives = root / "wab"
    if archives.is_symlink():
        raise ValueError("The account archive directory is a symlink")
    if not archives.exists():
        return []
    numbers = []
    for folder in archives.iterdir():
        if not _PHONE.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        state_dir = folder / ".wab-import"
        state = state_dir / "state.json"
        if state_dir.is_symlink() or state.is_symlink() or not state.is_file():
            continue
        try:
            with state.open(encoding="utf-8") as stream:
                record = json.load(stream)
        except (ValueError, OSError):
            continue
        if (
            isinstance(record, dict)
            and record.get("format") == 1
            and record.get("account") == folder.name
        ):
            numbers.append(folder.name)
    return sorted(numbers)


def _one_line(value: str, limit: int) -> str:
    """Remove terminal controls, line breaks and direction overrides from untrusted text."""
    plain = " ".join("".join(char if char.isprintable() else " " for char in value).split())
    return plain if len(plain) <= limit else plain[:limit].rstrip() + "…"


def _preview(database: Path, base: str) -> None:
    uri = database.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.text_factory = lambda value: value.decode("utf-8", "replace")
        columns = {row[1] for row in db.execute("PRAGMA table_info(message)")}
        count = db.execute("SELECT count(*) FROM message").fetchone()[0]
        snippet = "substr(text_data, 1, ?)" if "text_data" in columns else "NULL"
        params = (_EXCERPT_LENGTH + 1,) if "text_data" in columns else ()
        last = db.execute(
            f"SELECT timestamp, {snippet} FROM message "
            "WHERE typeof(timestamp) IN ('integer', 'real') AND timestamp BETWEEN 1 AND 253402300799999 "
            "ORDER BY timestamp DESC, _id DESC LIMIT 1",
            params,
        ).fetchone()

    print(f"Selected backup: {_one_line(base, 500)}", file=sys.stderr)
    print(f"Messages: {count:,}", file=sys.stderr)
    if last is not None:
        when = datetime.fromtimestamp(int(last[0]) // 1000, UTC)
        print(f"Latest message: {when:%Y-%m-%d %H:%M:%S} UTC", file=sys.stderr)
        text = _one_line(last[1], _EXCERPT_LENGTH) if isinstance(last[1], str) else ""
        print(f"Message excerpt: {text or '(no text)'}", file=sys.stderr)
    elif count:
        print("Latest message timestamp unavailable.", file=sys.stderr)


def _read_line(prompt: str) -> str:
    print(prompt, end=" ", file=sys.stderr, flush=True)
    try:
        line = sys.stdin.readline()
    except KeyboardInterrupt:
        raise ValueError("Account selection cancelled.") from None
    if not line:
        raise ValueError("Account selection cancelled.")
    return line.rstrip("\r\n")


def prompt_phone(database: Path, root: Path, base: str) -> str:
    """Show a local preview and ask the operator to identify the owning phone number."""
    ensure_interactive()
    numbers = _known_numbers(root)
    _preview(database, base)
    if numbers:
        print("Existing account numbers:", file=sys.stderr)
        for number in numbers:
            print(f"  {number}", file=sys.stderr)
        prompt = "Enter the owning phone number from the list, or a new international number beginning with + (Enter to cancel):"
    else:
        prompt = "Enter the owning international phone number, beginning with + (Enter to cancel):"
    while True:
        value = _read_line(prompt)
        if not value.strip():
            raise ValueError("Account selection cancelled.")
        try:
            return normalize_phone(value)
        except ValueError as exc:
            print(exc, file=sys.stderr)


def confirm_next_import(phone: str) -> bool:
    """Ask whether this base follows the existing account history, with no default approval."""
    ensure_interactive()
    while True:
        answer = (
            _read_line(f"Use this backup as the next update to {normalize_phone(phone)}? [y/N]")
            .strip()
            .lower()
        )
        if answer in ("", "n", "no"):
            return False
        if answer in ("y", "yes"):
            return True
        print("Enter yes or no.", file=sys.stderr)
