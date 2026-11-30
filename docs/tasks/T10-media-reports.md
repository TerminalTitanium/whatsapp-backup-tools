# T10 — Missing and unreferenced media reports

**Status** `accepted` after independent review. Work starts from the [reviewed T09 source checkpoint](T09-offline-contact-refresh.md#reviewed-working-tree-checkpoint) on `development/whatsapp-rework-2` at Git HEAD `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3`.

**Assignment.** Implement the two per-run reports required by [WAB-09](../specification.md#wab-09-missing-and-unreferenced-media-reports) for managed Android processing. Identify each missing attachment in its account and selected database. Find inventory files without a confirmed reference across the associated archives, including archives processed earlier. Record partial coverage and failed copies. Preserve old reports and receipt replay compatibility. [Acceptance scenario](../implementation-plan.md#release-iterations)

**Baseline.** The managed importer only wrote the missing CSV when it had rows. A synthetic two-account import had no unreferenced CSV and the missing report lacked account, selection and attachment identity. Replay of earlier receipts compared message ID and reported path.

**Field scope.** The two earlier Note9 imports recorded 0 missing and 0 conflicts for A, and 859 missing and 72 conflicts for B. T10 ran on private APFS copies of these archives and saved inputs. Only aggregate results belong in this record. [Earlier field evidence](stage-1-offline-field-check.md#field-results)

## Implementation

Each managed import or replay step regenerates both CSVs. Missing rows carry the account, saved base, increment digests, message and attachment identifiers, original path when available, and the outcome. A retained attachment keeps its earlier source context when it can be established. The receipt distinguishes gaps, confirmed source conflicts, copy failures and incomplete processing. A replay validates individual attachment identities for current receipts and reads the original report format for older receipts.

The unreferenced report compares inventory entries against source evidence from associated archives, including earlier managed indexes and rolled-back copy attempts. Cross-account checks use stored identity, size, timestamp and available digests. Scoped conflict candidates have their own reason. Header-only results are written too. Coverage details in the receipt name the checked accounts, unavailable archives and saved bases without an owner. [Reading the reports](../archiver/command-reference.md#read-the-media-reports)

## Note9 field results

The two permanent archives and all saved inputs stayed in place. The practical runs used private APFS copies. A repeated normally. The existing B archive predates T08 and has multiple historical folders for one chat. Its in-place upgrade stopped at the existing confirmation guard and rolled back. A fresh B import used exactly its confirmed full database, three increments and saved media roots in an empty staging account. The fresh selection copied 29,757 files (13,461,343,269 bytes) and published with its known conflicts. The subsequent repeat transferred zero bytes for both A and B.

| Measure | A | B |
| --- | ---: | ---: |
| Messages in working database | 263 | 166,251 |
| Unavailable attachment rows | 0 | 2,227 |
| Missing / conflicting attachment rows | 0 / 0 | 2,154 / 73 |
| Rows without an original path | 0 | 1,370 |
| Distinct conflicting source paths | 0 | 72 |
| Media records with no surviving parent message | 0 | 5 |

All 854 earlier B report rows that identified a message matched the new results by message and original path, with equal multiplicity. Five of the earlier 859 rows had no surviving message and are counted separately. The detailed report also covers previously omitted native requirements. The message database supplied a SHA-256 for 2,226 of the 2,227 B attachments, including all 1,370 without an original path. The archived chat, message and message-media tables matched their permanent counterparts in both directions for each account. B's incomplete receipt still requires a successful repair before replay.

The two final unreferenced CSVs were byte-identical. Across the two checked accounts, 1,109 source files had no confirmed reference and 72 were candidates with conflicting evidence, for 1,181 total entries. Coverage is partial because two other saved database versions have no confirmed owner. The reports are private. No contact identifiers or attachment contents are recorded in Git.

## Verification and review

All 1,917 default tests passed in 38.48 seconds on the final checkpoint. Ruff lint and formatting passed for its nine Python files. The Git whitespace check passed. The independent reviewer checked public CLI imports and replay across two accounts, a source copy failure, interrupted publication, retained album variants, reports with missing original paths, and legacy index formats using synthetic data on macOS. They additionally verified the final upgrade with a fresh archive produced by the actual T09 code and 42 targeted tests. The final reviewer independently reproduced the checksum below and accepted the change.

The private field delivery is under `~/whatsapp-archive/reports/T10-Note9-2026-11-30/`. Subdirectories `A/` and `B/` each contain the two CSVs and a `scope.json`. The four delivered CSVs are byte-identical to their corresponding final runs. The delivered coverage metadata also matched. The checked-in record contains aggregate counts only.

## Remaining work

T11 starts from the B missing report and operator-selected Mac source directories. Link a candidate to the exact message and attachment, preserve its evidence, open the result in Viewer and repeat the offline rebuild. The historical B chat-folder assignment remains open before updating that permanent index. T12 covers avatars. The Stage 1 fork PR still awaits field acceptance.

## Reviewed working-tree checkpoint

Git HEAD is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`. The baseline includes the reviewed Stage 1, T08 and T09 working-tree changes. T10 is a local checkpoint. The manifest covers all changed implementation and test files, including new files. Each column contains the Git blob ID of the file at that checkpoint.

| File | Before T10 | Reviewed T10 |
| --- | --- | --- |
| `tests/archiver/test_offline_report_outcomes.py` | `new` | `88f6255f040f37f5ee611982302784ac49981a2b` |
| `tests/archiver/test_offline_reports.py` | `new` | `5c647fd16fbda1f68ac3afe973be82e16939f0c4` |
| `tests/e2e/test_offline_media_reports.py` | `new` | `ff3356375ab7d9f561f815bd9c9de40d4de63906` |
| `wab_archiver/main.py` | `7b2e1af9f1805a68e7a2f673fefab75764112ccc` | `e0025f25bd437604bd143541918ce500b97c9f33` |
| `wab_archiver/offline_attachments.py` | `4842ac96a62b2b731778987c886c5c6f95e34a87` | `3db295cd138b285d30bae9d0fdb04921d6912bc8` |
| `wab_archiver/offline_forward.py` | `5d07e778a402a2963e8cc2ff2bef46296dff84c4` | `7d9f8ab77c0775c94ce2e27fb1bdb06e21d19c60` |
| `wab_archiver/offline_import.py` | `99f229b1c8ba5c8edb64c5a3a3bb3f4d4bf53dea` | `613de40b155d6d70d26255f96da73836d1e6e55a` |
| `wab_archiver/offline_replay.py` | `e33819bf7884f0b3e39bed08600776893b48bc4f` | `7f9cd7f3e78674ffa6aac65776d53b301a9db373` |
| `wab_archiver/offline_reports.py` | `new` | `1e3a99fb300be517a463a847bb5b894c1a38e873` |

Aggregate SHA-256: `a812c6551fa10ef13a452e03f6d1b6df6704ec3794858bd0098e3e36b85b699a`. To reproduce it, sort the paths in the table and hash the concatenation of each UTF-8 path, NUL, lowercase hexadecimal SHA-256 of its file contents, and newline.
