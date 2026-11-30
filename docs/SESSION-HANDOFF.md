# Session handoff — WAB development coordinator

**December 1 follow-up.** [T15 managed iPhone continuation](tasks/T15-managed-iphone-continuation.md) records the subsequent account-continuity implementation, review and offline recovery checks. See the [first-run guide](first-run.md) for setup and the mixed-account Viewer.

**November 30 fork candidate.** Independent review accepted T13 routine updates and legacy conflict recovery, T14 single-Viewer switching and the iPhone synthetic beta. Real A/B switching and a fresh B replay passed on disposable copies. A later real hardware capture and clean physical Mac remain open field checks. Follow the [T13 release handoff](tasks/T13-routine-update.md) for current verification and field limits. The operator authorized a draft PR in the fork. Publication remains a separate decision.

**Prior checkpoint — 2026-11-30.** The operator stopped further manual missing-attachment searches. Keep the saved originals, recovered files, both B archives and all reports; do not resume searches implicitly. The [pre-production checkpoint and release assessment](tasks/pre-production-checkpoint-2026-11-30.md) supersedes the older sequencing notes below. A retained local source checkpoint includes the uncommitted work and latest task records, with a reconstruction check. No Git publication or real-data modification was performed.

**Checkpoint:** 2026-11-30, branch `development/whatsapp-rework-2`. Capture baseline `db9062e`; authorized combined local checkpoint `690a26b` introduces the [final T03/T04 synthetic result](tasks/T03-T04-re-review.md#final-combined-result-2026-11-29). Its nine-file source fingerprint is `c7dfaa8b6c151d867db93a1a84d5c8008a7151b2af764bb2949bd21d93fcf0e3`. The Samsung listing correction, performance correction and planning/performance documents are subsequent uncommitted changes; see the [reviewed checkpoint](tasks/T04-performance-review.md) and check the actual starting tree.

## Working relationship — important

The default role is **coordinator and prompt writer**. The operator explicitly assigned T05, T06 and T07. Their independently accepted handoffs are recorded below. For a subsequent task, prepare the assignment and follow the operator's instructions on execution.

Discuss the work with the operator in Russian. Write technical prompts, task records and repository documentation in English, per `AGENTS.md`. Keep prompts short, concrete and proportionate: reuse existing functionality, focused tests and one handoff per useful increment. No repeated research, sprawling planning, speculative checks or endless review iterations. Preserve unrelated changes; no Git commits, merges or pushes without authorization.

## Project direction and sources of truth

The product is a minimal, reliable extension of upstream WhatsApp Backup Tools v0.80 (`0ad5ff9`). Preserve original Archiver, Viewer, CLI and iOS functionality; add the requested device-level Android capture and account-level archive workflow as delicately as possible. Prioritize source integrity and fast repeat updates. The earlier implementation in the bundle is evidence of what to avoid, not the foundation for new code.

- [AGENTS.md](../AGENTS.md): repository rules and task lifecycle.
- [specification.md](specification.md): English requirements WAB-01 through WAB-10, including the operator's 2026-11-29 post-review capture clarifications. Use these requirements, not the historical 32-task process.
- [T01 previous implementation audit](research/T01/Previous%20Implementation%20Audit.md): lessons from the earlier implementation, including unnecessary media rehashing, copies, history scans and progress overhead.
- [T02 implementation reference](research/T02/Implementation%20Reference.md): consolidated, self-contained implementation guidance. This is the main technical reference for new assignments; developers should not need to reopen the bundle, stash, or lengthy previous research.

The operator chose to skip further preliminary practical phone research because original WAB and the previous bundle worked for them. Do not reopen that decision. The actual Samsung run exposed a listing compatibility issue and unacceptable ordinary new-media transfer overhead. The November 30 specification clarification separates fast media copying from full content verification. Correct and measure the specific performance regression, not a new research stage. No real backups, keys or personal data belong in the repository.

## Current task state

| Task | State at checkpoint | Artifact |
| --- | --- | --- |
| T01 | Consolidated audit complete; no more bundle research | [Audit](research/T01/Previous%20Implementation%20Audit.md) |
| T02 | Consolidated implementation reference complete | [Reference](research/T02/Implementation%20Reference.md) |
| T03 | `accepted` — synthetic criteria, including RR03-01 | [Database and contacts snapshot](tasks/T03-device-snapshot-capture.md) |
| T04 | `accepted` — synthetic criteria | [Cumulative device media](tasks/T04-cumulative-device-media.md) |
| T03–T04 review | Independent review complete; operator narrowed findings 01/03, clarified 02, retained 04/05, withdrew 06/07/08 | [Review and decisions](tasks/T03-T04-review.md) |
| T03–T04 corrections and re-review | All active synthetic acceptance findings closed; combined local checkpoint authorized | [Final combined result](tasks/T03-T04-re-review.md#final-combined-result-2026-11-29) |
| Real-device acceptance | `accepted` for the operator-selected fresh capture and repeat. All 29,987 media files were saved, then skipped on the unchanged repeat. Both runs completed. | [Practical acceptance task](tasks/T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture) |
| T04 performance correction | `accepted`. PVR-01/02/03 closed, 358 tests passed. Measured original and corrected transfers averaged 11.85 s and 11.90 s for 400 files. | [Implementer](tasks/T04-performance-correction-prompt.md), [re-review](tasks/T04-performance-review.md#independent-re-review) |
| WAB-03/04 planning | The operator assigned T05, T06 and T07 on November 30. | [Implementation plan](implementation-plan.md) |
| T05 | `accepted` after independent review. Offline selection, account attribution and authenticated preparation passed 124 focused tests on synthetic inputs. | [Implementation and checkpoint](tasks/T05-offline-base-preparation.md) |
| T06 | `accepted` after independent review. Base-only import creates standard Viewer archives, preserves history and recovers interrupted updates. | [Implementation and checkpoint](tasks/T06-offline-account-import.md) |
| T07 | `accepted` after independent review. Confirmed incremental imports and ordered offline rebuilds passed the full 1,767-test suite on synthetic inputs. | [Implementation and checkpoint](tasks/T07-incremental-import-and-replay.md) |
| WAB-03 phone selection | `accepted` after independent review. A first import previews the selected database and asks for its owner's phone number. All 1,800 tests passed. | [Phone attribution](tasks/WAB-03-phone-account-selection.md) |
| T07 Samsung compatibility | `accepted` after independent review. Three captured packages applied to the larger database. Two fresh builds matched byte for byte and Viewer displayed new messages from all three. | [Compatibility and practical evidence](tasks/T07-native-increment-compatibility.md) |
| T08 | `accepted` after independent review. Synthetic updates, failure recovery, Viewer retrieval and receipt replay retained the expected attachment paths. All 1,867 tests passed. | [Stable paths and reviewed checkpoint](tasks/T08-stable-paths.md) |
| T09 | `accepted` after independent review. Contact refresh, Viewer and replay passed the full 1,904-test suite and a synthetic Chrome check. | [Offline contact refresh and reviewed checkpoint](tasks/T09-offline-contact-refresh.md) |
| T10 | `accepted` after independent review. Both Note9 accounts produced the detailed attachment and cross-account inventory CSVs. All 1,917 tests passed. | [Media reports, field evidence and checkpoint](tasks/T10-media-reports.md) |
| T11 | `accepted` after independent review. Matched 102 Mac files to 103 Note9 B attachment slots and served every restored file from its message in Viewer. | [Mac attachment recovery and reviewed checkpoint](tasks/T11-mac-attachment-recovery.md) |
| T12 | `accepted` after independent review. 303 confirmed local avatars installed in each B archive; repeat copied zero files. | [Local avatars and working-tree checkpoint](tasks/T12-local-avatars.md) |
| Viewer navigation performance | `accepted` after independent code review and field verification; tested fresh chat opens below one second. | [Performance correction](tasks/viewer-navigation-performance.md) |
| Stage 1 field acceptance | The prior B receipt remains incomplete. T13 replay on the separately repaired B copy passed after checked re-publication under the approved policy. | [Field results](tasks/T13-routine-update.md#independent-review-and-field-results) |
| T13 | `accepted` for routine update and conflict-aware publication. Additional hardware release checks remain open. | [Release handoff](tasks/T13-routine-update.md) |
| T14 | `accepted` for single-Viewer switching, including isolated real A/B field verification. | [Independent review](tasks/T14-viewer-account-switcher.md#independent-review) |

T03/T04 together add `wab-archiver capture --root <archive-root> --device <label>`, optionally `--verify-media`, database/contact snapshots, cumulative contacts and cumulative media. The original interrupted run had saved 28,372 files. At the subsequent preflight its inventory and payload were absent from the registered location. The operator explicitly selected a fresh full capture there. Preserve the two completed snapshots and cumulative media in `~/whatsapp-archive/sources/samsung-note9`. [Device results](tasks/T03-T04-real-device-acceptance.md#fresh-capture-and-unchanged-repeat)

## Historical implementation sequence

1. Independent review closed PVR-01/02/03 and separately accepted the Samsung listing fix. The uncommitted six-file diff against `690a26b` has SHA-256 `56f73687fd9fadeeb869871a0567335fc3630b7a9f5ecaff08109b50218faf50`. [Re-review result](tasks/T04-performance-review.md#independent-re-review)
2. The bounded device comparison and both captures passed independent review. The fresh capture took 1,026.445 s. The unchanged repeat took 21.340 s, with zero media transfers or hashes. [Device evidence](tasks/T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture)
3. Both permanent archives use operator-confirmed numbers. Independent review accepted the managed Viewer correction and A's recovery. A retained 263 messages and all 14 attachments through Viewer, unchanged repeat and fresh replay. Viewer also opened permanent B without changing its 166,251 messages or chat rows. The 72 verified attachment conflicts in B's incomplete receipt are the remaining field issue. Resume from the [Stage 1 field results and recovery notes](tasks/stage-1-offline-field-check.md#viewer-correction-and-permanent-recovery-of-a). [Samsung reconstruction](tasks/T07-native-increment-compatibility.md), [specification](specification.md)
4. T09 implements offline contact refresh and verified identity display. Its acceptance evidence and review status are in the [T09 task record](tasks/T09-offline-contact-refresh.md). T10 produced per-run CSVs and checked the Note9 results on private copies. T11 matched 103 of B's 2,227 missing-report rows. A separate repaired B archive, its changed reports and persistent Mac source package are available. The rebuilt account still has 71 conflicting paths. T12 passed independent review. Both working B archives now have 303 confirmed Mac avatars. Their repeats copied zero files. T13 is the next planned implementation task, but the operator has stopped manual missing-file recovery. Keep the outstanding B conflicts visible rather than treating the operator's decision as field acceptance. [Implementation, field results and review status](tasks/T12-local-avatars.md), [T11 practical outcome](tasks/T11-mac-attachment-recovery.md#note9-field-check), [release assessment](tasks/pre-production-checkpoint-2026-11-30.md). The earlier Stage 1 fork PR remains planned after field acceptance; no publication was authorized.
5. Recheck task status and Git state before drafting any new prompt; the checkpoint described here is not proof of later worktree state.

## Historical material (only if specifically needed)

- `~/Downloads/whatsapp-backup-tools-2026-11-28.bundle`, previous revision `4a30070`.
- Previous planning branch `development/whatsapp-rework` at `dbe28df`; original Stage 0 evidence retained in stash `ddab1b5`. These have already been consolidated into T01/T02. Do not apply the stash or merge the old branch into the current development branch.

To resume in a new session, ask the assistant to read this handoff, retain the coordinator-only role and continue using the latest task records.
