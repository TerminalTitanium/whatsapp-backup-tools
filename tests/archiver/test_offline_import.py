"""Account ownership, ordering and recovery around the real T05 preparation step."""

import hashlib
import shutil
import sqlite3
from contextlib import closing
from dataclasses import asdict

import pytest
from tests.conftest import make_android_db
from wab_archiver import offline_import as imp
from wab_archiver.adb_extractor import DATABASE_ROOTS

PHONE = "+12025550124"
OTHER_PHONE = "+12025550125"
DEVICE = "phone"
SNAP = "2026-11-30T000000Z"
FIRST = "databases/whatsapp/msgstore.db"
NEXT = "databases/whatsapp/msgstore-2026-11-30.db"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    snap = tmp_path / "sources" / DEVICE / "snapshots" / SNAP
    (snap / "databases" / "whatsapp").mkdir(parents=True)
    rows = []
    for marker, name in enumerate([FIRST, NEXT], 1):
        local = snap / name
        with closing(make_android_db(local)) as db:
            db.execute(f"PRAGMA user_version={marker}")
        rows.append(
            {
                "status": "saved",
                "root": "whatsapp",
                "relative_path": local.name,
                "local_path": name,
                "original_path": dict(DATABASE_ROOTS)["whatsapp"] + "/" + local.name,
                "size": local.stat().st_size,
                "sha256": hashlib.sha256(local.read_bytes()).hexdigest(),
            }
        )
    manifest = {
        "format": 1,
        "kind": "wab-device-capture",
        "snapshot": SNAP,
        "device": {"label": DEVICE},
        "status": "complete",
        "finished_at": "time",
        "databases": rows,
        "roots": [{"id": r, "path": p} for r, p in DATABASE_ROOTS],
    }
    imp._write(snap / "manifest.json", manifest)
    monkeypatch.setattr(imp, "check_account_match", lambda *args: None)
    monkeypatch.setattr(imp, "import_prepared", _forward)
    return tmp_path, snap


