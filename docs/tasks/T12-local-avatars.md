# T12 — Local avatars

**Status** `accepted` after independent review. The baseline is Git HEAD `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` plus the accepted T11 working tree on `development/whatsapp-rework-2`. [T11 checkpoint](T11-mac-attachment-recovery.md#reviewed-working-tree-checkpoint)

**Assignment.** Capture local avatars with confirmed accounts and full contact or group JIDs. Apply the latest confirmed image independently of message attachments. Preserve existing avatars across gaps, exclude ambiguous mappings, isolate accounts, display local images in Viewer and rebuild offline from the package. [WAB-07](../specification.md#wab-07-local-avatars)

## Implementation

The public `capture-avatars` command supports the paired Mac group-container database and profile directory, and a folder with explicit TSV mappings. Timestamped packages contain image bytes and their attribution. Native capture uses verified account preferences and matches the exact JID user part and native picture ID to a cache filename. It decodes each image and checks its digest when loading a saved package. A filename or a contact present in a conversation cannot establish the owning account.

The public `refresh-avatars` command accepts either the working account or an explicitly selected standalone managed archive. The archive stores content-addressed avatar files and a separate manifest. Publishing the manifest switches the current images. The archive retains each timestamp's distinct digests and the bytes of earlier confirmed observations. A contradiction can therefore restore an earlier confirmed image, or initials, even after the original source is disconnected. Ordinary import includes it in the recovery checkpoint. Replay applies current, verified packages before publishing the completed archive. [Commands and data layout](../archiver/command-reference.md#capture-and-refresh-local-avatars)

## Note9 field check

The WhatsApp group container's current `OwnJabberID` exactly matched account B's confirmed international number and standard contact JID domain. `LastOwnJabberID` agreed with the current preference. The other managed account had a different number. The permanent B archive and T11's separate repaired B archive had matching managed owner and device records.

The group contained 345 profile files. The public capture published `~/whatsapp-archive/sources/mac/avatars/2026-11-30T184015Z/`. It contained 303 JPEGs with distinct digests, each linked to a distinct native JID. Of these, 291 were LIDs and 12 were group JIDs. Every saved image decoded and matched the exact source bytes for its native JID and picture ID. Other cached files had insufficient evidence for inclusion. The native chat database and its WAL both retained modification times earlier than the extraction.

The final public refresh applied all 303 images to both the permanent B account and `~/whatsapp-archive/recovery/T11-Note9-B-2026-11-30/archive/`. Each first apply copied zero message-media files. Immediate repeats copied zero files of either kind. The two installed manifests were byte-identical. All 606 installed files matched the package's digests. A comparison of paths, file IDs, sizes and modification times covered every non-avatar file in both archives (29,761 in permanent B and 29,864 in repaired B) and all 345 Mac profile files. All comparisons matched. All 22 files in A also matched their individual before/after content hashes.

A separate field check copied just the package and account databases into private directories. An audit hook denied access to the original collection and the original WhatsApp group container during refresh and Viewer requests. Both copies of B served all 303 JPEGs with their expected SHA-256. Matching against their 900 listed chats yielded 217 contact and 12 group rows with images. The remaining 74 images were available by verified identity. A's six listed chats had zero avatar matches. In a separate browser check on the private repaired-B copy, headless Chrome reported 179 loaded list images at the observation point. The selected image also decoded in the chat header and the details panel.

## Verification and review

The focused package, archive, Viewer and command tests cover exact ownership, age ordering, ties discovered after publication, corrupt and missing images, empty observations, ambiguous native filenames, a portable transfer, ordinary import and receipt replay, import rollback, concurrent refresh of a separately located archive and account isolation. The new CLI paths and Viewer paths use the existing managed state and native identities. An isolated Chrome instance rendered loaded image elements and initials on synthetic data.

Independent review accepted the final 20-file checkpoint below. The implementer ran the full default suite with 1,950 tests passing in 47.49 seconds. The reviewer independently ran all 1,950 tests in 48.52 seconds. Ruff lint, formatting and Git whitespace checks passed. The reviewer reproduced a conflict arriving later from a disconnected collection, a retry after forced termination and competing writers using a single destination. Sixty shuffled multi-collection sequences converged on the same manifests and image bytes as one-shot reconstruction. Synthetic browser checks verified changing images on a warm Viewer and the initials fallback.

## Remaining work

T12 is complete. T13 is the next planned implementation task. The separate Stage 1 fork PR still requires a successful B replay. Original B's incomplete receipt has 72 attachment conflict rows. T11's separate repaired B has 71 conflicting source paths and 2,124 unresolved attachment rows in total. Resolving the outstanding paths needs further verified source bytes or an operator decision on the conflicting candidates, followed by a fresh B field replay. The release plan records zero open fork pull requests at its November 30 check. This iteration made no Git publication changes. [Stage 1 field status](stage-1-offline-field-check.md)

## Working-tree checkpoint

Git HEAD is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`. The baseline contains the uncommitted T11 checkpoint. The table identifies every T12 implementation, dependency and test change. The checkout has no T12 commit or push.

| File | Before T12 | Accepted T12 |
| --- | --- | --- |
| `pyproject.toml` | `9b32fda535e0aaf80fe5c4dabbbd8006a93130d8` | `07125fae9fe327412c53f1528a783c1909d8bdd8` |
| `tests/archiver/test_offline_avatar_packages.py` | `new` | `d58e7c434bf11a5c08751f57f5ee0929acf2d0cc` |
| `tests/e2e/test_offline_avatars.py` | `new` | `cc14f6ffe9bc23df616c0645627dcf8d41b94d41` |
| `tests/viewer/test_managed_avatars.py` | `new` | `ed6c4f51a7c6393604594a4e4336c4df09086d4e` |
| `wab_archiver/avatar_store.py` | `new` | `4f8250c5f08a27d0bf605cc4f6c6e1323406052e` |
| `wab_archiver/main.py` | `f85f4da1a51592510200926ddcf8dd20332563b7` | `9b1ccbd92f7123745936fea56074dce0f6d148d8` |
| `wab_archiver/offline_avatar_packages.py` | `new` | `9c24e631ef157a207030f2a8fa92c0581bafb5be` |
| `wab_archiver/offline_avatars.py` | `new` | `09560287587701dcaa924b2de72ffe8783989d88` |
| `wab_archiver/offline_import.py` | `601aa5bb4877f38b0792fec6e080895564272f4e` | `42a28909a7db07c971052b992b3059b3cf79fe0d` |
| `wab_archiver/offline_replay.py` | `2f0ad8385848137e230f77add54c12e5d3e343b6` | `bae77f31a120730ec9b127329cc2d6b8e8235ed4` |
| `wab_viewer/chat_viewer/css/03_chat_list.css` | `10e0fc6bfa1ebc620734d3dd6ffabf4cc6b6d651` | `08ee26ec8c7e16cc23814645a979396be3b7431f` |
| `wab_viewer/chat_viewer/js/01_utils_text.js` | `8ff6021dbb1b12ff543890048691b16a2e38f599` | `c6493b7f012321c8a4e2b351b556ff43db5029b9` |
| `wab_viewer/chat_viewer/js/03_navigation.js` | `2d23ee2012c3daa47953c557a1c88307c18fcbe6` | `f189fd27e6fbe21b3261127ea944c3d3a4632284` |
| `wab_viewer/chat_viewer/js/21_panel_chat_info.js` | `6de7fdcc32c8fbbccc9e643fe963b2f3aa21c513` | `1ab4a635cf686e03d03c97a8c04322770bfd6cab` |
| `wab_viewer/chat_viewer/js/24_panel_starred_sidebar.js` | `ed44d5c5cbf3c27831c7fee994ea43d23921c358` | `cfd201a581901db709d101e511363445e577ef22` |
| `wab_viewer/chat_viewer/js/25_calls.js` | `52a4bc2fd8889263a0fe05baa7d3514c71f25a95` | `df6163876c2fd97dc1cd1c63e90cdfebc68a1d45` |
| `wab_viewer/chat_viewer/js/30_bootstrap.js` | `f3c471613337889cf2902d0b794986b892f4db2f` | `9ba13fb58a2352e01f38a7c126a8dfcdc7e5cce4` |
| `wab_viewer/managed_avatars.py` | `new` | `a3c262a48357c879d574dfa197943133e7fe02e8` |
| `wab_viewer/queries/calls.py` | `1a5f9aa0c2c9f43e25003d03b57944bc503cf0c8` | `fb3205977e6da13541252b57ef6ac1fe0e935b8d` |
| `wab_viewer/routes/chats.py` | `11fbcef72f7984a2307bfaa261c918c0f8eb041c` | `97106fb6e72f7836c49505589e5e745469d4a443` |

Aggregate SHA-256 `7eb777ea3be9ecc563a70029e0dd1c376d2264ab51129d28fd8d92be0064480f`. Sort the listed paths and hash each UTF-8 path, NUL, lowercase hexadecimal SHA-256 of its file contents and newline in sequence.
