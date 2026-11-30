# T04 — Capture cumulative device media

**Status:** accepted

**Depends on:** T03 device snapshot capture; use its completed implementation and recorded checkpoint as the baseline.

**Requirements:** WAB-02, remaining capture portion of WAB-01, relevant WAB-10 progress and logging

## Assignment

Extend the existing `wab-archiver capture` command from T03 to maintain the shared media collection of an authorized Android device. One capture should save the database/contact snapshot and incrementally update device media, independently of account selection or import. Routine repeat captures must be fast when media has not changed.

Read `AGENTS.md`, [T03](T03-device-snapshot-capture.md), the storage layout and WAB-01/02/10 in [specification.md](../specification.md), and the WAB-02 section of [Implementation Reference](../research/T02/Implementation%20Reference.md). Use the actual T03 implementation rather than recreating its device discovery, session, or transfer helpers. Do not reopen the bundle or earlier research. Do not start overlapping modifications while T03 is still being implemented.

## Scope

Keep T03's normal `capture` invocation. Add an explicit `--verify-media` option for full content verification; normal capture remains the fast mode. Preserve all existing upstream commands and their behavior.

- Discover accessible shared-storage media roots using T03's source identities. Save all available media independently of message references, under `sources/<device>/media/<root-id>/Media/<relative-path>`, compatible with upstream's media-root layout. Keep ordinary distinct source paths distinct, including equal basenames; exceptional file/directory ancestor conflicts may remain explicitly incomplete without overwriting old bytes. Do not access private app storage or bypass permissions.
- Reuse suitable parts of `wab_archiver/adb_extractor.py` (`enumerate_remote_files`, `_staging_path`, `pull_media`, and existing transfer/progress helpers). Do not use the per-account archive's basename or completed-pull state as the device inventory. Keep a compact, durable device-level inventory keyed by root and relative path, with verified digest, size, and observed remote/local metadata. Reuse T03's path-safety and transfer-verification logic.
- In fast mode, skip a previously verified, locally unchanged file when reliable available remote metadata matches its recorded state. Describe this as a metadata-based comparison, not proof of equal content. Check only new, changed, missing, or suspect files as necessary; do not routinely rehash or recopy the whole collection, rescan past manifests, or write a full media inventory into every new snapshot.
- New files are published only after a verified transfer to a temporary file. If an occupied source path has different content, preserve the local bytes, record the conflict and the fact that the incoming version was not saved, and mark the run incomplete. Never overwrite earlier copies, automatically store additional versions, or delete media simply because it disappeared from the phone. A missing indexed local file may be restored only if its expected content is verified. Ambiguous comparisons remain incomplete rather than being reported as successful skips.
- In explicit `--verify-media` mode, verify content across the accessible device/local files and the saved inventory. Record a known local integrity failure even if the independent device digest is unavailable. Report local files not accounted for by the inventory or a verified device comparison as unverified/incomplete; distinguish device comparisons from local-only checks and unavailable root listings. Any extra local enumeration is restricted to explicit verification. Do not change the fast-mode behavior or add a separate verification framework.
- Extend the existing capture manifest, log and progress summary with media counts (discovered, copied, skipped, conflicts, errors), reported transfer payload bytes (additional retry/USB wire bytes need not be counted), elapsed time, comparison scope and overall result. Keep durable root/path and run provenance for conflicts so later imports can avoid treating unconfirmed content as a correct match. Use the same session and log as database/contact capture, not a second independent run. A successful database snapshot remains usable if the media phase is incomplete.

Use a maintainable delta mechanism, not another archive system. No account selection, key handling, working-archive import, missing/unreferenced attachment reports, automatic conflict resolution, or Viewer changes are in scope.

## Acceptance criteria