def _forward(prepared, device_dir, target, logger, *, report_dir, reuse_published_database=False):
    path = target / imp._WORKING_DB
    path.parent.mkdir(exist_ok=True)
    shutil.copyfile(prepared.database, path)
    for name in (imp._INDEX, imp._DATABASES[2]):
        with closing(sqlite3.connect(target / name)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS counts (n INTEGER)")
            db.execute("INSERT INTO counts VALUES (1)")
            db.commit()
    return {
        "copied": 0,
        "copied_bytes": 0,
        "skipped": 0,
        "errors": 0,
        "conflicts": 0,
        "missing": 1,
        "reports": [],
    }


def _call(root, base=FIRST, **kwargs):
    return imp.run_import(root, DEVICE, SNAP, base, **kwargs)


def _state(root):
    return imp._read(root / "wab" / PHONE / imp._STATE)


def _receipts(root):
    return [
        imp._read(p) for p in (root / "sources" / DEVICE / "logs").glob("import-*/receipt.json")
    ]


def test_list_only_and_explicit_empty_increment_selection(setup, capsys):
    root, snap = setup
    manifest = imp._read(snap / "manifest.json")
    manifest["databases"].append(
        {"root": "whatsapp", "relative_path": "msgstore-increment-2.db.crypt15", "status": "saved"}
    )
    imp._write(snap / "manifest.json", manifest)
    assert _call(root, None) == 0
    assert FIRST in capsys.readouterr().out
    assert not (root / "sources" / DEVICE / "logs").exists()
    assert _call(root, account=PHONE) == 1
    assert "base_confirmations" not in imp._read(snap / "manifest.json")
    assert not (root / "wab").exists()
    assert _call(root, account=PHONE, no_increments=True) == 0
    assert _call(root) == 0
    assert len(_state(root)["history"]) == 1
    assert sorted(r["status"] for r in _receipts(root)) == ["complete", "complete", "incomplete"]
    for receipt in _receipts(root):
        durations = receipt["stage_seconds"]
        assert sum(t or 0 for t in durations.values()) == pytest.approx(
            receipt["elapsed_seconds"], abs=0.002
        )
        if receipt["status"] == "complete":
            assert all(t is not None and t >= 0 for t in durations.values())
        else:
            assert durations["selection"] is not None and durations["publication"] is None


def test_explicit_scope_can_change_but_replaced_base_cannot_rewind(setup, monkeypatch):
    root, snap = setup
    reused = []

    def forward(*args, **kwargs):
        reused.append(kwargs["reuse_published_database"])
        return _forward(*args, **kwargs)

    monkeypatch.setattr(imp, "import_prepared", forward)
    assert _call(root, account=PHONE) == 0
    assert _call(root, media_roots=[]) == 0
    assert _call(root, media_roots=["whatsapp"]) == 0
    assert _call(root, NEXT, account=PHONE) == 1
    assert NEXT not in imp._read(snap / "manifest.json")["base_confirmations"]
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 0
    assert _call(root, FIRST, confirm_next=True) == 1
    with closing(sqlite3.connect(root / "wab" / PHONE / imp._WORKING_DB)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
    assert len(_state(root)["history"]) == 4
    assert reused == [False, True, True, False]


def test_unmanaged_or_incompatible_target_does_not_pin_attribution(setup, monkeypatch):
    root, snap = setup
    (root / "wab" / OTHER_PHONE).mkdir(parents=True)
    assert _call(root, account=OTHER_PHONE) == 1
    assert not list((root / "wab" / OTHER_PHONE).iterdir())
    assert "base_confirmations" not in imp._read(snap / "manifest.json")
    assert _call(root, account=PHONE) == 0

    def incompatible(*args):
        raise ValueError("Conflicting account")

    monkeypatch.setattr(imp, "check_account_match", incompatible)
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 1
    assert NEXT not in imp._read(snap / "manifest.json")["base_confirmations"]
    assert len(_state(root)["history"]) == 1


def test_failed_copy_restores_prior_databases_and_keeps_attachments(setup, monkeypatch):
    root, _ = setup
    assert _call(root, account=PHONE) == 0
    target = root / "wab" / PHONE
    previous = target / "Gallery.jpg"
    previous.write_bytes(b"original")
    marker = previous.stat().st_ino

    def copy_failure(*args, **kw):
        stats = _forward(*args, **kw)
        stats["errors"] = 1
        return stats

    monkeypatch.setattr(imp, "import_prepared", copy_failure)
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 1
    assert previous.read_bytes() == b"original" and previous.stat().st_ino == marker
    with closing(sqlite3.connect(target / imp._WORKING_DB)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
    for name in (imp._INDEX, imp._DATABASES[2]):
        with closing(sqlite3.connect(target / name)) as db:
            assert db.execute("SELECT * FROM counts").fetchall() == [(1,)]
    state = _state(root)
    assert len(state["history"]) == 1 and state["pending"] is None
    (failed,) = (r for r in _receipts(root) if r["base"] == NEXT)
    assert failed["status"] == "incomplete" and failed["summary"]["errors"] == 1
    assert failed["stage_seconds"]["publication"] is not None
    assert not failed["published"]
    monkeypatch.setattr(imp, "import_prepared", _forward)
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 0


class ProcessTerminated(BaseException):
    """Model a process ending without an opportunity to run managed exception recovery."""


@pytest.mark.parametrize("existing", [False, True])
def test_interrupted_work_is_recovered_on_next_invocation(setup, monkeypatch, existing):
    root, _ = setup
    target = root / "wab" / PHONE
    if existing:
        assert _call(root, account=PHONE) == 0

    def terminated(*args, **kwargs):
        _forward(*args, **kwargs)
        (target / imp._WORKING_DB).write_bytes(b"unfinished publication")
        raise ProcessTerminated()

    monkeypatch.setattr(imp, "import_prepared", terminated)
    with pytest.raises(ProcessTerminated):
        _call(root, NEXT, account=PHONE, confirm_next=True)
    assert _state(root)["pending"]["phase"] == "writing"
    monkeypatch.setattr(imp, "import_prepared", _forward)
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 0
    assert _state(root)["pending"] is None and not (target / imp._RECOVERY).exists()
    prior = [r for r in _receipts(root) if r["status"] == "incomplete"]
    assert len(prior) == 1 and prior[0]["published"] is False
    with closing(sqlite3.connect(target / imp._INDEX)) as db:
        assert db.execute("SELECT COUNT(*) FROM counts").fetchone() == (1 + int(existing),)


def test_commit_receipt_recovery_does_not_roll_back_published_data(setup, monkeypatch):
    root, _ = setup
    real_write = imp._write

    def torn_receipt(path, document):
        if path.name == "receipt.json" and document.get("status") == "complete":
            raise ProcessTerminated()
        real_write(path, document)

    monkeypatch.setattr(imp, "_write", torn_receipt)
    with pytest.raises(ProcessTerminated):
        _call(root, account=PHONE)
    assert _state(root)["pending"]["phase"] == "committed"
    monkeypatch.setattr(imp, "_write", real_write)
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 0
    assert [r["status"] for r in _receipts(root)] == ["complete", "complete"]
    assert len(_state(root)["history"]) == 2


def test_recovery_includes_committed_wal_pages(setup, monkeypatch):
    root, _ = setup
    assert _call(root, account=PHONE) == 0
    index = root / "wab" / PHONE / imp._INDEX
    wal = index.with_name(index.name + "-wal")
    with closing(sqlite3.connect(index)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("INSERT INTO counts VALUES (99)")
        db.commit()
        main_pages, wal_pages = index.read_bytes(), wal.read_bytes()
    # Recreate a closed archive with a surviving WAL, as after a Viewer process exit.
    index.write_bytes(main_pages)
    wal.write_bytes(wal_pages)

    def failure(*args, **kw):
        result = _forward(*args, **kw)
        result["errors"] = 1
        return result

    monkeypatch.setattr(imp, "import_prepared", failure)
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 1
    with closing(sqlite3.connect(index)) as db:
        assert db.execute("SELECT n FROM counts ORDER BY n").fetchall() == [(1,), (99,)]
    assert _state(root)["pending"] is None


def test_replay_with_ordered_receipts_and_without_original_working_archive(setup, monkeypatch):
    from wab_archiver.offline_replay import run_replay

    root, snap = setup
    seen = []

    def forward(prepared, *args, **kwargs):
        result = _forward(prepared, *args, **kwargs)
        result["missing"] = 0
        seen.append(prepared.base.local_path)
        return result

    monkeypatch.setattr(imp, "import_prepared", forward)
    assert _call(root, account=PHONE) == 0
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 0
    assert _call(root, NEXT) == 0
    original = root / "wab" / PHONE
    original_state = (original / imp._STATE).read_bytes()
    original_db = (original / imp._WORKING_DB).read_bytes()
    original_manifest = (snap / "manifest.json").read_bytes()
    history = _state(root)["history"]
    runs = [step["receipt"] for step in history]
    assert len(runs) == 2
    for bad in (list(reversed(runs)), [runs[1]], [runs[0], runs[0]]):
        assert run_replay(root, DEVICE, PHONE, root / "bad", receipts=bad) == 1
        assert not (root / "bad").exists()
    assert run_replay(root, DEVICE, "Another", root / "bad", receipts=runs) == 1
    assert run_replay(root, DEVICE, PHONE, original) == 1
    assert run_replay(root, DEVICE, PHONE, original / "nested") == 1
    assert run_replay(root, DEVICE, PHONE, snap / "nested") == 1
    seen.clear()
    assert run_replay(root, DEVICE, PHONE, root / "rebuilt") == 0
    assert seen == [FIRST, NEXT]
    assert (original / imp._STATE).read_bytes() == original_state
    assert (original / imp._WORKING_DB).read_bytes() == original_db
    original.rename(root / "detached")
    legacy_path = root / "sources" / DEVICE / "logs" / runs[0] / "receipt.json"
    legacy = imp._read(legacy_path)
    del legacy["previous_receipt"]  # public T06 receipts predate explicit predecessor links
    imp._write(legacy_path, legacy)
    seen.clear()
    assert run_replay(root, DEVICE, PHONE, original, receipts=runs) == 0
    assert seen == [FIRST, NEXT]
    assert (original / imp._WORKING_DB).read_bytes() == original_db
    assert _state(root)["history"] == history
    assert (snap / "manifest.json").read_bytes() == original_manifest


def test_replay_rejects_incomplete_changed_or_lost_inputs(setup, monkeypatch):
    from wab_archiver.offline_replay import run_replay

    root, snap = setup

    def initial(*args, **kwargs):
        return {**_forward(*args, **kwargs), "missing": 0}

    monkeypatch.setattr(imp, "import_prepared", initial)
    assert _call(root, account=PHONE) == 0
    output = root / "new-target"
    output.mkdir()
    state = _state(root)
    run = state["history"][0]["receipt"]
    receipt = root / "sources" / DEVICE / "logs" / run / "receipt.json"
    success = imp._read(receipt)
    imp._write(receipt, {**success, "status": "incomplete"})
    assert run_replay(root, DEVICE, PHONE, output) == 1
    imp._write(receipt, success)

    def missing(*args, report_dir, **kwargs):
        result = _forward(*args, report_dir=report_dir, **kwargs)
        (report_dir / "missing_media_report.csv").write_text(
            "message_id,file_path\n1,Media/photo.jpg\n"
        )
        return result

    monkeypatch.setattr(imp, "import_prepared", missing)
    assert run_replay(root, DEVICE, PHONE, output) == 1
    assert not list(output.iterdir())
    (snap / FIRST).write_bytes(b"changed source")
    assert run_replay(root, DEVICE, PHONE, output) == 1
    assert not list(output.iterdir())
    assert _state(root) == state


def test_increment_progression_requires_identical_applied_prefix():
    first = {"local_path": "inc1", "sha256": "a"}
    second = {"local_path": "inc2", "sha256": "b"}
    base = {"local_path": "base", "sha256": "db"}
    record = {
        "base": base,
        "selected_increments": [first, second],
        "applied_order": ["inc1", "inc2"],
        "media_roots": ["whatsapp"],
    }
    state = {"history": [{**record, "selected_increments": [first], "applied_order": ["inc1"]}]}
    # Selecting both inputs in a different CLI order preserves the applied sequence.
    imp._guard_order(
        state, {**record, "selected_increments": [second, first]}, False, explicit_scope=False
    )
    for bad in (
        {**record, "selected_increments": [], "applied_order": []},
        {**record, "selected_increments": [{**first, "sha256": "changed"}, second]},
        {
            **record,
            "base": {**base, "local_path": "another-copy"},
            "selected_increments": [],
            "applied_order": [],
        },
    ):
        with pytest.raises(ValueError, match="increment"):
            imp._guard_order(state, bad, True, explicit_scope=False)


def test_incomplete_publication_must_be_repaired_before_advancing(setup, monkeypatch):
    from wab_archiver.offline_replay import run_replay

    root, snap = setup

    def partial(*args, **kwargs):
        return {**_forward(*args, **kwargs), "conflicts": 1, "missing": 0}

    monkeypatch.setattr(imp, "import_prepared", partial)
    assert _call(root, account=PHONE) == 1
    initial_run = _state(root)["history"][0]["receipt"]
    first = next(r for r in _receipts(root) if r["run"] == initial_run)
    assert first["published"] and first["status"] == "incomplete"
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 1
    assert NEXT not in imp._read(snap / "manifest.json")["base_confirmations"]

    def success(*args, **kwargs):
        return {**_forward(*args, **kwargs), "missing": 0}

    monkeypatch.setattr(imp, "import_prepared", success)
    assert _call(root, media_roots=[]) == 0
    assert _call(root, NEXT, account=PHONE, confirm_next=True) == 0
    history = _state(root)["history"]
    assert len(history) == 2 and initial_run not in [entry["receipt"] for entry in history]
    assert run_replay(root, DEVICE, PHONE, root / "rebuilt") == 0


def test_preview_is_authenticated_once_and_reused_for_publication(setup, monkeypatch):
    root, snap = setup
    decrypted = []
    prepare = imp.selection.prepare_database

    def count_decrypt(src, dst, key):
        prepare(src, dst, key)
        decrypted.append(dst)

    def choose(db, collection, base):
        assert collection == root and base == FIRST and decrypted == [db]
        assert "base_confirmations" not in imp._read(snap / "manifest.json")
        assert not (root / "wab").exists()
        return PHONE

    monkeypatch.setattr(imp.selection, "prepare_database", count_decrypt)
    monkeypatch.setattr(imp.offline_account, "ensure_interactive", lambda: None)
    monkeypatch.setattr(imp.offline_account, "prompt_phone", choose)
    assert _call(root) == 0
    assert not decrypted[0].exists()
    assert imp._read(snap / "manifest.json")["base_confirmations"][FIRST]["account"] == PHONE
    assert _call(root) == 0
    assert len(decrypted) == 2


def test_preview_rejects_source_change_before_pinning_account(setup, monkeypatch):
    root, snap = setup

    def choose(db, collection, base):
        with (snap / FIRST).open("ab") as source:
            source.write(b"modified during interactive prompt")
        return PHONE

    monkeypatch.setattr(imp.offline_account, "ensure_interactive", lambda: None)
    monkeypatch.setattr(imp.offline_account, "prompt_phone", choose)
    assert _call(root) == 1
    assert "base_confirmations" not in imp._read(snap / "manifest.json")
    assert not (root / "wab" / PHONE).exists()


def test_preview_rechecks_bytes_when_descriptor_change_time_is_unavailable(setup, monkeypatch):
    root, snap = setup

    def replace_same_size(db, collection, base):
        with (snap / FIRST).open("r+b") as source:
            source.write(b"altered")
        return PHONE

    monkeypatch.setattr(imp.selection, "_REHASH_AFTER_PREVIEW", True)
    # Model an unchanged creation time and a restored last-write timestamp.
    monkeypatch.setattr(imp.selection, "_same_open_file", lambda before, after: True)
    monkeypatch.setattr(imp.offline_account, "ensure_interactive", lambda: None)
    monkeypatch.setattr(imp.offline_account, "prompt_phone", replace_same_size)
    assert _call(root) == 1
    assert "base_confirmations" not in imp._read(snap / "manifest.json")
    assert not (root / "wab" / PHONE).exists()


def test_explicit_account_normalization_and_legacy_confirmed_folder(setup, monkeypatch):
    root, snap = setup
    assert _call(root, account="home") == 1
    assert not (root / "wab").exists()
    assert _call(root, account="+1 202 555-0124") == 0
    assert _call(root, account="+1 202 555-0124") == 0
    assert list((root / "wab").iterdir()) == [root / "wab" / PHONE]
    # Seed a surviving T05/T06 confirmation as recorded before phone-number attribution.
    manifest = imp._read(snap / "manifest.json")
    source = next(b for b in imp.selection.list_bases(root, DEVICE, SNAP) if b.local_path == NEXT)
    manifest["base_confirmations"][NEXT] = {
        "base": asdict(source),
        "basis": "operator",
        "account": "Historical",
        "media_roots": ["whatsapp"],
        "key_ref": None,
        "selected_increments": [],
        "applied_order": [],
    }
    imp._write(snap / "manifest.json", manifest)

    def success(*args, **kwargs):
        return {**_forward(*args, **kwargs), "missing": 0}

    monkeypatch.setattr(imp, "import_prepared", success)
    assert _call(root, NEXT) == 0
    assert _call(root, NEXT, account="Historical") == 0
    assert _call(root, NEXT, account=OTHER_PHONE) == 1
    assert imp._read(snap / "manifest.json")["base_confirmations"][NEXT]["account"] == "Historical"
    from wab_archiver.offline_replay import run_replay

    assert run_replay(root, DEVICE, "Historical", root / "rebuilt-legacy") == 0


def test_interactive_progression_authorizes_only_displayed_predecessor(setup, monkeypatch):
    root, snap = setup
    monkeypatch.setattr(imp.offline_account, "ensure_interactive", lambda: None)
    monkeypatch.setattr(imp.offline_account, "prompt_phone", lambda *a: PHONE)
    assert _call(root, account=PHONE) == 0
    monkeypatch.setattr(imp.offline_account, "confirm_next_import", lambda phone: False)
    assert _call(root, NEXT) == 1
    assert NEXT not in imp._read(snap / "manifest.json")["base_confirmations"]

    def race(phone):
        # An exact repeat published from another terminal during the question advances its receipt.
        assert phone == PHONE and _call(root) == 0
        return True

    monkeypatch.setattr(imp.offline_account, "confirm_next_import", race)
    assert _call(root, NEXT) == 1
    assert NEXT not in imp._read(snap / "manifest.json")["base_confirmations"]
    monkeypatch.setattr(imp.offline_account, "confirm_next_import", lambda phone: True)
    assert _call(root, NEXT) == 0
    assert len(_state(root)["history"]) == 2


def test_changed_capture_while_previewing_is_rejected(setup, monkeypatch):
    root, snap = setup
    manifest = (snap / "manifest.json").read_bytes()
    monkeypatch.setattr(imp.offline_account, "ensure_interactive", lambda: None)

    def change(*args):
        (snap / FIRST).write_bytes(b"changed")
        return PHONE

    monkeypatch.setattr(imp.offline_account, "prompt_phone", change)
    assert _call(root) == 1
    assert (snap / "manifest.json").read_bytes() == manifest
    assert not (root / "wab").exists()
