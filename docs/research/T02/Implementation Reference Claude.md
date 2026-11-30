# Implementation Reference

**Status:** ready-for-review. Consolidated reference, 2026-11-29.

**Assignment:** [Consolidation Prompt](../T02/Consolidation%20Prompt.md).

**Baseline:** upstream WAB v0.80 `0ad5ff9`. The application code on `development/whatsapp-rework-2` is identical (only `AGENTS.md` differs). All `file:line` references point to this code.

**Requirements:** WAB-01 to WAB-10 (`dbe28df:docs/specification.md`).

**Inputs:**

- [T01 audit](../T01/Previous%20Implementation%20Audit.md).
- Stage 0 research in Git object `34c2894`.
- The final task records of that research, in `ddab1b5:docs/tasks/`.

**Evidence status:**

- The Stage 0 baseline audit was accepted with qualifications.
- The extraction report was revised after review and has not been re-reviewed.
- The other three reports were returned with changes requested. The review did not accept their recommendations on automatic attribution, increment pairing, key verification, migration, `file_hash` matching or report provenance.

This reference keeps the code facts, applies the review's qualifications, and treats the remaining recommendations as options.

**Tags:**

- **[obs]** marks a synthetic Stage 0 observation.
- **[asm]** marks an assumption not verified on a real device or real data.
- Untagged statements are read from the code.

No device, backup, key or Mac application data was examined.

## Direction

Treat upstream WAB as the product and add a thin workflow around it:

- **Capture.** A new `capture` command copies everything from the phone into an immutable `sources/` tree. It needs no key and does not touch any working archive.
- **Import.** The existing `archive` flow runs once per account on working copies of the selected snapshot files, with a single media root.

Change upstream code only where a requirement fails today. Do not build any of the following:

- publication staging;
- content-addressed versions;
- message ledgers;
- migration code.

Every working archive can be rebuilt from `sources/`, and that rebuild is the recovery path. Where a fact about real devices or data is unknown, mark the result incomplete, leave it pending, or ask the operator. Never guess.

## Requirement Map

### WAB-01. Extraction from Android

**Reuse:**

- `check_adb` and `check_device_connected` (`adb_extractor.py:39`, `113–201`).
- `_run_adb` with its retries (`421–456`) and `_classify_adb_error` (`459–469`).
- The contacts query in `pull_contacts` (`342–385`). Its output is the format that `load_contacts` reads.
- `setup_logging` (`main.py:263–289`), `ProgressReporter` and `shared/db.sanitize_filename`.

**Gaps:**

- Databases come from one fixed directory (`adb_extractor.py:15–21`).
- Only one base and one increment generation are kept; other files are skipped silently (`234–295`).
- All retrieved files go to a temporary directory that is deleted at exit (`main.py:2834–2835`).
- The media pull needs the key: decryption (`2845`) runs before the pull (`2847`) and exits when no key is given (`2530–2532`).

**Change:** add a `capture` command that never asks for a key and never opens an archive.

- **Roots.** Probe a fixed list of candidate roots:
  - `/storage/emulated/0/Android/media/com.whatsapp/WhatsApp/` (in the code);
  - the Business root `…/com.whatsapp.w4b/WhatsApp Business/` (in the code);
  - the legacy `/storage/emulated/0/WhatsApp/` and `/storage/emulated/0/WhatsApp Business/` [asm].
- **Root states.** Classify `Databases/` and `Media/` separately as present, empty, absent, inaccessible or failed. If no root is found, the capture has failed.
- **Databases.** Save every regular file in each `Databases/`. Use the name patterns (`adb_extractor.py:259–262`) only to label files.
- **Storage layout.** Store each file as `databases/<root-id>/<name>`. This keeps the consumer and Business `msgstore.db.crypt15` apart, and keeps duplicate content stored twice.
- **Transfer check, per file:**
  1. Pull to a temporary name and check the size.
  2. Compare a device digest with a local digest of the **same** algorithm. Prefer `sha256sum`, then `md5sum` against a local MD5. Upstream probes MD5 only (`404–418`).
  3. Rename to the final name.
  4. Record the local SHA-256 separately.

  If no comparable digest is available, keep the bytes as `unverified` and mark the capture incomplete. Never report such a file as saved.