- [x] On a fake device, one capture creates a database/contact snapshot and accumulates all available media. Files from distinct roots or relative paths with the same basename remain distinct, and earlier source bytes are unchanged.
- [x] An unchanged repeat creates a new database snapshot but transfers zero new media and does not perform full-content hashing of unchanged verified files in fast mode. Check the relevant transfer and digest call counts, not a timing threshold.
- [x] New files are added where the paths can be represented; removed device files remain locally. A missing or locally modified file, changed remote file, observed listing failure, or interrupted transfer cannot be silently treated as an unchanged match. Verified existing content survives all failures and conflicts, and status/log/manifest agree.
- [x] Full verification detects content differences that fast metadata comparisons may miss, preserves known local failures when device evidence fails, reports unindexed local files with unavailable evidence, leaves prior bytes intact, and reports the comparison's scope. Existing upstream media/CLI behavior still works.

Use synthetic fixtures and mocked ADB. Run focused tests for the new media behavior, the T03 capture tests, relevant existing `tests/archiver/test_adb_extractor.py` and CLI tests, plus lint/format checks for touched code. No live-phone research, broad benchmarks, or full-suite repetition for this increment. Do not commit or push unless authorized.

## Handoff

Update this record with the actual baseline, status, changed components, verification results, and remaining issues. Record whether full WAB-01 capture is now satisfied under the synthetic scenarios and flag any remaining real-device acceptance checks. Leave the changes `ready-for-review`, not accepted, when the criteria are met.

**Results:** accepted. The T03 contact correction is now also accepted; see the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29). Real-phone acceptance of the combined capture remains pending.

### Implementation record (2026-11-29)

**Baseline and diff reference.** `db9062e` plus the uncommitted T03 working tree. T03 had no checkpoint commit (committing was not authorized), and the operator chose to continue before reviewing it. T03 and T04 changes are therefore mixed in the same uncommitted files on `development/whatsapp-rework-2`. Review both with `git diff db9062e` plus the untracked `wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py` and `tests/archiver/test_capture_media.py`. Recommended: commit T03+T04 as one checkpoint once authorized.

**Changed components**

- `wab_archiver/media_inventory.py` (new, ~120 lines): device-level SQLite inventory `sources/<device>/media-inventory.db`. `media_files` is keyed by (root, path under `Media/`) and holds the local path, verified size/SHA-256 (MD5 only when the device tool is MD5), remote size/mtime, local mtime, `state` (`ok`/`conflict`), first and last verifying run. `media_conflicts` is the conflict history: root/path, run id, time, kind, local SHA-256, remote size/mtime/algorithm/digest, `incoming_saved = 0`. There is a format check in `meta`.
- `wab_archiver/capture.py` (now ~1220 lines):
  - A media phase (`_MediaCapture`) runs in the same session and log, after the database snapshot is settled and written. The snapshot gets a new `database_snapshot_status`, so it stays usable whatever happens to media.
  - T03's transfer is split into `_pull_verified` (size plus same-algorithm device/local digest) and `_publish` (temporary file, never replaces). Both databases and media use them, along with the shared `_unique_path`/`_is_safe_relative` path rules.
  - The digest tool is now probed once per run.
  - The manifest has a `media` section: status, mode, comparison basis, roots, counts, bytes, device digests, local rehashes, elapsed time, problems (capped at 200, plus a total).
- `wab_archiver/adb_extractor.py`: `SOURCE_ROOTS`, the T03 root IDs with `DATABASE_ROOTS` and the new `MEDIA_ROOTS` derived from them. T03's `list_remote_database_files` is renamed to the generic `list_remote_tree` with a `timeout` parameter. Upstream `enumerate_remote_files` is not used, because it silently drops entries it cannot read. `_staging_path` is reused for the `media/<root-id>/Media/<rel>` layout. `pull_media` and the per-account basename/`adb_pull_state` index are untouched and unused by `capture`.
- `wab_archiver/main.py`: `capture --verify-media`; the help text mentions media.
- Tests: `tests/archiver/test_capture_media.py` (new, 22 tests). The T03 `FakeDevice` in `test_capture.py` now records pull/digest calls. There are CLI tests for `--verify-media`, and the `TestListRemoteTree` rename.

**Behavior**

