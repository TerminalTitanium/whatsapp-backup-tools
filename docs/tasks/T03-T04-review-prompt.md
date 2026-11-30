# Independent review — T03 and T04

> Completed on 2026-11-29. See the [review and subsequent operator disposition](T03-T04-review.md) and the [final combined result](T03-T04-re-review.md#final-combined-result-2026-11-29). Do not reopen withdrawn findings or repeat the original review.

Review the completed database/contact snapshot capture and cumulative device media implementation together. Both tasks are `ready-for-review`; their changes share an uncommitted working tree. Do not implement fixes.

## Inputs

- [T03 — Device snapshot capture](T03-device-snapshot-capture.md) and [T04 — Cumulative device media](T04-cumulative-device-media.md), including their acceptance criteria and implementation records.
- `AGENTS.md`, [specification.md](../specification.md) (WAB-01, WAB-02, relevant WAB-10), and the corresponding sections of [Implementation Reference](../research/T02/Implementation%20Reference.md).
- Baseline `db9062e`. Inspect `git diff db9062e` and the new untracked implementation/test files listed in T04. Do not miss untracked files or reopen the old bundle and research.

## Review

Verify scope, correctness, source integrity, meaningful incomplete results, the fast media path, full verification, and compatibility with upstream commands. Check whether the tests actually exercise the required scenarios. Pay particular attention to preservation of previous bytes, conflicting paths, verified transfers, interruption and repeat capture. Flag concrete defects or meaningful acceptance gaps, not hypothetical enhancements.

Run the focused synthetic tests for T03/T04, ADB and CLI, and lint/format on the touched files if the environment permits. Do not repeat the implementer's mutation campaign, run unrelated full suites, conduct new research, or access the real phone. Record unverified real-device behavior separately rather than requiring another preliminary research cycle.

## Deliverable

Write one concise review in `docs/tasks/T03-T04-review.md`: findings ordered by severity with file:line evidence, verification actually performed, and a separate verdict for each task (`accepted` or `changes-requested`). Update the two task records with their verdict, remaining work and a link to the combined review. Accept the implementation only when its assigned criteria are met; do not claim real-device acceptance or measured USB performance.

No code fixes, commits, merges, pushes, or additional task implementation. Stop after the review and handoff.
