# T13 — Routine update and fork acceptance

**Status:** accepted for the routine-update implementation and legacy conflict-recovery scope of this draft candidate. The remaining release field checks are open. The operator authorized an English draft pull request in the fork. Publishing a tag or a release requires a separate decision.

## Scope and implementation

The `wab-archiver update --root ROOT --device LABEL` command uses the capture manifest from its own run, then applies the selected full backups to their individual accounts using the existing import transaction. The terminal offers numbered database and increment selections and the existing authenticated owner preview. An unattended caller can specify each base, account, key file and selected increments. An unchanged active input can reuse its recorded owner, key and scope. The import checks its predecessor under lock. Earlier public commands remain available.

An incoming media conflict retains the existing bytes and records the omitted file. A successful capture or import can finish as `complete-with-conflicts`. Each new conflict-bearing import receipt binds its omitted slots to the stable attachment identities and SHA-256 of its missing-media CSV. Replay respects those historical omissions and fails if it loses an originally available attachment or the conflict report changes. Known local integrity failures, copy errors, failed account validation and interrupted publication remain failures. Each successful account is independent of failures processing another selected account.

The aggregate summary, capture log, individual account receipts, per-stage times and both CSV reports are stored in the device log tree. The [command reference](../archiver/command-reference.md#update-one-or-more-android-archives) gives first-run, repeat, legacy transition and error recovery instructions. Keep the original incomplete receipts and sources. No manual missing-attachment search is part of this task.

The GitHub test and release jobs install the declared package and test extras, including Pillow. Hosted test runners also check installed entry points outside the checkout. The fork release workflow builds the sdist and wheel and uses GitHub Releases. The fork version is `0.80+terminaltitanium.1`.

## Baseline and verification

The unchanged Git baseline is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3`. The [pre-production checkpoint](pre-production-checkpoint-2026-11-30.md) fully reconstructs the starting tree. Its aggregate source SHA-256 is `a07ad42af3a27c4870c88ff82907abef16997e7e0afbcd386964a2631a3145a2`. The SHA-256 of the sorted 234-file runtime, tests, workflows and packaging checksum list is `d5aa954e05350e59d5671fec0f44721d65f32554db5e9e0c723b12ad767950f9`. The isolated verifier and release-delivery checkout can compare this list against the candidate. The separate fork PR identifies the public release candidate.

- Synthetic tests exercised two-account initial capture, a later confirmed database, zero new transfer on an unchanged media set, retained valid bytes, omitted conflicting bytes, preserved earlier evidence, replay into a fresh directory, rejection of a changed report and legacy incomplete receipt, and partial account and capture failures.
- The final integrated run passed 1,986 tests on macOS with Python 3.12.13 in 53.24 seconds. Ruff lint, Ruff formatting and Git whitespace checks passed. One headed browser test was intentionally excluded from the default suite. The T14 implementer ran its real-browser case separately.
- The initial fork wheel and sdist built locally. A clean virtual environment on the existing Mac installed the fork wheel and all declared dependencies. A second environment used the installed 0.80 pre-production checkpoint wheel to produce a published incomplete receipt, then upgraded in place. Repeating the selection registered a new conflict-bearing receipt with zero new copies. The clean installed fork replayed this receipt offline and served the valid attachment through its installed Viewer, with the conflict omitted, the historical receipt unmodified and the original database SHA-256 preserved. These runs are independent from a clean macOS host or hosted CI.
- The [T14 record](T14-viewer-account-switcher.md) tracks Viewer switching. The [iPhone beta](ios-beta-preflight.md) has been independently accepted in synthetic scope. Extraction from a physical iPhone has not been performed.

## Independent review and field results

The independent reviewer accepted T13 implementation and legacy conflict recovery against the 234-file digest above, with no blocking code findings. The reviewer ran 80 focused tests with one optional UI case deselected, then used independently isolated working copies of the real saved account data.

- An exact repeat on the delivered repaired B copy took 25.6 seconds, copied zero files and zero bytes, and produced a new `complete-with-conflicts` receipt. The old incomplete receipt remained unchanged. The two report outcomes were 2,052 ordinary missing and 72 conflicting attachment rows.
- Standard offline replay from the new active receipt chain completed in 114.8 seconds. The original Android base and three selected increments in both source sets matched their recorded SHA-256.
- The rebuilt and repaired archives matched every native chat, message and message-media row in both directions (1,865, 166,251 and 32,364 rows). All 29,860 distinct indexed archive paths matched by SHA-256. All 103 previously recovered Mac attachment slots matched the expected digests. All 72 conflicted slots had a NULL archive path in both archives.
- One Viewer process served the real A and B copies. Independent verification followed A to B and back to A, searched both accounts and retrieved a decoded JPEG with verified bytes from each. [T14 review](T14-viewer-account-switcher.md#independent-review)

## Remaining release checks

The unchanged original permanent B was not migrated. The practical check used a disposable clone of the separately repaired archive. No new real phone backup was available to verify a later hardware capture. Successive updates were exercised with synthetic captures. A fresh virtual environment on the existing Mac and an in-place wheel upgrade were tested. A clean physical Mac remains a field check. Real iPhone extraction has not been performed. These limits remain visible for the draft PR; they do not authorize a release tag or publication.

## PR #3 initial hosted CI and portability correction

The first [fork draft PR](https://github.com/TerminalTitanium/whatsapp-backup-tools/pull/3) candidate was commit `f32eef4e890b02164e6c1e37634bd0d8931691e9`. The local source checkpoint from December 1, 2026 has fingerprint `a423e196c885e9b405009cfa8822238356243840f2fb12d35e10f40d1951a4d9`. Ubuntu and Ruff passed. The hosted Windows job reported 24 failures, 1,961 passes, one skip and one deselection; macOS failed one retained-navigation test and passed 1,985 tests. [Initial Actions run](https://github.com/TerminalTitanium/whatsapp-backup-tools/actions/runs/46513201014)

The Viewer correction releases request-local SQLite connections on context teardown and keeps exclusively leased managed connections reusable while the app runs. After serving requests, the embedded owner can join database workers and close the idle pool, cache and archive connections. End-to-end workflows close the embedded Viewer before changing or moving its archive. Read-only preserved SQLite connections use encoded absolute file URIs, including when attaching the navigation cache. Verification reproduced the original error on SQLite 3.42.0 compiled with URI handling off by default and confirmed that the corrected reader could query the attached read-only database. macOS verification of this subset passed 1,987 default tests with one optional browser case deselected. The initial hosted Windows and macOS runs remain historical failed runs.


The portability correction compares file-descriptor metadata consistently for preview and avatar verification, retains full-width Windows filesystem identifiers in SQLite, preserves raw contact-export line endings and prevents unmanaged archives from receiving a lock file. It records Windows-unrepresentable Android paths explicitly. Regression coverage distinguishes signed/oversized file identifiers, path-level creation times from descriptor change times, an actual change during confirmation and Windows file naming limits. The real Chrome collection-switching smoke passed again after the SQLite changes. Hosted Windows results on the corrected commit are tracked in PR #3.
