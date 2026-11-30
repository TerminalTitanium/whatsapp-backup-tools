"""Synthetic, owner-confirmed local avatars and warm Viewer refresh."""

import hashlib
import io
import json
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image
from tests.conftest import make_android_db, make_archive_db, seed_android_db
from wab_archiver.avatar_store import (
    apply_avatar_observations,
    read_avatar_manifest,
)
from wab_archiver.offline_avatar_packages import AvatarObservation
from wab_viewer.main import create_app

ACCOUNT = "+12025550101"
OTHER = "+12025550102"
PHONE = "123456789@s.whatsapp.net"
LID = "123456789@lid"
MAPPED = "777777777@lid"
GROUP = "700@g.us"


def _owner(root, account=ACCOUNT):
    (root / ".wab-import").mkdir(parents=True)
    (root / ".wab-import/state.json").write_text(
        json.dumps({"format": 1, "account": account}), encoding="utf-8"
    )


def _observation(tmp_path, jid, ns, color, *, account=ACCOUNT):
    image = io.BytesIO()
    Image.new("RGB", (3, 4), color).save(image, format="PNG")
    data = image.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    path = tmp_path / (digest + ".png")
    path.write_bytes(data)
    return AvatarObservation(
        account, jid, ns, digest, len(data), "png", path, "sources/mac/avatars/synthetic"
    )


def _filename(observation):
    return observation.sha256 + "." + observation.extension


def test_store_refresh_replay_and_conflicting_observations(tmp_path):
    root = tmp_path / "archive"
    _owner(root)
    initial = _observation(tmp_path, PHONE, 1, "red")
    repeat = _observation(tmp_path, PHONE, 5, "red")
    stale = _observation(tmp_path, PHONE, 3, "blue")
    green = _observation(tmp_path, PHONE, 6, "green")
    ambiguous = _observation(tmp_path, PHONE, 6, "orange")
    group = _observation(tmp_path, GROUP, 6, "yellow")
    assert apply_avatar_observations(root, ACCOUNT, [initial])["images_copied"] == 1
    assert apply_avatar_observations(root, ACCOUNT, [repeat])["images_copied"] == 0
    assert apply_avatar_observations(root, ACCOUNT, [stale])["stale"] == 1
    assert apply_avatar_observations(root, ACCOUNT, [])["updated"] == 0
    result = apply_avatar_observations(root, ACCOUNT, [green, ambiguous, group, initial, repeat])
    assert result["ambiguous"] == 1
    assert result["updated"] == 1
    manifest = read_avatar_manifest(root, ACCOUNT)
    assert manifest[PHONE]["sha256"] == initial.sha256
    assert manifest[PHONE]["observed_ns"] == repeat.observed_ns
    assert manifest[GROUP]["sha256"] == group.sha256

    fresh = tmp_path / "rebuilt"
    _owner(fresh)
    apply_avatar_observations(fresh, ACCOUNT, [ambiguous, stale, repeat, group, green, initial])
    assert read_avatar_manifest(fresh, ACCOUNT) == manifest
    new = _observation(tmp_path, PHONE, 7, "green")
    assert apply_avatar_observations(root, ACCOUNT, [new])["updated"] == 1
    assert read_avatar_manifest(root, ACCOUNT)[PHONE]["sha256"] == new.sha256
    assert not (root / "Contacts").exists()
    assert not (root / "Groups").exists()


@pytest.mark.parametrize("with_previous", [True, False])
def test_later_contradiction_and_replay_converge(tmp_path, with_previous):
    root = tmp_path / "archive"
    _owner(root)
    first = _observation(tmp_path, PHONE, 1, "red")
    confirmed = _observation(tmp_path, PHONE, 2, "green")
    contradiction = _observation(tmp_path, PHONE, 2, "blue")
    earlier = [first] if with_previous else []
    apply_avatar_observations(root, ACCOUNT, earlier + [confirmed])
    assert read_avatar_manifest(root, ACCOUNT)[PHONE]["sha256"] == confirmed.sha256
    result = apply_avatar_observations(root, ACCOUNT, earlier + [confirmed, contradiction])
    assert result["ambiguous"] == 1
    manifest = read_avatar_manifest(root, ACCOUNT)
    if earlier:
        assert manifest[PHONE]["sha256"] == first.sha256
    else:
        assert PHONE not in manifest
    fresh = tmp_path / "fresh"
    _owner(fresh)
    apply_avatar_observations(fresh, ACCOUNT, earlier + [contradiction, confirmed])
    assert read_avatar_manifest(fresh, ACCOUNT) == manifest
    # Empty package sets do not create avatars for legacy/non-phone archive names.
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    assert apply_avatar_observations(legacy, "legacy", [])["updated"] == 0
    assert not (legacy / "Avatars").exists()


