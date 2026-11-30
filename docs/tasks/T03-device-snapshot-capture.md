# T03 — Capture a device's databases and contacts

**Status:** accepted

**Baseline:** `db9062e` (upstream WAB v0.80, `0ad5ff9`, plus `AGENTS.md`)

**Requirements:** WAB-01 (first increment), capture portions of WAB-06 and WAB-10 (operator clarification 2026-11-29)

## Assignment

Implement the first useful addition to the original WAB: independently save the accessible backup databases and available contacts of an authorized Android device to a timestamped local snapshot. No archive, account choice, or key is needed. The phone's backup files must not be changed.

Read `AGENTS.md`, the relevant sections of [specification.md](../specification.md) (WAB-01, storage layout and WAB-10), and [Implementation Reference](../research/T02/Implementation%20Reference.md), especially WAB-01 and the first implementation increment. These are sufficient; do not reopen the bundle, prior research, or planning discussions. The operator has opted to skip further preliminary device research. This assignment authorizes only the scope below once given to an implementer; no additional design approval is needed for routine choices within it.

## Scope

Add a small subcommand to the existing CLI, using the existing ADB helpers and progress/logging facilities where practical:

```text
wab-archiver capture --root <archive-root> --device <confirmed-device-label>
```

The root is the user's archive collection, not an account archive. Keep the `archive`, `restore`, `update-metadata`, and existing implicit-archive CLI behavior unchanged.

- Reuse WAB's authorized-device connection checks; discover accessible standard and legacy WhatsApp backup directories in shared storage, including the Business layout where present. Do not access private app storage or bypass device permissions. Report observed listing failures and no databases found/saved explicitly; distinguish them from a disconnected/unauthorized phone using the existing connection check where needed. Missing optional roots are normal; no exhaustive permission diagnostics are required at this increment.
- Create one distinct UTC-named snapshot under `sources/<device>/snapshots/` per invocation, a small `device.json`, and a capture log under `sources/<device>/logs/<run-id>/`. Use the operator-confirmed `--device` label if the persistent identity is unavailable; refuse known contradictory identity. The operator keeps one phone connected throughout the run; no automatic reassociation or phone-switch handling is required. Preserve ordinary distinct paths on macOS; rare file/directory ancestor conflicts can remain incomplete with earlier bytes intact.
- Save every discovered regular database file, including rotations, increments, crypt14/15 and other filenames, retaining distinct original paths even if names or content match. Namespace source roots under the snapshot's `databases/`. Do not replace previously saved snapshots.
- Use temporary transfer files and verify successful copies before publication, following the reference's WAB-01 guidance. Record original path, local size/SHA-256, transfer evidence and result in `manifest.json`. Reuse a computed digest where possible; avoid redundant hashing, extra persistent copies, history scans, or a new framework. Unverifiable, changed, or failed transfers must not appear as saved. Preserve other successfully saved files and make an incomplete result explicit.
- Save the valid retrieved contacts in the new snapshot without modifying earlier snapshots. Maintain `sources/<device>/contacts/wa_contacts` as the cumulative known address book: add newly identified contacts and replace only meaningful changed values for reliably identified contacts, retaining omitted/deleted contacts and prior values when incoming ones are missing, empty or placeholders. Merge only the previous cumulative copy and the new valid export, using the existing WAB contact format/reader. Detect provider errors on both output streams, including exit 0; a failed or partial retrieval must leave the cumulative copy unchanged. No account import or Viewer work is required.
- Provide concise progress and a final count of database files discovered/saved, failures, contacts result, snapshot path, and elapsed time. The manifest, log and exit status must agree. `complete` means database/contact capture for this increment, not full WAB-01; media capture is the next task.

Prefer straightforward changes in `wab_archiver/adb_extractor.py` and `wab_archiver/main.py`, with one small capture module if it materially improves readability. The reference identifies existing entry points and pitfalls. Keep new code narrow and readable; no speculative framework.

## Acceptance criteria

- [x] A fake authorized device with two source roots and varied backup filenames is captured without a key or prior archive. Distinct source files are preserved, including equal-content files and colliding basenames (an exceptional ancestor collision may be reported incomplete without overwriting); contacts, manifest and log are produced.
- [x] A repeat capture within the same second creates a separate snapshot. A valid contact update adds new contacts and replaces only meaningful changes in the cumulative address book, preserving omitted/deleted/empty contacts and earlier snapshot bytes; an unsuccessful retrieval leaves the cumulative copy unchanged.
- [x] Focused failure tests cover failed listing, interrupted or corrupt transfer (including same-size corruption), changing database inventory, and failed or partial contact retrieval including provider errors on stderr with exit 0. A missing/disconnected device or no databases found/saved gives a clear unsuccessful result. No false `saved` status; verified files remain usable; incomplete results are explicit.
- [x] The new command dispatches independently from account archiving. Existing ADB and CLI behavior remains covered by the relevant upstream tests; no real personal data or secrets appear in new tests, and no keys or contact contents appear in logs. Local device identifiers in capture logs are permitted.

