"""One Viewer process, independent archive routes and runtime state."""

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image
from tests.conftest import make_android_db, make_archive_db, make_ios_db, seed_android_db
from wab_archiver.avatar_store import apply_avatar_observations
from wab_archiver.offline_avatar_packages import AvatarObservation
from wab_archiver.preservation import PRESERVED_SCHEMA_TABLES
from wab_viewer import archive_collection, main

ACCOUNT_A = "+12025550101"
ACCOUNT_B = "+12025550102"
CHAT = {"chat_id": "123456789", "chat_type": "contact"}
MEDIA = "Contacts/A/shared.png"


def make_account(root, name, color, avatar=True):
    (root / "Whatsapp Databases").mkdir(parents=True)
    (root / ".wab-import").mkdir()
    (root / ".wab-import/state.json").write_text(
        json.dumps({"format": 1, "account": root.name}), encoding="utf-8"
    )
    with (
        closing(make_android_db(root / "Whatsapp Databases/msgstore.db")) as db,
        closing(make_archive_db(root / ".wa_media_archiver.db")) as archive,
    ):
        seed_android_db(db, archive)
        db.execute("UPDATE jid SET raw_string='123456789@s.whatsapp.net'")
        db.execute("UPDATE message SET text_data=?, key_id='same-key'", (name + " message",))
        archive.execute("UPDATE contacts SET display_name=?", (name,))
        db.commit()
        archive.commit()
    path = root / MEDIA
    path.parent.mkdir(parents=True)
    picture = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(picture, format="PNG")
    data = picture.getvalue()
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    if avatar:
        apply_avatar_observations(
            root,
            root.name,
            [
                AvatarObservation(
                    root.name,
                    "123456789@s.whatsapp.net",
                    1,
                    digest,
                    len(data),
                    "png",
                    path,
                    "sources/mac/avatars/synthetic",
                )
            ],
        )
    return data, digest + ".png"


@pytest.fixture
def accounts(tmp_path):
    first = tmp_path / ACCOUNT_A
    second = tmp_path / ACCOUNT_B
    data_a, avatar_a = make_account(first, "Alpha", "red")
    data_b, avatar_b = make_account(second, "Beta", "blue")
    return first, second, data_a, data_b, avatar_a, avatar_b


def mounts(client, prefix=""):
    first = client.get(prefix + "/").headers["Location"]
    doc = client.get(first).get_data(as_text=True)
    urls = re.findall(r'href="([^"]+/archives/[0-9a-f]+/)"', doc)
    if not urls:
        urls = re.findall(r'href="(/archives/[0-9a-f]+/)"', doc)
    assert len(urls) == 2
    return urls


def wait_index(client, mount):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = client.get(mount + "api/chat-index-status", query_string=CHAT).get_json()
        if status["status"] == "done":
            return
        time.sleep(0.02)
    pytest.fail("Archive chat indexing did not finish")


@pytest.mark.parametrize("prefix", ["", "/viewer/wa"])
def test_collection_isolates_accounts_and_keeps_warm_contexts(accounts, monkeypatch, prefix):
    first, second, data_a, data_b, avatar_a, avatar_b = accounts
    created = []
    original = main.create_app

    def capture_created(*args, **kwargs):
        app = original(*args, **kwargs)
        created.append(app)
        return app

    monkeypatch.setattr(archive_collection, "create_app", capture_created)
    app = archive_collection.create_collection_app([first, second], base_path=prefix)
    client_a, client_b = app.test_client(), app.test_client()
    assert not created
    a, b = mounts(client_a, prefix)
    assert a != b and len(created) == 1
    assert not (second / ".wa_viewer.db").exists()
    for client, mount, name, data, avatar, foreign_avatar in (
        (client_a, a, "Alpha", data_a, avatar_a, avatar_b),
        (client_b, b, "Beta", data_b, avatar_b, avatar_a),
    ):
        html = client.get(mount).get_data(as_text=True)
        assert f'window.BASE_PATH = "{mount.rstrip("/")}"' in html
        assert f'src="{mount}static/app.js' in html
        assert client.get(mount + "static/app.js").status_code == 200
        chats = client.get(mount + "api/chats").get_json()
        assert any(name == row["display_name"] for row in chats)
        rows = client.get(mount + "api/messages", query_string=CHAT).get_json()
        assert any(row["text_body"] == name + " message" for row in rows)
        wait_index(client, mount)
        assert client.get(mount + "api/search", query_string={"q": name}).get_json()["results"]
        assert not client.get(
            mount + "api/search", query_string={"q": "Alpha" if name == "Beta" else "Beta"}
        ).get_json()["results"]
        assert client.get(mount + "media/" + MEDIA).data == data
        assert client.get(mount + "api/avatar/" + avatar).data == data
        assert client.get(mount + "api/avatar/" + foreign_avatar).status_code == 404
        assert avatar in str(client.get(mount + "api/avatars").get_json())
    assert len(created) == 2
    assert (
        client_a.post(a + "api/preferences", json={"key": "theme", "value": "light"}).status_code
        == 200
    )
    assert client_b.get(b + "api/preferences").get_json()["theme"] == "dark"
    assert client_a.get(a + "api/preferences").get_json()["theme"] == "light"
    assert f'aria-current="page">{ACCOUNT_A}' in client_a.get(a).get_data(as_text=True)
    assert len(created) == 2
    assert client_b.get(b + "api/index-status").get_json()["indexed"] == 1
    assert client_a.post(a + "api/index/clear").status_code == 200
    assert client_b.get(b + "api/index-status").get_json()["indexed"] == 1
    assert client_a.get(a + "media/../" + second.name + "/" + MEDIA).status_code == 403
    assert client_a.get(prefix + "/api/chats").status_code == 404
    assert client_a.get(prefix + "/archives/unknown/api/chats").status_code == 404
    # The account mount does not depend on launch order.
    reverse = archive_collection.create_collection_app([second, first], base_path=prefix)
    assert reverse.test_client().get(prefix + "/").headers["Location"] == b


