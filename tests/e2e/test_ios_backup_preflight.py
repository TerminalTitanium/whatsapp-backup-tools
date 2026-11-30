"""Local synthetic iPhone backup checks and separate archive/Viewer flows."""

import hashlib
import plistlib
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.conftest import make_ios_db
from wab_archiver.main import main
from wab_viewer.main import create_app

STANDARD = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"
BUSINESS = "AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared"


def _add_file(root: Path, domain: str, relative: str, content: bytes) -> Path:
    file_id = hashlib.sha1(f"{domain}-{relative}".encode()).hexdigest()
    path = root / file_id[:2] / file_id
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content)
    with closing(sqlite3.connect(root / "Manifest.db")) as conn:
        conn.execute("INSERT INTO Files VALUES (?, ?, ?, 1, NULL)", (file_id, domain, relative))
        conn.commit()
    return path


def _create_backup(root: Path, *, encrypted: bool = False) -> None:
    root.mkdir()
    (root / "Manifest.plist").write_bytes(plistlib.dumps({"IsEncrypted": encrypted}))
    with closing(sqlite3.connect(root / "Manifest.db")) as conn:
        conn.execute(
            "CREATE TABLE Files(fileID TEXT, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)"
        )
        conn.commit()


def _chat_db(number: str, text: str, count: int) -> bytes:
    with closing(make_ios_db(":memory:")) as conn:
        conn.execute(
            "INSERT INTO ZWACHATSESSION(Z_PK,ZCONTACTJID,ZLASTMESSAGEDATE) VALUES (1,?,800000000)",
            (f"{number}@s.whatsapp.net",),
        )
        for index in range(1, count + 1):
            conn.execute(
                "INSERT INTO ZWAMESSAGE(Z_PK,ZCHATSESSION,ZMESSAGEDATE,ZTEXT,ZSTANZAID,ZFROMJID) VALUES (?,1,800000000,?,?,?)",
                (index, text, f"synthetic-{index}", f"{number}@s.whatsapp.net"),
            )
        conn.commit()
        return conn.serialize()


def _snapshot(root: Path):
    return {
        file.relative_to(root): (file.read_bytes(), file.stat().st_mtime_ns)
        for file in root.rglob("*")
        if file.is_file()
    }


def _preflight(root, *options):
    with (
        patch(
            "sys.argv", ["wab-archiver", "check-ios-backup", "--ios-backup", str(root), *options]
        ),
        pytest.raises(SystemExit) as result,
    ):
        main()
    return result.value.code


def test_app_selection_and_archive_to_viewer(tmp_path, monkeypatch, capsys):
    root = tmp_path / "private-device-folder"
    _create_backup(root)
    _add_file(root, STANDARD, "ChatStorage.sqlite", _chat_db("15550001001", "Synthetic home", 1))
    _add_file(root, BUSINESS, "ChatStorage.sqlite", _chat_db("15550001002", "Synthetic work", 2))
    before = _snapshot(root)
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text("not valid config syntax")
    for flag, count, text in (([], 1, "Synthetic home"), (["--business"], 2, "Synthetic work")):
        assert _preflight(root, *flag) == 0
        output = capsys.readouterr().out
        assert f"Messages: {count}" in output
        assert "Chat sessions: 1" in output
        assert "ContactsV2.sqlite: not found or unavailable" in output
        assert text not in output and "1555000" not in output and root.name not in output
        assert _snapshot(root) == before
        expected = ["config.toml", root.name] + (["archive-1"] if count == 2 else [])
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(expected)
        config.unlink()
        # The existing standalone archive is built separately for each app.
        target = tmp_path / f"archive-{count}"
        with patch(
            "sys.argv",
            ["wab-archiver", "archive", "--ios-backup", str(root), "--output", str(target), *flag],
        ):
            main()
        with create_app(target).test_client() as client:
            response = client.get("/api/chats")
            assert response.status_code == 200
            (chat,) = response.get_json()
            response = client.get(
                "/api/messages", query_string={"chat_id": chat["id"], "chat_type": "contact"}
            )
            assert response.status_code == 200
            messages = response.get_json()
            assert len(messages) == count
            assert all(text in str(msg) for msg in messages)
        assert _snapshot(root) == before
        config.write_text("not valid config syntax")


@pytest.mark.parametrize(
    "case",
    [
        "missing-directory",
        "encrypted",
        "missing-manifest",
        "truncated-xml",
        "unfinished-status",
        "manifest-journal",
        "chat-journal",
        "wrong-domain",
        "missing-db",
        "invalid-db",
        "invalid-schema",
        "shared-app-id",
        "duplicate-db",
        "pending-wal",
        "traversal-id",
        "symlink-db",
    ],
)
def test_preflight_fails_without_modifying_source_or_reporting_paths(tmp_path, capsys, case):
    root = tmp_path / "private-device-folder"
    if case != "missing-directory":
        _create_backup(root, encrypted=case == "encrypted")
        if case == "truncated-xml":
            (root / "Manifest.plist").write_bytes(b'<?xml version="1.0"?><plist><dict>')
        elif case == "unfinished-status":
            (root / "Status.plist").write_bytes(plistlib.dumps({"SnapshotState": "running"}))
        elif case == "manifest-journal":
            (root / "Manifest.db-journal").write_bytes(b"pending")
        elif case == "missing-manifest":
            (root / "Manifest.db").unlink()
        elif case not in ("encrypted",):
            domain = BUSINESS if case == "wrong-domain" else STANDARD
            chat_db = _add_file(
                root, domain, "ChatStorage.sqlite", _chat_db("15550001001", "Private text", 1)
            )
            if case == "missing-db":
                chat_db.unlink()
            elif case == "invalid-db":
                chat_db.write_bytes(b"not a SQLite database")
            elif case == "invalid-schema":
                with closing(sqlite3.connect(chat_db)) as conn:
                    conn.execute("DROP TABLE ZWAMESSAGE")
                    conn.commit()
            elif case == "shared-app-id":
                with closing(sqlite3.connect(root / "Manifest.db")) as conn:
                    conn.execute(
                        "INSERT INTO Files SELECT fileID, ?, relativePath, flags, file FROM Files",
                        (BUSINESS,),
                    )
                    conn.commit()
            elif case == "symlink-db":
                target = tmp_path / "outside.sqlite"
                chat_db.rename(target)
                chat_db.symlink_to(target)
            elif case == "chat-journal":
                _add_file(root, domain, "ChatStorage.sqlite-journal", b"pending")
            elif case == "pending-wal":
                _add_file(root, domain, "ChatStorage.sqlite-wal", b"pending WAL")
            elif case in ("duplicate-db", "traversal-id"):
                with closing(sqlite3.connect(root / "Manifest.db")) as conn:
                    if case == "duplicate-db":
                        conn.execute("INSERT INTO Files SELECT * FROM Files")
                    else:
                        conn.execute("UPDATE Files SET fileID = '../outside.sqlite'")
                    conn.commit()
    before = _snapshot(root)
    assert _preflight(root) == 1
    output = capsys.readouterr()
    assert "Check failed:" in output.err
    if case == "encrypted":
        assert "Encrypted iPhone backup detected" in output.err
    assert "private-device-folder" not in output.out + output.err
    assert "Private text" not in output.out + output.err
    assert "Messages:" not in output.out
    assert _snapshot(root) == before