@pytest.mark.parametrize("with_previous", [True, False])
def test_disconnected_collections_keep_conflict_evidence_and_fallback_bytes(
    tmp_path, with_previous
):
    root = tmp_path / "archive"
    _owner(root)
    earlier_root = tmp_path / "earlier-package"
    earlier_root.mkdir()
    first = _observation(earlier_root, PHONE, 1, "red")
    first_collection = tmp_path / "first-collection"
    first_collection.mkdir()
    confirmed = _observation(first_collection, PHONE, 2, "green")
    second_collection = tmp_path / "second-collection"
    second_collection.mkdir()
    contradiction = _observation(second_collection, PHONE, 2, "blue")
    earlier = [first] if with_previous else []
    # Even if a preceding observation is already older when first encountered,
    # its verified bytes must remain available after the collection disconnects.
    apply_avatar_observations(root, ACCOUNT, [confirmed])
    apply_avatar_observations(root, ACCOUNT, earlier)
    first.path.unlink()
    confirmed.path.unlink()
    result = apply_avatar_observations(root, ACCOUNT, [contradiction])
    assert result["ambiguous"] == 1
    current = read_avatar_manifest(root, ACCOUNT)
    if earlier:
        assert current[PHONE]["sha256"] == first.sha256
        assert (root / "Avatars/images" / _filename(first)).is_file()
    else:
        assert PHONE not in current
    # A second refresh from only the conflicting collection cannot silently
    # turn a disputed observation back into a confirmed current avatar.
    repeated = apply_avatar_observations(root, ACCOUNT, [contradiction])
    assert repeated["updated"] == repeated["images_copied"] == 0
    assert repeated["ambiguous"] == 1
    assert read_avatar_manifest(root, ACCOUNT) == current
    latest = _observation(second_collection, PHONE, 3, "yellow")
    assert apply_avatar_observations(root, ACCOUNT, [latest])["updated"] == 1
    assert read_avatar_manifest(root, ACCOUNT)[PHONE]["sha256"] == latest.sha256


def test_cross_account_and_checksum_failure_do_not_publish(tmp_path):
    root = tmp_path / "archive"
    _owner(root)
    observation = _observation(tmp_path, PHONE, 1, "red", account=OTHER)
    with pytest.raises(ValueError, match="another account"):
        apply_avatar_observations(root, ACCOUNT, [observation])
    assert not (root / "Avatars").exists()
    verified = _observation(tmp_path, PHONE, 2, "red")
    apply_avatar_observations(root, ACCOUNT, [verified])
    with pytest.raises(ValueError, match="managed archive"):
        apply_avatar_observations(root, OTHER, [observation])
    latest = _observation(tmp_path, PHONE, 3, "green")
    latest.path.write_bytes(b"bad")
    with pytest.raises(ValueError):
        apply_avatar_observations(root, ACCOUNT, [latest])
    assert read_avatar_manifest(root, ACCOUNT)[PHONE]["sha256"] == verified.sha256


def _fixture(root):
    _owner(root)
    database = root / "msgstore.db"
    index = root / ".wa_media_archiver.db"
    with closing(make_android_db(database)) as db, closing(make_archive_db(index)) as archive:
        seed_android_db(db, archive)
        db.executescript("""
            UPDATE jid SET raw_string='123456789@s.whatsapp.net';
            INSERT INTO jid VALUES (2,'123456789','123456789@lid'),
                (3,'700','700@g.us'),(4,'777777777','777777777@lid'),
                (5,'9999999','9999999@lid');
            INSERT INTO jid_map(lid_row_id,jid_row_id) VALUES (4,1);
            INSERT INTO chat (_id,jid_row_id,subject,hidden,sort_timestamp,display_message_row_id)
                VALUES (20,2,NULL,0,200,2),(30,3,'Group',0,203,3),
                (40,4,NULL,0,204,4),(50,5,NULL,0,205,5);
            INSERT INTO message (_id,chat_row_id,from_me,sender_jid_row_id,timestamp,text_data,message_type)
                VALUES (2,20,0,2,200,'lid',0),(3,30,0,4,203,'group',0),
                (4,40,0,4,204,'mapped',0),(5,50,0,5,205,'unmapped',0);
        """)
        db.commit()
        archive.commit()