- **Set check.** List each `Databases/` again after the phase. Any difference makes the capture incomplete.

**Avoid:**

- **Size-only checks.** `adb pull` has no end-to-end check, and a killed pull leaves a truncated file under its final name. The upstream size check (`699–707`) accepted a same-length corrupted copy [obs].
- **Decryption as a transfer check.** wa-crypt-tools 0.1.0 only logs a GCM tag mismatch, and WAB never shows that log [obs].
- **`find -printf`** (`476`). Stage 0 reports from AOSP sources that it needs Android 11. The Galaxy Note 9 ends at Android 10 [asm], so list with `stat -c` instead.
- **Uncaught listing errors.** A non-zero `find` exit raises an error that `main.py:2871` does not catch.
- **Unsafe quoting.** Remote paths are double-quoted (`476`, `503`), so `$` and backticks expand. Use `shlex.quote`.
- **The 120-second timeout** (`35`). Large pulls can exceed it on USB 2. Scale it with the file size.
- **Silent contacts failures.** `content query` reports errors on stderr and exits 0, and `pull_contacts` writes whatever came back (`377`). Record the contacts as failed or empty; this does not block the database capture.
- **`adb get-serialno`** (`388–401`). It returns the transport serial, which changes between USB and Wi-Fi.
  - Use `getprop ro.serialno` [asm: readable], falling back to the USB serial.
  - Store only a derived hash in `device.json`, with the operator's label as the folder name.
  - Stop if the model does not match.
- **APFS name collisions.** APFS ignores case and normalization, and `os.path.exists` matches variant names [obs]. On a clash, do not overwrite; mark the capture incomplete.
- **Data in the repository.** Refuse a sources location inside the Git checkout.

### WAB-02. Cumulative Device Media

**Reuse:**

- The staging layout `<root>/Media/<rel>` (`_staging_path`, `adb_extractor.py:516–519`) is already a valid `--wa-root` (`android_handler.py:73–110`). Store media as `sources/<device>/media/<root-id>/Media/…` and pass it to import unchanged.
- The loop structure of `pull_media` (`522–716`).

**Change:** add a capture path scoped to the device. Leave `archive --pull-media` as it is.

- **State.** Keep one small device-level state file. For each (root, path) it records the size, mtime, SHA-256 of the saved bytes, the check algorithm and the session.
- **Fast mode.** Skip a file when root, path, size and mtime match and the local copy has the recorded size. Otherwise compare a device digest with the stored digest of the same algorithm:
  - equal: update the stored metadata;
  - different: record a conflict;
  - not comparable: mark the file `uncertain` and the capture incomplete.
- **New files** go through the WAB-01 check.
- **Deleted files.** A file that disappears from the device stays saved.
- **Full verification** is a separate offline re-hash against the stored SHA-256.

**Avoid** (each reproduced in Stage 0):

- **State per archive.** Pull state and the name index belong to one archive (`archive_db.py:74–80`, `433–444`), so a second account re-pulls everything.
- **The basename index** (`adb_extractor.py:606–619`). It skips files that were never saved and reports false conflicts.
- **Overwrites.** A path that is not marked `done` is pulled over the existing local file (`664–668`).
- **Partial cleanup.** It deletes a good earlier copy (`547–556`).
- **Stale `done` paths.** They are skipped even when the local copy is gone (`591–605`).
- **Failures not returned** (`659–716`).

On a conflict, keep the old bytes, record the conflict persistently, and mark the capture incomplete. A conflicted or uncertain path is ambiguous for every database that references it, whatever the order of snapshots. Import reports those references as missing until the operator resolves them.

**Open questions:**

- The cost of device hashing on the first run, and the false-match rate of the size-and-mtime skip, are unmeasured. Record them on the first real run.
- Upstream pulls `Media/.Statuses`, but import ignores it (`android_handler.py:229`). Capture it by default.

**Verify:**

- A repeat run with no changes transfers and hashes nothing.
- A conflict keeps the old bytes and marks the capture incomplete.

### WAB-03. Account Identification and Archive Selection

**Facts:**

