# Previous Implementation Audit (Claude)

**Status:** ready-for-review. This is an independent audit, done in parallel with [previous-implementation-audit-codex.md](previous-implementation-audit-codex.md), which another session maintains.

**Assignment:** [Research prompt](previous-implementation-audit-prompt.md).

**Revisions examined:** upstream WAB v0.80 `0ad5ff994382b28656e47946b8c29506972dfcff`; previous implementation `4a30070620faf8b1a38e53163eafc89fb8e92cb5` (`feature/preserve-device-databases`), plus `7b0004397af85150695c29b184a79ca5d5f40732` and `abcf03c758ba391da67d364e3e1b5e5829b679a8` to explain behavior changes. The current branch `development/whatsapp-rework-2` (`db9062e`) differs from `0ad5ff9` only in `AGENTS.md`.

Citations use `<rev>:<path>:<line>`. Unless a statement is marked *measured*, it is based on code reading.

## Verdict

The previous implementation was most likely slow because it repeated full-content verification. Its routine runs repeatedly read whole media collections on the phone and on the Mac, and every import rebuilt the entire working archive. Terminal output and logging are unlikely to be a material CPU cost. They make the output noisy, but they are not a bottleneck. Upstream's normal Android flow is one command with inexpensive delta logic. The new work should extend that flow rather than replace it with a separate pipeline.

Main differences from upstream:

- **Command flow.** Upstream needs one command per run: `wab-archiver archive --from-adb --pull-media --staging … --output …`, or the same settings from `config.toml`. The previous implementation needed three commands per account per cycle (`wab-capture` → `wab-prepare` → `wab-import`), plus copying the generated paths between steps.
- **Data model.** The previous implementation added a raw device snapshot, a separate account snapshot, a content-addressed `media-versions/` store, versioned `file_path` rewriting, an import ledger, and an atomic swap of the whole archive. It also changed the upstream index schema (`archive_copies.source_md5`).
- **Verification.** Upstream checks content only when it has to (an MD5 for an existing destination, a remote MD5 for a name and size match). The previous implementation added SHA-256 passes at almost every stage boundary.

## Findings

### 1. Repeat capture re-hashes media on the phone and on the Mac (high)

**Evidence:**