def test_concurrent_requests_share_only_their_own_lazy_context(accounts, monkeypatch):
    first, second, *_ = accounts
    created = []
    original = main.create_app

    def capture_created(root, **kwargs):
        created.append(root)
        time.sleep(0.03)
        return original(root, **kwargs)

    monkeypatch.setattr(archive_collection, "create_app", capture_created)
    app = archive_collection.create_collection_app([first, second])
    a = archive_collection.Archive(first.resolve(), "").url
    b = archive_collection.Archive(second.resolve(), "").url

    def get(mount):
        return app.test_client().get(mount + "api/chats").get_json()

    with ThreadPoolExecutor(max_workers=8) as executor:
        rows = list(executor.map(get, [a, b] * 4))
    assert sorted(created) == sorted([first.resolve(), second.resolve()])
    for n, result in enumerate(rows):
        assert ("Beta" if n % 2 else "Alpha") in str(result)


def test_discovery_and_invalid_archive_are_safe(accounts, tmp_path):
    first, second, *_ = accounts
    (tmp_path / "not-an-archive").mkdir()
    (tmp_path / "missing").mkdir()
    (tmp_path / "missing" / ".wa_media_archiver.db").touch()
    assert archive_collection.discover_archives(tmp_path) == [first, second, tmp_path / "missing"]
    app = archive_collection.create_collection_app([tmp_path / "missing", first, second])
    client = app.test_client()
    unavailable = archive_collection.Archive((tmp_path / "missing").resolve(), "").url
    assert client.get(unavailable).status_code == 503
    assert b"Archive unavailable" in client.get(unavailable).data
    assert b"source database is missing" in client.get(unavailable).data
    assert not (tmp_path / "missing" / ".wa_viewer.db").exists()
    assert (
        b"No available archives"
        in archive_collection.create_collection_app([]).test_client().get("/").data
    )
    assert client.get("/").headers["Location"] != unavailable
    with pytest.raises(ValueError, match="must not contain"):
        archive_collection.create_collection_app([tmp_path, first])