def test_viewer_native_avatar_lookup_and_warm_refresh(tmp_path):
    root = tmp_path / "archive"
    _fixture(root)
    first = _observation(tmp_path, PHONE, 1, "red")
    group = _observation(tmp_path, GROUP, 1, "green")
    newest = _observation(tmp_path, MAPPED, 2, "blue")
    app = create_app(root)
    app.config["TESTING"] = True
    with app.test_client() as client:
        assert client.get("/api/avatars").get_json() == {"contact": {}, "group": {}, "jid": {}}
        apply_avatar_observations(root, ACCOUNT, [first, group])
        response = client.get("/api/avatars")
        assert response.headers["Cache-Control"] == "no-store"
        data = response.get_json()
        assert data["contact"] == {"123456789": _filename(first)}
        assert data["group"] == {"30": _filename(group)}
        assert data["jid"][MAPPED] == _filename(first)
        assert LID not in data["jid"]
        # Actual PNG bytes decode as the synthetic source image, not an archive placeholder.
        image = client.get("/api/avatar/" + _filename(first))
        assert image.mimetype == "image/png"
        assert image.headers["X-Content-Type-Options"] == "nosniff"
        with Image.open(io.BytesIO(image.data)) as decoded:
            decoded.load()
            assert decoded.size == (3, 4)
            assert decoded.getpixel((0, 0)) == (255, 0, 0)
        apply_avatar_observations(root, ACCOUNT, [newest])
        data = client.get("/api/avatars").get_json()
        assert data["contact"]["123456789"] == _filename(newest)
        assert data["jid"][PHONE] == _filename(newest)
        assert LID not in data["jid"]
        # Missing, unsafe and unassociated files do not get served.
        assert client.get("/api/avatar/anything.png").status_code == 404
        assert client.get("/api/avatar/../msgstore.db").status_code == 404
        arbitrary = _observation(tmp_path, LID, 3, "yellow")
        stray = root / "Avatars/images" / _filename(arbitrary)
        stray.write_bytes(arbitrary.path.read_bytes())
        assert client.get("/api/avatar/" + _filename(arbitrary)).status_code == 404
        path = root / "Avatars/images" / _filename(newest)
        path.unlink()
        assert client.get("/api/avatar/" + _filename(newest)).status_code == 404
        assert "123456789" not in client.get("/api/avatars").get_json()["contact"]
        path.symlink_to(newest.path)
        assert client.get("/api/avatar/" + _filename(newest)).status_code == 404
        assert "123456789" not in client.get("/api/avatars").get_json()["contact"]


def test_avatar_lookup_requires_owner_and_safe_alias_resolution(tmp_path):
    root = tmp_path / "archive"
    _fixture(root)
    phone = _observation(tmp_path, PHONE, 1, "red")
    alias = _observation(tmp_path, MAPPED, 1, "blue")
    separate = _observation(tmp_path, LID, 1, "green")
    apply_avatar_observations(root, ACCOUNT, [phone, alias, separate])
    with create_app(root).test_client() as client:
        result = client.get("/api/avatars").get_json()
        assert result["contact"] == {LID: _filename(separate)}
        # Equal-time conflicting avatars from the two explicitly linked identities
        # are not assigned; the same numeric but unrelated LID stays independent.
        assert PHONE not in result["jid"]
        assert MAPPED not in result["jid"]
        (root / ".wab-import/state.json").write_text(
            json.dumps({"format": 1, "account": OTHER}), encoding="utf-8"
        )
        assert client.get("/api/avatars").get_json() == {"contact": {}, "group": {}, "jid": {}}
        assert client.get("/api/avatar/" + _filename(phone)).status_code == 404


def test_local_avatar_js_refresh_and_fallback():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is optional; used here to verify browser load/error handling")
    js = Path(__file__).resolve().parents[2] / "wab_viewer/chat_viewer/js/01_utils_text.js"
    run = subprocess.run(
        [
            node,
            "-e",
            r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const els = [];
const pending = [];
const makeElement = () => ({
  dataset: {}, style: {}, textContent: '',
  replaceChildren(img) { this.textContent = ''; this.child = img; },
});
const img = () => {
  const el = makeElement();
  Object.defineProperty(el, 'src', {set(value) { pending.push([value, el]); }});
  return el;
};
let map = {};
const ctx = vm.createContext({
  API: '/nested/api',
  document: {createElement: img, querySelectorAll: () => els},
  fetch: async () => ({ok:true, json:async () => map}),
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
(async () => {
  const alice = makeElement(), bob = makeElement();
  els.push(alice, bob);
  ctx.alice = alice; ctx.bob = bob;
  vm.runInContext("renderLocalAvatar(alice,'Alice Name','key','contact','1')", ctx);
  vm.runInContext("renderLocalAvatar(bob,'Bob Name','key','contact','2')", ctx);
  assert.equal(alice.textContent, 'AN');
  assert.equal(bob.textContent, 'BN');
  const first = 'a'.repeat(64) + '.png';
  const second = 'b'.repeat(64) + '.png';
  map = {contact:{1:first}};
  await ctx.refreshLocalAvatars();
  assert.equal(pending.length, 1);
  assert.equal(pending[0][0], '/nested/api/avatar/' + first);
  assert.equal(alice.textContent, 'AN');
  pending[0][1].onload();
  assert.equal(alice.child, pending[0][1]);
  assert.equal(bob.textContent, 'BN');
  map = {contact:{1:second}};
  await ctx.refreshLocalAvatars();
  assert.equal(pending.length, 2);
  assert.equal(alice.textContent, 'AN');
  pending[0][1].onload(); // An obsolete load must not repaint a reused element.
  assert.equal(alice.textContent, 'AN');
  pending[1][1].onerror();
  assert.equal(alice.textContent, 'AN');
  map = {};
  await ctx.refreshLocalAvatars();
  assert.equal(alice.textContent, 'AN');
})().catch(e => { console.error(e); process.exitCode=1; });
""",
            str(js),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
