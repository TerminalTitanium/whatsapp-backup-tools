# Assignment: Consolidate the implementation reference

Prepare one concise, actionable reference for the new WAB implementation. The next developer should be able to start work without reading the old bundle, the previous research reports, or their long review history.

## Sources

- Current requirements: `~/Downloads/WAB-Development-Plan.md` (WAB-01–WAB-10). The English version is available as `dbe28df:docs/specification.md`.
- Upstream code: WAB v0.80, `0ad5ff9`. The current branch `development/whatsapp-rework-2` has the same application code.
- Previous implementation: [T01 consolidated audit](../T01/Previous%20Implementation%20Audit.md). It already compares upstream and the bundle's relevant revisions. Consult an old code reference only when needed to resolve a concrete ambiguity; do not repeat the bundle audit.
- Previous Stage 0 research is preserved in Git object `34c2894a3fac889ac479fc875cf8878cbef1ebd7` (the untracked-files tree of stash `ddab1b5`). Read its `docs/research/stage0-handoff-T01-T05.md` and `docs/research/stage0-independent-review-T01-T05.md` first, using `git show <object>:<path>`. Consult the individual `T01`–`T05` reports only for relevant details. The task records in `ddab1b5:docs/tasks/` establish the final research state; the T02 report was revised after review. Not all findings were accepted.

## Work

1. Extract actionable findings that still apply to the new requirements, reconcile the earlier research with T01, and discard duplicated, superseded, or speculative material. Keep upstream WAB as the foundation; do not treat the bundle as a codebase to port.
2. For each relevant functional area, identify the existing upstream modules/functions to retain or extend, the minimum useful change, important pitfalls, and the smallest meaningful verification. Give precise source references for significant points, with enough context that the implementer does not have to reopen the historical reports.
3. Resolve disagreements using the current requirements, actual upstream code, and the recorded review qualifications. Clearly label uncertainties that matter for implementation; do not convert unverified hypotheses into facts or invent new requirements. The operator has chosen to skip further preliminary phone research. Do not reopen that decision or run another research cycle.
4. End with the recommended first small implementation increment, its scope and a concrete acceptance check. Prioritize reuse of the original application's functionality and a straightforward path to the WAB-01 device capture requirement; avoid speculative infrastructure and future-feature work.

## Deliverable

Replace the placeholder in `docs/research/T02/Implementation Reference.md` with a standalone reference in English:

- One short paragraph stating the implementation direction.
- A compact table or grouped bullets mapping the relevant WAB requirements to upstream code, minimal changes, pitfalls to avoid, and verification.
- A short list of unresolved assumptions that genuinely affect implementation, with conservative dispositions where possible.
- The recommended first implementation increment.

Aim for a few readable pages at most. Include only information that changes an implementation decision or prevents a known mistake. Do not reproduce code, old task records, experimental scripts, review discussions, or the old implementation plan. Avoid repeating the specification. No new code, device access, full test runs, benchmarks, dependency changes, branch changes, stash application, merges, or commits. Read-only inspection of source material is sufficient; only write the single reference file. Once it is ready, stop.
