# T11 — Restore missing attachments from Mac media

**Status** `accepted` after independent review. Work starts at Git HEAD `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` and the [accepted T10 working-tree checkpoint](T10-media-reports.md#reviewed-working-tree-checkpoint).

**Assignment.** Implement [WAB-08](../specification.md#wab-08-supplementing-media-with-mac-files). Match Mac files against missing-report rows and their original managed Android selection. Preserve confirmed mappings with the saved Mac source. Restore each attachment to its particular message, including a pathless attachment. Verify Viewer, repeat, fresh offline restoration, an ambiguous filename and isolation between accounts. [Acceptance scenario](../implementation-plan.md#release-iterations)

**Field scope.** The operator selected only the local WhatsApp media directories. The earlier B report contained 2,227 gaps. The historical B archive predates stable folder assignments. Its previous in-place migration stopped on conflicting historical folder ownership. Use a separate working account for the practical checks and keep the established account available. [T10 field evidence](T10-media-reports.md#note9-field-results)

## Implementation

The public `recover-media` command reads the report for the selected Android device and account. It checks every accepted match against the relevant native message and attachment in the confirmed base and ordered increments. SHA-256 identifies renamed files. The additional mapping option accepts a specific operator choice for an attachment without native hash evidence and reads historical mapping files as candidate hints. Files with only the same basename stay unresolved until there is evidence.

The Mac source package stores one verified copy per digest and a cumulative `confirmed-attachments.tsv`. Ordinary imports and replay use that package. Managed publication connects the selected bytes to the precise current or retained message slot, including pathless media and album variants. Viewer uses that slot's actual archive path. An unchanged repeat can reuse a verified package file and its destination using stored metadata. [Command and options](../archiver/command-reference.md#recover-missing-attachments-from-the-mac)

## Note9 field check

The search covered WhatsApp's `Media` and `Message/Media` directories on this Mac. An independent content scan hashed 1,255,229 local regular files (354.13 GiB). Exactly 102 distinct SHA-256 values matched 103 attachment requirements in the B report. One saved file serves two attachment slots. Of the 103 matches, 54 had no original Android path and one resolved a conflicting source. All matches used content evidence. A public CLI scan of the same two directories also reported 103 matches and 2,124 unmatched rows. The public command rechecked each candidate against the recorded native selection and saved the verified package under the collection's `sources/mac/media/`.

An independent full import from the saved Android selection, its three increments and the Mac package produced the repaired account without the live WhatsApp media folders. All 103 restored attachment paths were reached through their respective message in Viewer and returned the expected SHA-256. Three images also decoded locally. The native chat, message and message-media tables matched the permanent B archive in both directions.

The new report contains 2,124 unresolved attachments, including 2,052 missing and 72 conflict rows at 71 source paths. The existing Stage 1 rule keeps a B receipt with outstanding conflicts ineligible for standard receipt replay.

The repair of a separate B archive copied 103 attachments (443,102,890 bytes). A repeat copied zero files and zero bytes. The rebuilt and repaired accounts agreed on every recovered path. The original permanent account and its historical folder assignments stayed in place. The standalone repaired account is in `~/whatsapp-archive/recovery/T11-Note9-B-2026-11-30/archive/`. Its sibling `reports/` contains the revised missing and unreferenced CSVs, a list of recovered message attachments and their archive paths, and aggregate verification evidence. The original unrepaired T10 reports remain available.

## Independent review and verification

The full default suite passed all 1,929 tests in 46.49 seconds on the final checkpoint. Ruff lint, formatting and Git whitespace checks passed. After publication, Viewer served all 103 restored files from the delivered archive with the expected digests.

The reviewer used synthetic data on macOS to exercise the public CLI and Viewer. All 16 independent scenarios and 26 focused tests passed on the final source checkpoint. Cases included a genuine pre-T11 archive, a renamed Mac file, explicit operator attribution, album and retained message slots, corrupted sources, changed row IDs, same-name collisions in both orders and relocated offline sources. Each new receipt records the content digest and assigned archive path of the Mac bindings actually used at that step. Replay preserves the original order of materialization and rejects a contradictory binding or a path assigned to a different chat.

## Remaining work

T12 covers locally available avatars with confirmed account and contact or group attribution. B still has 2,124 unresolved attachment rows. Additional future recovery would require further matching source bytes or an explicit attribution where the database lacks a digest. The historical folder ambiguity still needs a separate decision before updating the original B archive in place. The Stage 1 PR remains pending its release field checks.

## Reviewed working-tree checkpoint

Git HEAD is `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`. The baseline includes the reviewed Stage 1 and the accepted T08–T10 working-tree changes. T11 is a local checkpoint. The manifest covers all changed implementation and test files, including new files. Each column contains the Git blob ID of the file at that checkpoint.

| File | Before T11 | Reviewed T11 |
| --- | --- | --- |
| `tests/archiver/test_offline_mac_media.py` | `new` | `5e42923ab3022420d8bd777a68012f3e7b4f09b9` |
| `tests/archiver/test_offline_mac_resolution.py` | `new` | `c43f70175d83309e173318b349d5f7e61959f46b` |
| `tests/e2e/test_offline_mac_media.py` | `new` | `bc2a16e58f7d2dffc0095b3ca5489c032347a416` |
| `tests/e2e/test_offline_mac_receipts.py` | `new` | `57fcd843f1f4f9e0a87a14669ae95c33807c0b9f` |
| `wab_archiver/main.py` | `e0025f25bd437604bd143541918ce500b97c9f33` | `f85f4da1a51592510200926ddcf8dd20332563b7` |
| `wab_archiver/offline_attachments.py` | `3db295cd138b285d30bae9d0fdb04921d6912bc8` | `2100dba298183c258fd10c54c716272fa79869a0` |
| `wab_archiver/offline_forward.py` | `7d9f8ab77c0775c94ce2e27fb1bdb06e21d19c60` | `6f72a23739c78ecf96839eb0644c9d1feca013e0` |
| `wab_archiver/offline_import.py` | `613de40b155d6d70d26255f96da73836d1e6e55a` | `601aa5bb4877f38b0792fec6e080895564272f4e` |
| `wab_archiver/offline_mac_media.py` | `new` | `da4aa7b1e8901696826ff5cf20db7a3afaeaff51` |
| `wab_archiver/offline_mac_retained.py` | `new` | `f2089b60a1c66726f0e46caa7ac64bb23fdcaa10` |
| `wab_archiver/offline_replay.py` | `7f9cd7f3e78674ffa6aac65776d53b301a9db373` | `2f0ad8385848137e230f77add54c12e5d3e343b6` |
| `wab_archiver/offline_selection.py` | `bf3d382e0423f1061ca0862594a9e9cb092dc998` | `462d2af10981520f5df50ffb1f3932d870c537e6` |
| `wab_viewer/hydration.py` | `c2fa4c68c96b84c7584d0fca7967d6ae72e60175` | `4d23c811dbd88fc95b66481d26fb85a4d2538556` |

Aggregate SHA-256: `69fcdd87343d27182508e5855da0f67849d0b454ea9ed23bac3f4a3182a71584`. To reproduce it, sort the paths in the table and hash the concatenation of each UTF-8 path, NUL, lowercase hexadecimal SHA-256 of its file contents, and newline.
