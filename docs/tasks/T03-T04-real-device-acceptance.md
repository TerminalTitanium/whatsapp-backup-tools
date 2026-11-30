# T03/T04 — Quick real-device acceptance

**Current status.** `accepted` on 2026-11-30 for the bounded real transfer comparison, the operator-selected fresh capture and its unchanged repeat. [Measured results](#corrected-transfer-and-fresh-capture)

**Baseline:** `690a26b` on `development/whatsapp-rework-2`.

**Operator-confirmed destination:** `~/whatsapp-archive`, device label `samsung-note9`. The intended source location was unused at preflight. The existing archive directories are not being migrated or modified.

## Assignment

Check the accepted [T03/T04 capture implementation](T03-T04-re-review.md#final-combined-result-2026-11-29) on the operator's actual Samsung and intended archive volume. This is a short operational check, not another research stage or code review.

Use the current project environment, the operator's connected authorized phone, confirmed existing archive root outside the Git checkout, and intended device label. Preserve all existing data. A genuine first capture needs a previously unused source location; if data is already present, report that fact rather than deleting it or making an unnecessary duplicate. Ask the operator only for missing device/root/label information.

## Procedure

1. Confirm the checkout, authorized connection and archive volume. Run the normal command once:

   ```text
   wab-archiver capture --root <archive-root> --device <label>
   ```

2. When the first capture finishes, run exactly the same command once more, with the same phone and no deliberate changes to its data. Record any natural changes that prevent an unchanged-repeat comparison.
3. Read the two run summaries/manifests and existing inventory evidence. Confirm distinct snapshots, presence of the first snapshot after the repeat, database discovery/saved counts, contact capture/cumulative update, actual media/root results, and consistency of manifest/log/exit status. Check the reported digest capability and metadata-based repeat behavior using the capture evidence; do not run a separate exhaustive device audit.

**Expected result:** All available database files are saved (six in the known Note 9 scenario, not a hardcoded count). Contacts and media are retained; absent optional roots are normal. An unchanged repeat creates a new snapshot with zero new media transfers and no full-content hashing of unchanged media. Report discrepancies or incomplete results explicitly, including unstable metadata or inaccessible roots.

Keep the work to these two runs and brief result inspection. A large first transfer can take time; report progress if it is slow, not extra benchmarks. If the operator stops the run or a concrete blocker prevents meaningful completion, preserve the data and report the partial result. No `--verify-media`, manual bulk hashing, test-suite reruns, artificial phone changes, decryption/import, code corrections or renewed research.

## Handoff

Append a short results section to this record (one table plus any concrete problems):

- Actual Git checkpoint, archive filesystem type, and observed root/digest capability.
- Per run: database discovered/saved counts, contacts outcome, media discovered/copied/skipped, payload bytes, media digest/rehash counts, conflicts/errors, stage/total durations and final status.
- Whether the unchanged repeat and earlier-snapshot retention checks passed, or why they could not be established. State the practical verdict and any narrow follow-up needed; leave existing synthetic acceptance intact.

Keep real backup contents, keys, contact details and raw private logs outside the repository. Do not commit, merge or push. Leave successful captures available for the subsequent offline work.

## Results — 2026-11-29

**Environment:** actual Git checkpoint `690a26b` on `development/whatsapp-rework-2`, macOS, Python 3.11.4, local APFS archive volume (about 44 GiB available at preflight). The new archive root `~/whatsapp-archive` was created with owner-only permissions (`0700`); `sources/samsung-note9` was previously unused. The two runs used the identical normal CLI invocation from this checkout, `python3 -m wab_archiver capture --root ~/whatsapp-archive --device samsung-note9`, because the installed console script was not on `PATH`. One authorized ADB device was present (Samsung `SM-N960F`); both runs used serial association and reported a connected device on the failure recheck. No deliberate changes were made to the phone.

| Evidence | First capture | Repeat capture |
| --- | --- | --- |
| Snapshot (UTC) | `2026-11-29T184204Z` | `2026-11-29T185421Z` |
| Database files discovered / saved / unconfirmed / failed / missed | 0 / 0 / 0 / 0 / 0 (listing failed) | 0 / 0 / 0 / 0 / 0 (listing failed) |
| Snapshot contacts | Saved, 1,931 export rows | Saved, 1,931 export rows |
| Cumulative address book | Updated: 939 added, 939 total | Unchanged: 939 unchanged, 939 total |
| Media discovered / copied / skipped | 0 / 0 / 0 (listing failed) | 0 / 0 / 0 (listing failed) |
| Saved source payload: databases / contacts / media | 0 / 283,260 / 0 bytes | 0 / 283,260 / 0 bytes |
| Media device digests / local rehashes | 0 / 0 | 0 / 0 |
| Media file conflicts / processing errors | 0 / 0 | 0 / 0 |
| Root listing failures / total incomplete reasons | 3 / 4 | 3 / 4 |
| Startup + database stage / contacts + snapshot finalization | 0.561 s / 2.059 s | 0.655 s / 1.947 s |
| Media stage / total elapsed | 0.195 s / 2.832 s | 0.159 s / 2.776 s |
| Manifest / log / process exit | `incomplete` / `INCOMPLETE` / 1 | `incomplete` / `INCOMPLETE` / 1 |

Stage times before the media phase are derived from the run-log timestamps; media and total times come from the manifests. Saved payload is source-file bytes, not USB protocol traffic or the additional cumulative contact copy. Both manifests, log summaries and exit codes agree.

- **Observed root/digest capability:** on both runs, `whatsapp`, `whatsapp-business` and `legacy-whatsapp-business` database/media roots were absent. The `legacy-whatsapp` database listing (including its post-check) and media listing failed with `find: bad arg '-printf'`. This is an observed command-compatibility failure, not evidence that those directories are empty. The SHA-256 capability probe succeeded (`sha256sum`); no database or media file was discovered to exercise content-transfer verification.
- **Repeat and retention:** two distinct snapshots exist. The first snapshot's manifest and saved contact export retained their size, modification time and inode across the repeat; its log is still present. Both contact exports have the same reported SHA-256 and were present locally at the recorded size. The cumulative contact file retained its metadata and the repeat added or updated no contacts. Inventory format 1 contains zero media records and zero conflicts, both before and after the repeat. No actual media transfer, metadata skip or unchanged-media hashing behavior could be established; natural database/media changes could not be assessed. The zero media counts must not be interpreted as a successful unchanged-repeat media capture.

**Practical verdict:** real-device acceptance is not passed. Contact capture, retention of the first partial snapshot, and consistent reporting of incomplete results passed. A narrow follow-up is needed in the shared tree-listing implementation (`wab_archiver/adb_extractor.py`, `list_remote_tree`) to support this device without relying on its unsupported `find -printf` option, then repeat real-device acceptance in the same archive/device location while retaining both partial snapshots. The existing synthetic acceptance of T03/T04 is unchanged. No code corrections, additional device audit, full hashing, imports, test-suite reruns, commits, merges or pushes were performed. Both partial captures and their private logs remain outside the repository; the prior archive directories were left untouched.

## Operator-authorized compatibility follow-up

The operator requested using another command after the initial listing failure. Scope is limited to compatible file enumeration and the normal capture/repeat in the existing archive; all previously saved snapshots and media must remain intact. Baseline: `690a26b`. A read-only probe on the connected Samsung confirmed that batched `find -exec stat` emits size, whole-second modification time and path for all eight database-directory files (75,273,840 bytes), without stderr or an incomplete listing. The implementation retains the primary listing command on devices where it works and uses the compatible alternative only for an explicit unsupported-`-printf` diagnostic. Genuine listing errors still fail the capture.

**Implementation checkpoint (uncommitted):** `wab_archiver/adb_extractor.py` and `tests/archiver/test_adb_extractor.py`; SHA-256 of `git diff --no-ext-diff 690a26b -- wab_archiver/adb_extractor.py tests/archiver/test_adb_extractor.py`: `f50bb6cafa58dfbf9c0cc0101c1d844d392d89f838f0f02b3c1078f0faf493f3`. Focused regression verification (`tests/archiver/test_adb_extractor.py::TestListRemoteTree`, `tests/archiver/test_capture.py`, `tests/archiver/test_capture_media.py`) passed: 75 tests. Ruff lint, format and `git diff --check` passed. Tests cover both stderr/nonzero and stdout-only unsupported-option diagnostics, literal paths with whitespace, retention of the normal listing path, non-compatibility errors, and rejection of partial fallback output with stderr. Real-device capture/repeat follows; independent review of the correction remains pending.

**First correction attempt:** snapshot `2026-11-29T191551Z` saved and confirmed all eight discovered database files (75,273,840 bytes), saved the contact export and kept the cumulative address book unchanged. The database snapshot was complete. Media enumeration failed with `find: exec stat: Argument list too long`; overall status was incomplete (exit 1, about 6.7 s). This snapshot is retained. The fallback was therefore refined to a null-delimited `find`/`xargs` pipeline with bounded argument count and size and `pipefail` to propagate either command's failure. A read-only compatibility probe on the real media tree enumerated 29,983 valid file records (13,585,943,255 bytes) in 15.635 s, with a completion marker and no stderr; shell pipeline failure propagation was confirmed.

**Current implementation checkpoint (supersedes the first correction):** same two files, Git baseline `690a26b`, source/test diff SHA-256 `119f6f0c05c651c0eaea5b156af47b09f0059bc0964ab1fa6322caf2772411e7`. The focused tests now pass 76 cases, including rejection of nonzero fallback pipeline output; Ruff lint/format and `git diff --check` pass. No commit was made. Metadata of the three existing snapshots was recorded before the next run; all source data must remain in the existing archive. The normal first media capture and its unchanged repeat are next.

**Operational run started (2026-11-30 local time):** snapshot `2026-11-29T211052Z` has a complete database snapshot (8/8 verified files and contacts saved); the corrected listing discovered 29,986 media files. The normal first transfer is running. Its log is in the archive's `sources/samsung-note9/logs/2026-11-29T211052Z/run.log`; the same capture command is scheduled to run once more automatically only after a successful first run. Do not start an overlapping capture into this device directory.

**Operator stop request (2026-11-30 local time):** the operator requested stopping the running capture. Monitoring was stopped, and sending the normal terminal interrupt (Ctrl-C) to the capture session was rejected by the approval gate (`rejected by user`). No alternate termination was attempted. At the last read-only observation, 27,200 of the 29,986 listed media files were committed in the inventory (13,021,650,374 bytes); no conflict rows, capture-log errors or warnings were observed. The last progress milestone was 27,000/29,986 (90%); the database snapshot and contacts were already saved. No final exit was recorded and no repeat run had started at that observation. The process may still run, including its previously scheduled repeat if the first run finishes successfully. Do not claim that it was stopped or that real-device acceptance passed. Preserve all saved data, and inspect the current manifest/log state before any future run. The correction remains uncommitted and awaits independent review.

## Final observed outcome and performance finding — 2026-11-30

Subsequent read-only inspection established that the bounded-listing run finalized with `incomplete`, exit 1, after the device disconnected (`adb: no devices/emulators found`; connection recheck: `no device connected`). The conditional repeat did not start. No new capture or termination was attempted. All three earlier snapshots retained their recorded file sizes, modification times and inodes (14 recorded files in total).

| Evidence | Bounded-listing run, `2026-11-29T211052Z` |
| --- | --- |
| Database files discovered / saved | 8 / 8 (75,273,840 bytes; complete database snapshot) |
| Contacts | Saved; cumulative address book unchanged |
| Media discovered / copied / skipped / not processed | 29,986 / 28,372 / 0 / 1,614 |
| Reported media transfer payload | 13,337,705,304 bytes |
| Media device digest calls / saved-copy rehashes | 28,373 / 0 |
| Inventory files / recorded sizes / conflicts | 28,372 / 13,337,616,978 bytes / 0 |
| Media processing errors | 1 (device disconnected) |
| Media stage / total elapsed | 2,792.373 s / 2,797.639 s |
| Final result | `incomplete`; log `INCOMPLETE`, exit 1; no repeat |

The media stage lasted about 46 min 32 s (reported average payload rate 4.56 MiB/s). The manifest's reported payload and aggregate inventory sizes differ by 88,326 bytes; these are recorded separately without a new data audit. The compatibility listing itself succeeded; the separate metadata-only probe took 15.635 s. Ordinary new-file capture still invokes `_pull_verified` in `_MediaCapture._new_file`, doing an `adb pull`, a local full-content read and a separate device digest per file. The earlier synthetic unchanged-repeat checks did not establish new-file transfer performance. This is the concrete performance finding, not a reason to repeat the full transfer or hash the saved collection again.

The operator clarified [WAB-02](../specification.md#wab-02-cumulative-device-media) on November 30: ordinary initial/resumed/new-media transfers must use the existing fast transfer path without mandatory per-file device digests or redundant full-content verification. Preserve existing verified inventory records and prior media. The planned [performance correction](T04-performance-correction-prompt.md) and [independent review](T04-performance-review-prompt.md) govern the next work, including a bounded, comparable real transfer measurement against original WAB. Database verification remains unchanged. Real performance/unchanged-repeat acceptance is not passed. This observation updates the runtime state only; no further implementation, testing, capture or Git operation was performed.

## Corrected transfer and fresh capture

On 2026-11-30 one connected Samsung matched the persisted device identity. The archive and benchmark scratch directory were on the same APFS volume with 29 GiB available. No capture process was active. At `~/whatsapp-archive/sources/samsung-note9` the device registration remained. The media, snapshot, log and contacts directories contained no capture payload, and the inventory was absent. The operator explicitly selected a fresh full capture there followed by an unchanged repeat. The historical 28,372-file inventory was unavailable for a resume test.

### Comparable transfer timing

At the [reviewed six-file checkpoint](T04-performance-review.md#independent-re-review), media discovery took 17.041 s and five ADB shell commands across four roots. The legacy WhatsApp root contained 29,987 files. The other three roots were absent. SHA-256 capability detection took 0.066 s separately. A seeded sample (20261130) selected 400 files totaling 190,134,298 bytes. Each timed pass transferred that same ordered sample into an empty private directory on the archive volume. Setup, discovery, bookkeeping and removal of temporary copies were outside transfer timing. A 20-file warm-up took 0.602 s.

| Transfer path | Elapsed per pass | Physical ADB pulls per pass | ADB shell commands per pass | Local file hashes per pass |
| --- | --- | ---: | ---: | ---: |
| Original WAB new-file pull and size check | 11.694 s, 12.003 s | 400 | 0 | 0 |
| Corrected pull, size check and publication | 11.712 s, 12.087 s | 400 | 0 | 0 |
| Former verified transfer and publication | 37.495 s | 400 | 400 | 400 |

Pass order was original, corrected, corrected, original, then the verified reference. The corrected mean of 11.900 s was 0.4% above the original mean of 11.849 s, within the observed run-to-run spread. The corrected transfer stage was 3.15 times as fast as the verified reference on this sample. All passes succeeded. Temporary media copies were removed when each pass completed.

### Fresh capture and unchanged repeat

Both runs used the same checkout, phone, APFS destination and normal CLI command. The three optional roots were absent. The legacy WhatsApp database and media roots were listed successfully. Both runs used `sha256sum` for database transfer verification.

| Evidence | Fresh capture | Immediate repeat |
| --- | ---: | ---: |
| Snapshot (UTC) | `2026-11-30T103116Z` | `2026-11-30T104846Z` |
| Database files discovered / saved | 8 / 8 | 8 / 8 |
| Saved database bytes | 75,273,840 | 75,273,840 |
| Contacts export rows / bytes | 1,931 / 283,260 | 1,931 / 283,260 |
| Cumulative contacts | 939 added | 939 unchanged |
| Media discovered / copied / skipped | 29,987 / 29,987 / 0 | 29,987 / 0 / 29,987 |
| Reported media pulls / payload bytes | 29,987 / 13,546,663,692 | 0 / 0 |
| Media device digests / local rehashes | 0 / 0 | 0 / 0 |
| Media conflicts / errors / not processed | 0 / 0 / 0 | 0 / 0 / 0 |
| Media stage / total elapsed | 1,021.388 s / 1,026.445 s | 16.276 s / 21.340 s |
| Manifest / final log result / CLI exit | `complete` / `COMPLETE` / 0 | `complete` / `COMPLETE` / 0 |

After the repeat, all 29,987 media files retained their inodes, sizes and modification times. All 29,987 inventory rows retained their field values, including the transfer-and-size verification basis. The ten files of the first snapshot, its log and the cumulative contacts file retained their recorded metadata. Both snapshots recorded the same database and contact digests. The local media file sizes totaled 13,546,663,692 bytes.

A separate reviewer checked the benchmark runner, measurements, finalized run summaries and before/after metadata, and accepted the bounded comparison, fresh capture and unchanged repeat. The full runs used ordinary size-checked copies. Recovery of the absent historical inventory was outside the operator-selected run. Interrupted capture and resume remain covered by the focused synthetic regressions.