- **No owner identifier** has been established. The `me` and `lid_me` rows carry no ID (`wab_viewer/hydration.py:330`, `1223`), and the crypt header's `jidSuffix` is unauthenticated [obs].
- **The account check is weak.** `verify_account_match` (`preservation.py:321–407`) only skips preservation. Another account's database still replaces the archive database [obs].
- **Increments are matched by filename tag** (`increment_merger.py:2013–2087`). If no tag matches, all tags are merged (`2080–2081`).

**Change:** the operator's attribution is the source of truth, and the account folder is an operator label under `wab/`.

- **Manifest record.** The snapshot manifest stores:
  - the base (root, name, SHA-256);
  - the confirmed increments;
  - the key file path;
  - the account folder;
  - the basis of the decision.
- **Automatic reuse** applies only to an identical base SHA-256.
- **Proposals.**
  - Propose a base only when a root holds exactly one undated full backup.
  - Propose increments from the same root and snapshot, using upstream's active-generation filter, and require confirmation.
- **Keys.** Keep `key.txt` under the snapshot's `keys/`.
  - `crypt15` accepts a 64-character hex text or the key file (`main.py:2433–2441`).
  - `crypt14` accepts only the key file [obs].

**Key verification:**

- Make a tag mismatch fatal, either by capturing the dependency's log record or by checking the tag directly.
- Run `PRAGMA quick_check` and `android_handler.validate_schema` (`53–70`) on the decrypted working copy.
- WAB itself checks only decompression and the SQLite header (`main.py:2479–2489`). A truncated `crypt15` passed both checks and replaced a good database [obs].
- The dependency version is unpinned (`pyproject.toml:30`).

**Avoid:**

- **Paths, names, sizes or roots as account identity.** After an in-app account switch, another account's backup can appear at the same path [asm].
- **Treating key match or message overlap as proof.** They may pre-select an account, never assign one.
- **Key values in logs** (`main.py:2443–2447`, `increment_merger.py:1932–1936`). Pass key file paths, not keys on the command line.

**Verify:**

- Two synthetic accounts in one snapshot produce two archives.
- A wrong key can be corrected without another capture.
- A new base requires confirmation.

### WAB-04. Working Archive Updates

**Reuse:**

- Decryption and merging (`main.py:2507–2632`).
- Copy-or-skip and the index (`668–828`). Re-importing the same database changes nothing [obs].
- The Viewer (`wab_viewer/main.py:56–85`).
- Sources are copied, never hard-linked (`764–790`). EXIF stamping is off by default (`2219–2225`).

**Change:**

- **Working copies.** Per account, copy the base and the confirmed increments into a fresh temporary directory. Set `args.msgstore` and `args._staged_increments` to the copies, as the ADB path already does (`2834–2839`).
- **Arguments.** Pass:
  - `--wa-root` set to the base's own root only;
  - `-o wab/<account>`;
  - the key file;
  - a fixed `--timezone`.
- **Validation.** Validate `.incoming` with `quick_check` and the schema check before `_safe_replace_sqlite_db` (`2572–2612`). Today validation comes after the replacement (`3091–3092`).

**Avoid:**

- **Pointing `--msgstore` into a snapshot.** The fallback scans the base's directory for increments (`2511–2520`).
- **Passing source files as staged increments.** They are deleted after the merge (`2628–2631`) [obs].
- **Passing several roots.** The resolver picks any root's file, preferring the largest (`2768–2812`) [obs].
- **Importing out of order.** With `-P`, an older database marks newer messages as `deleted_on_phone`; without `-P`, it hides them. Refuse an older database unless the operator confirms. Newest message time is only a heuristic [asm].
- **Assuming atomicity.** Rollback is best-effort (`2591–2600`), `safe_replace_sqlite_db` deletes before replacing (`shared/db.py:232–241`), and folder renames precede the commit. Recover by rerunning or rebuilding.
- **Opening `sources/` in the Viewer, or importing while it is open.** The Viewer writes to the archive and clears read-only bits (`db_cache.py:25–41`).
- **Changing the hashing without measuring.** Import already re-hashes every referenced source file (`main.py:719–720`).

**Verify:**

- A re-import leaves message counts, index rows and attachment bytes unchanged.
- Source SHA-256 values are the same before and after.
- A rebuild into a new folder reproduces the chats.

