"""Route one Viewer server to a fixed set of independent archive applications."""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
from pathlib import Path

from flask import Flask, redirect, render_template_string
from wab_archiver.avatar_store import archive_account
from wab_archiver.managed_ios import HISTORY, source_history
from werkzeug.middleware.dispatcher import DispatcherMiddleware

from .db_cache import (
    _detect_source_db,
    _find_ios_call_history_db,
    _find_ios_db,
    get_archive_db_path,
    get_cache_db_path,
)
from .main import BasePathMiddleware, create_app, normalize_base_path
from .preserved import _detect_preserved_db

_LOG = logging.getLogger(__name__)

_COLLECTION_PAGE = """
<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WhatsApp Backup Viewer — Archives</title>
<style>
:root { color-scheme: dark light; font: 16px system-ui, sans-serif; }
body { max-width: 560px; padding: 24px; margin: 8vh auto; }
li { margin: 12px 0; }
a { color: #168a74; } @media (prefers-color-scheme: dark) { a { color: #63ddbd; } }
small { display: block; opacity: .8; overflow-wrap: anywhere; }
</style>
<h1>WhatsApp Backup Viewer</h1>
<h2>{{ heading }}</h2>
<p>{{ message }}</p>
{% if archives %}
<ul>
{% for archive in archives %}
<li><a href="{{ archive.url }}">{{ archive.label }}</a>
<small>{{ archive.root }}{% if archive.error %} — {{ archive.error }}{% endif %}</small></li>
{% endfor %}
</ul>
{% endif %}
</html>
"""


def discover_archives(collection_root: Path) -> list[Path]:
    """Find immediate account folders only; never search a whole storage tree."""
    root = collection_root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Archive collection is not a directory: {root}")
    return sorted(
        (
            p
            for p in root.iterdir()
            if not p.name.startswith(".")
            and p.is_dir()
            and not p.is_symlink()
            and p.resolve().parent == root
            and get_archive_db_path(p).is_file()
        ),
        key=lambda p: (p.name.casefold(), p.name),
    )


class Archive:
    """A fixed mount, lazily initialized once for the server's lifetime."""

    def __init__(self, root: Path, base_path: str):
        self.root = root
        # Path-based identity is stable when the operator changes launch order.
        digest = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()[:24]
        self.mount = f"/archives/{digest}"
        self.url = base_path + self.mount + "/"
        self.label = root.name or str(root)
        self.account = self
        self.source_label = "Android"
        self.sources = [self]
        self.available = True
        self.error = None
        self.app = None
        self.lock = threading.Lock()

    def check(self):
        """Check archive structure without opening or modifying any databases."""
        if not self.root.is_dir():
            raise ValueError("Archive folder is missing.")
        archive_db = get_archive_db_path(self.root)
        source_type, source = _detect_source_db(self.root)
        if not archive_db.is_file() or not source or not Path(source).is_file():
            raise ValueError("Archive database or WhatsApp source database is missing.")
        databases = [archive_db, Path(source), get_cache_db_path(self.root)]
        if preserved := _detect_preserved_db(self.root):
            databases.append(preserved)
        if source_type == "ios":
            # Single-root Viewer historically looks in nearby parent directories.
            # In collection mode, reject an archive whose existing lookup would
            # attach a database from outside its own configured root.
            for name in (
                "ContactsV2.sqlite",
                "LID.sqlite",
                "MessagingInfraDatabase.sqlite",
                "MessagingInfraDB_v2/MessagingInfraDatabase.sqlite",
                "ExtChatDatabase.sqlite",
                "ExtChatDB/ExtChatDatabase.sqlite",
            ):
                for root in (self.root, None):  # The FTS worker also uses the latter.
                    if found := _find_ios_db(source, name, root):
                        databases.append(found)
            if history := _find_ios_call_history_db(source, self.root):
                databases.append(history)
        for database in databases:
            for path in (database, Path(str(database) + "-wal"), Path(str(database) + "-shm")):
                if not path.resolve().is_relative_to(self.root):
                    raise ValueError("Archive database is not contained in its configured root.")
        self.databases = databases
        account = archive_account(self.root)
        if account and account != self.label:
            self.label = f"{account} · {self.label}"

    def metadata(self):
        return {"label": self.label, "url": self.url, "root": str(self.root), "error": self.error}

    def initialize(self, archives, mounts, rescan):
        with self.lock:
            if self.app is None and self.available:
                try:
                    app = create_app(self.root, rescan=rescan, base_path=self.url.rstrip("/"))
                    app.config["ARCHIVE_COLLECTION"] = [archive.metadata() for archive in archives]
                    app.config["ACTIVE_ARCHIVE"] = self.account.metadata()
                    if len(self.account.sources) > 1:
                        app.config["SOURCE_HISTORY"] = [
                            {
                                "label": source.source_label,
                                "url": source.url,
                                "active": source is self,
                            }
                            for source in self.account.sources
                        ]
                    app.extensions["viewer"].other_archive_roots = [
                        archive.root for archive in mounts if archive is not self
                    ]
                    self.app = app
                except (OSError, sqlite3.Error, ValueError, RuntimeError):
                    self.available = False
                    self.error = (
                        "The archive could not be opened. Check the Viewer console and restart."
                    )
                    _LOG.exception("Cannot open configured archive %s", self.root)
            return self.app