- **Layout and scope.** `sources/<device>/media/<root-id>/Media/<relative path>`; each `media/<root-id>` passes `validate_wa_root`. Every listed file is captured, independently of message references (including `.Statuses`, `.nomedia`). Names that would collide on macOS get `~N`, recorded in the inventory.
- **Fast mode** (default; a metadata comparison, not proof of equal content):
  - Skip only a row in state `ok` whose remote size/mtime and local size/mtime match the recorded values.
  - Changed local metadata, or a row in `conflict`: rehash the local copy. A mismatch is a `local-modified` conflict.
  - Changed or unreliable remote metadata: compare the device digest with the recorded digest. If they match, the file is `rechecked`; otherwise it is a `device-differs` conflict. Old bytes are kept, the incoming version is not saved, and the row is never skipped afterwards on metadata alone.
  - New file: verified pull, then publish. An unindexed local file at the target path is `adopted` if size and digest match; otherwise it is an `unindexed-local-differs` conflict and the file is left untouched.
  - Missing local copy: `restored` only if the re-transferred SHA-256 equals the recorded one; otherwise a `missing-local-differs` conflict.
  - Files gone from the device are `retained` and only stat-checked. A retained file missing locally is an error.
- **`--verify-media`.** Rehash every local copy and compare every device file by digest (`verified`). Retained files get a local-only integrity check (`local_only_checked`). The comparison scope is written in the manifest and log.
- **Failures.** A root that is `inaccessible`/`failed`, conflicts, errors, interruption or a lost device (pass stops, the rest counted `not_processed`) make media and the run `incomplete`. The exit status is 1, or 130 on Ctrl-C. Published bytes are never replaced or deleted. The inventory is committed every 200 changes and on exit; an interrupted publish is recovered by the adopt path.

**Verification** (macOS, Python 3.11.4, pytest 9.2.0, ruff 0.17.6, mocked ADB, synthetic data; no live device)

- `pytest tests/archiver/test_capture_media.py tests/archiver/test_capture.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py` → 314 passed (22 new media tests). With `tests/archiver/test_android_handler.py` → 371 passed.
- `ruff check` / `ruff format --check` on the eight touched files → clean.
- Mutation spot-checks were each caught by a failing test:
  - fast skip ignoring remote metadata;
  - fast skip ignoring local metadata;
  - skipping `conflict` rows;
  - conflict rows not rehashed locally;
  - restore without content check;
  - adopt without comparison;
  - verify ignoring the device digest;
  - conflicts not marking incomplete;
  - retained files not checked in verify mode;
  - device loss not detected.
- Two defects found and fixed during verification:
  - transfer-time device digests were missing from the manifest counter;
  - a fast run could clear a `local-modified` conflict found by `--verify-media` when local metadata had been preserved.

**Acceptance criteria mapping**

- AC1: `TestFirstCapture` — one run gives a complete DB/contact snapshot and seven media files across three roots, with equal basenames, equal content, a hidden folder, an empty file and case collisions. It also checks `validate_wa_root` compatibility.
- AC2: `test_unchanged_repeat_transfers_and_hashes_no_media` — new snapshot, 0 media pulls, 0 media device digests, 0 local rehashes, bytes 0, all skipped. Unchanged-tree digests are checked by call counts, not timing.
- AC3: `TestFastRepeat` and `TestMediaProblems` cover: new and removed files; missing local copy (restored or conflict); local modification; changed remote content; mtime-only change; inaccessible and failed listing; interrupted and same-size-corrupt transfer with later recovery; an unindexed local file; Ctrl-C; and device loss.
- AC4: `TestVerifyMedia` covers a device change and local corruption invisible to metadata (missed by fast mode, found by verify, and not cleared by a later fast run), plus the local-only check for files absent from the phone. Upstream ADB/CLI tests pass unchanged.

**WAB-01 status.** T03/T04 are accepted against the approved synthetic capture scope. The [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29) records the closed contact correction and integrated verification. Actual device acceptance remains pending.

**Remaining real-device acceptance checks**

