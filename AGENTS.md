
# Project Instructions

## Engineering Principles

- Prefer simple, maintainable solutions.
- Avoid unnecessary abstractions and speculative features.
- Verify assumptions against the actual codebase.
- Keep changes within the assigned task scope.
- Use English for technical communication, code,
  documentation, and commit messages.

## Sources of Truth

- `docs/specification.md`: project requirements.
- `docs/implementation-plan.md`: task decomposition
  and dependencies.
- `docs/tasks/`: task state and execution records.
- Git: implementation history.
- Tests: verified system behavior.

Do not rely on previous conversation history
as the authoritative project state.

## Roles

### Planner

- Decompose approved requirements into discrete tasks.
- Define dependencies and acceptance criteria.
- Identify unresolved requirements.
- Do not implement during the planning phase.

### Implementer

- Read the assigned task and relevant requirements.
- Inspect the existing implementation.
- Implement only the assigned scope.
- Run relevant verification.
- Record results, limitations, and affected components.
- Hand off the task for independent review.

### Reviewer

- Inspect the actual changes and acceptance criteria.
- Verify correctness, regressions, and test coverage.
- Record actionable findings and a review verdict.
- Do not modify implementation code during review.

## Task Lifecycle

- planned
- in-progress
- ready-for-review
- changes-requested
- accepted
- blocked

Do not mark implementation as accepted without
independent review.

## Handoff

Before ending a task session, update its task record with:

- Current status.
- Implementation or review results.
- Relevant Git commit references.
- Verification evidence.
- Remaining work and unresolved issues.

A new session must be able to continue using
repository artifacts alone.

## Git Workflow

- Preserve unrelated changes.
- Record a stable implementation checkpoint for review.
- Review changes against the recorded baseline.
- Do not commit, merge, or push unless authorized.
- Use separate worktrees for concurrent modifications.

## Requirements Management

- Do not silently change approved requirements.
- Report contradictions and blocking ambiguities.
- Do not introduce out-of-scope functionality.

## Sensitive Data

- Never commit credentials, keys, tokens,
  personal data, or real private backup contents.
- Prefer sanitized test fixtures.