- **`abcf03c` (the bundle's `master`/`HEAD`).** Every capture hashes every phone media file on the device (`abcf03c:wab_capture/source.py:135`, using `_HASH_FILES` in `adb.py`). It then re-hashes every stored local copy (`source.py:145`). With several `--account` values, this repeats once per account in the same session (`abcf03c:wab_capture/cli.py:38-51`).
- **`27e80c5`–`7b00043`.** A second full pass on the device runs before the snapshot is saved (`7b00043:wab_capture/raw.py:152,170`).
- **`4a30070`.**
  - Media is listed by metadata by default (`adb.py:217-252`), but the listing still runs twice (`raw.py:194,220`), and the whole local store is walked (`source.py:95-112`).
  - A file is skipped only if phone mtime, ctime and inode and local mtime and ctime all match exactly (`source.py:150-167,212-216`).
  - Any mismatch on an already stored path falls back to one `adb shell sha256sum` subprocess per file (`adb.py:254-259`) plus a full local SHA-256 (`source.py:183-186`).
  - Mismatches are certain on the first run after upgrading, because older manifests lack `source_stat`. They are also certain after `sources/` is copied to another volume, because ctime changes; the quickstart advises such a move.
- **Upstream.** One `find -printf` listing (`0ad5ff9:wab_archiver/adb_extractor.py:472-497`) and a lookup in a set of completed paths (`591-605`). A remote MD5 runs only for files whose name and size match an archived file (`606-647`). Upstream never re-hashes local copies.

**Impact (hypothesis, not measured):** this is the likeliest main cause of the slowness the operator observed. With `abcf03c`, every capture reads all media bytes on the phone, then all stored media bytes on the Mac.

**Recommendation:** extend upstream `pull_media`:

- List media once.
- Skip a file by path and size, plus mtime only if the phone experiment shows it is stable, compared with the recorded state.
- Do no content hashing in the normal path.
- Provide one explicit full-verification mode that makes a single pass.
- Do not use ctime or inode as identity.

### 2. Every import re-hashes the whole shared media store (high)

**Evidence:**

- `4a30070:wab_capture/importer.py:40-53` hashes every media entry in the snapshot manifest. That manifest contains the device's entire media store for the root (`prepare.py:199-206,362`).
- `versions.py:63-65,88-96` hashes each referenced file again.
- The archiver then computes an MD5 for every referenced file whose destination exists (`4a30070:wab_archiver/main.py:739`; upstream `0ad5ff9:wab_archiver/main.py:719-720`).
- Each account import therefore reads the whole store once, and referenced files twice more. With two accounts sharing one device store, the whole store is read at least twice per cycle.

**Measured (CPU floor):** in-memory throughput on an Apple M1 Pro with Python 3.11.4 was about 2.3 GB/s for SHA-256 and 0.52 GB/s for MD5. That is at least about 4 s of SHA-256 or 19 s of MD5 per 10 GB. A disk-bound pass is slower, for example about 70 s per 10 GB at 150 MB/s.

**Impact:** the cost grows with the total store size, not with the amount of new data. This contradicts WAB-02, which forbids unnecessary full hashing of the store in routine runs.

**Recommendation:**

- Do not verify the whole store during a routine import.
- Leave upstream's per-file MD5 unchanged as the only content pass. It is upstream's own baseline cost, so measure it rather than change it.
- Check the full store only in an explicit verification mode.

### 3. Every import restages and swaps the entire archive (medium-high)

**Evidence:**

- `4a30070:wab_capture/publish.py:17-34` walks the whole archive. It hard-links every file under `Contacts/`, `Groups/` and `.wab-recovered/` and copies everything else with `copy2`. The copied files include the decrypted `msgstore.db`, `preserved_messages.db`, `.thumbnails/`, `.wa_media_archiver.db` and the ledger.
- `importer.py:220-256` builds the copy in a temporary directory, swaps it in (`publish.py:37-54`), and then deletes the old tree.
- Each import also writes every message key into the ledger (`importer.py:86-110`). The ledger therefore grows with each import and is copied again on the next one.
- The quickstart requires closing the viewer before an import.

**Impact (inferred):** each import costs time in proportion to the archive's file count and database sizes, even when there are no new messages.

**Recommendation:** run the upstream archiver in place, as upstream does. It is already idempotent through `.wa_media_archiver.db`. Do not carry over the restaging, the directory swap or the message ledger.

### 4. Each snapshot stores a full media listing, and every command re-reads them all (medium, grows over time)

**Evidence:**

- Each raw manifest stores the full `media_by_root` listing (`4a30070:wab_capture/raw.py:223-240`).
- Each account manifest copies `media` and `retained_media` again (`prepare.py:362-382`).
- Every capture parses all raw and account manifests (`raw.py:85-97`).
- `wab-prepare` parses the manifests of all devices (`prepare.py:215-219`, which calls `source.py:224-232`). It parses them again for `--list` (`prepare.py:225-228`) and in `merge_media_history` (`source.py:235-258`).

**Measured (synthetic):** a 100,000-entry listing in the `4a30070` record format is 43 MB of JSON and takes 0.18 s to parse.

**Projection:** assume one raw and two account manifests per day. After one year that is about 47 GB of manifests and about 3 minutes of JSON parsing per command. The real media count is unknown.

**Recommendation:**

- Keep snapshot manifests small: databases, contacts, keys and a run summary, as in specification §3.
- Keep the current media state in one place per device and log only the changes from each run.

### 5. The three-command chain and repeated database handling (medium)

**Evidence:**

- **Upstream.** A single command (`0ad5ff9:wab_archiver/main.py:2829-2884`). It detects `config.toml` automatically (`1982-2014`) and shows progress in place on a terminal (`progress.py`).
- **Command chain.** The previous flow was `wab-capture` → `wab-prepare --list` → `wab-prepare --database … --account …` → `wab-import` → `wab-viewer`. Each step prints the next command with generated paths (`4a30070:wab_capture/raw.py:243-265`, `prepare.py:462-466`, `importer.py:323-324`).
- **No reuse of the selection.** Ownership is keyed on the encrypted file's hash, and every new backup has a new hash. So `--database` and `--account` have to be given again every cycle (`prepare.py:146-163,239-249`).
- **Prompts.** The `--account` mode adds Enter and confirmation prompts for each account (`cli.py:24-27,46-51`).
- **Repeated database reads.** Each database byte is read about seven times on the host and hashed twice on the phone per cycle:
  - Capture: device hash before and after (`raw.py:170,210-211`) and two host hashes (`adb.py:314-318`, `raw.py:54`).
  - Prepare: a copy plus a hash, and a full decryption (`prepare.py:300-304`). Increments are decrypted twice and also checked with `testzip` (`prepare.py:166-179`).
  - Import: another hash (`importer.py:62`) and the archiver's decryption.
- **Output.** Progress is printed as new lines every 4 s, with a heartbeat every 15 s, and everything is copied into the log (`source.py:143-147`, `raw.py:143-145`).

**Impact:** more operator actions and repeated reads of the databases. The logging overhead itself is negligible, at about one line every 4 s.

**Recommendation:**

- Keep the existing `wab-archiver archive` behavior unchanged.
- Add snapshot capture and the per-device media store as an opt-in extension of the `--from-adb` path, run in a single invocation.
- Save the confirmed assignment of database to archive, and the key reference, so repeat runs need no selection.
- Reuse `ProgressReporter`.

## Keep, reconsider, leave behind

**Upstream behavior to keep unchanged:**

- The `archive`, `restore` and `update-metadata` commands, `config.toml`, `--wa-root` (repeatable) and `--since`.
- ADB diagnostics and retries (`adb_extractor.py:49-201,421-456`) and increment discovery (`234-295`).
- `pull_media`'s state table, its partial-file cleanup and resume, and `adb_conflicts_report.csv`.
- Idempotent in-place archiving (`_copy_or_skip`), the existing reports, the viewer and iOS support.

**Upstream gaps the extension must close (from code):**

- Databases are pulled into a temporary directory that is later deleted (`main.py:2834-2835`), so no snapshot is kept.
- Only the standard path and the active chain are pulled (`adb_extractor.py:15-21,234-295`).
- Pull state lives in each archive's `.wa_media_archiver.db`. A second account's archive on the same device therefore starts with empty state. It would pull everything again into the shared staging directory, and `adb pull` overwrites existing files (`adb_extractor.py:548,591,663-668`).
- Completed paths are skipped without a size check.

**Ideas worth reconsidering, in small form:**

- Save every file in the discovered `Databases` directories without needing a key. Use one host SHA-256 per file and a size check, and write through a temporary file with an atomic rename (the pattern in `4a30070:wab_capture/adb.py:303-322`).
- A metadata-based media skip with stable keys.
- An explicit single-pass `--verify-media`.
- The `stable_paths` early exit in `sync_folder_names` and `sync_group_names`, and the JID-to-folder table (`4a30070:wab_archiver/archive_db.py`), as candidates for WAB-05 after review.
- A contacts-only update that does not traverse media, as the idea behind `--metadata-only`, for WAB-06.

**Complexity to leave behind:**

- The multi-command chain and UUID-named archive folders with a separate label file. The specification asks for an account identifier or an operator-chosen folder name.
- Separate raw and account snapshots, which duplicate the database files and keys.
- Inventories taken before and after capture.
- Hashing the whole store during import, and the second hash in `bind_snapshot`.
- Restaging and swapping the archive, and the `.wab-imports.sqlite` message ledger.
- Rewriting `file_path` to `.wab-versions/<sha>/` paths, and the `archive_copies.source_md5` schema change.
- Automatically saving conflicting versions to `media-versions/` while still reporting success. WAB-02 requires a conflict entry in the log and an incomplete status instead.
- Full media listings in every snapshot and scans of the entire history.

## Verification and remaining uncertainties

**Performed:**

- Read-only `git show` and `git diff` on local objects. Nothing was checked out and the bundle was not imported.
- `git bundle list-heads` confirmed that the bundle's `feature/preserve-device-databases` is `4a30070` and that its `master`/`HEAD` is `abcf03c`. `4a30070` exists only as unmerged PR #2.
- One synthetic micro-measurement in a scratch directory outside the repository: manifest size and parse time, and in-memory hash throughput.

**Limitations:**

- The measurements ran from the page cache and are CPU-bound; they do not represent disk or USB throughput.
- No test suite, previous-implementation runtime, ADB command or real data was used. All bottleneck claims, apart from the two micro-measurements, are hypotheses derived from code.
- Which revision the operator actually ran is unknown. The bundle's `master` suggests `abcf03c`.

**Questions for the phone experiment:**

1. How long does one media listing take, using upstream `find … -printf "%p\t%s\n"` compared with batched `stat`? Does the phone's toybox support `-printf`?
2. Do mtime, ctime and inode stay the same for unchanged media between captures, across a reboot, and after a WhatsApp backup?
3. What is the per-file overhead of `adb pull` for small files, the MB/s for large files, and the speed of `sha256sum` on the device for the largest database?
4. How many files, and of what sizes, are in each visible `Databases` directory? This decides whether transferring unchanged dated backups again on every capture matters.

## Research status

The research is complete and ready for review. No application code, tests, dependencies, branches or history were changed.

Remaining work:

- Reconcile this report with [previous-implementation-audit-codex.md](previous-implementation-audit-codex.md).
- Run the phone experiment for the questions above.
- During design, measure the time of upstream's repeat run (its per-file MD5) to set a baseline.