- Known Note 9 scenario: all six database files are found and saved; media is accumulated.
- Availability and output of `find -printf '%s\t%T@\t%p'`, `sha256sum` and `getprop ro.serialno`. Check that `%T@` stays stable between runs for unchanged files; otherwise fast mode falls back to device digests, which is correct but slower.
- Access to `Android/media/...` and the legacy roots on the user's Android version.
- First-capture and repeat-capture duration, file counts and bytes. The first run uses one `adb pull` plus one device digest call per file, so a large media folder may take a long time. Batching digests is a possible later optimization, not done here.
- Behavior on the actual archive volume. If it is exFAT or a network volume, check mtime granularity and SQLite locking.

**Limitations and open points**

- There is no lock against two concurrent captures of the same device.
- Conflicts are recorded but not resolved; resolution is out of scope. A run stays `incomplete` while the device still holds differing content.
- Stray local files at paths that do not exist on the device are not detected; there is no local tree scan.
- The "no device digest tool" case is reported per affected file, which can be verbose.
- Inherited from T03: `pull_contacts` has no timeout; an inaccessible root or an empty address book makes the run `incomplete`.
- User documentation for `capture` is still not updated.

### Independent review record (2026-11-29)

**Verdict:** `changes-requested`. The [original combined review](T03-T04-review.md) identified R03-04-04, 05, 06 and 08, plus inherited T03 issues. The operator retained 04/05 and withdrew 06/08 as blockers.

**Checkpoint:** shared uncommitted T03/T04 implementation against `db9062e` on `development/whatsapp-rework-2`; exact reviewed-source fingerprint and findings are in the combined review. No implementation code or commits were changed during review.

**Independent verification:** the four focused T03/T04, ADB and CLI test files passed (314 tests); lint/format checks passed on all eight touched Python files. Zero media pulls, device digests and saved-file rehashes on an unchanged fast repeat are covered and pass. Additional synthetic probes found lost local-conflict evidence when a remote digest fails, incomplete full-verification coverage after a failed inventory write, nested retained-path collisions and undercounted retry bytes.

**Remaining work (operator-approved, 2026-11-29):** follow the [correction prompt](T03-T04-correction-prompt.md): persist local verification conflicts before failed remote comparisons can obscure them, and report unindexed local media in explicit full verification. Retain the efficient unchanged fast path, prior source bytes and inherited T03 corrections. Do not implement exceptional ancestor-path remapping or retry-byte accounting. Add only focused regression tests, rerun focused verification and hand off for independent re-review, then real-phone acceptance. WAB-01/02 acceptance remains outstanding; no USB performance was measured.

### Correction record (2026-11-29)

Implements the operator-approved [corrections](T03-T04-correction-prompt.md) for R03-04-04/05, and inherits the T03 corrections (see the [T03 correction record](T03-device-snapshot-capture.md)). R03-04-06/08 are withdrawn and were not changed.

**Checkpoint:** uncommitted, based on `db9062e` on `development/whatsapp-rework-2` (no commit authorized). It starts from the reviewed checkpoint (fingerprint `b9c18487…434d` re-confirmed before editing). Corrected-source fingerprint: SHA-256 of the `shasum -a 256` output for the nine Python files sorted by path (the eight reviewed files plus `wab_archiver/android_handler.py`): `3d580e20776473f746cd46e7c96841a17678c9c5d15308b7f2aee62bf70e1303`. Review with `git diff db9062e` plus the untracked `wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py` and `tests/archiver/test_capture_media.py`.

**Verification** (macOS, Python 3.11.4, pytest 9.2.0, ruff 0.17.6; synthetic fixtures, mocked ADB, no phone):

- `pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py` → **325 passed** (was 314; 11 new regression tests).
- The contact reader changed, so its existing tests were also run: `pytest tests/archiver/test_android_handler.py` → **57 passed**.
- `ruff check` / `ruff format --check` on the nine touched Python files → clean; `git diff --check` → clean.
- No mutation campaign, broad suite, stress test or benchmark was run (not requested).

**Changes**

- **R03-04-04 (known local integrity failure).**
  - `--verify-media` now rehashes the local copy and compares it with the inventory SHA-256 *before* asking for any device digest. A mismatch is recorded as a `local-modified` conflict and the row is set to `conflict`, even when the digest would fail or the device has no digest tool.
  - Conflicts are committed to the inventory immediately.
  - A later fast capture rehashes `conflict` rows instead of skipping them on metadata, so the conflict is reported again and not cleared.
