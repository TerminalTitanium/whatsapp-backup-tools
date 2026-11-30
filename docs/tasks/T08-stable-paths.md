# T08 — Stable paths in managed Android account archives

**Status:** `accepted` after independent review. Stage 2 follows the independently reviewed [Viewer and A recovery checkpoint](stage-1-offline-field-check.md#viewer-correction-and-permanent-recovery-of-a) at Git HEAD `690a26b` plus its recorded working-tree changes.

**Assignment.** Implement [WAB-05](../specification.md#wab-05-stable-chat-and-attachment-paths) on the managed import and replay path. Keep the first folder associated with the confirmed native chat identity and the actual first destination of each attachment in the account index. Refresh display metadata independently. Retain already published files when extending older indexes, and surface a conflict where the prior association cannot be established.

**Acceptance.** Import a synthetic group, rename the group and sender, change native row IDs and add an attachment. The old file and its full path must survive and the new file must land in the original group folder. Check distinct messages sharing an Android media path, attachment variants, inline contact cards, collision suffixes and Viewer retrieval of the intended bytes. Exercise exact repeat, receipt replay and previous-index compatibility. Run affected Android and iOS regressions and obtain independent review.

B's unresolved field attachments belong in T10/T11 and avatars in T12. T08 uses synthetic inputs.

## Implementation

The account index records the first folder for a full native chat JID. It uses the selected snapshot's contact names for the initial path and the cumulative address book for current display metadata. Group subjects, sender names, local database row numbers and changes to the message year can change independently of the stored path. When the database lacks a reliable native identifier, the fallback is limited to the exact selected base and ordered increment digests.

The index records the actual destination of each attachment, including filename collision suffixes. The native association includes the chat, message stanza, direction, group participant where applicable, and attachment role and evidence. The current database's local slot resolves to that destination in the chat, warm cache, media gallery and preserved messages. Two slots may have different bytes at the same original Android path. New content evidence can identify a previous copy by checking the archived file without transferring it again.

When upgrading a previous index, the importer reads the last published database before replacing it. It adopts paths where the historical evidence establishes ownership. A separate historical archive directory, an arbitrary existing folder and an ambiguous original Android path are insufficient evidence to assign a folder or attachment to someone. The importer leaves these decisions to the operator. Historical receipts do not contain every past display name or arbitrary folder chosen outside managed imports.

## Verification

- A synthetic group and sender were renamed, local database IDs changed, the old message moved into another year, and a new attachment reused its Android path. The update copied just the new file. The original retained its inode and modification time. Both files opened with the expected contents in Viewer after repeat and fresh receipt replay.
- A message with both primary and extended media retained both attachments after removal from the active database. A headless Chromium check opened the second image in the lightbox and decoded both images in the chat. The gallery exposed both destinations. A second Chromium run repeated the check in a folder containing a literal number sign, percent sign and space. Chat and lightbox requested the correctly encoded file URLs.
- Independent review reproduced a gallery page stopping partway through a message and a digest upgrade copying a previously archived file into a new year. The revised gallery returned all 106 paths across two pages, and the digest upgrade copied one file and skipped one. Regression tests also cover several live and preserved messages that share the timestamp at a page boundary.

Independent review also reproduced a failed first import that left an extra folder on retry, and an unidentified historical folder being reassigned. The importer now retains historical ambiguity across upgrades and tracks its new media during publication. Synthetic failure and process-exit tests exercise the public CLI with a photo and an embedded vCard. The first recovery checkpoint passed these and the edited-file checks. The reviewer then demonstrated that another process creating a destination during publication could lose its file. The importer now publishes files and directories with an atomic operation that refuses an occupied name. The recovery journal distinguishes a staged item that never acquired a destination from an item this import actually published. A changed or replaced published file is preserved for inspection. Synthetic collisions and a crash between the two steps of the hardlink fallback exercise these cases.

**Independent verdict.** The reviewer accepted the 30-file checkpoint below. All 57 targeted tests passed. Separate probes verified stable paths through failures, fresh replay, the legacy ownership conflict, the digest upgrade, gallery pagination and literal URL characters. Two concurrent-writer probes verified that a competing file and an empty directory survived both publication refusal and rollback. The full default suite passed **1,867 tests in 36.95 seconds** on macOS with Python 3.12. Ruff lint and formatting checks passed for all 21 changed Python files and Node syntax checks passed for all nine changed JavaScript files. Headless Chrome exercised the chat, lightbox and gallery on synthetic data. The Linux and Windows publication branches received code review only.

## Remaining field work

T09 starts with a synthetic contacts-only update. Warm the chat, group sender and search caches, change a contact name using saved sources, and verify all three views after reopening Viewer. Check the international number and unknown LID fallbacks, and verify that no media bytes were copied. T10 will report the unresolved B attachments. T11 covers operator-selected Mac attachment sources and T12 covers avatars. B's independent phone-free rebuild remains pending.

## Reviewed working-tree checkpoint

Git HEAD is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`. The baseline includes the reviewed Stage 1 working-tree changes. T08 is a local checkpoint. The manifest covers all changed implementation and test files, including new files. Each column contains the Git blob ID of the file at that checkpoint.

| File | Before T08 | Reviewed T08 |
| --- | --- | --- |
| `tests/archiver/test_offline_attachment_paths.py` | `new` | `f3b1ad60192788143d839a7b40a6ba3c06ea096b` |
| `tests/archiver/test_offline_chat_paths.py` | `new` | `cb75977035e02523cb145fabba48c3a7f5f07e10` |
| `tests/e2e/test_offline_publication_recovery.py` | `new` | `e220c52beebec37eaec16f9fb3553439016107cc` |
| `tests/e2e/test_stable_android_paths.py` | `new` | `d3eba642e367d51c6b21d65e2ee9eec79c88b6c2` |
| `tests/viewer/test_managed_attachments.py` | `new` | `f75d7630ad4b99f5012390736edb1c3183fafae7` |
| `wab_archiver/android_handler.py` | `4652ff29255924313250ed743180ec696d40ff00` | `33810d0c321bf6e92220c45664f71e48d39d53b6` |
| `wab_archiver/main.py` | `e0abc80c42db181d03830a2e8cd6ff4dc60bb6be` | `c98ea8429d25007de423d47429a8eb4ed2ba2e6d` |
| `wab_archiver/offline_attachments.py` | `new` | `4842ac96a62b2b731778987c886c5c6f95e34a87` |
| `wab_archiver/offline_chat_paths.py` | `new` | `34c93803c6f23e4e5bfc2a6a2d2cc9f215560bcf` |
| `wab_archiver/offline_forward.py` | `d66820218e74d91cbaf17578597ef95296d76e0c` | `35a36a32c540e42f67759a63d4992566206472cf` |
| `wab_archiver/offline_import.py` | `98b1139f0897a2f5b896f45fba7c55166d0503de` | `0954f414ff3a4462c28c4138436be344522afcc7` |
| `wab_archiver/offline_publication.py` | `new` | `67f4b33b3544d5ccd777b822d15d0d6efbd5102d` |
| `wab_archiver/offline_selection.py` | `151a0c8dbba539d6df0b2402918c7481d4a30744` | `bf3d382e0423f1061ca0862594a9e9cb092dc998` |
| `wab_archiver/preservation.py` | `c704f4f2057b8ee385eaf0be217ec8ecfb7ad7ce` | `8b14f3862f4fd24ffa4d7d5acbba75b62f4d36ea` |
| `wab_viewer/chat_viewer/js/00_state.js` | `0f85e834b65b42fc91a4debd1c053d48147a470d` | `5370f5e7e4dd5db47fe4ee462199048f04d31ea1` |
| `wab_viewer/chat_viewer/js/05_grouping.js` | `ceefd3753f863ca14b556dc3a3f093dbf18e5660` | `ddc469b5d36401bc8f06b48dd21d480920145e68` |
| `wab_viewer/chat_viewer/js/07_bubble_render.js` | `5a14a85c82ed3293a1e92cc4a68451c006cd6ee6` | `f7ecb0b67bacfd986629be92bee40a32aba44175` |
| `wab_viewer/chat_viewer/js/08_bubble_media.js` | `0015fe4ee1e34fcc648241ecac9a70a70dd6e68b` | `c5e1ceda401871c434f8a82e98b09010970f84e5` |
| `wab_viewer/chat_viewer/js/09_player_video_notes.js` | `6a16911265e4358ffc744f31df45f95151a6bc92` | `171261ac447eebc9f6bdd85b76486d49a5b5e349` |
| `wab_viewer/chat_viewer/js/10_player_voice_notes.js` | `fc7cd972f3f3f8ba0b0eb9cdd8067d6a1da63669` | `e37d2d7ca002a69592f153877b5aef63e73234c7` |
| `wab_viewer/chat_viewer/js/11_bubble_media_archived.js` | `639bb7bfb1038da26bba8dcf85ad67ae11508f86` | `ff928a1e23d8345541500c5317887a1104516545` |
| `wab_viewer/chat_viewer/js/12_lightbox.js` | `9caf53d7ad690d4ddf77014bf6c22c8732475503` | `3be344d98785c77ea46dbd725fb842737994d3a6` |
| `wab_viewer/chat_viewer/js/16_gallery_render.js` | `98592de685df102dbed7930e384f2e7edc994cb7` | `1070adf9ad3d5afd75de223b71607ea498032629` |
| `wab_viewer/context.py` | `b72ca1c1c1daca6ff184f2bddb1dfa5808396486` | `26dfcf687155ff112936855f19966e434cb29228` |
| `wab_viewer/hydration.py` | `00d18f95124b10b05477a8d33d5cc10f513cf1b3` | `d0de8a7def1f49556a49cacdbdff13d4503b3330` |
| `wab_viewer/preserved.py` | `1ce94233bde10d479dde10161c3cf71184cc9e5c` | `de542993aebfe6929c7781506f2193880068e533` |
| `wab_viewer/queries/sql_builder.py` | `74357d1b9d5f55825ee4d8b433b5b10519f446a9` | `61a39c4f9e9dd8b1a20ee5c5ed837f5ea7bc11ef` |
| `wab_viewer/routes/chats.py` | `21f849bb05076e2ca737a068cb728f4e85d640f1` | `6cd3acd89e05ec37a1931a8ac764e6505776c646` |
| `wab_viewer/routes/media.py` | `f8637ece3a08d24addca148ae596d7c53ee2e341` | `5e66edc68d35243144bdeef76cad9b6dd202e8f9` |
| `wab_viewer/routes/messages.py` | `9582ac86c372d2d238d251992e8bc123c2a647b6` | `7c9a1f6d39c9f95d2ae15a59129d7bf7b8538cc7` |

Aggregate SHA-256: `79796022d44c22fbc1fd0ca4c577bc4475826107cc65315e7bec1942400adbc0`. To reproduce it, sort the paths in the table and hash the concatenation of each UTF-8 path, NUL, lowercase hexadecimal SHA-256 of its file contents, and newline.