Use synthetic fixtures and mocked ADB only for this task. Run the relevant focused tests, including `tests/archiver/test_adb_extractor.py` and `tests/archiver/test_cli_and_restore.py`, plus any new tests, and formatting/lint on touched code. Do not run unrelated research, broad benchmarks, or live phone extraction. Do not implement media capture, key handling, account attribution, import, Viewer changes, migration, or performance features outside this scope. Do not commit or push unless authorized.

## Handoff

At completion, update this record with status (`ready-for-review` if the criteria are met), changed components, baseline/diff reference, verification results, and remaining issues. Leave the implementation for independent review; do not mark it accepted yourself.

**Results:** accepted after final independent verification; RR03-01 is closed. See the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29). Actual phone acceptance remains pending.

> **Later change (T04, same uncommitted tree):** `list_remote_database_files` was renamed to `list_remote_tree`. `DATABASE_ROOTS` is now derived from `SOURCE_ROOTS`. The database transfer uses the shared `_pull_verified`/`_publish`, and the digest tool is probed once per run. The manifest gained `database_snapshot_status` and a `media` section, and `scope` now includes `media`. See [T04](T04-cumulative-device-media.md).

### Implementation record (2026-11-29)

**Diff reference.** Uncommitted working tree on `development/whatsapp-rework-2` against baseline `db9062e` (committing was not authorized). Review with `git diff db9062e` plus the untracked files `wab_archiver/capture.py` and `tests/archiver/test_capture.py`. `docs/` files are also untracked; they are planning inputs and this record, not implementation.

**Changed components**

- `wab_archiver/capture.py` (new, ~620 lines): the `capture` run. It validates the label/root, runs the WAB device checks, checks the device association, allocates a unique snapshot and run log, does verified transfers, re-lists after transfer, captures contacts, then writes the manifest and summary.
- `wab_archiver/adb_extractor.py`: `DATABASE_ROOTS` (standard, Business, legacy, legacy Business); `list_remote_database_files` (absent / inaccessible / failed / listed, with an end marker so a partial `find -printf` listing is never treated as complete); `probe_digest_tool` (checks `sha256sum`, then falls back to `md5sum`, against the known empty-input digest); `remote_file_digest`; `pull_remote_file`; `get_device_identity` (`ro.serialno`, manufacturer, model); `transfer_timeout` (120 s + 1 s/MiB); an optional `timeout` on `_run_adb`; `pull_contacts(..., strict=False)`. With strict, provider errors on exit 0 and empty results are rejected before anything is written. The default path is unchanged.
- `wab_archiver/main.py`: `capture` subcommand (`--root`, `--device`, `-v`); added to `_KNOWN_COMMANDS`. It skips `config.toml` auto-detection and is dispatched in `main()` before `args.output`/log creation. The exit status comes from `run_capture`.
- Tests: `tests/archiver/test_capture.py` (new, fake ADB device emulating shared storage). There are also new classes in `tests/archiver/test_adb_extractor.py` and `tests/archiver/test_cli_and_restore.py` (`TestCaptureCli`, plus one injection test).

**Behavior summary**

- Layout: `sources/<label>/device.json`, `snapshots/<YYYY-MM-DDTHHMMSSZ>[-N]/{databases/<root-id>/<relative path>, contacts/wa_contacts, manifest.json}`, `contacts/wa_contacts` (latest), `logs/<run-id>/run.log`. Run id = snapshot name. Early console records are buffered into `run.log`.
- Each file is pulled to `<snapshot>/.partial/`, sized, hashed once locally (SHA-256, plus MD5 only if that is the device tool), and compared with the device digest of the same algorithm. Only then is it published with `os.replace`. Existing paths are never overwritten. Names that collide on macOS (case or Unicode normalization) get a `~N` suffix. `original_path`/`relative_path` are always recorded.
- Entry statuses: `saved`; `unconfirmed` (verified bytes kept, but the file changed or vanished on the device, the after-capture listing failed, or the run was interrupted); `failed` (nothing kept); `missed` (seen but not transferred). The manifest is `in-progress` at start and `complete` or `incomplete` at the end, with `incomplete_reasons`.
- `incomplete` if any entry is not `saved`, a root is `failed`/`inaccessible` before or after, no database files exist, contacts are not saved, or the latest contacts were not refreshed. Exit status: 0 complete, 1 incomplete or not started, 130 interrupted.
- Device association: a new label writes `device.json` (label + identity). A stored non-empty identity field that differs (or is missing now), a case-variant label, or a missing `device.json` next to existing snapshots is refused before any snapshot is created. The same serial under another label only produces a warning.
- The root must already exist (so an unmounted volume is not silently created) and must not be inside the application directory. Labels are limited to `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`. The persistent serial is stored only in `device.json`, not in the manifest or log. Contact contents are not logged.

