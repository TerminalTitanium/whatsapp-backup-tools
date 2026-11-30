"""Prepare one captured Android database in a private working directory."""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import zlib
from contextlib import closing
from pathlib import Path

_SQLITE_MAGIC = b"SQLite format 3\x00"
_ENCRYPTED_SUFFIXES = {".crypt14", ".crypt15"}


class _InvalidKey(logging.Handler):
    """The native key reader reports some malformed fields only via error logs."""

    def emit(self, record: logging.LogRecord) -> None:
        raise ValueError("Invalid WhatsApp key file")


def _decrypt(source: Path, destination: Path, key_file: Path, *, increment: bool = False) -> None:
    """Run inside the private decoder process. Dependency diagnostics may contain keys."""
    from Cryptodome.Cipher import AES
    from wa_crypt_tools.lib.db.db14 import Database14
    from wa_crypt_tools.lib.db.db15 import Database15
    from wa_crypt_tools.lib.db.dbfactory import DatabaseFactory
    from wa_crypt_tools.lib.key.key14 import Key14
    from wa_crypt_tools.lib.key.key15 import Key15
    from wa_crypt_tools.lib.key.keyfactory import KeyFactory

    # This logger belongs to the child process, so validation cannot affect callers.
    logging.getLogger("wa_crypt_tools.lib.key").addHandler(_InvalidKey(logging.ERROR))
    text = key_file.read_bytes().strip()
    if re.fullmatch(rb"[0-9a-fA-F]{64}", text):
        key = KeyFactory.from_hex(text.decode("ascii"))
    else:
        key = KeyFactory.from_file(key_file)

    with source.open("rb") as stream:
        database = DatabaseFactory.from_file(stream)
        database_type, key_type = (
            (Database14, Key14) if source.suffix.lower() == ".crypt14" else (Database15, Key15)
        )
        if not isinstance(database, database_type) or not isinstance(key, key_type):
            raise ValueError("Backup and key formats must match")
        iv = database.get_iv()
        if len(iv) != 16:
            raise ValueError("Invalid backup header")
        payload = memoryview(stream.read())

    # Single-file backups append an MD5 checksum after the GCM tag. Multifile
    # backups end with the tag itself. The library parser already hashed the header.
    if len(payload) < 16:
        raise ValueError("Missing authentication tag")
    database.file_hash.update(payload[:-16])
    if database.file_hash.digest() == payload[-16:]:
        payload = payload[:-16]

    # wa-crypt-tools 0.1.0's decrypt() returns plaintext after a tag mismatch.
    # Use its parsed IV, trailer convention and derived key with strict AES-GCM.
    cipher = AES.new(key.get(), AES.MODE_GCM, nonce=iv)
    decrypted = cipher.decrypt_and_verify(payload[:-16], bytes(payload[-16:]))
    with destination.open("wb") as output:
        if decrypted.startswith(b"PK\x03\x04" if increment else _SQLITE_MAGIC):
            output.write(decrypted)
        else:
            decompressor = zlib.decompressobj()
            for start in range(0, len(decrypted), 65536):
                output.write(decompressor.decompress(decrypted[start : start + 65536]))
            if not decompressor.eof or decompressor.unused_data:
                raise ValueError("Invalid compressed database")


def validate_database(destination: Path) -> None:
    from shared.schema_validator import get_app_version, validate_archiver_schema

    uri = destination.resolve().as_uri() + "?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("Working database failed the SQLite integrity check")
            result = validate_archiver_schema(db.cursor(), "android", get_app_version())
            if not result.is_valid:
                raise ValueError("Working database has an unsupported Android WhatsApp schema")
    except sqlite3.Error:
        raise ValueError("Working database failed the SQLite integrity check") from None


def prepare_payload(
    source: Path, destination: Path, key_file: Path | None, *, increment: bool
) -> None:
    """Create a validated, independent database at a fresh private destination."""
    encrypted = source.suffix.lower() in _ENCRYPTED_SUFFIXES
    if encrypted and key_file is None:
        raise ValueError("An encrypted database requires its key file")
    if not encrypted and key_file is not None:
        raise ValueError("A plaintext database does not use a key file")
    # Exclusive creation also protects the source if it is supplied as the destination.
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            if not encrypted:
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
        if encrypted:
            # Both Java deserialization and wa-crypt-tools log key bytes at DEBUG.
            # Isolating the decoder also leaves unrelated in-process loggers untouched.
            run = subprocess.run(
                [
                    sys.executable,
                    __file__,
                    str(source),
                    str(destination),
                    str(key_file),
                    "increment" if increment else "base",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if run.returncode == 2:
                raise ValueError("Encrypted backups require wa-crypt-tools and its dependencies")
            if run.returncode == 3:
                raise OSError(
                    "Could not read the selected backup/key or write the working database"
                )
            if run.returncode:
                raise ValueError(
                    "Could not authenticate or decode the encrypted database with this key"
                )
        if not increment:
            validate_database(destination)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def prepare_database(source: Path, destination: Path, key_file: Path | None) -> None:
    """Authenticate and validate one full database."""
    prepare_payload(source, destination, key_file, increment=False)


if __name__ == "__main__":
    # Private child process only. Never forward decoder exceptions or third-party logs.
    try:
        _decrypt(*(Path(arg) for arg in sys.argv[1:4]), increment=sys.argv[4] == "increment")
    except ImportError:
        sys.exit(2)
    except OSError:
        sys.exit(3)
    except Exception:
        sys.exit(1)
