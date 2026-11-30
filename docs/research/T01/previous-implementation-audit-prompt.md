# Research assignment: Lessons from the previous WAB implementation

## Objective

Investigate the previous Android archive implementation to identify what may have made it slower, more complex, or less comfortable to use than the original WhatsApp Backup Tools (WAB). The result will inform a new, minimal extension of upstream WAB; it is not a plan to restore the old implementation.

The operator found the previous version slow and suspected unnecessary processing, checks, and terminal output. Treat this as an observation to investigate, not as an established technical diagnosis.

## Inputs

- Original WAB v0.80: commit `0ad5ff994382b28656e47946b8c29506972dfcff`.
- Current work: `development/whatsapp-rework-2`, based on upstream WAB plus the repository workflow instructions.
- Previous implementation: `~/Downloads/whatsapp-backup-tools-2026-11-28.bundle`.
- Primary comparison revision: `4a30070620faf8b1a38e53163eafc89fb8e92cb5` (`feature/preserve-device-databases`). This commit is already available locally as `origin/feature/preserve-device-databases`; the bundle contains the same revision. Consult `a272783` or `abcf03c` only if needed to explain a meaningful change in behavior.
- Project requirements: `~/Downloads/WAB-Development-Plan.md` (Russian). Use it to understand the intended functionality, not as an instruction to implement or repeat its entire research process.

## Focused investigation

1. Compare the original and previous implementations' normal capture, archive update, and viewing workflow. Identify existing upstream functionality that should remain unchanged and new work introduced by the previous implementation.
2. Trace the initial and repeat operations far enough to identify concrete potential performance costs: repeated scans, full-file checks, hashing, transfer or copy operations, subprocess invocations, temporary data, database work, and progress or logging overhead. Check where work is repeated, and distinguish necessary integrity checks from avoidable work. Do not assume that a large code diff or a long test suite causes runtime slowness.
3. Examine the command-line experience: additional commands or prompts, progress behavior, and whether the old workflow makes the operator repeat actions unnecessarily. Identify the most important differences from the upstream experience.
4. Recommend what to preserve from upstream, what small ideas from the old version are worth reconsidering, and what should not be carried into a new implementation. Prefer simple extensions to existing upstream components and unchanged behavior for existing commands. Reuse is a possibility, not a requirement.

## Boundaries and verification

- Read `AGENTS.md`. This is a research-only assignment. Do not change application code, tests, dependencies, existing Git branches, or Git history.
- Inspect the relevant diffs and calls directly; use existing local Git objects or an isolated temporary repository if the bundle must be opened. Do not merge or check out the previous implementation over the current worktree.
- Start with code evidence. Run a small, focused comparison using synthetic data only if it would materially resolve an important uncertainty and is practical with the available local environment. Do not run full test suites, undertake broad audits, or create elaborate benchmarks just to complete this report.
- Do not access the connected phone, real private backup contents, personal records, or keys for this assignment. A separate practical device investigation will establish actual phone behavior.
- Cite the revision and file:line location for significant findings. Distinguish directly observed behavior, measured results (if any), reasoned performance hypotheses, and unknowns. Do not claim that a bottleneck was measured if it was only inferred from code.
- Make one focused pass; stop when the evidence is sufficient to guide the new implementation. Do not propose speculative architecture or expand the specification.

## Deliverable

Write the research results in `docs/research/previous-implementation-audit.md`, replacing its placeholder with a concise report (aim for one or two pages). Include:

- A short verdict and the most important differences from upstream.
- Up to five prioritized, actionable findings with evidence, likely impact, and a recommendation.
- A breakdown of upstream functionality to keep, limited ideas worth retaining, and old complexity to leave behind.
- A short account of verification performed, measurement limitations, and any specific questions that genuinely require the later practical phone experiment.
- Research status and the exact revisions examined, so another session can continue from repository artifacts alone.

Do not implement changes. The next design should be based on upstream WAB and the approved requirements, with the previous implementation treated as evidence, not as the foundation.