**Verification** (macOS, Python 3.11.4, pytest 9.2.0, ruff 0.17.6, mocked ADB only; no live device)

- Baseline before changes: `pytest tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py` → 229 passed.
- `pytest tests/archiver/test_capture.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py` → 291 passed.
- `pytest tests/archiver tests/e2e tests/common` → 675 passed.
- `ruff check` and `ruff format --check` on the six touched files → clean.
- Mutation spot-checks (each temporarily applied, then reverted) were each caught by a failing test: skip digest check, skip size check, ignore changed metadata, non-unique snapshot name, no collision suffix, non-strict contacts, no identity check, config prompt for `capture`.

**Acceptance criteria mapping**

- AC1: `TestSuccessfulCapture` covers two roots, nine varied files, equal content, colliding basenames, a nested path, contacts, manifest, log and no writes outside `sources/<label>`. Case-collision and MD5-fallback cases are included.
- AC2: `TestRepeatCapture` covers a frozen clock giving `…Z` and `…Z-2`. The first snapshot's tree digests and the latest contacts are unchanged after a failing second run.
- AC3: `TestFailures` covers failed listing, inaccessible root, interrupted / truncated / same-size-corrupt pull, changing inventory (changed, removed and new file), three contacts failure modes, no digest tool, no databases and Ctrl-C.
- AC4: `TestCaptureCli` covers parsing, required args, no config prompt, `--help`, and `main()` dispatch without archive mode, `setup_logging` or output creation. Upstream ADB/CLI tests pass unchanged.

**Limitations and open points for review**

- Not tested on a real phone (by assignment). Support for `find -printf`, `sha256sum`/`md5sum` and `getprop ro.serialno` is detected at run time and reported as failure, not assumed.
- Conservative choices that may need operator agreement: an `inaccessible` root and an empty address book both make the run `incomplete`. `unconfirmed` files stay on disk, so later import must select by manifest status `saved`.
- `pull_contacts` still has no timeout (upstream behavior, left unchanged), so an unresponsive device can hang the contacts step.
- A hard kill leaves that snapshot's manifest `in-progress` and may leave `.partial/`. Earlier snapshots are unaffected.
- Operator-confirmed additional roots (mentioned in the reference) are not implemented; the task scope lists none.
- User documentation (`README.md`, `docs/archiver/`) has not been updated for `capture`.
- Next task: cumulative media capture (WAB-02).

### Independent review record (2026-11-29)

**Verdict:** `changes-requested`. The [original combined review](T03-T04-review.md) identified R03-04-01, 02, 03, 06 and 07; the operator subsequently narrowed 01/03, clarified 02, and withdrew 06/07 as blockers.

**Checkpoint:** uncommitted T03/T04 implementation against `db9062e` on `development/whatsapp-rework-2`; exact reviewed-source fingerprint and evidence are recorded in the combined review. No implementation code or commits were changed during review.

**Independent verification:** the four focused T03/T04, ADB and CLI test files passed (314 tests); lint/format checks passed on all eight touched Python files. Common snapshot and transfer scenarios work, but additional synthetic probes reproduced incorrect device association, replacement of latest contacts after a partial provider failure, misclassification of inaccessible roots, nested path collisions and identifier logging.

**Remaining work (operator-approved, 2026-11-29):** follow the [correction prompt](T03-T04-correction-prompt.md): keep the simple confirmed-label fallback and known-identity check; give clear connection/discovery errors; save independent snapshot contacts and merge the cumulative copy without deleting known contacts, rejecting incomplete retrieval. Do not implement automatic phone-switch detection, exceptional ancestor-path remapping or device-identifier redaction. Add only focused regression tests, rerun the specified suite/lint, then hand off for independent re-review and the operator's real-phone acceptance check. Implementation-record descriptions above reflect the reviewed checkpoint, not the clarified contact requirements.

### Correction record (2026-11-29)

