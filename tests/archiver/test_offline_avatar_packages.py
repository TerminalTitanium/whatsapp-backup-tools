"""Synthetic native and mapped avatar packages, chronology, identity and byte integrity."""

import csv
import hashlib
import json
import plistlib
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from PIL import Image
from wab_archiver import offline_avatar_packages as avatars

A = "+15550000001"
B = "+15550000002"
JID = "15550000003@s.whatsapp.net"
GROUP = "1234-5678@g.us"
STAMP = datetime(2026, 1, 4, tzinfo=UTC)
REQUEST = 780000000


def _picture(path, color="red", fmt="JPEG"):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), color).save(path, format=fmt)
    return path.read_bytes()


def _native(path, rows=(), owner=A):
    profile = path / "Media/Profile"
    profile.mkdir(parents=True)
    db = path / "ChatStorage.sqlite"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE ZWAPROFILEPICTUREITEM (ZJID TEXT, ZPICTUREID TEXT, ZREQUESTDATE REAL, ZPATH TEXT)"
        )
        conn.executemany(
            "INSERT INTO ZWAPROFILEPICTUREITEM VALUES (?, ?, ?, 'non-matching-native-path')", rows
        )
    if owner:
        prefs = path / "Library/Preferences/group.net.whatsapp.WhatsApp.shared.plist"
        prefs.parent.mkdir(parents=True)
        own = owner[1:] + "@s.whatsapp.net"
        prefs.write_bytes(
            plistlib.dumps({"OwnJabberID": own, "LastOwnJabberID": own}, fmt=plistlib.FMT_BINARY)
        )
    return profile, db


def _capture(root, profile, db, account=A, **kw):
    return avatars.capture_avatars(
        root,
        "mac",
        "phone",
        account,
        profile_dir=profile,
        chat_database=db,
        observed_at=STAMP,
        **kw,
    )


def _load(root, account=A):
    return avatars.load_avatar_packages(root / "sources/phone", account)


def _manifest(package):
    return json.loads((package / "manifest.json").read_text())


