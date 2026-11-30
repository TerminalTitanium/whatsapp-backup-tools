# T09 — Offline contacts and display names

**Status:** `accepted` after independent review. The implementation starts from Git HEAD `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` and the [accepted T08 working-tree checkpoint](T08-stable-paths.md#reviewed-working-tree-checkpoint).

**Assignment.** Apply [WAB-06](../specification.md#wab-06-contacts-and-display-of-unknown-numbers) through capture, managed import, contacts-only refresh, receipt replay and Viewer. On a saved device, update the names in one existing account without a phone or media copy. Keep the assigned paths from T08.

**Acceptance.** A contact rename must appear consistently in a direct chat, for the same sender in a group, and in search. Verify the warm cache, stale and empty observations, published pre-T09 indexes, conflicting number and LID identities, and repeat and replay. A verified international number displays with a leading plus sign. An unmapped LID without a meaningful name displays as an unknown contact. Review the resulting checkpoint independently.

**Baseline reproduction.** On the synthetic public CLI and Viewer scenario the prior code displayed `Unknown` for an unnamed contact with a verified phone JID. The expected header is its international number. The prior CLI also had no standalone contacts-only update.

## Implementation and verification

- Capture validates the provider output before updating the immutable snapshot and cumulative address book. It records per-name observation times, rejects incomplete rows, keeps meaningful names when a later export is empty or masked, and distinguishes a canonical phone number from its national dialing alias. Repeated observations retain the accepted byte-for-byte unchanged cumulative file and publish its observation metadata separately.
- The public `refresh-contacts` command updates the chosen managed account in one SQLite transaction. Import, contact-only refresh and receipt replay share the device address book reader. Untimestamped pre-T09 source files can supply missing names. An older observation cannot overwrite a known, newer name. Native LID display names are recorded by full JID through normal managed import, including migration from the last published database.
- Viewer uses native JID domains and explicit mappings to distinguish phone numbers from internal IDs. It refreshes the labels used by chats, group messages, search results, calls, starred messages and retained senders. A contact-only change preserves the warmed message-text search index. The retained chat index uses the saved message identities when an older archive has a single sidebar entry for multiple conversations.
- The CLI test temporarily removes the captured media directory, applies a saved rename and opens the warm chat, group sender, starred item, call and text-search result. The import history, attachment path, inode, timestamp and contents stay the same. An older saved book leaves the new name in place. Rebuilding a new archive from receipts and current sources reproduces the expected names.
- A headless Chrome session using synthetic data verified the renamed contact in the sidebar, the sender in a group message and the chat search result after reloading the page. The unmapped LID appeared as `Unknown Contact`.

## Independent review findings

The reviewer reproduced a fresh re-observation after restoring an old book, a national dialing alias attributed to the wrong international number, a masked name displacing a meaningful name, and a truncated provider row reported as complete. The corrected capture passed each independent probe. The reviewer also confirmed that a contact refresh during a Viewer HTTP request preserves that request's database handle. A later request sees the new name. The reviewer built archives using the pre-T09 implementation with synthetic contacts. An unrelated contact could inherit a name from a numeric LID or a national spelling of a different verified number. Refresh now clears a matching historical name only when the saved provider evidence identifies such an alias and the account has no independent confirmation for that name. A confirmed number or native LID-to-phone mapping retains the supported name. Capture carries the evidence forward when it rewrites a legacy address book.

Existing import receipts without a path-format version continue to use the historical path rules on replay. An exact repeat retains its original version. The next distinct input uses the current rules. A mixed two-step receipt test rebuilt both physical files under their original names.

Two contacts may share the same digits, one as a verified phone number and one as a native WhatsApp LID. The public import and Viewer tests cover one surviving contact in either direction and both contacts retained after deletion. The same labels and separate chat histories must be available through search. An older preservation database may already lack a message if two distinct conversations had the same digits and stanza ID. When both input snapshots and a complete receipt chain remain available, a fresh replay can recover the message from those inputs. Viewer can only display records that its archive contains.

## Final verification

The independent reviewer reproduced the 42-file checkpoint below and accepted it with no open T09 findings. They ran 209 targeted tests and three public CLI upgrades from archives actually created by the pre-T09 code. Those upgrades verified both historical contact misattributions and reproduced the original attachment path and contents during fresh replay.

The default test suite passed all 1,904 tests in 43.48 seconds. Ruff lint and formatting passed for all 38 changed Python files. Node parsed all four changed JavaScript files, and the Git whitespace check passed. Headless Chrome also passed on the final checkpoint. All T09 verification used synthetic data on macOS.

## Remaining field work

B's 72 media conflicts belong in T10 reporting and T11 attachment recovery. T12 covers avatars. These field results are recorded in the [Note9 acceptance task](stage-1-offline-field-check.md).

## Reviewed working-tree checkpoint

Git HEAD is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`. The baseline includes the reviewed Stage 1 and T08 working-tree changes. T09 is a local checkpoint. The manifest covers all changed implementation and test files, including new files. Each column contains the Git blob ID of the file at that checkpoint.

| File | Before T09 | Reviewed T09 |
| --- | --- | --- |
| `tests/archiver/test_contact_store.py` | `new` | `467df249ebe70c49ef9a281d7097317ddd50c3d1` |
| `tests/archiver/test_managed_preservation_contacts.py` | `new` | `586ff177d92be521c489d02b7550aa283ca8354f` |
| `tests/archiver/test_refresh_contacts.py` | `new` | `828f0610ffc931350649684946499ab8c179da3e` |
| `tests/e2e/test_contact_path_receipts.py` | `new` | `7dbfd8febd00a9a55d9e07402644a757330e4414` |
| `tests/e2e/test_offline_contact_refresh.py` | `new` | `a0f7760fe0be8bd16552ad4974236122647c7d29` |
| `tests/e2e/test_offline_native_contact_names.py` | `new` | `02c0fd8f9a28bd70ec713dc6fc7805234c9368a0` |
| `tests/viewer/test_fts_search.py` | `a0d7a80504551599aacbf601324a37222a19d02b` | `3c54070efd83fe22c112c15053f568beeca6f533` |
| `tests/viewer/test_managed_contacts.py` | `new` | `bd18a81488c2ed289a9b25f2c9ce90e2dd3db4ff` |
| `tests/viewer/test_preserved_routes.py` | `new` | `7f08f1d8777bed74362f0c052b92da8a6cdaa03c` |
| `wab_archiver/adb_extractor.py` | `dd57f983c1f1eb3af2da5f36538bdb8dd6444447` | `6c1f7a731df6387e07ca70aac0e8671e6af8bab1` |
| `wab_archiver/android_handler.py` | `33810d0c321bf6e92220c45664f71e48d39d53b6` | `a39e9c216c0110c96159ced8ef0659bd93573351` |
| `wab_archiver/capture.py` | `c72959684ffb38e826969ad75985fce0206bd277` | `fde971c2b769eec8959ebaf45a3b012808613d58` |
| `wab_archiver/contact_store.py` | `new` | `f3ba31c58369bb9fdd9157930305ae9e7d850d8e` |
| `wab_archiver/increment_merger.py` | `ddae8f034d9eb2095e0761aebcee0a6651a93179` | `af817fce2ed27e89ffa1fb776ab0896be349b3e9` |
| `wab_archiver/main.py` | `c98ea8429d25007de423d47429a8eb4ed2ba2e6d` | `7b2e1af9f1805a68e7a2f673fefab75764112ccc` |
| `wab_archiver/offline_chat_paths.py` | `34c93803c6f23e4e5bfc2a6a2d2cc9f215560bcf` | `c95693d7954c6c31983804407283f40a26ce5662` |
| `wab_archiver/offline_contacts.py` | `new` | `683fd1e95e3f448229844a37a2d5b1b75d43788e` |
| `wab_archiver/offline_forward.py` | `35a36a32c540e42f67759a63d4992566206472cf` | `5d07e778a402a2963e8cc2ff2bef46296dff84c4` |
| `wab_archiver/offline_import.py` | `0954f414ff3a4462c28c4138436be344522afcc7` | `99f229b1c8ba5c8edb64c5a3a3bb3f4d4bf53dea` |
| `wab_archiver/offline_native_names.py` | `new` | `a8a5faccf9b38ce54fbb3fc9b41e056cde252838` |
| `wab_archiver/offline_replay.py` | `f3397ee9974f5d00713ea5ad3a1275f26a912fa4` | `e33819bf7884f0b3e39bed08600776893b48bc4f` |
| `wab_archiver/preservation.py` | `8b14f3862f4fd24ffa4d7d5acbba75b62f4d36ea` | `e9ced43234f5644ac0a0b5dfed391bb89ba53321` |
| `wab_viewer/chat_viewer/js/01_utils_text.js` | `66474b81a1950d30684068f5d2e4e5d5ddbca794` | `8ff6021dbb1b12ff543890048691b16a2e38f599` |
| `wab_viewer/chat_viewer/js/03_navigation.js` | `c7dc4796be49079c7d3018f4ffe02b0296e83f17` | `2d23ee2012c3daa47953c557a1c88307c18fcbe6` |
| `wab_viewer/chat_viewer/js/19_search.js` | `c2596479f20d403ff9512ff2c753be73909f7dca` | `bcd476b44e2b6c950e5b0f1b3cacb100fe7e7ed8` |
| `wab_viewer/chat_viewer/js/21_panel_chat_info.js` | `6273a6d3ef6af36ad33cee9a317657222e57ef40` | `6de7fdcc32c8fbbccc9e643fe963b2f3aa21c513` |
| `wab_viewer/context.py` | `26dfcf687155ff112936855f19966e434cb29228` | `34dcfcb45791afcdde4f4cda8a02f5f90bf5e535` |
| `wab_viewer/db_cache.py` | `07f75441e1728b420e1aed40cb0c7b2a223d1dde` | `d2e04699c0940d30c29931870a3cef072b083179` |
| `wab_viewer/fts.py` | `7c88e8cb2c59d1eee84441ceeae314118fc8cfdf` | `24e1f2ed09a0d135bb01185c9db7222fd84053e7` |
| `wab_viewer/hydration.py` | `d0de8a7def1f49556a49cacdbdff13d4503b3330` | `c2fa4c68c96b84c7584d0fca7967d6ae72e60175` |
| `wab_viewer/main.py` | `76cb3ccb427ea4d162d0e681488efa4a9d184d06` | `99d9b2a4d44c16c2422c9c581d4cf0e2407d8926` |
| `wab_viewer/managed_contacts.py` | `new` | `a353c5d641f7d0e0f6a61d57d706dab4927689cc` |
| `wab_viewer/preserved.py` | `de542993aebfe6929c7781506f2193880068e533` | `7c18bd4831cb6dfaa14633a86e9db3d9035f5276` |
| `wab_viewer/preserved_routes.py` | `new` | `3612797805b72b376a505ba450c71448a72b693b` |
| `wab_viewer/queries/calls.py` | `4af8ada19be3499781cbc1682700a51be23016ff` | `1a5f9aa0c2c9f43e25003d03b57944bc503cf0c8` |
| `wab_viewer/queries/group_members.py` | `629bc0bf22b0af0de55d2021b57cf8ecbfa5434a` | `8eaba64527c1cc824f6dd905a594446d0f3c5577` |
| `wab_viewer/queries/sql_builder.py` | `61a39c4f9e9dd8b1a20ee5c5ed837f5ea7bc11ef` | `b6d5f3aa2e9eaf73474be376b403db169551e8df` |
| `wab_viewer/queries/starred_pinned.py` | `66e67d4fec34f87702fdf0ad3de91912be65f239` | `d9c802ba722c199758d93ee721ed63fbfaccf18b` |
| `wab_viewer/routes/chats.py` | `6cd3acd89e05ec37a1931a8ac764e6505776c646` | `11fbcef72f7984a2307bfaa261c918c0f8eb041c` |
| `wab_viewer/routes/collections.py` | `350617d050b03699e114d8ef3d920e163f53ce8e` | `350fec7ae57dac710de6daaf97f49816d10d648c` |
| `wab_viewer/routes/media.py` | `5e66edc68d35243144bdeef76cad9b6dd202e8f9` | `cb3117d37b06a10121542ee4e67524fb26f86077` |
| `wab_viewer/routes/messages.py` | `7c9a1f6d39c9f95d2ae15a59129d7bf7b8538cc7` | `61350b3bef03d88a5a8cd3ee09d217d4ba0e71e8` |

Aggregate SHA-256: `a0d196afef577d6facf3037ad52c877e07c105e4a2d9968f6ecf024334bf97b8`. To reproduce it, sort the paths in the table and hash the concatenation of each UTF-8 path, NUL, lowercase hexadecimal SHA-256 of its file contents, and newline.
