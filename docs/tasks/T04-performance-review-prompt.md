# T04 — Independent performance correction review

**Review status.** The implementation, measured new-file transfer performance and operator-selected full capture and repeat are `accepted`. [Review result](T04-performance-review.md#independent-re-review) · [Device evidence](T03-T04-real-device-acceptance.md#corrected-transfer-and-fresh-capture)

## Assignment

Review the actual correction against its recorded baseline/diff, the November 30 [WAB-02 clarification](../specification.md#wab-02-cumulative-device-media) and the implementer's acceptance criteria. The baseline is `690a26b` plus the pending Samsung listing fix; review that fix separately if included in the uncommitted changes. Do not reopen already accepted synthetic findings unrelated to the correction.

Focus on these questions:

1. **New-file performance:** Does normal initial/resumed/new-media capture use the fast transfer path without separate per-file remote digests, separate full-content reads on either side or added ADB operations? Independently verify call-count coverage for new and unchanged files, not just the repeat test. Check the real transfer timing against a genuinely comparable original WAB sample (same files/device/volume, counts and bytes). A material transfer regression or absence of credible comparable evidence is not a passed performance check; distinguish fixed discovery overhead and measurement variability.
2. **Source preservation and evidence:** Are existing verified inventory records, collision paths, snapshots and saved media retained without recopy/overwrite? Ordinary successful transfers validate outcome/size and record their limited basis, rather than claim content equality. Known failed/truncated transfers, conflicts or corruption are not accepted. Fast-mode entries, interrupted/resumed runs and unchanged repeats behave correctly without mass fallback hashing.
3. **Scope and regression:** Explicit `--verify-media` still verifies content, retains known local failures and reports insufficient evidence. T03 database/contact behavior, Samsung listing compatibility and standard upstream commands remain intact. No out-of-scope redesign.

Run the relevant focused regressions and inspect the recorded real-device evidence. Do not repeat an already completed comparable benchmark, make another full media copy, launch a live capture while another may run, or access private source contents unnecessarily. If actual performance is unverified, state that separately and leave practical acceptance pending. No code fixes, broad test campaign, commits, merges or pushes.

## Handoff

Write `docs/tasks/T04-performance-review.md` with the actual reviewed checkpoint, concise actionable findings (or none), focused verification and measured performance evidence, separate listing-fix verdict if applicable, and verdict for the performance correction. Distinguish synthetic correctness from real transfer acceptance; mark accepted only with independent evidence for the applicable criteria. Update the correction task record and hand off to the architect.
