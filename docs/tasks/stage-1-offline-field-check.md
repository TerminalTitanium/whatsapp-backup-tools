# Stage 1 field check — Note9 account archives

**Status:** Stage 1 remains `changes-requested` for B's 72 verified attachment conflicts. The [reviewed Viewer correction and A recovery](#viewer-correction-and-permanent-recovery-of-a) passed the practical checks on 2026-11-30.

**Checkpoint:** `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`, plus the reviewed working-tree changes. The 25 distinct latest implementation and test blobs recorded for T05 through T07, phone attribution and native packages matched the checkout. The six-file capture diff reproduced the [reviewed digest](T04-performance-review.md#independent-re-review).

The finalized snapshot `2026-11-30T104846Z` under the registered device `samsung-note9` supplied both full backups. Each encrypted source matched the size and SHA-256 in its manifest. Both keys authenticated their corresponding databases. The disposable copies passed SQLite integrity and Android schema validation. The operator preview showed the following counts. Message excerpts stay local.

| Preview | Full backup in `databases/legacy-whatsapp/` | Messages | Packages for first import |
| --- | --- | ---: | --- |
| A | `msgstore.db.crypt15` | 263 | Explicit empty set |
| B | `msgstore-2026-11-26.1.db.crypt15` | 166,154 | Numbered crypt15 packages 1, 2 and 3, previously [verified against B](T07-native-increment-compatibility.md#practical-verification) |

The latest message in each database had no text. The private operator sheet also included one short excerpt from the most recent text-bearing message in each base for recognition. The manifest retained its original digest across the standard previews. At this checkpoint it contained zero account confirmations and the archive root had no managed `wab/` directory. Each resume should check current confirmations and account state before writing.

## Field results

Both imports used the public offline CLI and the saved device inventory. The snapshot now records two confirmed account selections. All eight encrypted capture files were checked against their recorded sizes and SHA-256 after publication.

| Operation | Messages in working DB | Files copied / bytes | Missing / conflicts / errors | Result |
| --- | ---: | ---: | ---: | --- |
| A, first permanent import | 263 | 14 / 7,059,420 | 0 / 0 / 0 | Complete |
| A, permanent repeat after opening Viewer | 262 | 0 / 0 | 0 / 0 / 0 | CLI complete. Message comparison failed. |
| A, fresh replay of the repeat receipt | 263 | 14 / 7,059,420 | 0 / 0 / 0 | Complete. Working DB and indexed media matched the first import. |
| B, first permanent import with packages 1–3 | 166,251 | 29,757 / 13,461,343,269 | 859 / 72 / 0 | Published incomplete in 89.441 s. Three unlinked add-on receipts retained. |
| B, repeat in a disposable copy of the published account and its sources | 166,251 | 0 / 0 | 859 / 72 / 0 | Published incomplete in 23.654 s. Working DB and indexed media matched the first import. |

The field probes located an indexed image in a chat, fetched it through the Viewer message and media routes and decoded it locally for both accounts. A was opened directly. For B and the rebuilt A, the probe used disposable copies of their database and index and served the actual archived attachments through Viewer's supported external media directories.

**Viewer finding.** Startup removed one message from A and changed six chat rows. The independently replayed working DB matched the initial DB byte for byte and all 14 attachment paths and contents matched. Opening a disposable copy of the replay reproduced the loss of one row. On a disposable copy of B the same startup removed eleven message rows. The permanent B database retained all 166,251 rows. The cause is the Android empty-text cleanup in [Viewer index setup](../../wab_viewer/db_cache.py), called by `create_app`. It can delete a message with a valid identity and update chat state. An independent synthetic reproduction also demonstrated an orphaned receipt. A normal exact repeat reuses the current working database.

**Attachment finding.** B's index has 29,764 mappings to 29,757 files. Each of the 72 conflicting image paths had one candidate in scope. Its size and mtime matched the capture inventory, and its independently calculated SHA-256 matched the importer's cache. In all 72 cases its SHA-256 differed from the digest recorded by the message. Seventy-one message records also supplied a positive size. The available cached digests and a targeted check of the one additional size candidate provided no verified replacement. The remaining reference had no usable size and 1,186 captured files still had no cached digest. The 859 missing references and 72 conflicted paths are different counters and should not be added together.

**Repeat and recovery limits.** Automatic approval review rejected a direct repeat on permanent B because its receipt contained unresolved conflicts and the volume had about 4.3 GiB free at the time. The isolated repeat used independent APFS clones, read-only attachment directories and a disk-space bound. The public import command returned exit 1 again, with zero new copies and the same conflicts. A full comparison matched its working DB bytes, message signature and all indexed attachment paths and bytes. The public replay validator rejected B's incomplete receipt before reconstruction. B still needs a successful selection and space for a fresh archive, including over 13.46 GB of archived media on the observed input. A's successful explicit-receipt replay used no phone and remains locally available under the output path in its replay report.

**Private run references.** The device's local `logs/` directory contains A's first and repeat receipts in `import-2026-11-30T142601Z-cfinlony` and `import-2026-11-30T142645Z-60_b4hbj`, A's rebuild report in `replay-ebwhdpnm`, and B's first receipt and conflict report in `import-2026-11-30T142809Z-d5jx7qe6`. The isolated repeat ran in temporary storage. The recorded run identifiers contain no account number.

**Initial independent verdict.** The reviewer requested a Viewer correction and recovery of A. The operator authorized that work. B needs corroborated attachment bytes or an operator-approved change to the treatment of unresolved media, followed by another field check.

## Viewer correction and permanent recovery of A

Viewer now recognizes the import state file on both managed accounts and standalone receipt replays. Its Android startup skips the cleanup that deletes native messages, changes chat visibility and clears display-message pointers. Lookup indexes still build. Unmanaged archives retain their earlier behavior.

**Implementation review.** Baseline Git HEAD `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3`. The replay test file started from its previously reviewed blob `f998fa173af674bd6b7b40bb55f7e47b0aa80414`. The independent reviewer verified and accepted the following working-tree blobs.

| File | Reviewed Git blob |
| --- | --- |
| `wab_viewer/main.py` | `76cb3ccb427ea4d162d0e681488efa4a9d184d06` |
| `wab_viewer/db_cache.py` | `07f75441e1728b420e1aed40cb0c7b2a223d1dde` |
| `tests/e2e/test_offline_increment_replay.py` | `0003419d95349a6fa35b3fec7314d1f334914e53` |

The regression failed on the prior code when startup orphaned a receipt. The corrected full suite passed 1,836 tests in 40.58 s. Ruff lint and format checks passed for all three files. The independent reviewer ran 649 focused tests and a separate synthetic CLI probe covering normal startup, rescan, exact repeat, standalone replay, empty-text receipt relationships, chat state and legacy cleanup.

**A recovery.** Under the archive publication lock, the operator's account state, receipt chain, native tables and all 14 indexed files matched the earlier field evidence. The original replay still matched the first import byte for byte. With the account closed, the recovery exchanged the `Whatsapp Databases` directory atomically with a checked copy of the replayed database on APFS. The previous working database and its SQLite sidecars remain under `~/whatsapp-archive/recovery/stage1-account-A-i1_y17ev/previous-working-database/`. The permanent archive retained its attachment files, media index, account state and Viewer preferences. The first corrected Viewer session refreshed its caches.

| Post-fix check | Measured result |
| --- | --- |
| Open permanent A and rescan | Viewer served and decoded an indexed image from its chat message. All columns in 263 messages and 114 chat rows matched the reference. |
| Repeat A using its saved selection | Complete in 0.173 s. All 14 files skipped, zero files or bytes copied, zero missing, conflicts or errors. All native message and chat rows matched. The 14 attachment paths, contents, inodes and modification times matched the first import. |
| Fresh offline replay of the new receipt | The working DB matched the first import byte for byte before Viewer startup. The rebuilt account matched all 14 indexed attachment paths and file contents (7,059,420 bytes). Viewer decoded an image and retained every message and chat field. |
| Open permanent B directly | Viewer served and decoded an indexed image. All columns in 166,251 messages and 1,865 chat rows matched the pre-Viewer database. B's incomplete import receipt still records 72 conflicts. |

The final A repeat receipt is `import-2026-11-30T144317Z-aqb2ituf`. Its independent fresh rebuild is recorded in `replay-iaim1u3s`. Both are in the device's private `logs/` directory. The original replay and the pre-repair database were retained for comparison.

**Independent field verdict.** A is `accepted`. A separate reviewer reopened the permanent and rebuilt databases read-only, checked SQLite integrity, compared both full native tables in both directions, and verified all 14 indexed paths, sizes and file hashes against the original replay. They checked the new receipt chain, transfer counters and retained previous database. Stage 1 and its fork PR still await resolution of B's conflicts and a successful B replay.

**Operator sequencing decision.** Continue with Stage 2. Carry B's 72 verified conflicts into the T10 report and revisit their possible recovery in T11 with confirmed Mac attachment sources. T12 covers local avatars. B's import and replay evidence remains open for release acceptance. The operator has not changed the receipt eligibility rule. The field issue does not block work on stable paths or contacts.

**Latest operator decision — 2026-11-30.** Stop further manual missing-attachment searches. T11's verified recovery of 103 attachment rows is retained; the separate repaired B report has 2,124 unresolved rows, including 72 conflict rows at 71 paths. The original permanent B receipt still has 72 conflicts. This is a decision to defer further manual recovery, not a correction of the stored source evidence, an amendment to receipt eligibility, authorization to replace permanent B or acceptance of Stage 1. The field status stays `changes-requested`; T13 remains `planned`. See the [current pre-production checkpoint and release assessment](pre-production-checkpoint-2026-11-30.md).
