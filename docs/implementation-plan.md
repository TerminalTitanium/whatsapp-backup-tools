# Implementation plan — offline account archives

**Status.** T05 preparation, T06 account import and T07 incremental import and replay passed independent review on 2026-11-30. [T05 acceptance](tasks/T05-offline-base-preparation.md#independent-review), [T06 acceptance](tasks/T06-offline-account-import.md#independent-review), [T07 acceptance](tasks/T07-incremental-import-and-replay.md#independent-review)
**Baseline:** `690a26b` on `development/whatsapp-rework-2`.
**Scope:** WAB-03, WAB-04 and the basic import portion of WAB-10.

**Current release iteration.** The operator approved T13, reported attachment conflicts as a nonblocking outcome, T14 single-Viewer archive switching, a local iPhone beta path and an English fork release candidate. Prepare a draft PR for independent review. Tagging and publishing remain separate. Keep the [pre-production checkpoint](tasks/pre-production-checkpoint-2026-11-30.md) as the immutable baseline. The operator has stopped manual searches for missing attachments.

The subsequent WAB-03 clarification requires operator-selected phone numbers for new account bindings. [Phone attribution](tasks/WAB-03-phone-account-selection.md)

The [Stage 1 checkpoint and remaining release plan](#stage-1-checkpoint-and-remaining-release-plan) records the practical results and the proposed iterations for Stages 2 through 4.

## Starting point

T01/T02 research is complete. T03/T04 are accepted for the [synthetic capture criteria](tasks/T03-T04-re-review.md#final-combined-result-2026-11-29) (383 focused tests, as recorded by the reviewer). Capture provides independent snapshots, cumulative contacts and media, and a device-level media inventory. Keep the accepted capture behavior. The real Samsung transfer comparison, fresh capture and unchanged repeat also passed. [Device results](tasks/T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture)

The [specification](specification.md) controls requirements; the [Implementation Reference, WAB-03/04](research/T02/Implementation%20Reference.md#wab-03--base-account-key-and-increment-selection) provides the integration evidence. The planner has not re-inspected implementation code or rerun tests. Each implementer verifies the relevant upstream integration in the current checkout.

## Proposed architecture

**One selected backup and one confirmed account per import.** The phone is not needed. Use the saved snapshot and device media as inputs, a disposable working database for preparation, and the existing Archiver to create or extend the standard `wab/<account>/` archive. Viewer opens that archive unchanged.

- **Source eligibility.** Use finalized manifests and individual `saved` entries (including in incomplete captures). Verify the selected snapshot/root/path, size and SHA-256. Decrypt and validate disposable copies, never the source files.
- **Account attribution.** Require the owner's international phone number for a new, unrecognized base. Prompt on the terminal after authentication and show a message count, latest message, and existing archive numbers. Accept explicit command-line attribution for unattended imports. Reuse an exact-base confirmation, including an existing legacy folder, and stop on conflicting ownership or chronology.
- **Selection record.** Add separate confirmation metadata to the manifest without changing capture evidence/status: exact base, account and confirmation basis, media-root scope, selected increments and applied order, and relative key references. Keep verified key bytes in snapshot `keys/`, independently associated with each selected file; never expose values in manifests, arguments or logs. Failed validation must not replace valid confirmations or keys.
- **Media and contacts.** Use confirmed root/path-to-local-path inventory mappings, including collision-renamed paths. Path/name/size/root priority alone cannot resolve conflicting candidates. Leave invalid, unindexed or ambiguous references unresolved unless evidence establishes a match; conflict history alone does not establish message association. Check candidates as needed, not all accumulated media. Reuse the existing contacts reader with available cumulative contacts.
- **Publication and replay.** Validate before archive mutation. Use standard WAB processing, ordinary copies (no source hard links/default EXIF rewriting), and consistent recovery points for mutable DB/index/preservation state, not whole-archive staging. Record import receipts in `sources/<device>/logs/<run-id>/`; keep only small account-local state/ordered receipt references for repeat/order/recovery. Rebuild by replaying successful selections in order. No global catalogue, per-message ledger, routine historical scan or new concurrency framework; close Viewer during updates.

## Offline CLI

```text
wab-archiver import --root <archive-root> --device <label>
                    --snapshot <snapshot-id> [--base <snapshot-relative-path>]
                    [--account <international-phone-number>] [--key-file <local-path>]
                    [--media-root <root-id> ...]
                    [--increment <snapshot-relative-path> ... | --no-increments]
                    [--increment-key <snapshot-relative-path> <key-file> ...]
                    [--confirm-next] [-v]

wab-archiver replay --root <archive-root> --device <label> --account <folder>
                    --output <fresh-account-directory> [--receipt <run-id> ...] [-v]
```

- `--base`: exact saved full-backup path, not a basename. If omitted, list eligible choices without modifying the archive. `--account` and `--key-file` provide explicit attribution and a local key file; reuse still-valid confirmations on exact repeats. A new base may explicitly reference an earlier key, subject to validation. No inline secrets or trials of all stored keys.
- `--media-root`: repeatable confirmed scope; default to the base's recorded origin root on first selection and remembered scope on repeat. With no usable media, process the valid DB and report missing attachments.
- T06 is base-only; T07 adds `--increment` from the selected snapshot. Reuse a confirmed set on exact repeats. For a new selection with candidate increments, require selection or `--no-increments`. Never auto-discover siblings; pass an explicit empty set for base-only imports.
- `--confirm-next` approves progression for a different base under an existing number. Interactive attribution can ask for this approval in the same run. An exact repeat reuses the prior selection. Existing rewind checks still apply.
- One invocation per selected base. On a first interactive import, omitting `--account` starts phone selection.

## Ordered implementation increments

The operator assigned T05, T06 and T07. Each task has a separate implementation and review record.

### T05 — Offline full-backup selection and preparation (WAB-03)

**Depends on:** T03/T04 (`690a26b`).

Build the reusable selection/preparation step using WAB decryption and validation, with an explicitly empty increment set. Persist verified confirmation/key metadata and return a validated disposable working DB for T06; no archive mutation or permanent preparation command.

**Acceptance:**

- Select distinct saved bases (including colliding filenames) from one snapshot without USB or existing archives. Reuse exact confirmations; reject ambiguous/conflicting attribution and non-saved or changed inputs.
- Supported encrypted/plaintext backups yield valid working copies. Missing/wrong keys or invalid databases fail clearly; a later correct key works without recapture. Original source bytes and earlier valid confirmations remain unchanged. No secrets in logs/manifest or unintended increments.
- Verify the documented decryption/authentication limitation in the supported integration. Require authenticated decryption and SQLite integrity/schema checks; a header alone is insufficient. Use a minimal fix if needed, or report the concrete blocker. No new cryptography. Run focused synthetic selection/preparation and existing decryption/schema tests.

### T06 — Standard account import and safe repeat updates (WAB-04, basic WAB-10)

**Depends on:** T05.

Expose base-only `import` through the existing WAB forward path, index, copying, preservation and progress facilities. Use T05's prepared DB and the confirmed inventory mapping. Provide minimal receipt/recovery state; publish the standard working DB/index even without increments or media.

**Acceptance:**

- Offline import of two bases from one snapshot creates independent archives readable by Viewer; only valid confirmed media candidates are used, unresolved references reported. Preserve source bytes with no mutable sharing.
- Exact repeat with unchanged inputs yields no duplicate messages/copies, no changed earlier attachment bytes/paths or full-media pass. A confirmed next base retains history per the approved preservation policy; older/conflicting selections cannot rewind or mix archives. Rename stability remains WAB-05.
- Rejected preparation leaves target unchanged. Test interrupted publication and copy failure: retain valid earlier data, mark incomplete, and retry after establishing consistent mutable DB/index/preservation state without cloning the archive.
- Log stage, exact selection/account, attachment counts/bytes, conflicts/errors, result, elapsed time and log/report locations; return a non-success status for incomplete operations. Reuse existing reports (full two-CSV coverage is WAB-09). Run focused import/copy/CLI and Viewer tests plus relevant Android/iOS regressions.

### T07 — Confirmed incremental backups and offline replay (WAB-03/04)

**Depends on:** T06.

Extend T05 with explicit incremental selection and the existing sequence validator/merger on disposable files. Verify saved files, base/account association and corresponding keys; record the applied order and feed the validated merged DB into T06. No sibling discovery, source deletion or premature preservation writes.

**Acceptance:**

- Only the confirmed increments for the selected account/base are applied in supported order. Wrong keys, unconfirmed/unrelated inputs, gaps or invalid sequences fail or stay explicitly pending before publication. Record applied versus selected inputs; explicit empty selection stays empty.
- Repeat merged imports without duplicates/source changes. Import successive confirmed packages in order; retain applicable prior history and reject conflicting/backward progression.
- Rebuild a fresh archive by replaying recorded selections offline. Verify expected history, referenced attachments, Viewer access, account separation and source digests. Run focused merger/sequence, multi-cycle and affected regression tests, using synthetic data only.

Each implementation handoff records the actual baseline/diff, changed components, focused verification, limitations and independent review status in `docs/tasks/`. Do not mark an implementation accepted without review or commit/push without authorization.

## Decisions for operator agreement

1. **Selection interface.** The operator approved interactive phone attribution for a selected base on November 30. Remembered selections reduce repeat-run input. Initial incremental selection stays within the chosen captured snapshot.
2. **Preservation and chronology:** enable existing `-P` preservation by default in the new offline workflow (recommended for retaining known history), without changing normal upstream `archive` defaults. The alternative is upstream current-backup-only behavior; this hides previously known messages absent from the new backup. Require explicit progression confirmation when reliable chronology is unavailable; `-P` is not a general chronological merge.
3. **Key-file representation:** use the specification's `key.txt` in a distinct snapshot key directory as necessary, preserving original text or native binary bytes (recommended); the extension is a storage name, not proof of format. Alternatively, retain the native filename and reference it in the manifest. Verify actual supported format handling in T05; do not silently convert or rename incompatible key formats.

T05 implements explicit base/account selection and per-file key storage. T06 adds archive publication, preservation and confirmed progression. T07 adds confirmed incremental backups and offline replay. WAB-05/06 stable paths and name display, WAB-07/08 Mac additions, WAB-09 complete reports, legacy migration and final real-device/release acceptance remain later work. [T07 handoff](tasks/T07-incremental-import-and-replay.md)

## Stage 1 checkpoint and remaining release plan

The [Note9 field check](tasks/stage-1-offline-field-check.md#viewer-correction-and-permanent-recovery-of-a) records both permanent imports and attachment opens. Independent review accepted the Viewer correction and A's permanent recovery, unchanged repeat and offline rebuild. Stage 1 remains `changes-requested` because 72 attachment conflicts block B's replay.

The operator directed development to proceed with Stage 2. T08 established stable paths. T09 adds offline contact refresh and keeps the assigned paths when replaying earlier receipts. See the [T08 checkpoint](tasks/T08-stable-paths.md) and [T09 evidence and review status](tasks/T09-offline-contact-refresh.md). T10 recorded the outstanding B attachments and the inventory coverage of both Note9 archives. [T10 implementation and field results](tasks/T10-media-reports.md) T11 recovered 103 B attachments from the operator-selected Mac WhatsApp media directories, leaving 71 conflicting source paths in the separate repaired archive. [T11 field results](tasks/T11-mac-attachment-recovery.md#note9-field-check) T12 now supports account-confirmed local avatars. [T12 implementation and field results](tasks/T12-local-avatars.md) B's fresh rebuild remains a field check for release acceptance.

**November 30, 2026.** T01 and T02 completed the implementation research. T03 through T07, phone selection and the Samsung compatibility correction passed their respective reviews. The Note9 capture saved eight database files and 29,987 media files. A repeat transferred zero media files. Applying three change files from that capture to a temporary copy of the larger database produced 166,251 messages. Two fresh builds matched byte for byte. The accepted checkpoint passed 1,835 tests. The operator subsequently assigned both owning numbers and ran the field scenario described above. [Capture evidence](tasks/T03-T04-real-device-acceptance.md), [reconstruction evidence and limitations](tasks/T07-native-increment-compatibility.md)

**Git checkpoint.** The current local branch is `development/whatsapp-rework-2`. Commit `690a26b` contains the initial T03/T04 work. The later fixes and T05–T07 are in the working tree, with reviewed file identities in the task records. On November 30 the fork had zero open pull requests. Historical PR 1 was merged and PR 2 was closed without merging. The fork's current `master` points to `0ad5ff9`. The proposed milestone is one new PR for the reviewed Android capture and offline account import work, with its limitations documented. After authorization, check the actual staged files against the task records, run tests on the exact commit, push the branch to the fork and merge after the PR checks pass. Shipping the first release is a separate milestone. [Fork PRs](https://github.com/TerminalTitanium/whatsapp-backup-tools/pulls?q=is%3Apr), [PR 1](https://github.com/TerminalTitanium/whatsapp-backup-tools/pull/1), [PR 2](https://github.com/TerminalTitanium/whatsapp-backup-tools/pull/2)

### Release iterations

Independent review accepted T08 through T12. Independent source and disposable-copy field review accepted the T13 implementation and T14 switching for the fork candidate. A fresh hardware backup and clean physical Mac remain release field checks. WAB numbers refer to the approved product requirements. Each iteration includes its own tests and independent review. The two Mac inputs can be implemented in parallel after the shared identity rules are established. [Release scope and acceptance cases](specification.md#7-acceptance-criteria)

| Proposed task | Implementation and dependency | Acceptance example |
| --- | --- | --- |
| T08 · Stable chat and attachment paths (WAB-05), `accepted` | Extend the existing per-account WAB index. Verify a stable native chat identity, starting with the full JID. Save its first assigned folder. Identify each attachment within its message, including variants, and persist its actual path after filename collisions. Preserve already assigned paths when extending older indexes. | Rename a group and its sender, import again with one new attachment, and open both files in Viewer. Only the new file is copied. Two attachments with the same original path can still open independently. |
| T09 · Contacts and display names (WAB-06), `accepted` | Reuse the cumulative contacts created by capture. Update display metadata separately from stored paths. Refresh the relevant Viewer caches. Use the latest meaningful name, then a verified international number, then the unknown-contact label. | Refresh contacts without a phone or media copy. Chat headers, group senders and search agree. An empty or older observation preserves the known name. An unmapped LID displays as unknown. |
| T10 · Media reports (WAB-09 and part of WAB-10), `accepted` | Use T08 attachment identities, the device inventory, per-account index and import outcomes. Regenerate both CSVs for every processing run, including empty results. The missing report identifies the account, selected database, message and attachment. The unreferenced report covers all known associated archives, including earlier imports. Record partial coverage and copy failures explicitly. | Process two accounts, then update just one. A file used only by the other account stays referenced. A failed copy has a distinct outcome. A resolved gap disappears from the new report while earlier run reports remain available. |
| T11 · Fill missing attachments from Mac (WAB-08), `accepted` | Start with a T10 missing row. Store the confirmed mapping alongside the Mac source, including the exact account, database, message, attachment, file and evidence. Use T08 to resolve the final destination. Reuse the mapping on later imports, including when the original Android path is absent. | Attach the correct file to a specific message, open it in Viewer and rebuild from saved inputs. The gap disappears from the new report. A second candidate with the same name needs independent evidence or an operator choice. |
| T12 · Local avatars (WAB-07), [accepted](tasks/T12-local-avatars.md) | Use the T08 chat identity. Establish which Mac source can reliably identify the account and contact or group, or use explicit operator mappings. Save timestamped avatar packages and apply the latest confirmed image independently of message media. | Updating an avatar needs zero message-media copies. An empty package keeps the existing image. The image appears only in the confirmed account. A fresh rebuild works from the saved package. |
| T13 · [Routine update and release acceptance](tasks/T13-routine-update.md) (remaining WAB-10 and Stage 4) | Compose existing capture and offline import operations into the ordinary update workflow while retaining their separate entry points. Provide a single summary with incomplete results, counts, timings and paths to reports. Verify installation on a clean Mac and document first use, regular updates and recovery. | Run the two-account practical scenario, open chats, search and view real attachments. Repeat and rebuild from saved sources without the phone. Check upstream Android and iOS workflows, failure recovery and source integrity. Reuse applicable earlier practical evidence. |
| T14 · [Single-Viewer switching](tasks/T14-viewer-account-switcher.md) | Dispatch each allowed archive to its own Viewer context. Retain single-root CLI behavior. | Verify overlapping native IDs and media paths, isolated settings and search, concurrent requests and browser switching. |
| iPhone beta | Supply a read-only local-backup check and exercise upstream standalone archiving and Viewer with synthetic inputs. | Disclose absent real extraction evidence and [document test results](tasks/ios-beta-preflight.md). |
| T15 · [Continue a managed Android account on iPhone](tasks/T15-managed-iphone-continuation.md) | Keep per-app native iPhone captures under the original account folder, bind a confirmed owner and source, and support offline replay. | Verify same-phone A/B separation, later Android and iPhone inputs, retry, missing media, original-source removal and one account picker with both source histories. |
| Fork release preparation | English README and release notes, diagram, screenshot locations and GitHub package workflow. | Fresh and upgrade wheel checks, independent review, sanitized draft PR and hosted CI. |

**Viewer navigation performance correction.** After T12, the operator reported multi-second delays opening chats and Contact Info. This is a separate Viewer correction, not a change to T12 avatar capture or the planned T13 workflow. [Measured baseline, implementation, and review checkpoint](tasks/viewer-navigation-performance.md).

The device store owns source bytes and the inventory. The snapshot records the selected database, package order, key references and operator attribution. The account index owns the chat folder, individual attachment destination and current display metadata. The existing import receipts supply replay order. Mac packages and mappings must identify the specific account they supplement and be available to a fresh rebuild. Viewer reads a single account archive. Reporting uses the inventory and the references in associated archives without reading and hashing all source media on ordinary updates.

Existing managed archives should retain their established file paths. An ambiguous historical mapping needs operator confirmation before reuse. Migration of a separate legacy `android-source/` or `wab-main/` collection is only needed if the operator wants to adopt it and agrees to a transition after inspection.

### After the first release

T15 covers same-number Android-to-iPhone continuation and retained iPhone source replay. The Android receipt chain remains device-specific. Each iPhone capture has a separate receipt for the account, app, source device label and selected contents. Future work includes other migration directions, confirmed old/new phone-number links and Mac conversation snapshots. [Further development](specification.md#8-further-development)
