# Architect handoff — offline account selection and archive import

**Role:** planner/architect, not implementer. The operator requested the next architecture assignment after accepting the T03/T04 synthetic capture scope. Do not implement code or start a new research stage in this assignment.

## Inputs

- `AGENTS.md`, [specification.md](../specification.md) (storage, WAB-03/04 and relevant WAB-10), and the WAB-03/04 sections of [Implementation Reference](../research/T02/Implementation%20Reference.md). These consolidate prior research; do not reopen the bundle, stash or historical drafts.
- [Final T03/T04 result](T03-T04-re-review.md#final-combined-result-2026-11-29), [T03](T03-device-snapshot-capture.md), and [T04](T04-cumulative-device-media.md). The authorized combined development-branch checkpoint contains both accepted tasks; source fingerprint `c7dfaa8b6c151d867db93a1a84d5c8008a7151b2af764bb2949bd21d93fcf0e3`. Integrated focused verification passed 383 tests. Actual phone/volume acceptance remains a separate pending operator check, not a new preliminary research task.
- Inspect the current code only where required to verify the concrete upstream integration points. `capture` already creates independent device snapshots, cumulative media/inventory and cumulative contacts; do not redesign capture or re-open its accepted limitations.

## Assignment and deliverable

Prepare a concise next-increment plan in `docs/implementation-plan.md`, with small, ordered implementation tasks (T05 onward), dependencies, acceptance criteria and decisions that still require operator confirmation. The target is offline selection/preparation of a saved database and a standard per-account WAB working archive, using existing Archiver functionality as much as possible.

- Preserve the source snapshot and media bytes. Use recorded saved-file evidence and confirmed root/path mappings. No phone connection is required for offline processing.
- Keep account-folder attribution explicit when reliable ownership evidence is unavailable; matching filename, size or decryption success is not sufficient. Plan key handling, validated working copies, confirmed incremental-backup selection and safe archive updates within WAB-03/04.
- Preserve upstream commands, avoid needless media recopy/hash passes and whole-archive duplication. Keep independent account archives and a repeatable import of already saved data. Do not pre-implement WAB-05 onward.
- Identify only concrete unresolved requirements or integration blockers. Prefer the smallest useful increments and focused synthetic acceptance checks; no speculative framework, broad test campaign, real backup data or live-phone experiments.

Stop after presenting the proposed architecture and task decomposition for the operator's agreement. The next implementer receives only an approved, discrete assignment.

## Architect result (2026-11-29)

**Status:** Planning deliverable prepared; awaiting operator approval. T05–T07 are planned, not authorized for implementation.

**Baseline:** `690a26b` (`Add Android device capture and cumulative media`) on `development/whatsapp-rework-2`; the worktree was clean at planning start.

**Deliverable:** [Implementation plan](../implementation-plan.md) — T05 selection and verified full-backup preparation, T06 base-only account import and safe repeat updates, T07 confirmed increments and offline replay, with dependencies and synthetic acceptance criteria. The plan proposes the offline CLI, explicit account confirmation, preservation/order policy and local key-file representation.

**Evidence and limits:** Used the specification, consolidated T02 reference, T03/T04 task records, final independent acceptance and existing CLI documentation. No source code inspection, new research, test reruns or implementation. The actual decryption/authentication integration remains a focused T05 check; Samsung and archive-volume acceptance remain pending separately.

**Next:** Obtain approval of the plan's decisions, then prepare the T05 assignment only. No task implementation, commit, merge or push has been authorized by this planning handoff.