Implements the operator-approved [corrections](T03-T04-correction-prompt.md) for R03-04-01/02/03. R03-04-06/07 are withdrawn and were not changed.

**Checkpoint:** uncommitted, based on `db9062e` on `development/whatsapp-rework-2` (no commit authorized). It starts from the reviewed checkpoint (fingerprint `b9c18487…434d` re-confirmed before editing). Corrected-source fingerprint: SHA-256 of the `shasum -a 256` output for the nine Python files sorted by path (the eight reviewed files plus `wab_archiver/android_handler.py`): `3d580e20776473f746cd46e7c96841a17678c9c5d15308b7f2aee62bf70e1303`. Review with `git diff db9062e` plus the untracked `wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py` and `tests/archiver/test_capture_media.py`.

**Verification** (macOS, Python 3.11.4, pytest 9.2.0, ruff 0.17.6; synthetic fixtures, mocked ADB, no phone):

- `pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py` → **325 passed** (was 314; 11 new regression tests).
- The contact reader changed, so its existing tests were also run: `pytest tests/archiver/test_android_handler.py` → **57 passed**.
- `ruff check` / `ruff format --check` on the nine touched Python files → clean; `git diff --check` → clean.
- No mutation campaign, broad suite, stress test or benchmark was run (not requested).

**Changes**

- **R03-04-01 (device label).**
  - `_ensure_device_association` refuses only a *known* contradiction, meaning a field present in both `device.json` and on the device with different values.
  - If the serial is unavailable on either side, the run relies on the confirmed `--device` label. A WARNING says so in the log, and `manifest.device.association` is `confirmed-label` (otherwise `serial`).
  - `device.json` is never rewritten. There is no reassociation, transport pinning or phone-switch detection.
- **R03-04-02 (contacts).**
  - The snapshot keeps this run's export unchanged in `snapshots/<run>/contacts/wa_contacts`; earlier snapshots are not touched.
  - `sources/<device>/contacts/wa_contacts` is now cumulative. New `android_handler.merge_contact_exports` identifies a contact exactly as `load_contacts` does: WhatsApp profile or phone entry plus number cleaned by `_clean_phone_number`. The classification was extracted from `load_contacts` into `_contact_row_numbers` with unchanged reader behavior.
  - Merge rules: new contacts are added; a value is replaced only by a meaningful new one (not empty/`NULL`, not the number used as a name); omitted contacts and values are retained. The result is ADB `Row:` lines readable by `load_contacts`, with current-export rows last.
  - Publication is a temporary file, fsync and `os.replace`. An identical result is `unchanged` and counts as success.
  - Strict retrieval rejects provider failures on stdout or stderr even with exit 0 (`_contacts_output_problem`). A failed retrieval, partial retrieval or unreadable cumulative copy leaves the previous copy untouched and makes the run incomplete.
  - The manifest records `contacts.cumulative` (status, added/updated/unchanged/retained).
- **R03-04-03 (connection/discovery).**
  - The start-up checks are unchanged (`check_adb`, `check_device_connected`).
  - If a database or media listing failed, no database was saved, contacts failed or the device was lost, one recheck runs at the end, reusing `_query_adb_devices`. It is recorded in `manifest.connection_recheck`.
  - A disconnected or unauthorized result is placed first in `incomplete_reasons`. A still-connected result leaves the actual listing failure, "no database files found" or the new "no database files saved" as the reported result.
  - Missing optional roots and an unchanged repeat do not trigger the recheck. There is no permission probing or per-file polling.

**Regression tests added:** a repeat with renamed, new, omitted, blank and placeholder contacts, with both snapshot copies unchanged and the cumulative result checked through `load_contacts`. Also: a no-change repeat succeeds; an unreadable cumulative copy is kept; one partial row with a stderr exception and exit 0 is rejected; serial unavailable now; label registered without a serial (later serial accepted, `device.json` unchanged, different model refused); unauthorized device; disconnect mid-capture reported as such; connected but no databases. The existing contact-failure tests were updated to the cumulative semantics.

**Remaining limitations**

- Contact identity is the number per WhatsApp/phone kind, as in WAB's reader. A number whose primary normalized form changes (e.g. `data4` disappears) is treated as a new entry and the old one is retained. The name the reader resolves for each number is corrected as described in the RR03-01 record below.
- Rows the reader cannot attribute to a number are not carried into the cumulative copy; they stay in the snapshot.
- stderr is screened for `error|exception|denied|fail` (case-insensitive). Other stderr text is accepted.
- Real-device behavior is unverified: root access, `find -printf`/digest/`getprop` support, the six-database Note 9 scenario, and contact output.
- `pull_contacts` still has no timeout (upstream).