def test_cross_archive_symlink_media_is_forbidden(accounts):
    first, second, data_a, data_b, *_ = accounts
    link = first / "Groups"
    try:
        link.symlink_to(second / "Contacts", target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks not supported")
    app = archive_collection.create_collection_app([first, second])
    client = app.test_client()
    a, b = mounts(client)
    assert client.get(a + "media/Groups/A/shared.png").status_code == 403
    assert client.get(a + "media/" + MEDIA).data == data_a
    assert client.get(b + "media/" + MEDIA).data == data_b


def test_cli_collection_and_explicit_roots(monkeypatch, accounts):
    first, second, *_ = accounts
    calls = []

    class FakeApp:
        def run(self, **kwargs):
            calls.append(kwargs)

    def collection(roots, **kwargs):
        calls.append((roots, kwargs))
        return FakeApp()

    monkeypatch.setattr(archive_collection, "create_collection_app", collection)
    monkeypatch.setattr(
        "sys.argv", ["wab-viewer", "--collection", str(first.parent), "--no-browser"]
    )
    main.main()
    assert calls[0][0] == [first, second]
    monkeypatch.setattr(
        "sys.argv", ["wab-viewer", str(second), "--archive", str(first), "--no-browser"]
    )
    main.main()
    assert calls[2][0] == [second, first]
    assert calls[3]["threaded"] is True


def test_own_external_media_remains_supported_and_shared_target_blocked(accounts, tmp_path):
    first, second, data_a, *_ = accounts
    external = tmp_path / "first-external"
    shutil.move(first / "Contacts", external)
    try:
        (first / "Contacts").symlink_to(external, target_is_directory=True)
        (second / "Groups").symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks not supported")
    # Existing single-root behavior remains available, including external containers.
    assert main.create_app(first).test_client().get("/media/" + MEDIA).data == data_a
    a = archive_collection.Archive(first.resolve(), "").url
    b = archive_collection.Archive(second.resolve(), "").url
    client = archive_collection.create_collection_app([first, second]).test_client()
    assert client.get(a + "media/" + MEDIA).status_code == 403
    assert client.get(b + "media/Groups/A/shared.png").status_code == 403
    (second / "Groups").unlink()
    assert client.get(a + "media/" + MEDIA).data == data_a


def test_preserved_thumbnail_paths_cannot_cross_archives(accounts):
    first, second, data_a, *_ = accounts
    with closing(sqlite3.connect(first / "preserved_messages.db")) as conn:
        conn.executescript(PRESERVED_SCHEMA_TABLES)
        for n, path in ((1, str(second / MEDIA)), (2, MEDIA)):
            conn.execute(
                """INSERT INTO preserved_messages
                (chat_id,chat_type,stanza_id,msg_id,timestamp_ms,sender,from_me,media_type,
                archive_path,preserved_at,preservation_reason,source_platform)
                VALUES ('123456789','contact',?,?,1700000000000,'A',0,'image',?,
                'now','missing_from_backup','android')""",
                (f"retained-{n}", 10 + n, path),
            )
        conn.commit()
    client = archive_collection.create_collection_app([first, second]).test_client()
    a, _ = mounts(client)
    assert client.get(a + "api/thumbnail/-1").status_code == 404
    assert client.get(a + "api/thumbnail/-2").data == data_a


def test_shared_mutable_database_is_not_opened(accounts):
    first, second, *_ = accounts
    source_a = first / "Whatsapp Databases/msgstore.db"
    source_b = second / "Whatsapp Databases/msgstore.db"
    source_b.unlink()
    try:
        os.link(source_a, source_b)
    except OSError:
        pytest.skip("Hard links not supported")
    client = archive_collection.create_collection_app([first, second]).test_client()
    assert b"No available archives" in client.get("/").data
    assert b"shared with another" in client.get("/").data
    assert not (first / ".wa_viewer.db").exists()
    assert not (second / ".wa_viewer.db").exists()


def test_android_and_ios_collection_with_legacy_single_root(accounts, tmp_path):
    first, _, *_ = accounts
    ios = tmp_path / "iOS archive"
    ios.mkdir()
    with (
        closing(make_ios_db(ios / "ChatStorage.sqlite")) as db,
        closing(make_archive_db(ios / ".wa_media_archiver.db")),
    ):
        db.execute(
            "INSERT INTO ZWACHATSESSION (Z_PK, ZCONTACTJID, ZPARTNERNAME, ZHIDDEN) VALUES (10,'123456789@s.whatsapp.net','iOS Contact',0)"
        )
        db.execute(
            "INSERT INTO ZWAMESSAGE (Z_PK,ZCHATSESSION,ZISFROMME,ZMESSAGEDATE,ZMESSAGETYPE,ZTEXT,ZSTANZAID) VALUES (1,10,1,700000000,0,'different iOS text','same-key')"
        )
        db.commit()
    a = archive_collection.Archive(first.resolve(), "").url
    b = archive_collection.Archive(ios.resolve(), "").url
    client = archive_collection.create_collection_app([first, ios]).test_client()
    assert b"Alpha message" in client.get(a + "api/messages", query_string=CHAT).data
    assert b"different iOS text" in client.get(b + "api/messages?chat_id=10&chat_type=contact").data
    assert b"different iOS text" not in client.get(a + "api/messages", query_string=CHAT).data
    # A nearby parent auxiliary file used by historical fallback must not be
    # attached by an archive in a collection. The legacy single-root API stays unchanged.
    (tmp_path / "ExtChatDatabase.sqlite").touch()
    isolated = archive_collection.create_collection_app([first, ios]).test_client()
    assert isolated.get(b).status_code == 503
    assert isolated.get(a).status_code == 200
    single = main.create_app(ios).test_client()
    assert b"different iOS text" in single.get("/api/messages?chat_id=10&chat_type=contact").data


@pytest.mark.ui
def test_account_picker_in_real_browser(accounts, monkeypatch, tmp_path):
    """Launch the normal CLI and switch two synthetic managed accounts in Chrome."""
    import subprocess
    import sys
    import urllib.request

    from tests.ui import cdp_driver

    first, second, *_ = accounts
    try:
        cdp_driver.find_browser_executable()
    except FileNotFoundError:
        mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if not mac_chrome.exists():
            pytest.skip("Chrome or Edge is not installed")
        monkeypatch.setattr(cdp_driver, "find_browser_executable", lambda: str(mac_chrome))

    port = cdp_driver.find_free_port()
    url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "wab_viewer",
            "--collection",
            str(first.parent),
            "--port",
            str(port),
            "--base-path",
            "/nested",
            "--no-browser",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    browser = second_tab = None

    def wait_for(session, expression, attempts=60):
        for _ in range(attempts):
            try:
                value = session.evaluate(expression, 2)
                if value:
                    return value
            except (RuntimeError, TimeoutError):
                pass  # The previous document may be replaced during navigation.
            time.sleep(0.1)
        pytest.fail("Browser did not reach expected state: " + expression)

    def current(session, name, account):
        expr = (
            "document.querySelector('#active-archive-label')?.textContent === "
            + json.dumps(account)
            + " && document.querySelector('.chat-name')?.textContent === "
            + json.dumps(name)
        )
        wait_for(session, expr)
        return session.evaluate("window.location.pathname", 5)

    def open_chat(session, content):
        session.evaluate("document.querySelector('.chat-item').click()", 5)
        wait_for(
            session,
            f"document.querySelector('#message-scroll')?.textContent.includes({json.dumps(content)})",
        )

    def select(session, account):
        session.evaluate("document.querySelector('#archive-switcher summary').click()", 5)
        wait_for(session, "document.querySelector('#archive-switcher').open")
        session.evaluate(
            "setTimeout(() => Array.from(document.querySelectorAll('.archive-options a'))"
            f".find(a => a.textContent.includes({json.dumps(account)})).click(), 30)",
            5,
        )

    try:
        for _ in range(50):
            try:
                with urllib.request.urlopen(url + "/nested/", timeout=1) as response:
                    assert response.status == 200
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("Collection CLI did not start")
        cdp_port = cdp_driver.find_free_port()
        browser = cdp_driver.launch_browser_session(
            url + "/nested/", tmp_path / "browser", cdp_port, 50, 0.2
        )
        a = current(browser, "Alpha", ACCOUNT_A)
        open_chat(browser, "Alpha message")
        select(browser, ACCOUNT_B)
        b = current(browser, "Beta", ACCOUNT_B)
        assert a != b
        open_chat(browser, "Beta message")
        assert not browser.evaluate(
            "document.querySelector('#message-scroll').textContent.includes('Alpha message')", 5
        )
        browser.evaluate("setTimeout(() => location.reload(), 30)", 5)
        time.sleep(0.5)
        assert current(browser, "Beta", ACCOUNT_B) == b

        # A second, simultaneous tab in the same browser is independently routable.
        with urllib.request.urlopen(
            urllib.request.Request(f"http://127.0.0.1:{cdp_port}/json/new?{url}{a}", method="PUT"),
            timeout=3,
        ) as response:
            target = json.load(response)
        second_tab = cdp_driver.CDPSession(
            cdp_driver.SimpleWS(
                "127.0.0.1", cdp_port, target["webSocketDebuggerUrl"].split(str(cdp_port))[1]
            ),
            browser.proc,
            browser.user_data_dir,
            cdp_port,
        )
        assert current(second_tab, "Alpha", ACCOUNT_A) == a
        open_chat(second_tab, "Alpha message")
        assert current(browser, "Beta", ACCOUNT_B) == b

        select(browser, ACCOUNT_A)
        assert current(browser, "Alpha", ACCOUNT_A) == a
        open_chat(browser, "Alpha message")
        browser.evaluate("setTimeout(() => history.back(), 30)", 5)
        assert current(browser, "Beta", ACCOUNT_B) == b
        browser.evaluate("setTimeout(() => history.forward(), 30)", 5)
        assert current(browser, "Alpha", ACCOUNT_A) == a
    finally:
        if second_tab is not None:
            second_tab.ws.close()
        if browser is not None:
            browser.close()
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
