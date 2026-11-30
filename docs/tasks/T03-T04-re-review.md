# Focused independent re-review — T03 and T04

**Date:** 2026-11-29

**Checkpoint:** uncommitted implementation on `development/whatsapp-rework-2` against `db9062e`. The nine-file source fingerprint was independently confirmed: `3d580e20776473f746cd46e7c96841a17678c9c5d15308b7f2aee62bf70e1303`.

> The remaining RR03-01 correction has since been independently verified. The historical review below is retained; see **Final combined result** for the current accepted synthetic checkpoint.

## Remaining finding

**RR03-01 — Medium — Cumulative names can regress when the same number has phone and WhatsApp records (T03, R03-04-02).** `wab_archiver/android_handler.py:534-549,552-600,620-638`. The merge protects meaningful values only within `(kind, first normalized number)`. The existing reader, correctly unchanged, prefers WhatsApp rows over phone rows for the same normalized number. Consequently a new numeric-placeholder WhatsApp row can mask a known meaningful phone name, or a retained old WhatsApp row can mask a newly retrieved meaningful phone name. The claim that newly retrieved rows always win is not true across these two supported kinds.

Two small synthetic captures using the existing fixtures confirmed the defect: (1) a known phone name followed by the same phone row plus a WhatsApp row with its number as the name resulted in the numeric name being returned by `load_contacts`; (2) a previous WhatsApp name followed by a meaningful new phone name for the same number resulted in the old name being returned. Both repeats exited 0 with complete manifests. Earlier snapshots remained intact. The existing cumulative test (`tests/archiver/test_capture.py:569-618`) uses different numbers for the two kinds and misses this ordinary overlap. The reader's precedence is explicitly tested in `tests/archiver/test_android_handler.py:307-317`.

**Required correction:** make the cumulative merge preserve and update the effective known meaningful name for the same already-recognized normalized number across these supported row kinds. Do not change the established upstream reader precedence, raw snapshot exports, or add fuzzy matching. Add one focused regression covering a new placeholder and a meaningful update across the two row kinds. No other new contact features are required.

## Approved correction checks

| Finding | Re-review result |
| --- | --- |
| R03-04-01 (narrowed) | Met. Known contradictory identity is refused; missing serial uses the confirmed label with recorded association and without rewriting `device.json`. (`capture.py:190-245`; `test_capture.py:631-665`.) |
| R03-04-02 | Partial/provider-error retrieval, immutable snapshots, safe cumulative publication and unchanged merge are corrected. The effective-name overlap above remains an acceptance gap. |
| R03-04-03 (narrowed) | Met. Empty/failed discovery reports the actual cause with a limited connection recheck; absence of optional roots and unchanged media are not errors. (`capture.py:1167-1218,1241-1255`; `test_capture.py:446-465`; `test_capture_media.py:184-199`.) |
| R03-04-04 | Met. Local SHA-256 mismatch is checked first, the conflict is committed immediately, and the next fast repeat reports it again. (`capture.py:760-789,967-995`; `test_capture_media.py:489-513`.) |
| R03-04-05 | Met. Explicit verification reports unindexed local files, keeps their bytes, and distinguishes unavailable listings from confirmed absence. The local walk is restricted to verify mode. (`capture.py:684-688,877-927`; `test_capture_media.py:515-549`.) |

## Verification performed

- Inspected the corrected tracked diff against `db9062e`, the four untracked Python files, the contact-reader refactor and the focused regression tests against the operator-approved scope. Did not reopen R03-04-06/07/08 or the withdrawn parts of 01/03.
- `python -m pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py tests/archiver/test_android_handler.py -q` — **382 passed in 7.29s** (macOS, Python 3.12.13, pytest 9.2.0, existing isolated environment; 325 focused tests plus 57 existing reader/Android-handler tests).
- Ruff 0.17.6 lint and format checks on the nine touched Python files passed; `git diff --check db9062e` passed. The unchanged-repeat test confirms zero media pulls, device digests and local rehashes; the verify-only orphan tests confirm that the fast path does not report those files. The additional two small contact examples above were synthetic, not a new test campaign.

## Verdicts

| Task | Verdict | Remaining work |
| --- | --- | --- |
| [T03 — Device snapshot capture](T03-device-snapshot-capture.md) | `changes-requested` | RR03-01 only: correct the effective cumulative name across the existing phone/WhatsApp row types, with focused regression coverage. |
| [T04 — Cumulative device media](T04-cumulative-device-media.md) | `accepted` | The approved media corrections meet the synthetic criteria. No further T04 implementation or re-review is required for these findings; the combined capture still awaits the T03 contact correction. |

Keep the contact correction narrow and retain the accepted media behavior. After the focused contact regression and independent check, proceed to the operator's planned first and unchanged-repeat real-phone capture. Actual shared-storage capabilities, contacts output, archive-volume behavior and USB timing remain unverified. No phone was accessed, no implementation files were changed, and no commit/push was made.

## Final combined result (2026-11-29)

**Both T03 and T04 are accepted for the operator-approved synthetic capture criteria.** RR03-01 is closed. The final reviewed source fingerprint (nine Python files, same method as above) is `c7dfaa8b6c151d867db93a1a84d5c8008a7151b2af764bb2949bd21d93fcf0e3` against baseline `db9062e`.

- **T03:** `android_handler.py:569-634` resolves the cumulative reader-visible name for an already recognized number from the newest meaningful observation, retaining the known name when the new export has only a placeholder. It corrects the row selected by the unchanged reader's precedence. The added regression (`tests/archiver/test_capture.py:620-641`) covers both the numeric WhatsApp placeholder and the retained older WhatsApp name, verifies the raw second snapshot export, and requires the third identical run to be unchanged. The previously approved identity, connection and partial-contact handling remain satisfied.
- **T04:** the accepted media behavior is retained. The integrated verification includes the unchanged-repeat, known corruption and verify-only unindexed-file regressions. There is no further T04 correction or reopened withdrawn finding.
- **Independent verification:** `python -m pytest tests/archiver/test_capture.py tests/archiver/test_capture_media.py tests/archiver/test_adb_extractor.py tests/archiver/test_cli_and_restore.py tests/archiver/test_android_handler.py -q` — **383 passed in 6.74s** (macOS, Python 3.12.13, pytest 9.2.0; existing isolated environment). Ruff 0.17.6 lint/format on all nine Python files and `git diff --check db9062e` passed. No production code was changed by the reviewer; no broad suite, mutation campaign or real phone was used.
- **Accepted limitations:** the operator instructed proceeding with the documented rare multi-number phone-row/name and disappeared-secondary-number limitations of the simple cumulative contact merge. Raw snapshot exports remain available. Exceptional ancestor collisions, local device-identifier logging and approximate retry bytes remain accepted limitations under the original disposition; no additional work requested here.

The operator authorized the combined local development-branch checkpoint after successful verification. The stable Git checkpoint is the commit introducing this final result (use `git log` for its commit ID); both task records carry the exact source fingerprint. No master merge or remote push is included in this checkpoint.

**Remaining acceptance:** first and unchanged-repeat capture on the operator's actual Samsung and archive volume, with observed database/media/contact counts, root/digest capabilities and stage durations/payload bytes. No real-device or measured USB-performance claim. The next planning assignment is the [WAB-03/04 architecture handoff](WAB-03-WAB-04-planning-prompt.md); do not reopen T03/T04 research or extend implementation in the planning session.
