# T07 follow-up — Native Android change files

**Status.** `accepted` after independent review on November 30, 2026. The practical check used the larger authenticated Samsung database and its three numbered crypt15 packages. The observed message identifiers and sequence counters matched this database. Selecting the owning phone number remains a separate operator decision. [Original practical finding](T07-incremental-import-and-replay.md#subsequent-practical-check--2026-11-30), [phone selection](WAB-03-phone-account-selection.md)

## Implementation

Offline preparation validates the native package header, referenced files, message encoding, entity columns and primary keys against the selected base. The merger applies sparse updates and explicit deletions for the eleven additional native tables listed in `wab_archiver/increment_entities.py`. These tables contain message and device receipts, media references, contact activity and device metadata.

Offline replay uses numbered message records to translate the phone's row IDs across packages. This keeps receipts with the same message when SQLite assigns a different local ID. Offline reconstruction preserves source messages, including empty text, and follows explicit deletion records. Existing standalone merger callers retain their previous mode.

If a reaction or edit is re-created, its receipt follows the identifiable event. Where the packages provide several possible parents, the database retains the source receipt and parent ID in `wab_unlinked_addon_receipts`. Subsequent sparse updates and deletions still apply. The import and replay reports expose the count. [Operator reference](../archiver/command-reference.md#select-incremental-backups)

## Practical verification

- The sizes and SHA-256 digests of the encrypted base and three packages matched the capture manifest. The four input digests and the manifest digest were checked again after the temporary builds.
- The base contained **166,154 messages**. Each fresh build produced **166,251 messages**. All original message keys remained present. Across the three packages there were **107 serialized message records**, including updates to existing messages. The only package message key absent at the end had an explicit deletion in the input.
- Both reconstructed databases passed SQLite's integrity quick check and had identical file digests. Viewer returned the chat list and displayed the exact contents of one newly added message from each package, checked in memory.
- Three device receipts retained their original details separately because the exact reaction or edit could not be identified. These are delivery records. They are counted separately from the 166,251 messages.
- An independent comparison accounted for all 350 net modified service records. Of these, 345 matched live records, three matched their separately retained fields exactly and two were receipts for the explicitly deleted message. All 190 explicitly deleted service rows were absent. The comparison checked the message identities for 120 translated references and verified the relinked edit against its original and edited message identifiers.
- Decryption, reconstruction and Viewer checks used disposable local directories. No real account number was assigned. A permanent import, its media inventory and receipt-based replay under the owner's number remain untested on these personal inputs. The public CLI import, repeat and receipt-based replay were verified with synthetic data.

## Independent review and checkpoint

Git baseline `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`, with the earlier uncommitted T07 and phone-selection checkpoints. Reproduce the uncommitted implementation and test blob IDs with `git hash-object <path>`.

| Path | Git blob |
| --- | --- |
| `wab_archiver/increment_merger.py` | `ddae8f034d9eb2095e0761aebcee0a6651a93179` |
| `wab_archiver/increment_entities.py` | `0800caa57d775beb5e013073d9d9f337489a9efb` |
| `wab_archiver/increment_addons.py` | `7f426b026464c9ae595dddf314c9ddf03a672219` |
| `wab_archiver/offline_increments.py` | `d910e062743ba0ec42efd23b680be3e0a01b3534` |
| `wab_archiver/offline_forward.py` | `d66820218e74d91cbaf17578597ef95296d76e0c` |
| `wab_archiver/offline_replay.py` | `f3397ee9974f5d00713ea5ad3a1275f26a912fa4` |
| `tests/merger/test_entity_lifecycle.py` | `60ce6535e192fbf5b1642e39e0d34e4762cda850` |
| `tests/merger/test_native_entities.py` | `719ef577bdc918a08649ce67a568ffb5c9e5db4d` |
| `tests/merger/test_increment_addons.py` | `74964de17d807500799632f2e42fa883140ff097` |
| `tests/archiver/test_offline_native_entities.py` | `3afffa3e77ece2cb47d646979e7d68e02eab0726` |
| `tests/e2e/test_offline_native_receipts.py` | `d2277954018aa7693f0eb629bd1c03e7a0da628b` |

An independent reviewer verified all six production blobs, ran 411 focused tests and exercised six public CLI scenarios with encrypted synthetic backups and two direct merger scenarios. The probes covered receipt identity across packages, sparse updates and deletions, separate agent and device identities, failed imports preserving the prior publication, replaced reactions and older databases without message keys. The reviewer accepted the corrected checkpoint.

The full repository suite passed **1,835 tests in 34.47 s** on macOS with Python 3.12.13. Ruff lint and format checks passed for all eleven files above. `git diff --check` passed.