- **R03-04-05 (full-verification coverage).**
  - In `--verify-media` only, the device's `media/` tree is walked. Every local file not covered by the inventory (and not already reported in this run) is reported as `unindexed`: bytes are kept, nothing is adopted or repaired, and the run is incomplete. macOS `.DS_Store`/`._*` files are ignored.
  - Each such file's detail says whether its root was listed ("no inventory record and no matching device file") or its listing was unavailable ("device listing failed/inaccessible").
  - Indexed files not in the device listing are now split. `retained` means confirmed absent (root listed or absent). `unlisted` means the root listing was unavailable, so the file was not compared with the device. Summary, manifest counts and the missing-copy error text distinguish the two.
  - Fast mode still performs no local tree scan or content hashing for unchanged files. The unchanged-repeat test still shows 0 media pulls, 0 media device digests and 0 saved-file rehashes, and now also checks that no connection recheck runs.

**Regression tests added:**
- local same-size corruption with preserved mtime, combined with (a) a failing device digest and (b) no device digest tool. The conflict is persisted, the row state is `conflict`, and the next fast run rehashes and reports it again.
- an unindexed retained file (inventory row removed, file gone from the phone) with a `.DS_Store` beside it: fast mode does nothing, and verify reports exactly one unindexed file. One case has the root listed, the other has its listing failed, with `unlisted` counted.
- the unavailable-listing test was updated to count `unlisted` instead of `retained`.

**WAB-01/02 status:** with these corrections, the synthetic scenarios cover the approved capture requirements. Acceptance still depends on the focused independent re-review and on the operator's real-phone first and unchanged-repeat capture.

**Remaining limitations**

- Exceptional ancestor-path collisions stay explicitly incomplete without overwriting (R03-04-06, withdrawn).
- `bytes_transferred` counts payload approximately and does not include earlier retry attempts (R03-04-08, withdrawn).
- There is no lock against concurrent captures of the same device. Conflicts are not resolved automatically.
- The verify-mode walk reports unindexed files but does not adopt them, even if they match the device. A file at a path that also exists on the device is adopted by the normal device pass when its digest matches.
- First-run duration with one `adb pull` plus one device digest per file, mtime stability, and archive-volume behavior remain to be measured on the real phone. No USB performance was measured.

### Independent re-review record (2026-11-29)

**Verdict:** `accepted` for T04's approved synthetic media criteria. See the [focused re-review](T03-T04-re-review.md). Reviewed checkpoint: `db9062e` plus corrected-source fingerprint `3d580e20776473f746cd46e7c96841a17678c9c5d15308b7f2aee62bf70e1303` (nine Python files, independently confirmed).

**Verification:** 382 focused/Android-handler tests passed; Ruff lint/format and diff checks passed. The regression tests confirm persisted local corruption conflicts, detection of retained unindexed media in explicit verify mode, distinct unavailable-listing status and zero media pulls/digests/rehashes on an unchanged fast repeat.

**Remaining work:** no further T04 correction is requested. Keep this media behavior while T03 resolves RR03-01; the combined command and actual WAB-01/02 device acceptance remain pending the planned real-phone first/repeat capture. No real-device behavior or USB performance was measured. Withdrawn findings remain withdrawn.

### Final combined checkpoint (2026-11-29)

**Verdict:** `accepted` remains in effect. T03's RR03-01 is closed without reopening T04 scope. Baseline `db9062e`, final integrated nine-file SHA-256 fingerprint `c7dfaa8b6c151d867db93a1a84d5c8008a7151b2af764bb2949bd21d93fcf0e3`; the authorized combined Git checkpoint includes this record. The final independently run suite passed **383 tests**, including the unchanged fast-repeat and full-verification regressions; Ruff and diff checks passed. See the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29).

**Remaining work:** no T04 synthetic correction remains. Perform the planned real-phone first and unchanged-repeat capture separately; actual performance/volume behavior is not established by the synthetic tests. Proceed to WAB-03/04 architecture planning without revisiting withdrawn findings.
