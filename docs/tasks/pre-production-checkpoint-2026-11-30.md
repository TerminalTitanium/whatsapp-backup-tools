# Pre-production checkpoint and release assessment — 2026-11-30

**Status:** Assessment and local checkpoint only. T03–T12 and the subsequent Viewer navigation correction are independently `accepted` within their recorded scopes. Stage 1 field acceptance remains `changes-requested`. T13 (routine update and first-release acceptance) remains `planned`. No implementation, migration, commit, merge, push or release was authorized in this session.

**Operator decision:** Stop further manual searches for missing attachments. Retain the original capture, both permanent archives, the separate repaired B archive, confirmed Mac media/avatar packages, existing logs and reports. Do not resume manual recovery automatically. The decision does not alter the formal acceptance criteria, the source evidence or the replay eligibility rules. [Specification](../specification.md#7-acceptance-criteria), [implementation plan](../implementation-plan.md#release-iterations).

## Actual state and previously accepted work

| Milestone | Verified state and limitations |
| --- | --- |
| T01/T02 | Audit and implementation reference complete. |
| T03/T04 | Accepted capture, including the field-performance correction. Fresh Note9 capture saved 29,987 media files; the unchanged repeat transferred zero files. [Practical capture](T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture). |
| T05–T07 | Accepted selection, account import and sequential offline replay; phone attribution and Samsung incremental compatibility accepted. Three native increments reproduced 166,251 messages in B. [T05](T05-offline-base-preparation.md), [T06](T06-offline-account-import.md), [T07](T07-incremental-import-and-replay.md), [attribution](WAB-03-phone-account-selection.md), [native increments](T07-native-increment-compatibility.md). |
| Stage 1 field gate | A is accepted: 263 messages, 14 retained attachments, zero-copy repeat and fresh offline replay. B's permanent archive opened directly with all 166,251 messages and 1,865 chat rows unchanged, but its incomplete receipt still records 72 verified attachment conflicts and cannot be used by standard replay. [Field evidence](stage-1-offline-field-check.md#viewer-correction-and-permanent-recovery-of-a). |
| T08/T09 | Accepted stable attachment paths and offline contact refresh, including Viewer display and replay. [Stable paths](T08-stable-paths.md), [contacts](T09-offline-contact-refresh.md). |
| T10/T11 | Accepted reports and evidence-based Mac recovery. 102 verified local files restored 103 B attachment slots; the separate repaired B archive was built from saved inputs and Viewer returned the expected bytes for all 103. Its report contains 2,124 unresolved attachment rows, including 72 conflict rows at 71 source paths. The original permanent B was not replaced; historical folder ownership ambiguity prevented its in-place migration. [Reports](T10-media-reports.md), [recovery](T11-mac-attachment-recovery.md#note9-field-check). |
| T12 | Accepted local avatars. 303 verified images in each B archive; repeat copied zero files. [Avatars](T12-local-avatars.md#note9-field-check). |
| Viewer navigation | Accepted independent code and field review. Tested fresh opens were below one second, and populated Info took 45–256 ms on the tested Mac and archive. [Performance evidence](viewer-navigation-performance.md#verification-and-field-results). |
| T13 | Planned: routine update workflow, summary and first-release acceptance. No separate T14 task is defined. |

The results above are documented field evidence, not a fresh inspection or new modification of private WhatsApp archives during this assessment. Distinguish ordinary missing attachments, which may be reported without disqualifying a complete receipt, from verified conflicting bytes, which prevent a completed receipt and standard receipt replay. The current implementation also prevents progressing from a conflicted selection. Recovering some attachments and recreating B from selected source inputs does not establish a successful replay of its permanent receipt chain. Do not claim that all media was restored or that release acceptance passed.

## Fresh independent source and delivery verification

- The independent release audit ran the exact current implementation in a temporary copy: **1,956 tests passed in 44.32 s**. Ruff lint and repository formatting checks passed (224 files); package source distribution and wheel builds succeeded.
- The reviewer installed the built wheel and its 17 resolved dependencies in a fresh Python 3.12.13 virtual environment on this Mac, without system site packages. `uv pip check` and both installed console commands' help passed outside the checkout. The installed CLI also repeated and replayed two synthetic accounts; fresh Viewer starts served the packaged HTML and JavaScript, correct account-specific chats and attachment bytes. This is a package-install smoke test, not the required clean-Mac acceptance, managed persistent installation or upgrade test.
- The existing test and release workflows explicitly install dependencies without `Pillow`, which is now a core declared dependency and is imported during test collection. The reviewer reproduced that exact dependency list in a fresh environment: collecting `tests/archiver/test_offline_avatar_packages.py` exited 2 with `ModuleNotFoundError: No module named 'PIL'`. Fix and test the CI dependency setup before publication: [.github/workflows/tests.yml](../../.github/workflows/tests.yml), [.github/workflows/release.yml](../../.github/workflows/release.yml), [pyproject.toml](../../pyproject.toml).
- The separate account audit reran two relevant synthetic Viewer tests. A further synthetic smoke used two distinct public managed imports and simultaneous Flask clients for each account with identical native identifiers and relative attachment paths. Text, media bytes, search results and persisted settings stayed isolated. No live in-Viewer account switcher was implemented or tested.
- The independent fork check found no open pull requests or releases. Fork `master` remains `0ad5ff994382b28656e47946b8c29506972dfcff`. The local work has not been published.

## Use the permanent archives now, without migration

The first-release requirement explicitly permits separate Viewer instances, one for each account. Use the already-confirmed permanent `wab/<account-folder>/` roots, not the parent `wab/` folder and not an automatic choice of the repaired B. For the accepted implementation, the existing launch command accepts an explicit archive root and optional port:

```shell
wab-viewer <permanent-account-A-root> --port 5000
wab-viewer <permanent-account-B-root> --port 5001
```

Use the intended installed checkout; keep the local default bind address. Either open them in separate tabs or stop one Viewer and launch the other. Close the relevant Viewer during an import/update. The managed Viewer preserves native messages and chat rows, but startup can still refresh its caches and indexes. A and B can be browsed now without completing a missing-file hunt. Do not replace B, move either source tree, perform in-place migration, or run a blocked replay merely to view an archive. The separate repaired B remains an optional verified recovery copy, not the permanent target automatically. Transition from a separate legacy layout requires inspection and operator agreement. [WAB-04](../specification.md#wab-04-working-archive-updates), [Viewer usage](../viewer/index.md#quick-start).

An integrated account selector inside a single Viewer is explicitly deferred by the approved first-release scope; it is not a condition for production readiness. If the operator later requests it, plan it separately around existing isolated account contexts, preserving archive attribution and settings. [Further development](../specification.md#8-further-development).

## Remaining release work and recommendation

The current software is a useful, locally verified **pre-production checkpoint**. Individual accepted capabilities can be used now with separate archive roots. It is not the approved first release. Do not block useful viewing on searching for every missing file, or conflate an absent attachment with contradictory source bytes.

1. Preserve this checkpoint. No further manual attachment search is scheduled.
2. Before B's regular update and first-release field acceptance, obtain an explicit operator decision on safe handling of its existing conflicts. Under current rules B remains incomplete, cannot advance from the conflicted selection and cannot replay that receipt. A future change or acceptance of a revised policy for safely retaining/reproducing unresolved conflicts must be separately approved and tested; never silently attach unverified bytes or mark conflicts as resolved. If the current rule remains unchanged, the B gate remains open without resuming manual searches.
3. Assign T13 separately. Compose the accepted capture and offline import entry points into the minimal ordinary update workflow, provide the required aggregate summary and clear incomplete results, and document first setup, updates and recovery. Fix CI's missing dependency and verify a clean Mac installation. Reuse completed field evidence rather than repeating broad investigations.
4. Complete the remaining two-account practical update/replay checks (including the agreed handling of B), failure recovery, standard upstream Android/iOS regressions and source-integrity checks. Run the final suite and conduct independent acceptance review on the exact release candidate.
5. With separate authorization, create the reviewed Git checkpoint and planned fork PR, verify CI, then publish the first release only after the agreed acceptance criteria have been met. No Git commit, merge or push was performed here.

## Recoverable local source checkpoint

The repository's base commit is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`. No changes were staged. The accepted later source, tests and documentation were still in the working tree rather than committed. The retained source checkpoint is under `.local-checkpoints/2026-11-30-pre-production/` in the repository directory; this dedicated local folder is Git-ignored. Its access permissions restrict it to the local owner.

It contains the full tracked and nonignored untracked source tree (including this assessment and the updated handoff), a binary-capable tracked patch against the named base, an archive of all untracked files, a per-file SHA-256/mode manifest, captured Git status and recovery/verification instructions. It does not contain `.git`, ignored caches, local configuration, dependencies, captured databases, actual keys, private backups or WhatsApp media. The checkpoint retains source bytes, rather than only recording blob identifiers of untracked files. The external `SHA256SUMS` and `source-manifest.json` record the archive and file fingerprints; they deliberately remain outside the hashed source tree to avoid circular references. The retained verifier checks the full archive and independently reconstructs the tree from the base Git archive plus patch and untracked files in temporary storage, without changing the active checkout. Keep the directory when cleaning ignored files; it is not a substitute for a separate data backup or Git publication.
