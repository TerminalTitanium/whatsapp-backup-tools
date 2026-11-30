"""Read-only checks for a user-selected, completed local iPhone backup."""

import plistlib
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from shared.schema_validator import validate_archiver_schema

from .backup_reader import _WA_BUSINESS_DOMAIN, _WA_DOMAIN


class BackupCheckError(ValueError):
    """A shareable error without local paths, personal identifiers, or message contents."""


def _regular_file(root: Path, relative_path: Path) -> Path:
    path = root / relative_path
    if path.resolve() != path or not path.is_file():
        raise BackupCheckError("A required backup file is missing or is not a regular local file.")
    return path


def _connect_readonly(path: Path) -> sqlite3.Connection:
    # A finished backup is immutable during this check. Avoid creating SQLite sidecars.
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
    conn.execute("PRAGMA trusted_schema=OFF")
    return conn


def _backup_file(root: Path, file_id: object) -> Path:
    if not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{40}", file_id):
        raise BackupCheckError("The selected manifest contains an invalid file identifier.")
    return _regular_file(root, Path(file_id[:2]) / file_id)


def _plist(root: Path, filename: str):
    with _regular_file(root, Path(filename)).open("rb") as stream:
        try:
            return plistlib.load(stream)
        except Exception as exc:
            # plistlib exposes different parse exceptions for malformed XML and binary data.
            raise BackupCheckError(f"Could not read {filename} from the selected backup.") from exc


def _check(root: Path, business: bool, tool_version: str) -> tuple[int, int, bool]:
    if not root.is_dir():
        raise BackupCheckError(
            "Select an existing iPhone backup directory containing Manifest.plist."
        )
    status_file = root / "Status.plist"
    if status_file.is_symlink() or status_file.exists():
        status = _plist(root, "Status.plist")
        if not isinstance(status, dict) or status.get("SnapshotState", "finished") != "finished":
            raise BackupCheckError("Status.plist identifies an unfinished or invalid backup.")
    manifest = _plist(root, "Manifest.plist")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("IsEncrypted"), bool):
        raise BackupCheckError("Manifest.plist does not identify the backup's encryption status.")
    if manifest["IsEncrypted"]:
        raise BackupCheckError(
            "Encrypted iPhone backup detected. This read-only check does not unlock encrypted "
            "backups. The existing archive command supports the owner's known backup password."
        )
    manifest_db = _regular_file(root, Path("Manifest.db"))
    for suffix in ("-wal", "-journal"):
        sidecar = root / ("Manifest.db" + suffix)
        if sidecar.is_symlink() or (sidecar.exists() and sidecar.stat().st_size):
            raise BackupCheckError("Manifest.db has a pending journal. Select a completed backup.")
    domain = _WA_BUSINESS_DOMAIN if business else _WA_DOMAIN
    with closing(_connect_readonly(manifest_db)) as conn:
        rows = conn.execute(
            "SELECT fileID FROM Files WHERE domain = ? AND relativePath = 'ChatStorage.sqlite'",
            (domain,),
        ).fetchall()
        if not rows:
            raise BackupCheckError(
                "ChatStorage.sqlite is not listed for the selected WhatsApp app. "
                "Check that the correct app was included in this backup."
            )
        if len(rows) != 1:
            raise BackupCheckError(
                "Multiple ChatStorage.sqlite records exist for the selected app."
            )
        chat_db = _backup_file(root, rows[0][0])
        other_domain = _WA_DOMAIN if business else _WA_BUSINESS_DOMAIN
        if conn.execute(
            "SELECT 1 FROM Files WHERE domain = ? AND fileID = ? LIMIT 1",
            (other_domain, rows[0][0]),
        ).fetchone():
            raise BackupCheckError("The same chat database file identifier is shared by both apps.")
        # Existing archive extraction copies the main database, not a separately stored WAL.
        journal_rows = conn.execute(
            "SELECT fileID FROM Files WHERE domain = ? AND relativePath IN ('ChatStorage.sqlite-wal','ChatStorage.sqlite-journal')",
            (domain,),
        ).fetchall()
        if any(_backup_file(root, row[0]).stat().st_size for row in journal_rows):
            raise BackupCheckError(
                "The selected chat database has a separate journal. "
                "This beta check cannot establish that the main database contains all messages."
            )
        contacts = conn.execute(
            "SELECT fileID FROM Files WHERE domain = ? AND relativePath = 'ContactsV2.sqlite'",
            (domain,),
        ).fetchall()
        contacts_available = len(contacts) == 1
        if contacts_available:
            try:
                _backup_file(root, contacts[0][0])
            except BackupCheckError:
                contacts_available = False
    with closing(_connect_readonly(chat_db)) as conn:
        result = validate_archiver_schema(conn.cursor(), "ios", tool_version)
        if not result.is_valid:
            raise BackupCheckError("ChatStorage.sqlite does not match the supported iOS schema.")
        chats = conn.execute("SELECT count(*) FROM ZWACHATSESSION").fetchone()[0]
        messages = conn.execute("SELECT count(*) FROM ZWAMESSAGE").fetchone()[0]
    return chats, messages, contacts_available


def run_check_ios_backup(backup_dir: str, business: bool, tool_version: str) -> int:
    """Print only non-identifying aggregate results and return a CLI exit status."""
    print(f"iPhone backup check (beta) — {'WhatsApp Business' if business else 'WhatsApp'}")
    try:
        chats, messages, contacts = _check(
            Path(backup_dir).expanduser().resolve(), business, tool_version
        )
    except BackupCheckError as exc:
        print(f"Check failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError, sqlite3.Error, plistlib.InvalidFileException):
        print(
            "Check failed: Could not read the backup metadata or chat database. "
            "The selected files may be inaccessible, incomplete, encrypted, or incompatible.",
            file=sys.stderr,
        )
        return 1
    print("Backup encryption: none")
    print("Required iOS chat schema: supported")
    print(f"Chat sessions: {chats}")
    print(f"Messages: {messages}")
    print(f"ContactsV2.sqlite: {'present' if contacts else 'not found or unavailable'}")
    print("No files copied. Media availability and complete archive behavior were not checked.")
    return 0
