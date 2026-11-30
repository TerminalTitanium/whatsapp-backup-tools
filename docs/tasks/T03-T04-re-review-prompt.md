# Focused independent re-review — T03 and T04

> Completed; the final RR03-01 follow-up is also accepted. See the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29). This prompt is historical, not an open assignment.

Both tasks are `ready-for-review` after the operator-approved corrections. Review only the active correction scope and directly affected regressions. Do not implement fixes.

## Inputs

- `AGENTS.md`, [approved corrections](T03-T04-correction-prompt.md), the **Operator disposition** in the [original review](T03-T04-review.md), and the relevant clarified WAB-01/02/06/10 requirements in [specification.md](../specification.md).
- The **Correction record** in [T03](T03-device-snapshot-capture.md) and [T04](T04-cumulative-device-media.md), including the implementer's results and remaining limitations.
- Baseline `db9062e` on `development/whatsapp-rework-2`. The corrected implementation is uncommitted; SHA-256 of `shasum -a 256` output for the nine touched Python files sorted by path is `3d580e20776473f746cd46e7c96841a17678c9c5d15308b7f2aee62bf70e1303` (confirmed by the coordinator). The implementer started from the original reviewed fingerprint `b9c18487…434d`. Inspect `git diff db9062e` and the four untracked files `wab_archiver/capture.py`, `wab_archiver/media_inventory.py`, `tests/archiver/test_capture.py`, and `tests/archiver/test_capture_media.py`; include the changed `wab_archiver/android_handler.py` contact reader. Do not reconstruct the earlier tree or redo the original review.

## Review scope

1. Confirmed-label fallback and refusal of known contradictory device identity, without extra reassociation or phone-switch handling.
2. Contacts: independent immutable snapshots; cumulative new/meaningful updates and retention of missing/deleted/empty names; failed/partial retrieval on either output stream cannot erase valid prior data; unchanged merge succeeds. Check the contact classification refactor preserves existing reader behavior and the cumulative file remains reader-compatible. Respect the operator-approved simple contact identity rules; no new matching/Viewer work.
3. Clear connection/discovery failure reporting with the limited recheck; optional absent roots and zero new media on an unchanged repeat remain normal.
4. Known local integrity conflicts are persisted before a failing/unavailable device digest can obscure them, and a subsequent fast capture does not skip them.
5. Explicit full verification reports unindexed local media and distinguishes confirmed absence from unavailable device evidence, without overwriting prior bytes. The unchanged fast path still does no local-tree scan, media transfer or full-content hashing.

Check that the added regression tests actually exercise these behaviors. Flag concrete active acceptance gaps or regressions only. R03-04-06/07/08 are withdrawn; no exceptional ancestor-collision remapping, identifier redaction or retry-byte accounting. The narrowed parts of R03-04-01/03 must not be reopened. No new speculative tests, mutation campaign, broad suite, benchmarks, prior research or real-phone access.

## Verification and deliverable

If the environment permits, run the four focused files `tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py` (implementer reported 325 passed), `tests/archiver/test_android_handler.py` (57 passed), and Ruff lint/format on the nine touched Python files, plus `git diff --check`. Record actual results, not the implementer's counts as independent evidence.

Write one concise re-review result in `docs/tasks/T03-T04-re-review.md` with any concrete findings and file:line evidence, verification performed, and separate `accepted` or `changes-requested` verdicts for T03 and T04. Update both task records with their verdict, checkpoint and link. Accept the implementation if the approved synthetic criteria are met; real-device acceptance and USB performance remain unverified. Leave the coordinator handoff file to the coordinator.

No code fixes, commits, merges, pushes or additional task implementation. Stop after the re-review and handoff; the operator plans a real-phone first and unchanged-repeat capture next.
