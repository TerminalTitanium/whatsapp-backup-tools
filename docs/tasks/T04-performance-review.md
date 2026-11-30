# T04 — Independent performance correction review

**Date:** 2026-11-30.

**Current verdict.** `accepted` for the reviewed implementation and operator-selected practical scope. PVR-01 through PVR-03 are closed. The measured new-file transfer comparison, fresh capture and unchanged repeat passed. [Measured evidence](T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture)

**Initial verdict.** The first checkpoint received `changes-requested` for the findings below.

## Reviewed checkpoint

- Git `690a26b`, branch `development/whatsapp-rework-2`; uncommitted changes, reviewed against the baseline and the [November 30 WAB-02 clarification](../specification.md#wab-02-cumulative-device-media).
- Performance correction (production and test files) diff SHA-256: `d706835e207c26dcfd72ba4a5657be70acc704daf06d277e5ec4cc51135830fd`.
- Separate Samsung listing correction diff SHA-256: `119f6f0c05c651c0eaea5b156af47b09f0059bc0964ab1fa6322caf2772411e7`.
- Combined six-file diff SHA-256: `f0dd8a4f4b27c0ee9536e99a62ce71986c6bb64ca832fbd3a96c52e0e5bb9f26`. All three match the [implementer checkpoint](T04-performance-correction-prompt.md#implementation-results-2026-11-30).

## Findings

### PVR-01 — Blocker: explicit verification silently fast-copies new and restored media

[`capture.py:900–905`](../../wab_archiver/capture.py#L900), [`capture.py:922–928`](../../wab_archiver/capture.py#L922). `_new_file` and the `transfer` branch of `_restore` call `_pull_checked` regardless of `self.verify`. The new/restored rows therefore remain `basis = 'transfer'`, yet `--verify-media` can report full content verification and `complete`.

Independent probes using the existing synthetic `FakeDevice` showed:

- Fresh `--verify-media` capture: two media pulled, zero media device digests and zero transfer hashes. One pull deliberately returned different bytes of the expected size. The corrupted copy was published, its row was `transfer`/`ok`, and the run returned exit 0 / `complete`.
- A normal fast capture followed by `--verify-media` with one missing fast-copied local file: the restored pull returned different bytes of the expected size. The other existing file was verified, but the restored file was not; its row remained `transfer`/`ok`, and the run returned exit 0 / `complete`.

**Required:** preserve the size-only path for ordinary copies. In explicit verification mode, new and restored transfers must be checked against the device before being accepted, with verified evidence recorded on success; mismatched or unavailable verification evidence must not yield a successful full verification. Add regressions for fresh/mixed verification and transfer-basis restoration in verify mode, including same-size corrupt pulls. The documented same-size limitation of ordinary mode is accepted, not a finding.

### PVR-02 — Blocker: a previously conflicting fast copy can become a successful retained result

[`capture.py:972–982`](../../wab_archiver/capture.py#L972). `_retained` checks local size, `self.verify` and changed local metadata, but ignores an existing non-`ok` state for `transfer` rows. There is no recorded digest or device file to resolve such a conflict.

Independent synthetic sequence: normal capture of two files; remote content and mtime of one change, producing exit 1, `device-differs`, and `state = 'conflict'`; that remote file then disappears while the other file remains. The next normal capture returns exit 0 / `complete` with `retained = 1`, `conflicts = 0`, `unverified = 0`. The unresolved row is still `conflict` and its conflict history is intact, but the current result silently drops the known problem.

**Required:** keep the local bytes and conflict history; explicitly report the unresolved/insufficient-evidence state and an incomplete result when the device file is absent or unavailable. No mass hashing or recopy is needed. Add a regression for conflict followed by confirmed device absence; ordinary retention of an unchanged non-conflicting fast copy should remain fast and successful.

### PVR-03 — Minor: new inventory-basis summary can count an uncommitted entry

[`capture.py:688–693`](../../wab_archiver/capture.py#L688), [`capture.py:909–911`](../../wab_archiver/capture.py#L909). The manifest's `inventory_basis` is calculated from `self.rows`, even if the corresponding inventory write failed. An independently injected SQLite save failure for one of two new synthetic files correctly produced an incomplete run and retained the published bytes, but reported two `transfer` inventory rows when only one was persisted.

**Required:** make the new summary reflect persisted records, or leave it explicitly unavailable when it cannot be established. Keep the published file and error; a later targeted adoption/verification can handle it. This is a new reporting discrepancy only, not a reopening of earlier unindexed-file recovery findings. It does not independently invalidate the ordinary transfer performance path.

## Independent verification and evidence

macOS, Python 3.12.13, pytest 9.2.0, Ruff 0.17.6; existing isolated environment and synthetic data only.

- `python -m pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py -q` — **349 passed in 8.31 s**.
- Ruff lint and format checks for the six changed Python files and `git diff --check` passed.
- Additional independent synthetic probes reproduced PVR-01, PVR-02 and PVR-03. Regression evidence is given above; the implementation/tests were not edited during review.

| Ordinary capture scenario | Independently rerun call-count coverage |
| --- | --- |
| Seven new media files | Seven pulls, four root listings, zero media device digests, zero transfer or saved-media hashes |
| Mixed existing/new, either prior basis | One new pull, zero media digests/hashes; retained previous bytes and inventory values |
| Resume from format 1 | Four remaining pulls, zero media digests/hashes; existing records and conflict history preserved |
| Resume after Ctrl-C | Six remaining pulls, zero media digests/transfer hashes, one previously copied file skipped |
| Unchanged repeat, either basis | Zero media pulls/digests/hashes, listings only, existing records unchanged |

`_pull_checked` uses the original WAB new-file sequence (successful pull and expected size), with local staging/publication and no extra full-content read. The no-digest-tool case still accepts ordinary media; database digest checking and contact behavior are unchanged. The format-1 migration copies all existing file-row fields transactionally, leaving conflict history intact; the independent synthetic migration/resume tests passed. The implementer recorded successful migration of a *copy* of the 28,372-row real inventory in 0.050 s and preservation of its original fingerprint. That recorded real-copy experiment was not repeated or misrepresented as independent device evidence. No real inventory or source file was opened or written in this review.

**Samsung listing correction (separate):** fingerprint matches the pre-performance baseline exactly; the fallback/error tests pass, and [recorded real-device evidence](T03-T04-real-device-acceptance.md#final-observed-outcome-and-performance-finding--2026-11-30) shows 8/8 database files saved and 29,986 media files enumerated. No performance-correction regression was found in the listing path. The reviewing session previously authored that listing correction; these technical/regression results are not an independent acceptance of its implementation.

**Real performance verdict: pending.** No comparable post-correction original-WAB/corrected transfer timing exists. The earlier 2,792.373 s run, with 28,373 device digests and 28,372 saved files, used the superseded path. It cannot prove the corrected path meets the performance requirement. The independent call-count review passes for ordinary copies, not actual USB throughput. No live capture, benchmark, full verification, or phone commands were run. The next practical check remains the bounded comparable measurement and normal resume/repeat described in the implementer handoff, when authorized; no second full media copy.

## Initial handoff

Correct PVR-01/PVR-02 and the narrow PVR-03 reporting discrepancy without adding any ordinary per-file digest or extra ADB operation; keep the migration, existing bytes, and listing correction intact. Repeat the relevant focused regressions including the reproduced cases, record the new checkpoint, and return for independent review. Keep T05 deferred and actual performance acceptance pending until the authorized comparable measurement and resume/repeat evidence are available. No commits, merges or pushes were made.

## Independent re-review

On 2026-11-30 the reviewers checked the uncommitted correction against Git `690a26b`. The four-file performance diff SHA-256 is `14957ef117d8feeea332ab30ffd91234e3a0d80a8ef4366656596093b68f3346`. The combined six-file diff SHA-256 is `56f73687fd9fadeeb869871a0567335fc3630b7a9f5ecaff08109b50218faf50`. Both match the [implementer checkpoint](T04-performance-correction-prompt.md#review-corrections-2026-11-30).

| Finding | Evidence for closure |
| --- | --- |
| PVR-01 | In explicit verification mode, new and restored fast copies require matching device and local digests before publication. A same-size mismatch leaves the destination unpublished and the run incomplete. A missing checksum tool causes zero pulls. |
| PVR-02 | A prior conflict followed by device-file absence or a failed listing yields an incomplete run with an unresolved-conflict message. The local bytes and conflict history survive with zero media digests or hashes. |
| PVR-03 | Inventory counts match committed rows. An injected failed promotion left six verified rows and one transfer row in both SQLite and the summary. A failed summary query yielded an incomplete run with `inventory_basis = null`. |

The four focused suites listed above passed independently, **358 tests in 8.88 s**, including the nine new regressions. Ruff lint, Ruff format and `git diff --check` passed. The ordinary new-file test recorded seven pulls for seven files, four media-root listings and zero media hashes or device digests. The mixed and resumed cases transferred only remaining new files. An unchanged repeat recorded zero media pulls or hashes.

**Retry reporting (minor, nonblocking).** The manifest's `media.pulls` counts calls to `pull_remote_file`. A synthetic transient disconnect followed by success produced one reported pull and two ADB commands because `_run_adb` retries internally. Interpret the field as logical transfer requests. For the device comparison, use observed ADB commands when reporting physical attempts.

**Samsung listing correction.** A separate reviewer accepted the compatibility fix at two-file diff SHA-256 `119f6f0c05c651c0eaea5b156af47b09f0059bc0964ab1fa6322caf2772411e7`. All 14 listing regressions passed. The recorded device run saved eight of eight database files and enumerated 29,986 media files. [Device evidence](T03-T04-real-device-acceptance.md#final-observed-outcome-and-performance-finding--2026-11-30)

**Subsequent practical acceptance.** A separate reviewer accepted the real transfer comparison after checking the benchmark runner and measurements. On 400 files the original and corrected means were 11.85 s and 11.90 s. The operator chose a fresh full capture because the historical partial inventory and saved media were absent. Both full and repeat runs completed. The repeat skipped all 29,987 media files with zero media pulls or hashes and preserved the first snapshot. [Device results and scope](T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture)
