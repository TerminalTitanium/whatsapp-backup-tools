# T04 — Restore fast ordinary media capture (implementer)

**Current status.** `accepted` for the reviewed implementation and operator-selected practical scope. The bounded transfer comparison passed, followed by a successful full capture and unchanged repeat. The operator chose a fresh capture because the historical partial archive was absent. [Review verdict](T04-performance-review.md#independent-re-review) · [Device results](T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture)

**Baseline:** `690a26b` on `development/whatsapp-rework-2`, plus the existing uncommitted Samsung listing-compatibility correction recorded in [real-device acceptance](T03-T04-real-device-acceptance.md#operator-authorized-compatibility-follow-up). Check and record the actual starting tree; preserve that correction and all unrelated work.

## Assignment

Implement the November 30 [WAB-02 clarification](../specification.md#wab-02-cumulative-device-media), not another capture redesign. The real Samsung listing found about 30,000 media files (13.6 GB). Ordinary capture performs a separate device digest and pull per new file; this is the performance problem. Prior synthetic acceptance covered unchanged repeats, not new-file transfer speed.

**Before working:** the recorded attempt to stop the capture was rejected, so the first run or its scheduled repeat may still be active. Establish the current state; do not interfere with the running process, let a queued repeat start from partially edited code, or run overlapping captures. Preserve every existing snapshot, published media file and inventory entry. Do not bypass the rejected stop approval.

- Reuse the existing fast WAB transfer mechanism for normal media capture (including initial, resumed and new-file copies). Keep device-level root/path selection, safe staging/publication, transfer-success and size checks. No separate full-file verification read/hash on either phone or Mac for ordinary new media, or other added per-file ADB work beyond transfer. A digest already available from the transfer needs no extra pass; do not require one merely to satisfy the inventory. Keep the unchanged metadata skip path. No automatic full-collection verification fallback.
- Record the actual copy/comparison basis in the inventory and manifest: ordinary successful copy/metadata match is not independent content verification. Keep existing verified digests and conflict history; support already saved media without clearing/rebuilding the inventory or recopying it. Failed/truncated transfers, known corruption and ambiguous/conflicting paths must not be declared valid or overwrite prior bytes. Use targeted checks only where needed for actual suspect cases; report insufficient evidence honestly.
- Preserve explicit `--verify-media`: verify device/local content where available, retain known local integrity failures even without device evidence, and report retained files without sufficient verification evidence as unverified. A normal successful fast copy need not have a device digest. Do not weaken T03 database verification, contact behavior or the Samsung listing fix. No changes to upstream commands, import, Viewer or later requirements.

## Acceptance and verification

1. Focused synthetic tests exercise **new media, mixed existing/new media, resumed capture and unchanged repeat**. Ordinary new-media copy has zero separate device-digest calls, no redundant full-file verification pass, and no extra per-file ADB checks beyond the transfer path; unchanged repeat has zero media pulls and content hashes. Existing verified entries and new fast-copied entries both remain usable. Update old media tests only where the approved verification basis changed; retain failure/conflict, explicit full-verification, database and listing regressions.
2. Establish real new-file transfer performance, not just the unchanged repeat. Use a brief comparable measurement of the original fast WAB transfer path and corrected normal media path on the same representative file set, phone and volume; record files, bytes, transfer-stage elapsed time and operation counts. Ordinary transfer must remain comparable to WAB without added per-file verification overhead; distinguish fixed discovery time and measurement variability from a regression. Use a small bounded sample/read-only source, outside Git, or existing genuinely comparable measurements. No second full 13.6 GB copy, new benchmark framework, arbitrary throughput target or automatic whole-device `--verify-media`. Use the authorized archive for normal resume/repeat only after confirming no active capture; leave prior bytes intact. If comparable real evidence is unavailable, explicitly leave performance acceptance pending.
3. Run the affected capture/media, listing and relevant transfer/CLI tests plus Ruff and diff checks. No broad suite or additional research campaign.

## Handoff

Append implementation results here: actual baseline and stable diff reference, changed components, focused test/call-count evidence, comparable real timing or its concrete absence, existing data retention and remaining issues. Mark `ready-for-review` only for completed implementation criteria; do not claim real performance acceptance without measurements. Preserve any completed/partial real captures. No commit, merge or push unless authorized. Independent review uses [T04 performance review prompt](T04-performance-review-prompt.md).

## Implementation results (2026-11-30)

**Status:** `ready-for-review` (implementation and synthetic criteria). Real new-file performance acceptance is **pending**: no comparable real measurement was made (see below). Not committed.

**Baseline and starting tree:** `690a26b` on `development/whatsapp-rework-2`. Uncommitted at start: the Samsung listing correction (`wab_archiver/adb_extractor.py`, `tests/archiver/test_adb_extractor.py`, diff SHA-256 `119f6f0c05c651c0eaea5b156af47b09f0059bc0964ab1fa6322caf2772411e7`, matching the [recorded checkpoint](T03-T04-real-device-acceptance.md#operator-authorized-compatibility-follow-up)) plus documentation changes. These files were not modified, and the listing fingerprint is identical after this work.

**Runtime state before work:** no capture process or queued repeat was active. Only the ADB server daemon was running. The earlier run had already finalized `incomplete` after a device disconnect, and its conditional repeat never started ([final observed outcome](T03-T04-real-device-acceptance.md#final-observed-outcome-and-performance-finding--2026-11-30)). `adb devices` listed no device. No capture or termination was attempted.

**Stable diff reference** (`git diff --no-ext-diff 690a26b -- <files> | shasum -a 256`):

- Correction (`wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py`, `tests/archiver/test_capture_media.py`): `d706835e207c26dcfd72ba4a5657be70acc704daf06d277e5ec4cc51135830fd`.
- All six source/test files including the listing fix: `f0dd8a4f4b27c0ee9536e99a62ce71986c6bb64ca832fbd3a96c52e0e5bb9f26`.

### Changed components

- **`capture._pull_checked`** is the fast transfer from upstream `pull_media`: `adb pull` must succeed, the file must exist, and the size must match the listing. It takes no digest on either side. Database transfers still use `_pull_verified`, unchanged.
- **New media** (`_MediaCapture._new_file`): one `adb pull` per file plus the size check, then the existing safe staging/publication (never replaces a path). No device digest, no local hash, and no other per-file ADB call. Rows are recorded with `basis = 'transfer'`, `sha256`/`md5`/`verified_run` NULL. Initial, resumed and later runs all use this path. An unindexed file already at the target path is still adopted only after a targeted device-digest/local-hash match (`basis = 'verified'`).
- **Inventory format 2** (`media_inventory.py`):
  - `sha256` and `verified_run` are nullable, and a `basis` column (`verified` / `transfer`) is added.
  - A format-1 inventory is upgraded in place on open, in one transaction with a row-count check. Every existing row keeps its values and gets `basis = 'verified'`. Conflict history and media files are not touched.
  - Older code refuses a format-2 inventory ("Unsupported media inventory format"); it does not misread it.
- **Suspect cases for `transfer` rows** (no recorded digest):
  - *Local copy changed* (size/mtime), *earlier conflict*, or *changed/unreliable remote metadata*: a targeted local hash plus device digest. A match upgrades the row to `verified` (`rechecked`).
  - *Mismatch*: a `device-differs` conflict. Local bytes are kept, and the row is never skipped afterwards on metadata.
  - *Local size differs from the transferred size*: a `local-modified` conflict without device work.
  - *Missing local copy*: restored by fast copy only if the row is `ok` and the remote size/mtime are unchanged; otherwise a `missing-local-differs` conflict. Verified rows still need the recorded content (`_pull_verified`).
  - *Absent from the device or under an unavailable listing*: only the size can be checked. In `--verify-media`, or when local metadata changed, the file is reported as `unverified`, kept, and the run is incomplete.
- **Verified rows** (all existing records): behavior is unchanged, including the unchanged-metadata skip, rehash of suspect local copies, device-digest rechecks and conflicts.
- **`--verify-media`:**
  - Verified rows: unchanged. They are rehashed against the inventory first, so known local failures are kept without device evidence.
  - Transfer rows: compared directly with the device. Rows that match become `verified`; a failed or unavailable device digest is an error, and the row is not declared verified.
  - Unindexed-file reporting: unchanged.
- **Manifest and log:**
  - The fast-mode `comparison` text states the transfer/size basis and that same-size corruption is not detected.
  - New `media.pulls` (adb pull calls), `media.inventory_basis` (rows per basis after the run) and `counts.unverified`.
  - The summary logs the pull count and an inventory line "N content-verified, M fast copies (transfer and size only, not content-verified)".
  - Wording of the `local-modified` and `missing-local-differs` conflict texts now covers size/metadata evidence.
- **Tests:**
  - `FakeDevice` records every ADB command.
  - `test_capture_media.py` grows from 26 to 45 cases. The old tests are kept, and those whose outcome depends on the basis now run both for format-1 verified rows and for fast copies.
  - Updated only where the approved basis changed: first-capture rows; a touched fast copy needs a targeted device comparison; same-size transfer corruption is now accepted and found by `--verify-media`; a missing fast copy with unchanged metadata is restored; for fast copies, same-size local damage is `device-differs` and a retained one is `unverified`.
  - Retained: interrupted/truncated transfer failure, conflict, local-corruption-without-device-evidence (verified rows), database, listing and CLI regressions.

### Verification

Environment: macOS, Python 3.12.13, pytest 9.2.0, Ruff 0.17.6, using the existing isolated environment from the T03/T04 review. Synthetic fixtures with mocked ADB; no phone.

- `python -m pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py -q`: **349 passed** (baseline before the change: 330 passed).
- Ruff lint and format check on the six touched Python files passed, and `git diff --check` is clean.

Call-count evidence (focused tests):

| Scenario | Test | Media ADB work | Local hashes |
| --- | --- | --- | --- |
| New media (7 files) | `test_new_media_costs_one_adb_pull_each_and_no_digest` | 7 pulls + 4 root listings; 0 device digests | 0 of transferred files, 0 of saved copies |
| Mixed existing/new, both bases | `test_new_files_added_and_removed_files_kept[*]` | 1 pull for the new file; 0 digests | 0 |
| Resumed (format-1 rows + remainder) | `TestResumedCapture` | 4 pulls for the remainder; 0 digests | 0; legacy rows/conflict history unchanged; format upgraded to 2 |
| Resumed after Ctrl-C | `test_keyboard_interrupt_keeps_snapshot_and_saved_media` | 6 pulls; 0 digests | 0 transfer hashes |
| Unchanged repeat, both bases | `test_unchanged_repeat_transfers_and_hashes_no_media[*]` | 0 pulls, 0 digests, listings only | 0; records identical |

Also covered: a capture without a device digest tool still fast-copies all media (databases still fail strictly); same-size transfer corruption is found only by `--verify-media`; failed or truncated pulls (including truncation with a success exit status) are not saved and recover later.

### Existing data retention

The real archive was not written. A copy of `~/whatsapp-archive/sources/samsung-note9/media-inventory.db` was upgraded in the session scratch directory, outside Git, and compared by aggregates only. It kept 28,372 rows and 13,337,616,978 recorded bytes, with an identical fingerprint over all original columns. All rows became `basis = 'verified'`, there were 0 conflict rows before and after, and the upgrade took 0.050 s with `PRAGMA integrity_check` returning `ok`. The copy was deleted. The original's size, mtime, inode and SHA-256 were unchanged afterwards. No snapshot, media file or log was touched.

The next normal capture will upgrade the real inventory the same way. Its 28,372 verified records should then be metadata-skipped, and only the remaining or new files fast-copied.

### Real performance: not measured (acceptance pending)

The operator directed implementation only for this session (2026-11-30), and no device was connected, so no comparable real measurement, resume capture or unchanged repeat was run. The only real evidence is the earlier slow run: 28,372 files in 2,792 s, 28,373 device digests. That run used the previous verified path and cannot accept the corrected one. Synthetic call counts show no added per-file work, but they are not performance acceptance.

Remaining practical check, when authorized:

1. A bounded read-only comparison on the same phone and volume: a seeded random sample of about 400 media files (about 180 MB), excluding files over 64 MiB, pulled to a scratch directory outside Git and deleted afterwards. Passes: a warm-up, then original WAB `pull_media` per-file steps ×2 and corrected `_pull_checked` + `_publish` ×2 in ABBA order, plus the previous `_pull_verified` path once for reference. For each pass, record files, bytes, elapsed time and ADB pull/shell and hash counts; report the listing time (about 15.6 s on this phone) separately.
2. The normal `capture --root ~/whatsapp-archive --device samsung-note9` once, which resumes about 1,614 files, then the identical command once as the unchanged repeat. Confirm first that no capture is active.

### Remaining issues and limitations

- **By design:** a fast copy does not detect same-size corruption, and it is not content-verified until a targeted check or `--verify-media` compares it with the device. A fast copy that has left the phone can no longer be verified: it is reported `unverified` in `--verify-media`, or in fast mode when its local metadata changes.
- **Missing copies:** a missing verified copy is still restored through `_pull_verified` (a targeted device digest for a suspect file). A missing fast copy whose device metadata changed is a conflict, not a restore.
- **Hard kill:** after a hard kill, up to 199 files published but not yet committed are adopted by a targeted device-digest check on the next run, as before.
- **Review and Git:** independent review is still required ([review prompt](T04-performance-review-prompt.md)). No commit, merge or push.

## Independent review result (2026-11-30)

**Verdict:** `changes-requested`. See [T04-performance-review.md](T04-performance-review.md) for the reviewed checkpoint and independent evidence.

- PVR-01: `--verify-media` must verify new and restored transfers instead of silently accepting the fast-copy basis.
- PVR-02: an unresolved conflict on a transfer-basis row must remain explicitly incomplete when its device file disappears or is unavailable.
- PVR-03: the new inventory-basis summary must not count records whose persistence failed.

All 349 focused tests, Ruff and diff checks passed independently. Additional synthetic probes reproduced these findings. Preserve the passing ordinary new/mixed/resumed/unchanged transfer call counts, the format-1 migration, existing media/snapshots, and the unchanged Samsung listing correction. No real timing, capture or verification run was authorized or performed during review. Real performance acceptance remains pending; correct the findings and return for independent review before proceeding to T05.

## Review corrections (2026-11-30)

**Status:** `ready-for-review` (PVR-01, PVR-02, PVR-03 corrected). Real new-file performance acceptance is still **pending**; no phone, capture or real-archive access in this session. Not committed.

**Starting checkpoint:** the reviewed diff fingerprints (`d706835e…`, listing `119f6f0c…`, six-file `f0dd8a4f…`) matched before editing; no capture process was active.

**New stable diff reference** (`git diff --no-ext-diff 690a26b -- <files> | shasum -a 256`):

- Correction (`wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py`, `tests/archiver/test_capture_media.py`): `14957ef117d8feeea332ab30ffd91234e3a0d80a8ef4366656596093b68f3346`.
- Samsung listing fix, unchanged: `119f6f0c05c651c0eaea5b156af47b09f0059bc0964ab1fa6322caf2772411e7`.
- All six source/test files: `56f73687fd9fadeeb869871a0567335fc3630b7a9f5ecaff08109b50218faf50`.

### Changes

- **PVR-01:** a new `_MediaCapture._pull` chooses the transfer. Ordinary mode keeps `_pull_checked` (adb pull plus size, unchanged). In `--verify-media`, new files and restored fast copies go through `_pull_verified`: same-algorithm device and local digests must match before publication. On success the row is `basis = 'verified'`, with its SHA-256 (MD5 where applicable) and `verified_run`. A digest mismatch, failed digest or missing digest tool is an error: nothing is published, the row (if any) is unchanged, and the run is incomplete. A later ordinary run fast-copies a rejected new file. The verify-mode `comparison` text states this.
- **PVR-02:** `_retained` now also reports a `transfer` row whose state is not `ok`. When its device file is absent or its listing unavailable, it is counted `unverified`, with detail "earlier conflict unresolved: …". Bytes, row state and conflict history are kept, and the run is incomplete. No hashing or device work. An unchanged, non-conflicting retained fast copy is still silent and successful.
- **PVR-03:** `media.inventory_basis` is counted from the committed inventory (`media_inventory.count_by_basis`) after the final commit. If the commit fails, it stays `null`.
- **Pull counter:** `media.pulls` is now incremented inside `_pull_checked`/`_pull_verified`, immediately before `adb pull`, so a verified transfer refused before pulling (no digest tool) is not counted. Database transfers pass no counters and are unchanged.

### Verification

Environment: macOS, Python 3.12.13, pytest 9.2.0, Ruff 0.17.6; existing isolated environment, synthetic data, mocked ADB.

- `python -m pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py -q`: **358 passed**. That is 349 earlier plus 9 new cases; `test_capture_media.py` now has 54 cases.
- Ruff lint/format on the six touched Python files and `git diff --check` pass.
- The existing ordinary call-count tests are unchanged and still pass: 1 pull and 0 digests/hashes per new file; 0 pulls/digests/hashes on an unchanged repeat; resumed and mixed captures fast.

New regressions:

| Finding | Test | Checks |
| --- | --- | --- |
| PVR-01 | `test_verify_mode_accepts_new_media_only_after_device_verification[none\|verified\|transfer]` | Fresh and mixed verify captures. One digest per file and one transfer hash per new file. A same-size corrupt pull is not published or indexed (error, exit 1). All other rows `verified` with correct SHA-256. The next ordinary run fast-copies the rejected file. |
| PVR-01 | `test_verify_mode_without_digest_tool_saves_no_unverified_new_media` | No digest tool in verify mode: 0 pulls, nothing saved, errors reported. |
| PVR-01 | `test_verify_mode_restores_fast_copy_only_after_device_verification[intact\|same-size-corrupt]` | Intact: restored as `verified`. Corrupt pull: not restored, row stays `transfer`/`ok`, exit 1. |
| PVR-02 | `test_conflicting_fast_copy_without_device_file_stays_reported[absent-from-phone\|listing-failed]` | Exit 1 with `unverified = 1` and an "earlier conflict unresolved" problem. 0 hashes/digests, state `conflict`, history unchanged (1 row), local bytes intact. |
| PVR-03 | `test_inventory_basis_counts_only_persisted_rows` | An injected save failure for one of seven new files: error, published bytes kept, summary counts the 6 persisted rows. The next run adopts the file by targeted check without a pull. |

Each finding was also reintroduced in a throwaway copy of the tree outside the repository; the new tests failed against it (PVR-01: 6 failed, PVR-02: 2 failed, PVR-03: 1 failed). The copy was deleted.

### Remaining

- Real performance acceptance is pending: run the bounded comparable measurement and the normal resume/repeat described [above](#real-performance-not-measured-acceptance-pending) when the operator authorizes it.
- The limitations recorded above still apply.
- An independent re-review of these corrections is required. No commit, merge or push.

## Independent re-review result

PVR-01, PVR-02 and PVR-03 closed on 2026-11-30 at the six-file checkpoint above. All 358 focused tests passed independently. The separate Samsung listing fix also passed independent review. The reviewer recorded one minor reporting limitation for retried ADB commands. The bounded device comparison, normal resume and unchanged repeat are next. [Independent evidence and verdict](T04-performance-review.md#independent-re-review)