### Independent re-review record (2026-11-29)

**Verdict:** `changes-requested` for RR03-01 only. See the [focused re-review](T03-T04-re-review.md). The reviewed checkpoint is `db9062e` plus the unchanged nine-file correction fingerprint `3d580e20776473f746cd46e7c96841a17678c9c5d15308b7f2aee62bf70e1303`.

**Verification:** 382 focused/Android-handler tests passed; Ruff lint/format and diff checks passed. A synthetic overlap of the existing phone and WhatsApp contact kinds for one number exposed the remaining failure: a new placeholder masks a known name, and a retained old WhatsApp row can hide a meaningful new phone name. Snapshot bytes remain intact.

**Remaining work:** correct the cumulative reader-visible name for the same recognized number across those row kinds, without changing upstream reader precedence, snapshot exports or matching scope. Add one focused regression and hand off for a short independent check. All other approved T03 corrections are satisfied; do not reopen withdrawn findings. Real-phone acceptance remains pending.

### RR03-01 correction record (2026-11-29)

**Change.** `wab_archiver/android_handler.py` only (plus one test). `merge_contact_exports` still merges per `(kind, first normalized number)`. It then corrects the name that the **unchanged** `load_contacts` resolves for each number (WhatsApp rows over phone rows, later rows over earlier):

- Target name = the new export's name for that number, resolved with the reader's precedence but ignoring blank/`NULL`/number-as-name placeholders. If the new export has no meaningful name for it, the target is the previously known cumulative name.
- The row that the reader resolves the number to receives the target name. As a result, a new WhatsApp placeholder no longer hides a known phone name, and a retained older WhatsApp name no longer hides a newer meaningful phone name.
- Within one export, the reader's WhatsApp-over-phone precedence is kept.
- Snapshot exports, the reader and the matching scope (exact normalized number, no fuzzy matching) are unchanged.
- `added`/`updated`/`unchanged`/`retained` counts are now computed from the final rows, so a retained row whose name was corrected counts as `updated`.

**Checkpoint:** uncommitted, `db9062e` on `development/whatsapp-rework-2`. Nine-file fingerprint (method as above): `c7dfaa8b6c151d867db93a1a84d5c8008a7151b2af764bb2949bd21d93fcf0e3`. Since the re-reviewed checkpoint `3d580e20…1303`, only `wab_archiver/android_handler.py` and `tests/archiver/test_capture.py` changed; the accepted T04 media code (`capture.py`, `media_inventory.py`, `test_capture_media.py`) and the other files are untouched.

**Verification** (macOS, Python 3.11.4, pytest 9.2.0, ruff 0.17.6; synthetic, mocked ADB, no phone):

- `pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py tests/archiver/test_android_handler.py` → **383 passed** (382 plus the new regression).
- Ruff lint/format on the nine touched Python files and `git diff --check` → clean.
- New regression `TestCumulativeContacts::test_effective_name_across_whatsapp_and_phone_rows_of_one_number` covers both overlaps:
  - a known phone name followed by a WhatsApp number-as-name row for the same number;
  - an older WhatsApp name followed by a newer phone name for the same number.
  It also checks that the second snapshot keeps its raw export and that a third identical run is `unchanged`. With only the new name-correction loop disabled, the test fails (`'10000000006' == 'Test Person P'`); with it, the test passes.

**Remaining limitations:**
- One phone row whose `data4` and `data1` normalize to two different numbers carries a single name. If those numbers need different names from other rows, the correction runs a bounded number of passes and may leave one of them with the other's name.
- A known number that stops being covered (its row's `data1` replaced by a different meaningful value) is not re-added.
- Real-phone contact output remains unverified.

### Final independent acceptance (2026-11-29)

**Verdict:** `accepted` for the agreed synthetic scope. RR03-01 is resolved by the cumulative reader-visible name correction and the focused cross-kind regression. The operator instructed proceeding with the two documented rare contact limitations; raw snapshot exports are retained.

**Checkpoint and verification:** baseline `db9062e`, final nine-file SHA-256 fingerprint `c7dfaa8b6c151d867db93a1a84d5c8008a7151b2af764bb2949bd21d93fcf0e3`; the authorized combined Git checkpoint introduces this final acceptance record. Independent combined suite: **383 passed** (including all 57 Android-handler tests), Ruff lint/format and diff checks clean. See the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29) for evidence.

**Remaining work:** no further T03 synthetic correction is requested. Actual phone/volume acceptance is still outstanding; the next architect assignment is WAB-03/04 planning, not further capture implementation.
