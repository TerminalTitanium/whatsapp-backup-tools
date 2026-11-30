"""Rollback new managed attachment paths alongside the importer's SQLite checkpoint."""

import ctypes
import errno
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from functools import cache
from pathlib import Path

from wab_archiver.offline_selection import _safe_child


@cache
def _posix_exclusive_rename():
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = getattr(libc, "renamex_np", None)
        if rename:
            rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    elif sys.platform.startswith("linux"):
        rename = getattr(libc, "renameat2", None)
        if rename:
            rename.argtypes = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            )
    else:
        return None
    return rename


def _rename_new(staged, destination):
    """Atomically install a file or directory only if the final name is vacant."""
    if os.name == "nt":
        # os.rename on Windows refuses to replace an existing destination.
        os.rename(staged, destination)
        return
    rename = _posix_exclusive_rename()
    if rename:
        source, target = os.fsencode(staged), os.fsencode(destination)
        if sys.platform == "darwin":
            status = rename(source, target, 0x4)  # RENAME_EXCL
        else:
            status = rename(-100, source, -100, target, 1)  # AT_FDCWD, RENAME_NOREPLACE
        if status == 0:
            return
        error = ctypes.get_errno()
        if error not in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise OSError(error, os.strerror(error), destination)
    if staged.is_dir():
        raise OSError(
            errno.ENOTSUP, "Filesystem cannot exclusively publish a chat directory", destination
        )
    # link() creates the directory entry exclusively even without an exclusive rename.
    os.link(staged, destination)
    staged.unlink()


class MediaPublication:
    def __init__(self, target):
        self.target = target
        self.recovery = _safe_child(target, ".wab-import/recovery")
        self.journal = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.journal is not None:
            self.journal.close()

    def _record(self, staged, destination, directory):
        """Commit ownership of the new inode before it becomes visible at the final path."""
        if self.journal is None:
            self.journal = sqlite3.connect(self.recovery / "new-media.db", isolation_level=None)
            self.journal.execute("PRAGMA journal_mode=WAL")
            self.journal.execute("PRAGMA synchronous=FULL")
            self.journal.execute(
                "CREATE TABLE IF NOT EXISTS created (path TEXT NOT NULL, device TEXT, inode TEXT, directory INTEGER, size INTEGER, mtime_ns INTEGER, staged TEXT NOT NULL)"
            )
        st = staged.stat()
        if not st.st_ino:
            raise OSError("Cannot identify the new attachment for rollback")
        self.journal.execute(
            "INSERT INTO created VALUES (?,?,?,?,?,?,?)",
            (
                destination.relative_to(self.target).as_posix(),
                str(st.st_dev),
                str(st.st_ino),
                directory,
                st.st_size,
                st.st_mtime_ns,
                staged.name,
            ),
        )

    def _mkdir(self, directory):
        if directory.is_dir():
            return
        if os.path.lexists(directory):
            raise OSError("Attachment directory is occupied")
        self._mkdir(directory.parent)
        staged = Path(tempfile.mkdtemp(dir=self.recovery))
        self._record(staged, directory, True)
        _rename_new(staged, directory)

    def publish(self, destination, writer):
        destination = Path(destination)
        if self.recovery.is_dir():
            self._mkdir(destination.parent)
            staging_dir = self.recovery
        else:
            # Replay is already staged as a whole in a fresh target.
            destination.parent.mkdir(parents=True, exist_ok=True)
            staging_dir = destination.parent
        fd, name = tempfile.mkstemp(prefix=".wab-import-", dir=staging_dir)
        os.close(fd)
        staged = Path(name)
        try:
            writer(staged)
            if staging_dir == self.recovery:
                self._record(staged, destination, False)
            _rename_new(staged, destination)
        finally:
            # An unpublished stage in the recovery directory proves we did not take
            # ownership of a concurrent destination. The outer checkpoint removes it.
            if staging_dir != self.recovery:
                staged.unlink(missing_ok=True)


def rollback_new_media(target, recovery):
    journal = _safe_child(recovery, "new-media.db")
    if not journal.exists():
        return
    with closing(sqlite3.connect(journal.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        # The first publication creates the journal before staging its first rename.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='created'").fetchone():
            return
        for relative, device, inode, directory, size, mtime_ns, staged_name in db.execute(
            "SELECT path, device, inode, directory, size, mtime_ns, staged FROM created ORDER BY rowid DESC"
        ):
            if relative.split("/", 1)[0] not in ("Groups", "Contacts"):
                raise ValueError("Invalid media recovery path")
            staged = _safe_child(recovery, staged_name)
            pending = staged.exists()
            if pending:
                st = staged.stat()
                if (str(st.st_dev), str(st.st_ino)) != (device, inode):
                    raise ValueError("An interrupted import's staging entry was replaced")
                if directory or st.st_nlink == 1:
                    continue
                # A crash between link() and unlink() can leave both names for our file.
            path = _safe_child(target, relative)
            if not path.exists():
                continue
            st = path.stat()
            if (str(st.st_dev), str(st.st_ino)) != (device, inode):
                if pending:
                    continue
                raise ValueError(
                    "An interrupted import's attachment was replaced; inspect the archive before retrying"
                )
            if directory:
                try:
                    path.rmdir()
                except OSError as exc:
                    # A directory created by us can now hold files owned by another writer.
                    if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                        raise
            elif (st.st_size, st.st_mtime_ns) != (size, mtime_ns):
                raise ValueError(
                    "An interrupted import's attachment was edited; inspect the archive before retrying"
                )
            else:
                path.unlink()