def create_collection_app(roots: list[Path], *, rescan=False, base_path="", direct=False):
    """Serve independent Viewer contexts with no shared active-account state.

    The mount table is fixed at launch. An identifier is only a lookup key,
    never a filesystem path. Selecting an account does not re-open its SQLite
    files or rebuild its caches.
    """
    base_path = normalize_base_path(base_path)
    unique_roots = list(dict.fromkeys(root.expanduser().resolve() for root in roots))
    for i, root in enumerate(unique_roots):
        if any(
            root.is_relative_to(other) or other.is_relative_to(root) for other in unique_roots[:i]
        ):
            raise ValueError("Configured archive roots must not contain one another.")
    archives = [Archive(root, base_path) for root in unique_roots]
    if direct:
        (account,) = archives
        account.mount = ""
        account.url = base_path + "/"
    mounts = list(archives)
    for account in archives:
        try:
            for record in source_history(account.root):
                source = Archive(account.root / HISTORY / record["id"], base_path)
                source.account = account
                source.source_label = f"iPhone · {record['app']} · {record['device']} · {record['imported_at'][:19]} UTC"
                source.mount = account.mount + "/sources/" + record["id"]
                source.url = base_path + source.mount + "/"
                account.sources.append(source)
                mounts.append(source)
        except (OSError, ValueError, RuntimeError) as exc:
            account.available = False
            account.error = str(exc)
    for archive in mounts:
        try:
            archive.check()
        except (OSError, ValueError, RuntimeError) as exc:
            archive.available = False
            archive.error = str(exc)
            _LOG.warning("Unavailable configured archive %s: %s", archive.root, exc)

    # Do not open two configured accounts that share a mutable SQLite file
    # through hard links. Canonical-path checks alone cannot detect hard links.
    owners = {}
    for archive in mounts:
        if archive.available:
            for path in archive.databases:
                if not path.is_file():
                    continue
                stat = path.stat()
                if not stat.st_ino:
                    continue
                key = (stat.st_dev, stat.st_ino)
                other = owners.setdefault(key, archive)
                if other is not archive:
                    for shared in (archive, other):
                        shared.available = False
                        shared.error = "A database file is shared with another configured archive."

    shell = Flask(__name__, static_folder=None)

    def archive_page(heading, message, status):
        return (
            render_template_string(
                _COLLECTION_PAGE,
                heading=heading,
                message=message,
                archives=[archive.metadata() for archive in archives],
            ),
            status,
            {"Cache-Control": "no-store"},
        )

    @shell.route("/")
    def index():
        for archive in archives:
            if archive.available:
                return redirect(archive.url)
        return archive_page(
            "No available archives",
            "No configured archive can be opened. Check the archive folders and restart Viewer.",
            200,
        )

    @shell.errorhandler(404)
    def not_found(_exc):
        return archive_page("Archive not found", "Choose a configured archive below.", 404)

    def mount_application(archive):
        unavailable = Flask(__name__, static_folder=None)

        @unavailable.route("/", defaults={"path": ""})
        @unavailable.route("/<path:path>", methods=["GET", "POST"])
        def unavailable_page(path):
            return archive_page(
                f"Archive unavailable: {archive.label}",
                archive.error or "The archive folder is missing. Check it and restart Viewer.",
                503,
            )

        def dispatch(environ, start_response):
            app = archive.initialize(archives, mounts, rescan) if archive.root.is_dir() else None
            return (app or unavailable)(environ, start_response)

        return dispatch

    shell.wsgi_app = DispatcherMiddleware(
        mount_application(archives[0]) if direct else shell.wsgi_app,
        {archive.mount: mount_application(archive) for archive in mounts if archive.mount},
    )
    if base_path:
        shell.wsgi_app = BasePathMiddleware(shell.wsgi_app, base_path)
    return shell
