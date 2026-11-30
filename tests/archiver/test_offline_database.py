"""Offline database preparation uses the project's supported WhatsApp schema."""

import hashlib
import logging
import os
import sqlite3
import zlib
from pathlib import Path

import pytest
from tests.conftest import make_android_db
from wab_archiver.offline_database import prepare_database


@pytest.fixture
def plain(tmp_path):
    path = tmp_path / "source.db"
    make_android_db(path).close()
    return path


def _encrypted(db: bytes, key_path: Path, version: int, *, as_hex=False, compress=True):
    from wa_crypt_tools.lib.db.db14 import Database14
    from wa_crypt_tools.lib.db.db15 import Database15
    from wa_crypt_tools.lib.key.key14 import Key14
    from wa_crypt_tools.lib.key.key15 import Key15
    from wa_crypt_tools.lib.props import Props

    key = Key14() if version == 14 else Key15()
    if as_hex:
        key_path.write_text(key.get_root().hex() + "\n")
    else:
        key.file_dump(key_path)
    database = Database14(key=key) if version == 14 else Database15(key=key)
    return database.encrypt(key, Props(), zlib.compress(db) if compress else db)


@pytest.mark.parametrize(
    "version,as_hex,compress,checksum",
    [(14, False, True, True), (15, False, True, True), (15, True, False, False)],
)
def test_real_format_decryption(tmp_path, plain, version, as_hex, compress, checksum):
    source = tmp_path / f"msgstore.db.crypt{version}"
    key = tmp_path / "key.txt"
    expected = plain.read_bytes()
    encrypted = _encrypted(expected, key, version, as_hex=as_hex, compress=compress)
    source.write_bytes(encrypted if checksum else encrypted[:-16])
    before = source.read_bytes(), key.read_bytes()
    output = tmp_path / "working.db"
    prepare_database(source, output, key)
    assert output.read_bytes() == expected
    assert (source.read_bytes(), key.read_bytes()) == before


@pytest.mark.parametrize("version", [14, 15])
@pytest.mark.parametrize("checksum", [False, True])
def test_damaged_tag_even_with_readable_sqlite_is_rejected(tmp_path, plain, version, checksum):
    source = tmp_path / f"msgstore.db.crypt{version}"
    key = tmp_path / "key.txt"
    encrypted = _encrypted(plain.read_bytes(), key, version, compress=False)
    # Leave all ciphertext intact, change only the tag, and refresh the optional trailer.
    body = encrypted[:-17] + bytes([encrypted[-17] ^ 1])
    source.write_bytes(body + hashlib.md5(body).digest() if checksum else body)
    output = tmp_path / "working.db"
    with pytest.raises(ValueError, match="authenticate"):
        prepare_database(source, output, key)
    assert not output.exists()


def test_wrong_or_missing_key_and_later_retry(tmp_path, plain, caplog, capfd):
    source = tmp_path / "msgstore.db.crypt15"
    key = tmp_path / "key.txt"
    wrong = tmp_path / "wrong.txt"
    wrong.write_text("a1" * 32)
    source.write_bytes(_encrypted(plain.read_bytes(), key, 15, as_hex=True))
    output = tmp_path / "work.db"
    caplog.set_level(logging.DEBUG)
    for candidate in (None, wrong):
        with pytest.raises(ValueError) as failed:
            prepare_database(source, output, candidate)
        assert "a1" * 32 not in str(failed.value)
        assert not output.exists()
    prepare_database(source, output, key)
    assert output.read_bytes() == plain.read_bytes()
    out, err = capfd.readouterr()
    for secret in (key.read_text().strip(), wrong.read_text()):
        assert secret not in caplog.text + out + err


def test_plaintext_is_copied_privately(tmp_path, plain):
    output = tmp_path / "working.db"
    prepare_database(plain, output, None)
    assert output.read_bytes() == plain.read_bytes()
    assert not os.path.samefile(output, plain)
    if os.name == "posix":
        assert output.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        prepare_database(plain, plain, None)


def test_requires_archiver_schema(tmp_path):
    source = tmp_path / "wrong.db"
    db = sqlite3.connect(source)
    db.execute("CREATE TABLE message (_id INTEGER)")
    db.close()
    output = tmp_path / "work.db"
    with pytest.raises(ValueError, match="schema"):
        prepare_database(source, output, None)
    assert not output.exists()


def test_sqlite_integrity_is_checked(tmp_path, plain):
    # The root page of the last required table is damaged. Its schema remains readable.
    data = bytearray(plain.read_bytes())
    page_size = int.from_bytes(data[16:18], "big")
    data[-page_size] = 0
    plain.write_bytes(data)
    output = tmp_path / "work.db"
    with pytest.raises(ValueError, match="integrity"):
        prepare_database(plain, output, None)
    assert not output.exists()


def test_malformed_native_key_rejected_even_when_aes_part_matches(tmp_path, plain, caplog, capfd):
    source = tmp_path / "msgstore.db.crypt14"
    key = tmp_path / "key.txt"
    source.write_bytes(_encrypted(plain.read_bytes(), key, 14))
    # Keep the cipher key intact and corrupt the native key's required zero padding.
    raw = bytearray(key.read_bytes())
    raw[-48:-32] = b"private test key"
    key.write_bytes(raw)
    output = tmp_path / "work.db"
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ValueError) as failed:
        prepare_database(source, output, key)
    assert not output.exists()
    out, err = capfd.readouterr()
    assert b"private test key".hex() not in caplog.text + out + err + str(failed.value)
