# Independent review — T03 and T04

**Date:** 2026-11-29

**Baseline:** `db9062e0a39fc27a66ff9a42d72c64d47fde787d` (`development/whatsapp-rework-2`, uncommitted implementation)

**Scope:** T03/T04, WAB-01/02 and capture-related WAB-10. Review of the tracked diff and all four untracked implementation/test files; no implementation changes.

> Follow-up complete: both tasks are accepted for the synthetic capture scope. See the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29). The findings and operator decisions below are retained as review history.

## Operator disposition (2026-11-29)

The operator narrowed the correction scope after discussing the review. The original findings and verification below remain the historical evidence; their original suggested remedies are not all required. The [correction prompt](T03-T04-correction-prompt.md) and updated [specification](../specification.md) define the active work.

| Finding | Decision |
| --- | --- |
| R03-04-01 | **Narrowed.** Use the existing operator-confirmed `--device` label if persistent identity is unavailable, and refuse known contradictory identity. No new automatic reassociation, session-pinning, or phone-switch handling; one phone is kept connected during the run. |
| R03-04-02 | **Retained and clarified.** Reject partial/provider-error retrieval. Each valid snapshot retains its own address book; the device-level copy accumulates new contacts and meaningful changes without deleting known contacts or replacing known values with missing/empty ones. |
| R03-04-03 | **Narrowed.** Use the existing connection check and a simple explicit error for a disconnected/unauthorized phone, failed discovery, or no databases found/saved. Do not confuse these cases or report zero new media as failure. Do not investigate ambiguous-parent permissions unless an actual root-access problem is encountered on the phone. |
| R03-04-04 | **Retained.** Record the local integrity failure before an independent device-digest operation can fail; preserve the fast path. |
| R03-04-05 | **Retained.** In explicit full verification, report unindexed local media for which verification evidence is unavailable. Preserve bytes; no new recovery framework or routine local-tree scan. |
| R03-04-06 | **Withdrawn as a blocker.** Rare file/directory ancestor conflicts may remain explicitly incomplete without overwriting existing bytes. Ordinary distinct-path/basename preservation remains required. |
| R03-04-07 | **Withdrawn.** Device identifiers are allowed in local capture logs; secrets and real-log commits remain prohibited. |
| R03-04-08 | **Withdrawn.** Approximate reported payload bytes are sufficient; additional retry and USB wire-level accounting are not required. |

Complete the remaining work with small changes and focused regression tests. Do not reopen withdrawn findings, repeat the mutation campaign, or undertake new research. The operator plans the real-phone acceptance check after corrections and focused independent re-review.

## Original findings (highest severity first; historical)

**R03-04-01 — High — Device association can silently mix different devices (T03/T04).** `wab_archiver/capture.py:200-211,978-985`, `wab_archiver/adb_extractor.py:526-535,552-555,598-610`. The identity comparison ignores empty stored fields and never learns a subsequently available serial. Also, the initial authorized-device/identity check does not bind subsequent ADB calls to that device. In a synthetic sequence with an unavailable serial followed by two different available serials (same model), all three runs returned 0, the stored serial remained empty and the final log claimed a match. In a separate simulated reconnect immediately after identity retrieval, the second device's database was marked `saved` under the first device's identity, with exit 0. Keep the confirmed device bound for the session; handle newly available or uncertain identity explicitly rather than claiming an established match. Add both repeat-association and reconnect regression tests.

**R03-04-02 — High — Partial contacts can replace the previous valid export (T03).** `wab_archiver/adb_extractor.py:362-374,387-423`, `wab_archiver/capture.py:448-476`. Strict validation inspects stdout only. A synthetic query returning one partial contact row, a provider exception on stderr and exit 0 was accepted; the run and contacts were marked complete/saved and the previous two-row latest export was replaced. Detect provider failures on both output streams before publication and test this case (the existing provider-error tests exercise stdout).

**R03-04-03 — High — An inaccessible root can be reported as absent (T03/T04).** `wab_archiver/adb_extractor.py:548-568`, `wab_archiver/capture.py:50,939-943,1121-1126`. The initial `! -e` test cannot distinguish a missing path from failure to search an ancestor; it runs before the permission checks. The actual probe script, exercised with a local POSIX shell and a synthetic existing directory under an unsearchable parent, returned `absent`, no entries and no error, although `stat` failed with `PermissionError`. Both capture phases treat `absent` as successful scope. Establish absence rather than infer it from an unsuccessful existence check; report permission/unknown scope as incomplete. Test the probe decision itself, not just the fake device's preselected markers. Android-specific behavior remains unverified.

**R03-04-04 — High — A failed device digest can discard a detected local integrity failure (T04).** `wab_archiver/capture.py:710-728,679-696,648-656`. Full verification hashes the local copy but requests the device digest before comparing the local SHA-256 with the inventory. With same-size local corruption and preserved mtime, combined with a failed remote digest, the verification run returned 1 with one error, no conflict and inventory state `ok`. The next ordinary capture returned 0, skipped all seven media files and performed no local rehashes. Persist the local mismatch before attempting the independent device comparison; check available local evidence even when the remote digest is unavailable. Add a full-verify/remote-failure/fast-repeat regression.

