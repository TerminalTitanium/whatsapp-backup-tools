"""Check terminal-only ownership selection with synthetic backup and account metadata."""

import io
import json
import logging
import sqlite3
from contextlib import closing

import pytest
from wab_archiver import offline_account as account


class Terminal(io.StringIO):
    def isatty(self):
        return True


def terminal(monkeypatch, answers):
    output = Terminal()
    monkeypatch.setattr(account.sys, "stdin", Terminal(answers))
    monkeypatch.setattr(account.sys, "stderr", output)
    return output


def database(tmp_path, rows, text_column=True):
    dest = tmp_path / "synthetic.db"
    with closing(sqlite3.connect(dest)) as db:
        columns = "_id INTEGER PRIMARY KEY, timestamp INTEGER" + (
            ", text_data TEXT" if text_column else ""
        )
        db.execute(f"CREATE TABLE message ({columns})")
        db.executemany(
            "INSERT INTO message VALUES (?,?,?)"
            if text_column
            else "INSERT INTO message VALUES (?,?)",
            rows,
        )
        db.commit()
    return dest


def managed(root, phone):
    folder = root / "wab" / phone / ".wab-import"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(
        json.dumps({"format": 1, "account": phone, "device": "test"})
    )


def test_canonical_number():
    assert account.normalize_phone("+1 (202) 555-0100") == "+12025550100"
    assert account.normalize_phone(" +44 20 7946 0958 ") == "+442079460958"
    assert account.normalize_phone("+123456789012345") == "+123456789012345"


@pytest.mark.parametrize(
    "raw",
    [
        "+0123",
        "+1",
        "+1234567890123456",
        "2025550100",
        "00 44 1234",
        "+1１２３",
        "+44 (0)20 1234",
        "+1202\n5550100",
        "group-name",
        None,
    ],
)
def test_invalid_phone_never_infers_a_number(raw):
    with pytest.raises(ValueError, match="international phone number"):
        account.normalize_phone(raw)


def test_recognizing_a_base_and_choosing_an_archive(tmp_path, monkeypatch, caplog):
    dest = database(
        tmp_path,
        [
            (1, 1000, "older"),
            (2, 1700000000000, "LAST\x1b[2J\ncontext\u202e" + "x" * 200),
            (3, -1, "invalid"),
            (4, 9223372036854775807, "invalid"),
        ],
    )
    managed(tmp_path, "+12025550100")
    managed(tmp_path, "+12025550119")
    managed(tmp_path, "legacy_label")
    (tmp_path / "wab/+12025550111").mkdir()
    (tmp_path / "wab/+12025550112").symlink_to(
        tmp_path / "wab/+12025550100", target_is_directory=True
    )
    stdout = io.StringIO()
    monkeypatch.setattr(account.sys, "stdout", stdout)
    output = terminal(monkeypatch, "old-name\n+1 (202) 555-0100\n")
    with caplog.at_level(logging.DEBUG):
        assert account.prompt_phone(dest, tmp_path, "databases/one\x1b[3J.db") == "+12025550100"
    shown = output.getvalue()
    assert "Messages: 4" in shown and "2023-11-14 22:13:20 UTC" in shown
    assert "LAST" in shown and "context" in shown and "…" in shown
    assert "\x1b" not in shown and "\u202e" not in shown and "x" * 121 not in shown
    assert "+12025550100" in shown and "+12025550119" in shown
    assert all(
        x not in shown for x in ("legacy_label", "+12025550111", "+12025550112", "older", "invalid")
    )
    assert stdout.getvalue() == "" and "LAST" not in caplog.text


def test_enter_a_new_number_when_others_exist(tmp_path, monkeypatch):
    dest = database(tmp_path, [(1, 1000)], text_column=False)
    managed(tmp_path, "+12025550100")
    shown = terminal(monkeypatch, "+33 1 23 45 67 89\n")
    assert account.prompt_phone(dest, tmp_path, "base.db") == "+33123456789"
    assert "(no text)" in shown.getvalue()
    assert "+12025550100" in shown.getvalue()


def test_empty_base_prompt_without_archives(tmp_path, monkeypatch):
    dest = database(tmp_path, [])
    shown = terminal(monkeypatch, "+12025550100\n")
    assert account.prompt_phone(dest, tmp_path, "base.db") == "+12025550100"
    assert "Messages: 0" in shown.getvalue()
    assert "Latest message" not in shown.getvalue()
    assert "Existing account" not in shown.getvalue()
    assert not (tmp_path / "wab").exists()


@pytest.mark.parametrize("answer", ["", "\n", "bad value\n"])
def test_cancel_never_binds_an_archive(tmp_path, monkeypatch, answer):
    dest = database(tmp_path, [])
    terminal(monkeypatch, answer)
    with pytest.raises(ValueError, match="cancelled"):
        account.prompt_phone(dest, tmp_path, "base.db")
    assert not (tmp_path / "wab").exists()


@pytest.mark.parametrize("stdin_tty,stderr_tty", [(False, False), (False, True), (True, False)])
def test_redirected_streams_cannot_get_private_preview(
    tmp_path, monkeypatch, stdin_tty, stderr_tty
):
    dest = database(tmp_path, [(1, 1000, "sensitive")])
    stdin = Terminal() if stdin_tty else io.StringIO()
    stderr = Terminal() if stderr_tty else io.StringIO()
    monkeypatch.setattr(account.sys, "stdin", stdin)
    monkeypatch.setattr(account.sys, "stderr", stderr)
    with pytest.raises(ValueError, match="Supply --account"):
        account.prompt_phone(dest, tmp_path, "base.db")
    assert stderr.getvalue() == ""


@pytest.mark.parametrize(
    "input_, expected",
    [("yes\n", True), ("Y\n", True), ("no\n", False), ("\n", False), ("maybe\nn\n", False)],
)
def test_confirm_next_is_explicit(monkeypatch, input_, expected):
    out = terminal(monkeypatch, input_)
    assert account.confirm_next_import("+12025550100") is expected
    assert "+12025550100" in out.getvalue()


def test_confirm_next_eof_cancels(monkeypatch):
    terminal(monkeypatch, "")
    with pytest.raises(ValueError, match="cancelled"):
        account.confirm_next_import("+12025550100")
