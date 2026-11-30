"""Saved-file selection and confirmation publication, independent of USB and decryption."""

import hashlib
import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest
from wab_archiver import offline_selection as selection
from wab_archiver.adb_extractor import DATABASE_ROOTS

SYNTHETIC_KEY = b"\x00synthetic key\xff"
PHONE = "+12025550124"
OTHER_PHONE = "+12025550125"
DEVICE = "synthetic-phone"
SNAPSHOT = "2026-11-30T010000Z"
FIRST = "databases/whatsapp/msgstore.db.crypt15"
SECOND = "databases/legacy-whatsapp/msgstore.db.crypt15"


def _manifest(directory):
    return json.loads((directory / "manifest.json").read_bytes())


def _write(directory, manifest):
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _add(directory, root, name, data=b"synthetic backup", *, status="saved", suffix=""):
    local = f"databases/{root}/{name}{suffix}"
    path = directory / local
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    manifest = _manifest(directory)
    manifest["databases"].append(
        {
            "status": status,
            "root": root,
            "relative_path": name,
            "local_path": local,
            "original_path": f"{dict(DATABASE_ROOTS)[root]}/{name}",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    )
    _write(directory, manifest)
    return local


@pytest.fixture
def archive(tmp_path, monkeypatch):
    directory = tmp_path / "sources" / DEVICE / "snapshots" / SNAPSHOT
    directory.mkdir(parents=True)
    _write(
        directory,
        {
            "format": 1,
            "kind": "wab-device-capture",
            "snapshot": SNAPSHOT,
            "device": {"label": DEVICE},
            "status": "incomplete",
            "finished_at": "2026-11-30T01:00:01Z",
            "roots": [{"id": k, "path": v} for k, v in DATABASE_ROOTS],
            "databases": [],
            "incomplete_reasons": ["no contacts"],
        },
    )
    _add(directory, "whatsapp", "msgstore.db.crypt15")
    _add(directory, "legacy-whatsapp", "msgstore.db.crypt15")
    key = tmp_path / "operator-key"
    key.write_bytes(SYNTHETIC_KEY)

    def validate(source, destination, key_file):
        # Capture and keys are never forwarded by original path. Only the selected input
        # and the explicit key are staged: sibling increments cannot enter preparation.
        assert not source.is_relative_to(directory)
        assert not list(source.parent.glob("*increment*"))
        if source.suffix != ".db" and (key_file is None or key_file.read_bytes() != SYNTHETIC_KEY):
            raise ValueError("Invalid test key")
        destination.write_bytes(source.read_bytes())

    monkeypatch.setattr(selection, "prepare_database", validate)
    return tmp_path, directory, key


def _prepare(root, base=FIRST, **kwargs):
    return selection.prepare_base(root, DEVICE, SNAPSHOT, base, **kwargs)


def test_offer_saved_bases_in_incomplete_snapshot_and_validate_exact_renamed_copy(archive):
    root, directory, key = archive
    rotated = _add(directory, "whatsapp", "old/msgstore-2026-11-29.1.db.crypt14")
    collision = _add(directory, "whatsapp", "MSGSTORE.DB.CRYPT15", suffix="~2")
    renamed = _add(directory, "whatsapp", "my copy.db.crypt15")
    skipped = [
        _add(directory, "whatsapp", "msgstore-increment-1.db.crypt15"),
        _add(directory, "whatsapp", "msgstore.db.crypt14", status="unconfirmed"),
        _add(directory, "whatsapp", "msgstore.db.crypt12"),
    ]
    _add(directory, "whatsapp", "wa.db.crypt15")
    before = (directory / "manifest.json").read_bytes()
    assert {b.local_path for b in selection.list_bases(root, DEVICE, SNAPSHOT)} == {
        FIRST,
        SECOND,
        rotated,
        collision,
    }
    for choice in [*skipped, "msgstore.db.crypt15", FIRST.upper()]:
        with pytest.raises(ValueError, match="exact saved full-backup"), _prepare(root, choice):
            pass
    assert (directory / "manifest.json").read_bytes() == before
    for choice in [renamed, collision]:
        with _prepare(root, choice, account=PHONE, key_file=key) as result:
            assert result.base.local_path == choice
            assert result.increments == ()
            assert result.media_roots == ("whatsapp",)
    assert not (root / "wab").exists()


def test_separate_accounts_reuse_exact_confirmation_and_private_keys(archive):
    root, directory, key = archive
    before = _manifest(directory)
    for base, name in [(FIRST, PHONE), (SECOND, OTHER_PHONE)]:
        with _prepare(
            root, base, account=name, key_file=key, media_roots=["whatsapp", "legacy-whatsapp"]
        ) as result:
            assert result.database.read_bytes() == (directory / base).read_bytes()
            result.database.write_bytes(b"work in T06")
            assert (directory / base).read_bytes() == b"synthetic backup"
            assert (directory / result.key_ref).read_bytes() == key.read_bytes()
            if os.name != "nt":
                assert stat.S_IMODE((directory / result.key_ref).stat().st_mode) == 0o600
        assert not result.database.exists()
    after = _manifest(directory)
    records = after.pop("base_confirmations")
    assert after == before
    assert records[FIRST]["key_ref"] != records[SECOND]["key_ref"]
    assert {name for name in records} == {FIRST, SECOND}
    evidence = (directory / "manifest.json").stat()
    key.unlink()
    assert b"synthetic key" not in (directory / "manifest.json").read_bytes()
    with _prepare(root) as result:
        assert result.account == PHONE
        assert result.media_roots == ("whatsapp", "legacy-whatsapp")
    assert (directory / "manifest.json").stat().st_ino == evidence.st_ino
    assert (directory / "manifest.json").stat().st_mtime_ns == evidence.st_mtime_ns


@pytest.mark.parametrize(
    "account", [None, "", "Small", "Large", ".", "..", "a/b", "a\\b", "a\x00b"]
)
def test_requires_explicit_safe_attribution_before_preparing(archive, account):
    root, directory, key = archive
    before = (directory / "manifest.json").read_bytes()
    with (
        pytest.raises(ValueError, match="phone number"),
        _prepare(root, account=account, key_file=key),
    ):
        pass
    assert (directory / "manifest.json").read_bytes() == before
    assert not (directory / "keys").exists()


def test_conflicting_phones_and_new_labels_do_not_change_confirmations(archive):
    root, directory, key = archive
    with _prepare(root, account=PHONE, key_file=key):
        pass
    before = (directory / "manifest.json").read_bytes()
    with pytest.raises(ValueError, match="conflicts"), _prepare(root, account=OTHER_PHONE):
        pass
    for legacy_label in ("HOME", "work"):
        with (
            pytest.raises(ValueError, match="phone number"),
            _prepare(root, SECOND, account=legacy_label, key_file=key),
        ):
            pass
    with pytest.raises(ValueError, match="media root"), _prepare(root, media_roots=["unknown"]):
        pass
    assert (directory / "manifest.json").read_bytes() == before


def test_file_digest_and_prior_identity_are_verified_again(archive):
    root, directory, key = archive
    with _prepare(root, account=PHONE, key_file=key):
        pass
    data = (directory / FIRST).read_bytes()
    (directory / FIRST).write_bytes(b"x" * len(data))
    before = (directory / "manifest.json").read_bytes()
    with pytest.raises(ValueError, match="SHA-256"), _prepare(root):
        pass
    assert (directory / "manifest.json").read_bytes() == before
    manifest = _manifest(directory)
    manifest["databases"][0]["sha256"] = hashlib.sha256(
        (directory / FIRST).read_bytes()
    ).hexdigest()
    _write(directory, manifest)
    with pytest.raises(ValueError, match="Stored confirmation conflicts"), _prepare(root):
        pass


@pytest.mark.parametrize(
    "change", ["device", "snapshot", "in-progress", "root", "alias", "traversal"]
)
def test_refuses_mismatched_manifest_evidence(archive, change):
    root, directory, key = archive
    manifest = _manifest(directory)
    if change == "device":
        manifest["device"]["label"] = "different-phone"
    elif change == "snapshot":
        manifest["snapshot"] += "-2"
    elif change == "in-progress":
        manifest["status"] = "in-progress"
    elif change == "root":
        manifest["databases"][0]["root"] = "legacy-whatsapp"
    elif change == "alias":
        manifest["databases"].append(manifest["databases"][0].copy())
    else:
        manifest["databases"][0]["relative_path"] = "../msgstore.db.crypt15"
    _write(directory, manifest)
    with pytest.raises(ValueError), _prepare(root, account=PHONE, key_file=key):
        pass
    assert _manifest(directory) == manifest


@pytest.mark.parametrize("target", ["manifest.json", FIRST, "keys"])
def test_symlinks_cannot_redirect_archive_reads_or_writes(archive, target):
    root, directory, key = archive
    path = directory / target
    outside = root / "outside"
    if path.exists():
        path.rename(outside)
    else:
        outside.mkdir()
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="Symlink"), _prepare(root, account=PHONE, key_file=key):
        pass
    assert not outside.is_dir() or list(outside.iterdir()) == []


