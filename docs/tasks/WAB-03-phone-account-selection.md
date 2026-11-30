# WAB-03 — Operator selection of the owning phone number

**Status.** `accepted` after independent review on November 30, 2026. This change implements the operator's WAB-03 clarification and extends the uncommitted T07 checkpoint on `development/whatsapp-rework-2` at Git HEAD `690a26b`. [Requirement](../specification.md#wab-03-account-identification-and-working-archive-selection), [T07 checkpoint](T07-incremental-import-and-replay.md#review-checkpoint)

## Assignment

Let the operator identify a new database by previewing it and choosing an existing account phone number or entering a new one. Keep one standard archive per confirmed number. Document how a future number change or platform transition should relate to that archive.

## Implementation

An interactive offline import verifies the selected full backup and opens a disposable, authenticated database. The terminal shows its snapshot-relative filename, message count, latest valid timestamp in UTC and a short single-line excerpt if the message has text. It shows existing managed archive numbers and asks for the owning number. Enter or end of input cancels. Preview text stays out of import receipts and logs.

Numbers use a leading `+` and country code. Spaces, parentheses and hyphens can be used for readability. Import uses the canonical digits with the leading `+` as the account folder. The operator supplies the attribution. The program checks its format locally. Unattended import can pass the number with `--account`.

An exact previously confirmed selection can reuse its account. Earlier confirmed folder names also remain available for exact repeats and historical replay. When a new base is assigned to an existing number, interactive import asks for separate confirmation to advance that archive. The operator can take time to choose. Publication rechecks the selected file and the approved predecessor. [Command reference](../archiver/command-reference.md#import-a-captured-android-account)

## Review checkpoint

These uncommitted code and test blobs extend the T07 checkpoint. Use `git hash-object <path>` to verify each file.

| Path | Git blob |
| --- | --- |
| `wab_archiver/main.py` | `e0abc80c42db181d03830a2e8cd6ff4dc60bb6be` |
| `wab_archiver/offline_account.py` | `30b2b9b23503ae87039d0baadaf6544b97abc490` |
| `wab_archiver/offline_import.py` | `98b1139f0897a2f5b896f45fba7c55166d0503de` |
| `wab_archiver/offline_selection.py` | `151a0c8dbba539d6df0b2402918c7481d4a30744` |
| `tests/archiver/test_offline_account.py` | `6d081645c300e7b0a2d1fe054b4764c91d27188f` |
| `tests/archiver/test_offline_import.py` | `6dad7fddb4be316eb8b00e52d14e290f167230e0` |
| `tests/archiver/test_offline_selection.py` | `f37b96b3603bbdb15529c548e49747cc0321af35` |
| `tests/archiver/test_offline_increments.py` | `79a575ac103b4aae755e811936316fbc1a08f822` |
| `tests/e2e/test_offline_base_preparation.py` | `d3ff392e3a90b6b5df6ff027eca22f4f6e524051` |
| `tests/e2e/test_offline_account_import.py` | `f36c571d96aecc9012b0afa33cbf18364179f7c3` |
| `tests/e2e/test_offline_increment_replay.py` | `f998fa173af674bd6b7b40bb55f7e47b0aa80414` |

## Verification and independent review

The full suite passed all 1,800 tests in 33.96 s on macOS with Python 3.12.13. Ruff lint and format checks passed for the eleven files above. `git diff --check` passed.

The independent reviewer accepted the implementation at the recorded checkpoint. They ran 250 affected tests and exercised the public CLI in a real pseudoterminal with synthetic encrypted backups. The probes covered two separate phone archives, invalid input, cancellation, wrong-key handling, private preview text, repeat and replay of a pre-change archive, and reuse of an existing number. An affirmative response became invalid when another import changed the predecessor during the prompt. The reviewer also verified direct database preparation rejects a new arbitrary name before confirmation and stores a formatted international number canonically. No findings remain open for this change.

## Deferred work

WhatsApp lets an account change its phone number. The specification records future operator-confirmed linking of the old and new numbers in Viewer. Cross-device and iPhone additions to the same managed history also require a future extension to its current per-device receipts. [WhatsApp Help Center](https://faq.whatsapp.com/1166321223998129/), [WAB-03 requirement](../specification.md#wab-03-account-identification-and-working-archive-selection)

The subsequent Samsung compatibility correction verified the larger database and its three change files on temporary copies. The owner of each database still selects the phone number at import. [Practical check](T07-native-increment-compatibility.md)

December 1 follow-up: [T15](T15-managed-iphone-continuation.md) adds same-number Android-to-iPhone continuation using the existing Android archive.