def _mapping(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(["jid", "file", "observed_at"])
        writer.writerows(rows)
    return path


def test_path_creation_time_may_differ_from_descriptor_change_time(tmp_path, monkeypatch):
    image = tmp_path / "image.jpg"
    data = _picture(image)
    lstat = type(image).lstat

    def path_stat(path):
        st = lstat(path)
        if path != image:
            return st
        # Emulate CPython 3.12 on Windows: the same file's lstat ctime
        # exposes creation time, unlike the file descriptor's change time.
        return SimpleNamespace(
            st_mode=st.st_mode,
            st_dev=st.st_dev,
            st_ino=st.st_ino,
            st_size=st.st_size,
            st_mtime_ns=st.st_mtime_ns,
            st_ctime_ns=st.st_ctime_ns - 1_000_000_000,
        )

    monkeypatch.setattr(type(image), "lstat", path_stat)
    assert avatars._image(image) == (data, "jpg")


def test_verified_mac_owner_exact_database_mapping_and_relocation(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    profile, db = _native(
        tmp_path / "whatsapp", [(JID, "current", REQUEST), (GROUP, "group", REQUEST)]
    )
    good = _picture(profile / "15550000003-current.thumb", fmt="PNG")
    group = _picture(profile / "1234-5678-group.jpg")
    _picture(profile / "15550000003-orphan.jpg", "blue")
    _picture(profile / "12345678-group.jpg", "blue")
    package = _capture(archive, profile, db)
    assert package.parent == archive / "sources/mac/avatars"
    manifest = _manifest(package)
    assert manifest["owner_basis"] == "native" and manifest["account"] == A
    assert {r["picture_id"] for r in manifest["images"]} == {"current", "group"}
    result = {row.jid: row for row in _load(archive)}
    assert result[JID].path.read_bytes() == good and result[JID].extension == "png"
    assert result[GROUP].path.read_bytes() == group
    assert result[JID].observed_ns == (REQUEST + 978307200) * 10**9
    assert _load(archive, B) == []
    assert _load(archive, "legacy") == []
    assert not avatars.load_avatar_packages(archive / "sources/other", A)
    with pytest.raises(ValueError, match="owner differs"):
        _capture(archive, profile, db, B, confirmed_owner=B)
    shutil.rmtree(profile.parent.parent)
    renamed = archive.rename(tmp_path / "relocated")
    assert {row.jid: row.path.read_bytes() for row in _load(renamed)} == {JID: good, GROUP: group}


def test_missing_owner_requires_explicit_confirmation_and_mismatched_roots_rejected(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    profile, db = _native(tmp_path / "whatsapp", [(JID, "photo", REQUEST)], owner=None)
    _picture(profile / "15550000003-photo.jpg")
    with pytest.raises(ValueError, match="Confirm the owning"):
        _capture(archive, profile, db)
    with pytest.raises(ValueError, match="owner differs"):
        _capture(archive, profile, db, confirmed_owner=B)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    with pytest.raises(ValueError, match="sibling Media/Profile"):
        _capture(archive, unrelated, db, confirmed_owner=A)
    saved = _capture(archive, profile, db, confirmed_owner=A)
    assert _manifest(saved)["owner_basis"] == "operator"
    with pytest.raises(ValueError, match="already attributed"):
        _capture(archive, profile, db, B, confirmed_owner=B)


def test_latest_native_record_never_falls_back_to_stale_or_ambiguous_files(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    profile, db = _native(
        tmp_path / "whatsapp",
        [
            (JID, "old", REQUEST - 100),
            (JID, "gone", REQUEST),
            ("100@lid", "same", REQUEST),
            ("100@s.whatsapp.net", "same", REQUEST),
            ("1234@g.us", "a", REQUEST),
            ("1234@g.us", "b", REQUEST),
            ("1235@g.us", "a", None),
            ("1235@g.us", "b", REQUEST),
            ("1236@g.us", "a", REQUEST),
            ("1236@g.us", None, REQUEST + 1),
            ("1237@g.us", "a", REQUEST),
        ],
    )
    for name in ("15550000003-old", "100-same", "1234-a", "1234-b", "1235-a", "1235-b", "1236-a"):
        _picture(profile / (name + ".jpg"))
    (profile / "1237-a.jpg").write_bytes(b"\xff\xd8\xff fake image")
    package = _capture(archive, profile, db)
    assert _load(archive) == []
    reasons = {row["reason"] for row in _manifest(package)["issues"]}
    assert reasons == {
        "missing_or_invalid_image",
        "ambiguous_cache_file",
        "ambiguous_picture_id",
        "ambiguous_picture_date",
        "missing_picture_id",
    }


def test_mapped_packages_have_explicit_chronology_and_distinct_accounts(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    source = tmp_path / "source"
    source.mkdir()
    first = _picture(source / "opaque", "blue")
    second = _picture(source / "new", "red", fmt="WEBP")
    now = STAMP.isoformat()
    earlier = "2026-01-01T00:00:00+00:00"
    mapping = _mapping(
        source / "mapping.tsv",
        [(JID, "new", now), (GROUP, "missing", now), ("15550000003@c.us", "opaque", earlier)],
    )

    def save(account):
        return avatars.capture_avatars(
            root, "mac", "phone", account, profile_dir=source, mappings=mapping, observed_at=STAMP
        )

    first_pkg, second_pkg = save(A), save(B)
    assert first_pkg != second_pkg
    assert {r.sha256 for r in _load(root, A)} == {
        hashlib.sha256(first).hexdigest(),
        hashlib.sha256(second).hexdigest(),
    }
    assert len(_load(root, B)) == 2
    assert all(r.account == A and r.jid == JID for r in _load(root, A))
    _mapping(mapping, [(JID, "new", now), (JID, "opaque", now)])
    empty = save(A)
    assert not _manifest(empty)["images"] and not list((empty / "images").iterdir())
    assert len(_load(root, A)) == 2
    _mapping(mapping, [(JID, "../outside", now)])
    with pytest.raises(ValueError, match="Unsafe"):
        save(A)


def test_saved_avatar_integrity_and_traversal_validation(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    profile, db = _native(tmp_path / "whatsapp", [(JID, "a", REQUEST)])
    _picture(profile / "15550000003-a.thumb")
    package = _capture(root, profile, db)
    (row,) = _load(root)
    _picture(row.path, "green")
    with pytest.raises(ValueError, match="differs"):
        _load(root)
    manifest = _manifest(package)
    manifest["images"][0]["file"] = "../../outside"
    (package / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Invalid saved"):
        _load(root)


def test_unsupported_jid_claim_blocks_other_native_identity_and_account_tampering(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    profile, db = _native(
        tmp_path / "whatsapp",
        [
            (JID, "a", REQUEST),
            (JID.split("@")[0] + "@newsletter", "a", REQUEST),
            (GROUP, "b", REQUEST),
        ],
    )
    _picture(profile / "15550000003-a.jpg")
    _picture(profile / "1234-5678-b.jpg")
    package = _capture(root, profile, db)
    (row,) = _load(root)
    assert row.jid == GROUP
    manifest = _manifest(package)
    manifest["account"] = B
    manifest["source"]["confirmed_account"] = B
    (package / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="owner evidence"):
        _load(root, B)
    manifest["account"] = A
    manifest["source"]["confirmed_account"] = A
    manifest["images"][0]["jid"] = JID
    (package / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="JID and picture ID evidence"):
        _load(root, A)


def test_native_owner_change_with_direct_evidence_and_portable_ambiguity(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    profile, db = _native(tmp_path / "whatsapp", [(JID, "a", REQUEST)])
    first = _picture(profile / "15550000003-a.jpg")
    _capture(root, profile, db)
    prefs = db.parent / "Library/Preferences/group.net.whatsapp.WhatsApp.shared.plist"
    own = B[1:] + "@s.whatsapp.net"
    prefs.write_bytes(plistlib.dumps({"OwnJabberID": own, "LastOwnJabberID": own}))
    second = _picture(profile / "15550000003-a.jpg", "blue")
    _capture(root, profile, db, B)
    assert _load(root, A)[0].path.read_bytes() == first
    assert _load(root, B)[0].path.read_bytes() == second
    mapping = _mapping(
        profile / "mapping.tsv", [(JID, "15550000003-a.jpg", ""), (JID, "missing.jpg", "")]
    )
    package = avatars.capture_avatars(
        root, "portable", "phone", A, profile_dir=profile, mappings=mapping, observed_at=STAMP
    )
    assert _manifest(package)["images"] == []


def test_missing_current_owner_requires_confirmation_consistent_with_last_owner(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    profile, db = _native(tmp_path / "whatsapp")
    prefs = db.parent / "Library/Preferences/group.net.whatsapp.WhatsApp.shared.plist"
    prefs.write_bytes(plistlib.dumps({"LastOwnJabberID": A[1:] + "@s.whatsapp.net"}))
    with pytest.raises(ValueError, match="Previous native owner"):
        _capture(root, profile, db, B, confirmed_owner=B)
    package = _capture(root, profile, db, A, confirmed_owner=A)
    assert _manifest(package)["owner_basis"] == "operator"


def test_damaged_native_owner_evidence_is_local_to_declared_owner(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    profile, db = _native(tmp_path / "whatsapp")
    package = _capture(root, profile, db)
    record = _manifest(package)
    record["source"]["owner"]["own_jid"] = B[1:] + "@s.whatsapp.net"
    (package / "manifest.json").write_text(json.dumps(record))
    assert _load(root, B) == []
    with pytest.raises(ValueError, match="owner evidence"):
        _load(root, A)