def test_failed_key_validation_and_publication_leave_prior_selection_reusable(archive, monkeypatch):
    root, directory, key = archive
    with _prepare(root, account=PHONE, key_file=key) as prepared:
        stored_key = directory / prepared.key_ref
    manifest = (directory / "manifest.json").read_bytes()
    bad = root / "wrong-key"
    bad.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="Invalid test key"), _prepare(root, key_file=bad):
        pass
    with monkeypatch.context() as m:

        def fail_publish(src, dst):
            raise OSError("injected manifest write failure")

        m.setattr(selection.os, "replace", fail_publish)
        with (
            pytest.raises(OSError, match="injected"),
            _prepare(root, SECOND, account=OTHER_PHONE, key_file=key),
        ):
            pass
    assert (directory / "manifest.json").read_bytes() == manifest
    assert list(directory.glob("keys/*/key.txt")) == [stored_key]
    with _prepare(root) as result:
        assert result.key_ref == stored_key.relative_to(directory).as_posix()


def test_concurrent_confirmations_for_different_accounts_survive(archive):
    root, directory, key = archive

    def run(base, account):
        with _prepare(root, base, account=account, key_file=key) as result:
            assert result.database.is_file()

    with ThreadPoolExecutor(2) as pool:
        outcomes = [
            pool.submit(run, base, name) for base, name in [(FIRST, PHONE), (SECOND, OTHER_PHONE)]
        ]
        for task in outcomes:
            task.result()
    records = _manifest(directory)["base_confirmations"]
    assert {base: rec["account"] for base, rec in records.items()} == {
        FIRST: PHONE,
        SECOND: OTHER_PHONE,
    }
