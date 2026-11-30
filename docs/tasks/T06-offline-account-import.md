# T06 — Offline account import and safe repeat updates

**Status.** `accepted` after independent review on November 30, 2026. [T06 acceptance criteria](../implementation-plan.md#t06--standard-account-import-and-safe-repeat-updates-wab-04-basic-wab-10)

**Baseline.** `690a26b` on `development/whatsapp-rework-2`, with the accepted uncommitted [T05 preparation checkpoint](T05-offline-base-preparation.md#implementation-and-verification) and [T04 capture corrections](T04-performance-review.md#independent-re-review).

## Assignment

Expose single-base Android import through the CLI and standard account archive. Integrate T05 selection, inventory-backed media lookup, the existing Archiver and Viewer layout, ordered account updates, preservation, run receipts and recovery. Verify synthetic two-account imports, unchanged repeats, progression, contradictory selections and interrupted publication. T07 owns increment application and replay.

## Implementation

The new `wab-archiver import` command lists eligible bases or publishes one confirmed selection in `wab/<account>/`. Both encrypted and plaintext inputs pass through T05. Target ownership and progression checks precede the new account confirmation. A validated different base requires `--confirm-next`, and an already superseded base cannot rewind the archive. Explicit media-root changes on the current base rerun attachment resolution. Newly selected bases with neighboring saved increments in the same root require `--no-increments`. [Command examples](../archiver/command-reference.md#import-a-captured-android-account)

The existing Android forward path publishes `Whatsapp Databases/msgstore.db` and the standard WAB index and uses upstream preservation for successive bases. Exact repeats reuse the working DB and look up the attachments referenced by the selected input. The resolver opens the device inventory read-only, checks confirmed root/path mappings and consults recorded conflicts. It caches targeted content comparisons in the account index. Ambiguous evidence yields a conflict report. A conflict that would attach earlier bytes to an unconfirmed message prevents publication. Ordinary missing attachments still allow publication of the database and receive a missing-media report.

Each selected import writes `run.log` and `receipt.json` under `sources/<device>/logs/import-*/`. Receipts record the exact selection, account, status, publication result, stage durations, counts, bytes and report locations. The account's `.wab-import/state.json` links the ordered selections to receipts. Before mutation the importer checkpoints the working DB, index and existing preservation DB using SQLite backup, including committed WAL data. An unsuccessful or interrupted update can restore the previous database set and reuse finished attachment copies on retry. A committed account update with an unfinished receipt can finalize that receipt on the next run. Close Viewer while updating an account.

## Review checkpoint

The following uncommitted Git blob IDs identify the implementation and tests. Reproduce each with `git hash-object <path>`. The T05 selection change adds an optional check of the prepared DB before confirmation.

| Path | Git blob |
| --- | --- |
| `wab_archiver/main.py` | `a44a71a5e120548a825190ae52695e24f6415592` |
| `wab_archiver/offline_selection.py` | `732ceffd5fcf6c861f1e3e274d5553e6202ab6e1` |
| `wab_archiver/offline_forward.py` | `61fbc44b5a672bffc8e3f4fad26e8c3dfe4aec3a` |
| `wab_archiver/offline_import.py` | `bf393bd6f5dff1282afdd5fec23911de7e674892` |
| `tests/archiver/test_offline_forward.py` | `f715935c12876df6cf8a6f795f38007d9b3ae021` |
| `tests/archiver/test_offline_import.py` | `02a05e072544d6c79696c732abed969e3f4d2c72` |
| `tests/e2e/test_offline_account_import.py` | `db948f3048ce45be74eea0577f760eea277f1e6b` |

## Verification

On macOS, the following 18 focused suites passed all **626 tests in 8.09 s** on Python 3.12.13 with synthetic inputs. Ruff lint and format checks passed for all seven files. `git diff --check` passed.

```bash
python -m pytest -q \
    tests/archiver/test_{offline_forward,offline_import,offline_database,offline_selection,decryption}.py \
    tests/archiver/test_{cli_and_restore,copy_engine,android_handler,ios_handler,archive_db}.py \
    tests/e2e/test_{offline_account_import,offline_base_preparation,e2e_archiver_simulation}.py \
    tests/common/test_schema_validator.py \
    tests/preservation/test_{android_diff,viewer_preserved_integration}.py \
    tests/viewer/test_routes_{chats,media}.py
```

The CLI tests import two bases with the same filename and different attachments at the same source-relative path, then open both archives in Viewer. They also cover encrypted key retry, an attachment becoming available on a later capture, progression preserving a removed message, and backward import refusal. Component regressions cover multi-root and historical conflicts, repeated lookups without attachment content reads, staged copy failure, interrupted first and subsequent updates, committed WAL pages and receipt recovery.

## Independent review

**Verdict.** `accepted` at the seven blob IDs above. The reviewer reproduced two incorrect attachment associations. One reused an old Viewer mapping when the new scope lacked matching source evidence. The other mapped an earlier conflicted snapshot to bytes from a later capture that had cleared the inventory row's conflict flag. Both cases now report an incomplete operation and preserve previous bytes. A later `ok` flag cannot clear ambiguous historical evidence for a message.

The reviewer reran 473 tests on the production checkpoint, exercised the public CLI and real Viewer routes, then verified all four end-to-end cases after the encrypted-key test was added. An independent abrupt subprocess exit during publication was followed by successful restoration and retry with the earlier attachment intact. No open T06 findings remain. Verification covered process interruption on macOS. Native Windows execution, power loss and import of private device data were outside this run. T07 remains planned.