### WAB-05 and WAB-06. Stable Paths, Contacts and Display (Stage 2)

**Facts:**

- **Keys.** Contacts are keyed by `jid.user` and groups by the local `chat._id` (`archive_db.py:27–36`). The increment merge renumbers local IDs (`increment_merger.py:4553–4564`), and a renumbered group renamed another group's folder [obs].
- **Paths.** Folders are renamed (`archive_db.py:290–425`) and each file's path is recomputed on every import:
  - the contact folder from the current name (`main.py:643–656`);
  - the group sender suffix (`632–638`);
  - the year from the time zone (`151`).
- **Duplicates.** A missing destination is copied without checking the index (`754–756`), so a rename duplicates attachments [obs]. The test at `tests/e2e/test_e2e_archiver_simulation.py:1221–1222` encodes this behavior.
- **Viewer lookup.** The Viewer matches copies by path only (`sql_builder.py:1760–1772`) and keeps the first row (`05_grouping.js:93–102`).
- **Names.**
  - Names are derived from folders (`db_cache.py:496–497`), so a number without a name shows "Unknown" (`shared/db.py:22–29`).
  - `+` is added to unconfirmed IDs (`preserved.py:535`, `hydration.py:107–108`).
  - 1:1 chats skip `jid_map` (`android_handler.py:241–256`).
  - The name cache is cleared only on decryption (`main.py:2614–2623`).

**Change:**

- **Groups** are keyed by chat JID. Assign each folder once; afterwards update names only.
- **Existing copies.** Reuse an existing copy of the same original path in the same chat. New files carry no sender suffix.
- **Folder names** are compared after casefold and NFD normalization. LID chats get no `00` folders.
- **The Viewer** prefers the copy in the message's own chat.
- **Names and numbers.** Keep the latest real name. Format as a number only a confirmed phone JID or a unique `jid_map` pair. Clear the cache whenever names change.
- **Rollout.** The workflow enables all of this through an archive option, so upstream defaults and existing tests stay valid.

**Avoid:**

- **Migrating existing archives by lookup.** Rebuild them from `sources/` instead.
- **Merging folders on a conflicting JID** [asm]. Stop and ask instead.

### WAB-07, WAB-08 and WAB-09. Avatars, Mac Media and Reports (Stage 3)

**Avatars:**

- The Viewer shows initials only (`01_utils_text.js:26–41`). No reliable Mac avatar association is known [asm].
- Keep timestamped packages under `sources/<mac>/avatars/` with operator-confirmed JIDs.
- Add a JID-keyed index table and a route that serves only avatars. `/media/` serves the whole archive (`wab_viewer/context.py:141–170`), so it is not an avatar boundary.

**Mac media:**

- No "additional media directory" exists. An extra `--wa-root` (`main.py:2075–2084`) bypasses content checks; a larger file replaced a valid copy [obs].
- Apply the confirmed `attachment-map.tsv` for one account only. Key it by message key and database SHA-256, never by the local `_id`.
- Treat `message_media.file_hash` as evidence only [asm].

**Reports:**

- **Current behavior.**
  - The missing-media report is written only when it has rows and is never removed (`main.py:339–343`).
  - Copy failures add no rows and still exit 0 [obs].
  - Media without a path is never selected (`android_handler.py:227–230`).
- **Change.**
  - Always write both reports to `logs/<run-id>/`.
  - Each row carries the account, snapshot, message key, path and hash. Include pathless media and copy errors.
  - Unreferenced media are the device inventory minus the paths of all archives associated with that root. State the scope.

### WAB-10. Progress, Logging and Daily Operation

**Reuse:**

- `ProgressReporter`.
- `setup_logging`.
- The summary (`main.py:3272–3349`).

**Change:**

- **Partial failures** print INCOMPLETE and exit with a non-zero status.
- **Logs.** Each run logs to `logs/<run-id>/run.log`.
- **Registration.** Add the new commands to `_KNOWN_COMMANDS` (`1953`). Otherwise they are treated as `archive` arguments.
- **Dispatch.** Run them before `main()` creates `args.output` and its log (`3358–3360`).

**Avoid:**

