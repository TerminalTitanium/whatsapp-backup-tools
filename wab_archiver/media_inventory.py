"""Device-level inventory of captured media (sources/<device>/media-inventory.db).

One row per media file, keyed by source root and path relative to that root's
Media/ folder. A row records the saved copy (size, and SHA-256 plus MD5 when the
device only offers MD5, if known), the remote metadata seen at that time, the
local file's metadata after publication, and the basis of that record:

  verified  the content was compared with the device (same-algorithm device and
            local digests matched) or with an earlier verified record
  transfer  a fast copy: adb pull succeeded with the expected size; no digest was
            taken, so equal content and same-size corruption are not established

Fast captures skip a file only when both remote and local metadata still match:
a metadata comparison, not proof of equal content.

Conflicts are kept as history with the run that detected them. A row in state
'conflict' is never skipped on metadata alone, so its content stays
unconfirmed until a later device comparison agrees again.
"""

import os
import sqlite3

INVENTORY_NAME = "media-inventory.db"
_FORMAT = "2"

_FILES_TABLE = """
CREATE TABLE IF NOT EXISTS media_files (
    root           TEXT    NOT NULL,
    rel_path       TEXT    NOT NULL,
    local_path     TEXT    NOT NULL,   -- relative to the device folder
    size           INTEGER NOT NULL,
    sha256         TEXT,               -- NULL when basis is 'transfer'
    md5            TEXT,
    basis          TEXT    NOT NULL,   -- 'verified' or 'transfer'
    remote_size    INTEGER NOT NULL,
    remote_mtime   TEXT    NOT NULL,
    local_mtime_ns INTEGER NOT NULL,
    state          TEXT    NOT NULL,   -- 'ok' or 'conflict'
    first_run      TEXT    NOT NULL,
    verified_run   TEXT,               -- last run that compared its content with the device
    PRIMARY KEY (root, rel_path)
)
"""
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
{_FILES_TABLE};
CREATE TABLE IF NOT EXISTS media_conflicts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    root             TEXT NOT NULL,
    rel_path         TEXT NOT NULL,
    run_id           TEXT NOT NULL,
    detected_at      TEXT NOT NULL,
    kind             TEXT NOT NULL,
    local_path       TEXT,
    local_sha256     TEXT,
    remote_size      INTEGER,
    remote_mtime     TEXT,
    remote_algorithm TEXT,
    remote_digest    TEXT,
    incoming_saved   INTEGER NOT NULL DEFAULT 0,
    detail           TEXT
);
CREATE INDEX IF NOT EXISTS idx_media_conflicts_path ON media_conflicts(root, rel_path);
"""

_FILE_COLUMNS = (
    "root",
    "rel_path",
    "local_path",
    "size",
    "sha256",
    "md5",
    "basis",
    "remote_size",
    "remote_mtime",
    "local_mtime_ns",
    "state",
    "first_run",
    "verified_run",
)
_CONFLICT_COLUMNS = (
    "root",
    "rel_path",
    "run_id",
    "detected_at",
    "kind",
    "local_path",
    "local_sha256",
    "remote_size",
    "remote_mtime",
    "remote_algorithm",
    "remote_digest",
    "detail",
)


def open_inventory(device_dir: str) -> sqlite3.Connection:
    conn = sqlite3.connect(os.path.join(device_dir, INVENTORY_NAME))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    stored = conn.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()
    if stored is None:
        conn.execute("INSERT INTO meta (key, value) VALUES ('format', ?)", (_FORMAT,))
    elif stored["value"] == "1":
        _upgrade_from_format_1(conn)
    elif stored["value"] != _FORMAT:
        conn.close()
        raise RuntimeError(f"Unsupported media inventory format {stored['value']!r}")
    conn.commit()
    return conn


def _upgrade_from_format_1(conn: sqlite3.Connection) -> None:
    """Allow digest-less 'transfer' rows; every format-1 row keeps its verified digest.

    SQLite cannot relax a NOT NULL column in place, so the table is copied within
    one transaction; conflict history and media files are not touched.
    """
    columns = ", ".join(c for c in _FILE_COLUMNS if c != "basis")
    conn.execute("BEGIN")
    try:
        before = conn.execute("SELECT COUNT(*) FROM media_files").fetchone()[0]
        conn.execute("ALTER TABLE media_files RENAME TO media_files_format_1")
        conn.execute(_FILES_TABLE)
        conn.execute(
            f"INSERT INTO media_files ({columns}, basis) "
            f"SELECT {columns}, 'verified' FROM media_files_format_1"
        )
        after = conn.execute("SELECT COUNT(*) FROM media_files").fetchone()[0]
        if after != before:
            raise RuntimeError(f"media inventory upgrade copied {after} of {before} rows")
        conn.execute("DROP TABLE media_files_format_1")
        conn.execute("UPDATE meta SET value = ? WHERE key = 'format'", (_FORMAT,))
        conn.commit()
    except BaseException:
        conn.rollback()
        conn.close()
        raise


def load_files(conn: sqlite3.Connection) -> dict[tuple[str, str], dict]:
    """Return all rows as {(root, rel_path): row dict}."""
    rows = conn.execute(f"SELECT {', '.join(_FILE_COLUMNS)} FROM media_files")
    return {(r["root"], r["rel_path"]): dict(r) for r in rows}


def count_by_basis(conn: sqlite3.Connection) -> dict[str, int]:
    """Number of stored file rows per basis."""
    counts = {"verified": 0, "transfer": 0}
    for basis, n in conn.execute("SELECT basis, COUNT(*) FROM media_files GROUP BY basis"):
        counts[basis] = n
    return counts


def save_file(conn: sqlite3.Connection, row: dict) -> None:
    placeholders = ", ".join("?" for _ in _FILE_COLUMNS)
    conn.execute(
        f"INSERT OR REPLACE INTO media_files ({', '.join(_FILE_COLUMNS)}) VALUES ({placeholders})",
        tuple(row[c] for c in _FILE_COLUMNS),
    )


def record_conflict(conn: sqlite3.Connection, conflict: dict) -> None:
    placeholders = ", ".join("?" for _ in _CONFLICT_COLUMNS)
    conn.execute(
        f"INSERT INTO media_conflicts ({', '.join(_CONFLICT_COLUMNS)}) VALUES ({placeholders})",
        tuple(conflict.get(c) for c in _CONFLICT_COLUMNS),
    )