**R03-04-05 — High — Full verification misses published bytes outside its inventory (T04).** `wab_archiver/capture.py:781-792,581-618,636-638,826-845`. Publication precedes inventory persistence, yet `--verify-media` enumerates only device entries and indexed retained rows. A synthetic inventory write failure after publication left a verified local file without a row. After that file disappeared from the fake phone, full verification returned 0 without hashing or reporting the retained file (zero local-only checks/errors/conflicts). A hard interruption before the batched commit can leave the same state. Preserve recoverable path provenance and/or explicitly check unindexed local files in full mode, reporting missing evidence rather than complete verification. Keep the ordinary unchanged fast path free of full-content scans. Also label retained files under unavailable roots as not remotely confirmed, not necessarily absent as in `capture.py:1176`.

**R03-04-06 — Medium — Collision allocation ignores occupied ancestor paths (T03/T04).** `wab_archiver/capture.py:87-97,322-327,356-365,740-761`. The uniqueness set checks full normalized filenames but not their directory prefixes. With three distinct synthetic database paths `A.db`, `a.db` and `a.db~2/child.db`, the suffix allocated to the second file occupied the third file's parent, so only two were saved and the run returned 1. A media repeat likewise could not add a new nested file when a previously captured file at its parent path had disappeared from the device: one error, no copy, earlier bytes intact. Allocate unambiguous paths accounting for both file and directory components, including retained media; reserve the original root/path mapping and preserve prior bytes. Add nested and repeat-collision tests.

**R03-04-07 — Medium — The capture log can expose the persistent device identifier (T03).** `wab_archiver/adb_extractor.py:154-157`, `wab_archiver/capture.py:128-150`, `tests/archiver/test_capture.py:59-60,227`. The reused connection check logs the transport serial, which is buffered into the capture log. The current test uses different values for the transport and persistent serial, masking the case when they coincide. Setting them equal in the synthetic device resulted in the persistent serial appearing in `run.log`, contrary to the implementation record and the reference's sensitive-identifier guidance. Redact it for capture while preserving upstream behavior; test coincident serials.

**R03-04-08 — Medium — Transfer byte totals omit earlier retry attempts (T04).** `wab_archiver/adb_extractor.py:465-499`, `wab_archiver/capture.py:302-307,658-660,784-785,812-813`. A retried pull overwrites its staging file; capture counts only the successful final file or remaining partial file. A synthetic transient failure writing five bytes before a successful retry produced 111 media payload bytes in the mock, but `bytes_transferred` was 106 and the run returned 0. Account for attempted payload across retries and describe what the counter measures; do not claim USB wire-level measurements. Add a retry accounting test.

## Verification performed

- Inspected `git diff db9062e` for `wab_archiver/adb_extractor.py`, `wab_archiver/main.py`, and the corresponding ADB/CLI tests; read untracked `wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py`, and `tests/archiver/test_capture_media.py`. The reviewed scope is capture, not account selection, key handling, archive import or Viewer changes.
- `python -m pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py -q` — **314 passed in 6.50s**. macOS, Python 3.12.13, pytest 9.2.0; isolated environment prepared offline (cached native dependency wheels were available for 3.12, not the implementer's 3.11).
- Ruff 0.17.6: `ruff check --no-cache` and `ruff format --check --no-cache` on all eight reviewed Python files — **passed**, eight files already formatted. `git diff --check db9062e` passed.
- The existing tests meaningfully exercise the ordinary T03 scenarios: varied databases, equal-content files, separate same-second snapshots, rejection of corrupt/truncated pulls, changed listings, the supplied contact failure modes and independent CLI dispatch. The existing T04 tests exercise cumulative storage, conflicts, missing/removed media, interruption, and successful database snapshots despite media failures. The unchanged-repeat test checks actual mocked media pull/digest calls and saved-file hash calls (all zero), and full verification detects metadata-invisible differences when the other evidence is available. Relevant upstream ADB and CLI tests passed. These successes do not cover the combined-failure and path-scope gaps above.
- Additional focused, temporary synthetic probes reproduced the eight findings above, using the existing fake device, mocked failures, and one local shell permission check. No production code was mutated and no real phone or private backup was accessed. No mutation campaign or unrelated suite was repeated.

**Reviewed checkpoint:** no implementation commit exists. SHA-256 of the `shasum -a 256` output for the eight reviewed Python files, sorted by path: `b9c184873a2dc5c548fb5123cc7ec2b00fb09b6a423ebc72cf0b5ec64580434d`.

## Verdicts and handoff

| Task | Verdict | Remaining acceptance work |
| --- | --- | --- |
| [T03 — Device snapshot capture](T03-device-snapshot-capture.md) | `changes-requested` | R03-04-01/03 as narrowed above; R03-04-02 including the clarified cumulative contact behavior. |
| [T04 — Cumulative device media](T04-cumulative-device-media.md) | `changes-requested` | R03-04-04/05 plus inherited T03 corrections. Maintain the demonstrated unchanged fast path. |

Use the [operator-approved correction prompt](T03-T04-correction-prompt.md) in a separate implementation session, then run the focused suite and lint/format checks and hand off for a short independent re-review of that scope. R03-04-06/07/08 no longer affect either verdict. The successful ordinary synthetic scenarios do not establish WAB-01/02 acceptance while the active corrections remain.

**Real-device acceptance remains separate and unverified:** capture of all available databases (six expected in the known Note 9 scenario), shared-storage root access and actual `find`/digest/identity capabilities, metadata stability, behavior on the archive volume, and first/repeat duration and transfer payload measurement. No new preliminary research is required by this review, and no real-device acceptance or measured USB performance is claimed.