- **Unattended prompts.** The `config.toml` question (`1982–2003`) blocks unattended runs; pass `--config` instead.
- **Secrets in logs.** Keys and raw serial numbers must never be logged.

## Unresolved Assumptions

| # | Assumption | Conservative disposition |
| --- | --- | --- |
| A1 | Where the Note 9 stores each account: an in-app account sharing the root, or a dual-app user under `/storage/emulated/<id>/` that ADB may not read. | Probe the fixed list and report each root's state. Add roots only after the operator confirms them. |
| A2 | The device has `sha256sum`, `md5sum` and `stat -c`, and its digests agree with local ones. | Probe on every run. Without a comparable digest, the file is `unverified`. |
| A3 | `ro.serialno` is readable and unique. | Fall back to the USB serial. Stop on a model mismatch. |
| A4 | The meaning of increment tags and their link to a base and account. | Same root and snapshot only, with operator confirmation. |
| A5 | No rule exists for assigning a new database to an account automatically. | Ask for each new base. Reuse only for an identical SHA-256. |
| A6 | Real tag checks in wa-crypt-tools; `crypt14` decryption is untested. | Fatal tag mismatch plus `quick_check`. Keep files that cannot be verified. |
| A7 | Whether to use `-P`, and whether message time can order backups. | Operator decision. Refuse older imports without confirmation. |
| A8 | JIDs stay stable across backups, and LID mappings are reliable. | Route by JID; stop on conflicts. |
| A9 | The meaning of `file_hash` in device databases. | Evidence only. |
| A10 | The cost of device hashing and the accuracy of the fast-mode skip. | Measure on the first real run. |
| A11 | The Mac avatar source and container access. | Operator-confirmed mappings only. |
| A12 | The existing `android-source/` and `wab-main/` archive. | Leave untouched; agree any transition separately. |

## Recommended First Increment: Database and Contacts Snapshot Capture

**Why first:**

- It satisfies WAB-01 items 1, 2, 3 and 5.
- It needs no key.
- It changes no existing code path.
- Media capture (WAB-02), the next increment, reuses its transfer check and manifest.

**Scope:**

- **Command.** `wab-archiver capture --root <dir> [--device-label <label>]`; option names are provisional.
- **Device.** Identify the device and create or match `sources/<label>/device.json`.
- **Snapshot.** Create a unique `snapshots/<UTC>/` with an exclusive `mkdir`.
- **Manifest.** Write `manifest.json` as `in-progress` at the start and as `complete` or `incomplete` at the end, atomically and without secrets.
- **Roots.** Probe the four user-0 roots.
- **Databases.** Capture every file in each `Databases/` found, using the transfer check and `databases/<root-id>/`.
- **Contacts.** Save them to `contacts/wa_contacts`, with failure detection.
- **Log and summary.** Write the run log to `logs/<run-id>/run.log` and print a summary.
- **Code.** Add a new module, for example `wab_archiver/device_capture.py`. In `main.py`, change only the parser, `_KNOWN_COMMANDS` and the dispatch.

**Out of scope:** media, keys, account selection, import, secondary users, and changes to `archive`.

**Acceptance check** on a fake device with synthetic files:

1. **Full capture.** The consumer root holds six files: a base, two dated copies, two increments and one `crypt14`. The Business root holds a copy of the base. Without a key, the expected result is:
   - seven files saved at distinct paths;
   - a manifest listing each file's path, size, SHA-256, algorithm and `saved`;
   - overall status `complete` and exit code 0;
   - nothing written outside `sources/<label>/`.
2. **Repeat.** A second run creates a new snapshot. The first snapshot's hashes are unchanged.
3. **Faults.** Each case leaves the earlier snapshot unchanged:
   - A corrupted pull or a truncated pull leaves the file not `saved` and the run `incomplete`, with a non-zero exit code.
   - A disconnect leaves no partial file under a final name.
   - A contacts failure still saves the databases.
4. **Secrets.** The log contains no raw serial and no key.
5. **Regression.** `pytest`, `ruff check .` and `ruff format --check .` pass, and existing tests are unchanged.
6. **First real run on the Note 9.**
   - The summary lists every database file found: six in the known scenario, with no count hardcoded.
   - An offline re-hash matches the manifest.
   - The log records the Android version, the digest tool and each root's state.
