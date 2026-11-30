"""Import a T05 working database with the Android Archiver and its device inventory."""

import argparse
import base64
import hashlib
import logging
import mimetypes
import os
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing, nullcontext
from dataclasses import asdict
from datetime import UTC
from itertools import chain
from pathlib import Path

from shared.hashing import file_md5
from wab_archiver import (
    increment_addons,
    main,
    offline_attachments,
    offline_mac_retained,
    offline_native_names,
    offline_reports,
    preservation,
)
from wab_archiver.media_inventory import INVENTORY_NAME
from wab_archiver.offline_chat_paths import ChatPaths
from wab_archiver.offline_publication import MediaPublication
from wab_archiver.offline_selection import PreparedBase, _safe_child, selection_digests


def _mac_stat_signature(st):
    # SQLite INTEGER is signed 64-bit; Windows file IDs can be 128-bit.
    # The prefix prevents SQLite's INTEGER affinity from rounding large IDs
    # to a floating-point value, while preserving existing small integer entries.
    def file_id(value):
        return value if -(1 << 63) <= value < (1 << 63) else f"id:{value:x}"

    return (file_id(st.st_dev), file_id(st.st_ino), st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def check_account_match(prepared, target: Path, logger=None) -> None:
    """Stop before publication if upstream's independent account check contradicts attribution."""
    current = _safe_child(target, "Whatsapp Databases/msgstore.db")
    working = getattr(prepared, "database", prepared)
    if current.is_file() and not preservation.verify_account_match(
        str(current), str(working), "android", logger or logging.getLogger(__name__)
    ):
        raise ValueError("The selected database conflicts with the existing account archive")


def _message_digest(raw):
    if isinstance(raw, bytes) and len(raw) == 32:
        return raw.hex()
    if isinstance(raw, (str, bytes)):
        try:
            raw = raw.decode("ascii") if isinstance(raw, bytes) else raw
            if re.fullmatch("[0-9A-Fa-f]{64}", raw):
                return raw.lower()
            decoded = base64.b64decode(raw, validate=True)
            if len(decoded) == 32:
                return decoded.hex()
        except (UnicodeError, ValueError):
            pass
    return None


def _increment_deletions(path):
    if path is None:
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in db.execute("""
            SELECT p.*, c.subject AS _chat_subject, c.description AS _chat_description,
                   c.created_ts AS _chat_created_ts, c.creator_jid AS _chat_creator_jid,
                   c.members_json AS _chat_members_json
            FROM preserved_messages p
            LEFT JOIN preserved_chats c USING (chat_type, chat_id)
        """)
        ]


class _InventoryMedia:
    def __init__(self, inventory, prepared, device_dir, target, logger, publication):
        self.prepared = prepared
        self.publication = publication
        self.replay_conflicts = getattr(prepared, "replay_conflicts", None) or {}
        self.mac_files = {}
        self.retained_slots = {}
        self.retained_links = []
        self.mac_sources = {}
        self.resolved_mac = 0
        self.applied_mac = {}
        self.reported_source_problems = set()
        self.inventory = inventory
        self.roots = prepared.media_roots
        self.device_dir = device_dir
        self.target = target
        self.chat_paths = ChatPaths(prepared, device_dir, target, logger)
        self.native_names = offline_native_names.import_observations(prepared, target)
        self.logger = logger
        self.scope = selection_digests(prepared.base.sha256, prepared.selection)
        self.items = offline_attachments.read_attachments(
            prepared.database, self.scope, _message_digest
        )
        self.hashes = {}
        for item in self.items.values():
            self.hashes.setdefault(item.original, set()).add(item.digest)
        self.deleted_paths = {}
        offline_attachments.migrate_legacy(target, self.scope, _message_digest)
        self.deletions = _increment_deletions(prepared.preservation)
        self.conflict_rows = []
        self.orphan_media_rows = 0
        self.gaps = {}
        self.resolution_problems = {}
        self.referenced_local_paths = set()
        self.equivalent_sources = {}
        for item in self.items.values():
            if item.report_only == "pathless":
                self.record_gap(item, "missing", "The message has no original attachment path")
        self.unresolved = set()
        self.copied_bytes = 0
        self.unusable_mappings = 0
        self.chosen = {}
        if inventory is not None:
            inventory.row_factory = sqlite3.Row
            version = inventory.execute("SELECT value FROM meta WHERE key='format'").fetchone()
            if not version or version[0] not in ("1", "2"):
                raise ValueError("Unsupported media inventory format")

    def deleted_attachments(self):
        """Feed media referenced by within-package deletions through the normal copy/index path."""
        rows = []
        for i, message in enumerate(self.deletions):
            item = offline_attachments.deleted_attachment(message, i, self.scope)
            if item is None:
                continue
            self.items[item.message_id, item.kind, i] = item
            path = item.original
            # The preservation format has no file digest. Keep ambiguous historical paths pending.
            self.hashes.setdefault(path, set()).add(None)
            group = message["chat_type"] == "group"
            sender = message["sender_phone"] if group else message["chat_id"]
            subject = (message["_chat_subject"] or message["chat_id"]) if group else None
            # Match the Android media query so a later deletion reuses its original copy.
            filename = (
                message["media_name"]
                if path.lower().startswith("media/whatsapp documents/")
                else None
            )
            if not path:
                self.record_gap(
                    item, "missing", "The retained message has no original attachment path"
                )
                continue
            rows.append(
                (
                    message["msg_id"],
                    message["timestamp_ms"],
                    path,
                    None,
                    message.get("chat_jid")
                    or f"deleted:{message['chat_type']}:{message['chat_id']}",
                    subject,
                    sender,
                    message["from_me"],
                    None,
                    filename,
                    None,
                    "deleted",
                    i,
                )
            )
        return rows

    @staticmethod
    def _mapped_filename(item, mac):
        name = item.media_name or os.path.basename(item.original) or mac.filename
        if item.original or not item.mime_type:
            return name
        # Mac caches commonly name decoded images with no suffix or a generic .bin.
        # A trusted native MIME lets Viewer classify and serve the recovered bytes.
        mime = item.mime_type.partition(";")[0].strip().lower()
        if mime == "application/octet-stream" or mimetypes.guess_type(name)[0] == mime:
            return name
        extension = mimetypes.guess_extension(mime) or main._infer_media_extension(mime)
        return os.path.splitext(name)[0] + extension if extension else name

    def extra_rows(self):
        """Include mapped payloads which the normal Android path query cannot enumerate."""
        from wab_archiver.offline_mac_media import load_mappings

        rows = self.deleted_attachments()
        recorded = self.prepared.replay_mac_attachments
        if recorded == {}:
            return rows
        matches = load_mappings(self.device_dir, self.prepared, self.items)
        self.mac_files.update((self.items[key], mac) for key, mac in matches.items())
        for i, (saved, gap, mac) in enumerate(
            offline_mac_retained.matched_slots(
                self.index, self.device_dir, self.prepared, self.target
            )
        ):
            item = offline_attachments.Attachment(
                saved["rowid"],
                "retained",
                i,
                gap.get("file_path") or "",
                gap.get("sha256"),
                gap["attachment_identity"],
                None,
                False,
                saved["chat_jid"],
                saved["stanza_id"],
                saved["sender_jid"],
                saved["from_me"],
                saved["timestamp_ms"],
                gap.get("mime_type"),
                gap.get("media_name"),
                gap.get("size"),
            )
            self.retained_slots[item] = saved
            self.mac_files[item] = mac
            self.items[item.message_id, item.kind, i] = item
        if recorded is not None:
            self.mac_files = {
                item: mac for item, mac in self.mac_files.items() if item.identity in recorded
            }
            if {item.identity for item in self.mac_files} != recorded.keys():
                raise ValueError(
                    "A Mac attachment mapping used by this import receipt is unavailable"
                )
            for item, mac in self.mac_files.items():
                entry = recorded[item.identity]
                if not isinstance(entry, dict) or mac.sha256 != entry.get("sha256"):
                    raise ValueError("Mac mapping differs from its recorded attachment digest")
                self.check_destination(_safe_child(self.target, entry.get("archive_path")))
        for item, mac in self.mac_files.items():
            if not (
                item.kind == "retained"
                or item.report_only in ("pathless", "outside_filter")
                or (item.kind == "deleted" and not item.original)
            ):
                continue
            rows.append(self._mapped_row(item, mac))
        return rows

    def _mapped_row(self, item, mac):
        sender = item.sender_jid.split("@", 1)[0] if item.sender_jid else None
        if item.kind == "retained":
            chat = item.chat_jid
        elif item.kind == "deleted":
            msg = self.deletions[item.media_id]
            chat = item.chat_jid or f"deleted:{msg['chat_type']}:{msg['chat_id']}"
            sender = msg["sender_phone"] if msg["chat_type"] == "group" else msg["chat_id"]
        else:
            chat = item.chat_row_id
        return (
            item.message_id,
            item.timestamp,
            item.original,
            item.mime_type,
            chat,
            None,
            sender,
            item.from_me,
            item.message_url,
            self._mapped_filename(item, mac),
            None,
            item.kind,
            item.media_id,
        )

    def process_order(self, cursor, query, extra):
        """Keep already available Android paths when fresh replay includes later Mac repairs."""
        rows = chain(cursor, extra)
        if not self.mac_files:
            yield from rows
            return
        recorded = self.prepared.replay_mac_attachments
        if recorded:
            # An exact repeat may have added Android homonyms after the Mac repair.
            # Publish recorded destinations first. Re-run the same native query so both
            # passes use the real message, contact and folder data without buffering all rows.
            for row in rows:
                if self.items.get((row[0], row[11], row[12])) in self.mac_files:
                    yield row
            for row in chain(cursor.execute(query), extra):
                if self.items.get((row[0], row[11], row[12])) not in self.mac_files:
                    yield row
            return
        deferred = defaultdict(list)
        for row in rows:
            item = self.items.get((row[0], row[11], row[12]))
            if item in self.mac_files:
                deferred[item].append(row)
            else:
                yield row
        # The saved mapping order also preserves the collision suffixes of earlier
        # repairs when another Mac file with the same proposed name is added.
        for item in self.mac_files:
            yield from deferred.get(item, ())

    def publish_deletions(self, repeat):
        offline_mac_retained.publish(self.target, self.retained_links)
        if not self.deletions:
            return 0
        with closing(preservation.open_preservation_db(str(self.target))) as output:
            preservation.match_managed_history_keys(output, self.deletions)
            links = []
            for i, msg in enumerate(self.deletions):
                path = self.deleted_paths.get(i)
                if path:
                    msg["archive_path"] = path
                    links.append((path, msg["chat_id"], msg["stanza_id"], msg["original_path"]))
            added = 0
            if not repeat:
                result = preservation.record_preserved_messages(
                    output, self.deletions, "android", self.logger
                )
                added = result.messages
            # A repeat may resolve an attachment that was missing during the first import.
            output.executemany(
                "UPDATE preserved_messages SET archive_path=? WHERE chat_id=? AND stanza_id=? "
                "AND original_path IS ? AND archive_path IS NULL",
                links,
            )
            output.commit()
            return added

    def use_index(self, conn):
        # Metadata for copies actually made by this importer. The ordinary WAB index
        # continues to provide the Viewer mapping and content MD5.
        self.index = conn
        offline_native_names.store_observations(conn, self.native_names)
        offline_attachments.create_tables(conn)
        conn.execute("DELETE FROM offline_current_attachments")
        # Save unmapped pathless slots as well: a later native snapshot may delete the
        # message before a Mac source is found, including individual parts of an album.
        for item in self.items.values():
            if item.report_only == "pathless":
                offline_attachments.project(conn, item, None)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS offline_media_sources (
                original_path TEXT NOT NULL, requested_path TEXT NOT NULL, archive_path TEXT NOT NULL,
                local_path TEXT NOT NULL, size INTEGER NOT NULL, source_mtime INTEGER NOT NULL,
                archive_mtime INTEGER NOT NULL, sha256 TEXT,
                PRIMARY KEY(original_path, requested_path)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS offline_media_hashes (
                local_path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime INTEGER NOT NULL, sha256 TEXT NOT NULL
            )
        """)

    def _problem(self, path, reason):
        self.logger.warning("Unresolved source %s: %s", path, reason)
        self.conflict_rows.append({"file_path": path, "reason": reason})

    def _candidate(self, row, path, expected, compare):
        root, local, size, recorded_mtime = (
            row["root"],
            row["local_path"],
            row["size"],
            row["local_mtime_ns"],
        )
        default = f"media/{root}/{path}"
        if not isinstance(local, str) or not (
            local == default or re.fullmatch(re.escape(default) + r"~[1-9]\d*", local)
        ):
            raise ValueError("Inventory path differs from its recorded source path")
        local_file = _safe_child(self.device_dir, local)
        if not local_file.is_file() or local_file.stat().st_size != size:
            raise ValueError("Previously saved inventory file is missing or has changed size")
        if size == 0:
            return None
        mtime = local_file.stat().st_mtime_ns
        sha = row["sha256"]
        basis = row["basis"] if "basis" in row.keys() else "verified"
        if basis not in ("verified", "transfer") or (
            basis == "verified"
            and (not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha))
        ):
            return None
        if row["state"] not in ("ok", "conflict") or (row["state"] == "conflict" and not expected):
            return None
        if mtime != recorded_mtime or row["state"] != "ok":
            if not expected and not sha:
                return None
            with local_file.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if sha and actual != sha:
                raise ValueError("Previously saved inventory file differs from its recorded digest")
            sha = actual
        if (expected or compare) and not sha:
            cached = self.index.execute(
                "SELECT sha256 FROM offline_media_hashes WHERE local_path=? AND size=? AND mtime=?",
                (local, size, mtime),
            ).fetchone()
            if cached is not None:
                sha = cached[0]
            else:
                with local_file.open("rb") as stream:
                    sha = hashlib.file_digest(stream, "sha256").hexdigest()
                self.index.execute(
                    "INSERT OR REPLACE INTO offline_media_hashes VALUES (?,?,?,?)",
                    (local, size, mtime, sha),
                )
        if expected and sha not in expected:
            return None
        return local, size, mtime, sha

    def attachment(self, mid, kind, rid):
        item = self.items[mid, kind, rid]
        offline_attachments.project(self.index, item, None)
        return item

    def record_gap(self, item, outcome, reason, *, details=None):
        row = self.gaps.setdefault(item, {})
        row.update(outcome=outcome, reason=reason)
        if details is not None:
            row.update(details)
            row["counted_missing"] = True

    def copy_error(self, item, reason):
        match = self._match(item)
        if match:
            self.confirm_source(match[0])
        self.record_gap(item, "copy_error", str(reason))

    def record_missing(self, item, details, reason=None):
        if item.identity in self.replay_conflicts:
            self.record_gap(item, "conflict", self.replay_conflicts[item.identity], details=details)
            return
        key = self._source_key(item)
        conflict = self.resolution_problems.get(key)
        match = self.chosen.get(key)
        if match:
            self.confirm_source(match[0])
            if not reason:
                self.record_gap(
                    item,
                    "copy_error",
                    "The matched source disappeared before copying",
                    details=details,
                )
                return
        self.record_gap(
            item,
            "conflict" if conflict else "missing",
            conflict or reason or "No matching media file in the selected inventory roots",
            details=details,
        )

    def report_rows(self):
        """Return unresolved requirements with their identities in this prepared selection."""
        rows = []
        for item, gap in self.gaps.items():
            key = self._source_key(item)
            match = self.chosen.get(key)
            candidates = []
            if gap["outcome"] == "conflict" and self.inventory is not None and self.roots:
                marks = ",".join("?" for _ in self.roots)
                candidates = [
                    r[0]
                    for r in self.inventory.execute(
                        f"SELECT local_path FROM media_files WHERE root IN ({marks}) AND rel_path=? ORDER BY root",
                        (*self.roots, item.original.removeprefix("Media/")),
                    )
                ]
            rows.append(
                {
                    "message_id": item.message_id,
                    "kind": item.kind,
                    "media_row_id": item.media_id,
                    "attachment_identity": item.identity,
                    "chat_jid": item.chat_jid,
                    "stanza_id": item.stanza_id,
                    "sender_jid": item.sender_jid,
                    "timestamp": item.timestamp,
                    "timestamp_human": main.human_datetime(item.timestamp, UTC)
                    if item.timestamp
                    else "",
                    "from_me": item.from_me,
                    "direction": "Sent" if item.from_me else "Received",
                    "original_filename": item.media_name or os.path.basename(item.original),
                    "sender": item.sender_jid,
                    "chat_name": item.chat_jid,
                    "counted_missing": False,
                    **gap,
                    "mime_type": item.mime_type or gap.get("mime_type"),
                    "media_name": item.media_name or gap.get("media_name"),
                    "size": item.size,
                    "message_url": item.message_url or gap.get("message_url"),
                    "file_path": item.original if item.kind != "vcard" else "",
                    "sha256": item.digest,
                    "local_path": match[0] if match else "",
                    "candidate_local_paths": candidates,
                }
            )
        return rows

    def _source_key(self, item):
        mac = self.mac_files.get(item)
        digest = mac.sha256 if mac else item.digest if item.native else None
        return item.original, digest

    def _match(self, item):
        key = self._source_key(item)
        if key not in self.chosen:

            def problem(path, reason):
                self.resolution_problems[key] = reason

            self.chosen[key] = self._resolve(*key, problem)
        return self.chosen[key]

    def resolve(self, item):
        if item.identity in self.replay_conflicts:
            self.record_gap(item, "conflict", self.replay_conflicts[item.identity])
            self._problem(item.original, self.replay_conflicts[item.identity])
            return None
        match = self._match(item)
        if match:
            return str(self.device_dir / match[0])
        mac = self.mac_files.get(item)
        if mac is not None:
            self.index.execute("""CREATE TABLE IF NOT EXISTS offline_mac_verified (
                source_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, device INTEGER NOT NULL,
                inode INTEGER NOT NULL, size INTEGER NOT NULL, mtime INTEGER NOT NULL,
                ctime INTEGER NOT NULL
            )""")
            with mac.path.open("rb") as stream:
                # CPython 3.12 exposes change time via fstat on Windows; older
                # Windows Python exposes creation time, so it cannot safely cache
                # a digest against mtime-restoring edits.
                st = os.fstat(stream.fileno())
                signature = _mac_stat_signature(st)
                if st.st_size != mac.size:
                    raise ValueError("Saved Mac media differs from its confirmed size")
                verified = self.index.execute(
                    "SELECT sha256,device,inode,size,mtime,ctime FROM offline_mac_verified WHERE source_id=?",
                    (mac.source_id,),
                ).fetchone()
                if (os.name == "nt" and sys.version_info < (3, 12)) or verified != (
                    mac.sha256,
                    *signature,
                ):
                    if hashlib.file_digest(stream, "sha256").hexdigest() != mac.sha256:
                        raise ValueError("Saved Mac media differs from its confirmed mapping")
                    if _mac_stat_signature(os.fstat(stream.fileno())) != signature:
                        raise ValueError("Saved Mac media changed while reading")
                    self.index.execute(
                        "INSERT OR REPLACE INTO offline_mac_verified VALUES (?,?,?,?,?,?,?)",
                        (mac.source_id, mac.sha256, *signature),
                    )
            self.mac_sources[item] = (mac.source_id, st.st_size, st.st_mtime_ns, mac.sha256)
            return str(mac.path)
        key = self._source_key(item)
        if key in self.resolution_problems and key not in self.reported_source_problems:
            self._problem(item.original, self.resolution_problems[key])
            self.reported_source_problems.add(key)
        self.unresolved.add(item)
        return None

    def _resolve(self, path, digest, problem):
        if not path.startswith("Media/"):
            return None
        try:
            _safe_child(self.device_dir, path)
        except ValueError as exc:
            problem(path, str(exc))
            return None
        if self.inventory is None or not self.roots:
            return None
        evidence = {digest} if digest else self.hashes.get(path, set())
        expected = evidence - {None}
        all_identified = bool(expected) and None not in evidence
        if len(expected) > 1:
            problem(path, "messages disagree about the content at this path")
            return None
        marks = ",".join("?" for root in self.roots)
        params = (*self.roots, path.removeprefix("Media/"))
        if (
            not all_identified
            and self.inventory.execute(
                f"SELECT 1 FROM media_conflicts WHERE root IN ({marks}) AND rel_path=? LIMIT 1",
                params,
            ).fetchone()
        ):
            problem(
                path,
                "recorded conflict history requires matching content evidence for each message",
            )
            return None
        rows = self.inventory.execute(
            f"SELECT * FROM media_files WHERE root IN ({marks}) AND rel_path=? ORDER BY root",
            params,
        ).fetchall()
        if not rows:
            return None
        try:
            matches = [self._candidate(row, path, expected, len(rows) > 1) for row in rows]
        except (ValueError, OSError) as exc:
            self.unusable_mappings += 1
            problem(path, str(exc))
            return None
        valid = [row for row in matches if row is not None]
        if (
            not valid
            or (not all_identified and len(valid) != len(rows))
            or (len(valid) > 1 and len({r[3] for r in valid}) != 1)
        ):
            problem(path, "the scoped inventory has invalid, ambiguous or mismatched content")
            return None
        # Every validated candidate with the same digest and original path matches
        # the attachment, including another copy in a second selected Android root.
        if len(valid) > 1:
            self.equivalent_sources[valid[0][0]] = tuple(row[0] for row in valid[1:])
        return valid[0]

    def confirm_source(self, local):
        self.referenced_local_paths.add(local)
        self.referenced_local_paths.update(self.equivalent_sources.get(local, ()))

    def check_destination(self, destination):
        rel = os.path.relpath(destination, self.target).replace(os.sep, "/")
        if rel.split("/", 1)[0] not in ("Groups", "Contacts"):
            raise ValueError("Attachment destination escapes its account folder")
        _safe_child(self.target, rel)
        return rel

    def check_variants(self, destination):
        self.check_destination(destination)
        # Validate collision variants before the upstream helper compares them.
        stem, ext = os.path.splitext(destination)
        variant, counter = destination, 0
        while os.path.lexists(variant):
            self.check_destination(variant)
            counter += 1
            variant = f"{stem}_{counter}{ext}"

    def _publish(self, destination, writer, timestamp):
        self.check_destination(destination)

        def prepare(staged):
            writer(staged)
            if timestamp is not None:
                try:
                    main.set_file_times(str(staged), timestamp)
                except OSError as exc:
                    self.logger.debug("Could not set timestamps on %s: %s", destination, exc)

        self.publication.publish(destination, prepare)

    def write_card(self, destination, payload, timestamp):
        self._publish(destination, lambda staging: staging.write_bytes(payload), timestamp)
        self.copied_bytes += len(payload)

    def _archived_digest(self, row):
        """Upgrade an older attachment's recorded MD5 with a checked SHA-256."""
        if row[6]:
            return row[6]
        path = _safe_child(self.target, row[3])
        self.check_destination(path)
        if not path.is_file() or path.stat().st_size != row[1]:
            raise ValueError(
                "Established attachment bytes are unavailable for variant identification"
            )
        md5 = hashlib.md5()
        sha = hashlib.sha256()
        with path.open("rb") as archived:
            for chunk in iter(lambda: archived.read(1024 * 1024), b""):
                md5.update(chunk)
                sha.update(chunk)
        if md5.digest() != row[5]:
            raise ValueError("Previously archived attachment has changed")
        digest = sha.hexdigest()
        self.index.execute(
            "UPDATE offline_attachment_paths SET sha256=? WHERE archive_path=? AND md5=? AND sha256 IS NULL",
            (digest, row[3], row[5]),
        )
        return digest

    def _old(self, item):
        select = "SELECT local_path,size,source_mtime,archive_path,archive_mtime,md5,sha256 FROM offline_attachment_paths"
        old = self.index.execute(select + " WHERE identity=?", (item.identity,)).fetchone()
        if old or not item.native or item.kind == "vcard":
            return old
        rows = self.index.execute(
            select + " WHERE message_key=? AND original_path=?",
            (item.message_key, item.original),
        ).fetchall()
        # Multiple generations of evidence can refer to the same established file.
        paths = {row[3]: row for row in rows}
        if item.unique_path and len(paths) <= 1:
            return next(iter(paths.values()), None)
        if item.digest is not None:
            matches = [row for row in paths.values() if self._archived_digest(row) == item.digest]
            if len(matches) <= 1:
                return matches[0] if matches else None
        if paths:
            raise ValueError("Attachment evidence does not distinguish established variants")
        return None

    def card_destination(self, item, destination, md5):
        old = self._old(item)
        if not old:
            return destination, False
        self.check_destination(self.target / old[3])
        if old[5] != md5:
            raise ValueError("Embedded vCard differs from its previously archived contents")
        path = _safe_child(self.target, old[3])
        if path.exists():
            st = path.stat()
            if not path.is_file() or (
                (st.st_size, st.st_mtime_ns) != (old[1], old[4]) and file_md5(path) != md5
            ):
                raise ValueError("Previously archived vCard has changed")
            self.remember_card(item, path, md5)
            return str(path), True
        return str(path), False

    def remember_card(self, item, destination, md5):
        rel = self.check_destination(destination)
        st = os.stat(destination)
        offline_attachments.remember(
            self.index, item, rel, "", st.st_size, 0, st.st_mtime_ns, md5, None
        )

    def _remember_mac(self, item, archived):
        if item in self.mac_files:
            self.applied_mac[item.identity] = {
                "sha256": self.mac_files[item].sha256,
                "archive_path": archived,
            }

    def copy_attachment(self, source, destination, item, timestamp, cursor, logger):
        original = item.original
        proposed = self.check_destination(destination)
        old = self._old(item)
        expected = None
        if self.prepared.replay_mac_attachments and item in self.mac_files:
            expected = self.prepared.replay_mac_attachments[item.identity]["archive_path"]
            if not old:
                stem, extension = os.path.splitext(proposed)
                variant = re.fullmatch(
                    re.escape(stem) + r"_[1-9][0-9]*" + re.escape(extension), expected
                )
                if expected != proposed and not variant:
                    raise ValueError(
                        "Recorded Mac destination differs from its assigned chat and attachment name"
                    )
            destination = str(_safe_child(self.target, expected))
        requested = proposed
        mac_source = self.mac_sources.get(item)
        local, size, mtime, sha = mac_source or self.chosen[self._source_key(item)]
        # Upstream files are keyed by original path. A pathless attachment needs its own
        # index key; its exact native slot in offline_current_attachments retains the empty path.
        index_original = (
            original or "mac-attachment:" + hashlib.sha256(item.identity.encode()).hexdigest()
        )
        if old:
            if expected is not None and old[3] != expected:
                raise ValueError(
                    "Recorded Mac destination conflicts with the existing attachment path"
                )
            same_source = (local, size, mtime) == old[:3] and not (sha and old[6] and sha != old[6])
            if not same_source and file_md5(source) != old[5]:
                reason = "the source differs from the previously archived attachment"
                self._problem(original, reason)
                self.record_gap(item, "conflict", reason)
                return main.CopyResult(0, 0, 0, 0)
            if mac_source is None:
                self.confirm_source(local)
            prior = _safe_child(self.target, old[3])
            self.check_destination(prior)
            if prior.exists():
                st = prior.stat()
                if not prior.is_file() or (
                    (st.st_size != old[1] or st.st_mtime_ns != old[4]) and file_md5(prior) != old[5]
                ):
                    reason = "previously archived attachment has changed"
                    self._problem(original, reason)
                    self.record_gap(item, "conflict", reason)
                    return main.CopyResult(0, 0, 1, 0)
                offline_attachments.remember(
                    self.index, item, old[3], local, size, mtime, st.st_mtime_ns, old[5], sha
                )
                if item.kind == "deleted":
                    self.deleted_paths[item.media_id] = old[3]
                elif item.kind == "retained":
                    self.retained_links.append((self.retained_slots[item], old[3]))
                self.gaps.pop(item, None)
                self._remember_mac(item, old[3])
                self.resolved_mac += int(mac_source is not None)
                return main.CopyResult(0, 1, 0, 0, str(prior))
            destination = str(prior)

        def copy_file(src, dest):
            def write(staging):
                shutil.copy(src, staging)
                if os.path.getsize(staging) != size or os.stat(src).st_mtime_ns != mtime:
                    raise OSError("Captured attachment changed during the copy")
                if mac_source:
                    with open(staging, "rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                            raise OSError("Copied Mac media differs from its confirmed SHA-256")

            try:
                self._publish(dest, write, timestamp)
            except OSError as exc:
                self.copy_error(item, exc)
                raise

        if expected is not None and Path(destination).exists():
            with open(destination, "rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != self.mac_files[item].sha256:
                    raise ValueError("Recorded Mac destination contains a different file")
        if mac_source is None:
            self.confirm_source(local)
        self.check_variants(destination)
        res = main._copy_or_skip(
            source,
            destination,
            os.path.dirname(destination),
            index_original,
            timestamp,
            str(self.target),
            False,
            logger,
            cursor,
            False,
            {},
            publish_copy=copy_file,
        )
        if res.path:
            actual = self.check_destination(res.path)
            if expected is not None and actual != expected:
                raise ValueError("Recorded Mac attachment path could not be reproduced")
            self._remember_mac(item, actual)
            st = os.stat(res.path)
            if mac_source:
                if not res[0]:
                    with open(res.path, "rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                            raise ValueError("Existing file differs from the confirmed Mac media")
                self.resolved_mac += 1
            else:
                self._remember(cursor, original, requested, actual, local, size, mtime, st, sha)
            self.gaps.pop(item, None)
            md5 = cursor.execute(
                "SELECT md5 FROM files WHERE original_path=?", (index_original,)
            ).fetchone()[0]
            offline_attachments.remember(
                self.index, item, actual, local, size, mtime, st.st_mtime_ns, md5, sha
            )
            if item.kind == "deleted":
                self.deleted_paths[item.media_id] = actual
            elif item.kind == "retained":
                self.retained_links.append((self.retained_slots[item], actual))
            self.copied_bytes += size * res[0]
        elif item not in self.gaps:
            self.record_gap(item, "copy_error", "Could not copy the matched attachment")
        return res

    def _remember(self, cursor, original, requested, actual, local, size, mtime, stat, sha):
        cursor.execute(
            "INSERT OR REPLACE INTO offline_media_sources VALUES (?,?,?,?,?,?,?,?)",
            (original, requested, actual, local, size, mtime, stat.st_mtime_ns, sha),
        )

    def check_unresolved_mappings(self):
        from wab_archiver.offline_reports import remember_references

        # The Android copy query handles its supported paths and prefers the HD
        # replacement over its parent. Other native references still inform the reports.
        for item in self.items.values():
            if item.report_only not in ("hd_parent", "outside_filter") or item in self.mac_files:
                continue
            if item.identity in self.replay_conflicts:
                self.record_gap(item, "conflict", self.replay_conflicts[item.identity])
                continue
            key = self._source_key(item)
            match = self._match(item)
            if match:
                self.confirm_source(match[0])
            if item.report_only == "hd_parent":
                continue
            if conflict := self.resolution_problems.get(key):
                self.record_gap(item, "conflict", conflict)
            elif match:
                self.record_gap(
                    item, "not_archived", "The Android importer does not copy this media path"
                )
            else:
                self.record_gap(
                    item, "missing", "No matching source for this native attachment path"
                )
        remember_references(self.index, self.referenced_local_paths, self.inventory)
        reported = {row["file_path"] for row in self.conflict_rows}
        for item in self.unresolved:
            if self._old(item):
                if self.gaps[item]["outcome"] != "conflict":
                    self.unusable_mappings += 1
                    self.record_gap(
                        item,
                        "conflict",
                        "previously archived attachment has no confirmed source in this selection",
                    )
                if item.original not in reported:
                    self._problem(
                        item.original,
                        "previously archived attachment has no confirmed source in this selection",
                    )
                    reported.add(item.original)


class MediaProcessingError(RuntimeError):
    """A failed account update with the reports collected before rollback."""

    def __init__(self, cause, summary):
        super().__init__(str(cause) or type(cause).__name__)
        self.summary = summary


def import_prepared(
    prepared: PreparedBase,
    device_dir: Path,
    target: Path,
    logger,
    *,
    report_dir=None,
    reuse_published_database=False,
) -> dict:
    """Publish the prepared selection and its staged history under the account checkpoint."""
    if reuse_published_database:
        if not _safe_child(target, "Whatsapp Databases/msgstore.db").is_file():
            raise ValueError("The previously published working database is missing")
    else:
        check_account_match(prepared, target, logger)
    path = _safe_child(device_dir, INVENTORY_NAME)
    inventory = (
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))
        if path.exists()
        else nullcontext(None)
    )
    with inventory as conn, MediaPublication(target) as publication:
        directory = Path(report_dir or getattr(logger, "report_dir", target))
        args = argparse.Namespace(
            output=str(target),
            msgstore=str(prepared.database),
            ios_backup=None,
            wa_roots=[],
            preserve_deleted=not reuse_published_database,
            dry_run=False,
            since=None,
            limit=None,
            timezone=None,
            log=str(directory / "run.log"),
        )
        selection = prepared.selection or {
            "base": asdict(prepared.base),
            "account": prepared.account,
            "media_roots": list(prepared.media_roots),
        }
        media = None
        failure = None
        try:
            media = _InventoryMedia(conn, prepared, device_dir, target, logger, publication)
            summary = main.run_forward_mode(args, logger, offline_media=media, report_dir=directory)
            if not summary["errors"]:
                summary["preserved_messages"] += media.publish_deletions(reuse_published_database)
        except (Exception, SystemExit, KeyboardInterrupt) as exc:
            failure = exc
            summary = {"errors": 1, "reports": [], "problem": str(exc) or type(exc).__name__}

        rows = media.report_rows() if media is not None else []
        if media is not None and media.applied_mac:
            summary["mac_attachment_paths"] = media.applied_mac
        if media is not None and media.resolved_mac:
            summary["mac_attachments"] = media.resolved_mac
        if media is not None and media.orphan_media_rows:
            summary["orphan_media_rows"] = media.orphan_media_rows
            logger.warning(
                "%d native media row(s) have no surviving message in the working database",
                media.orphan_media_rows,
            )
        reports = offline_reports.write_media_reports(
            directory,
            device_dir,
            target,
            prepared.account,
            selection,
            rows,
            media.referenced_local_paths if media is not None else (),
            processing_complete=failure is None,
        )
        if failure is not None:
            summary.update(reports)
            raise MediaProcessingError(failure, summary) from failure
        reports["reports"] = list(dict.fromkeys([*reports["reports"], *summary["reports"]]))
        summary.update(reports)
        logger.info("Attachment reports: %s", ", ".join(summary["reports"]))
        if prepared.increments:
            with closing(
                sqlite3.connect(prepared.database.resolve().as_uri() + "?mode=ro", uri=True)
            ) as merged:
                count = increment_addons.unlinked_count(merged)
            summary["unlinked_addon_receipts"] = count
            if count:
                logger.warning(
                    "Retained %d device receipt(s) separately because their exact add-on could not be identified.",
                    count,
                )
        return summary
