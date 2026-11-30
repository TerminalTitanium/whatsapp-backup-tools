# Managed archive preview · 0.80+terminaltitanium.1

This TerminalTitanium fork preview builds on upstream WhatsApp Backup Tools v0.80. It is a review candidate, not a production release on PyPI. The focus is an Android capture-once, process-offline workflow that keeps distinct WhatsApp account archives independently searchable and recoverable.

[Quick start](README.md) · [Archiver commands](docs/archiver/command-reference.md) · [Viewer documentation](docs/viewer/index.md) · [iPhone beta](docs/archiver/setup-ios.md)

## Highlights

![The same account retains its Android history and gains an iPhone capture](docs/images/fork/account-continuity.svg)

- **Android capture and offline import.** Save full and incremental databases, contacts, and cumulative device media from an authorized Android device. Select the owner, key, and associated source inputs separately for each account. Reuse saved input and confirmed attribution without reconnecting the phone.
- **One routine update.** `wab-archiver update` captures once and processes the selected accounts, with per-account outcomes, report paths and source-transfer counts in a saved summary. A partial account failure is visible in both the summary and exit status.
- **Conflicts are recorded, not silently resolved.** A successful database import with unresolved incoming attachment conflicts may now finish as `complete-with-conflicts`. The previous verified bytes survive; a conflicting attachment is omitted rather than associated with unverified bytes. Keep the receipts and CSVs for replay. Source corruption, failed transfers, and incomplete publication remain errors.
- **Repeatable recovery.** Retained source inputs, confirmed selections, ordered receipts and omission evidence support offline rebuilds. Media inventory reports distinguish missing message attachments from unreferenced source files. Verified local Mac attachment mappings and avatar packages can be retained for future refreshes and replay.
- **An account selector in Viewer.** Launch one local Viewer with a collection folder or multiple explicit roots. The account selector navigates to an independently scoped archive, keeping search, chats, media and settings separate. The existing single-archive invocation remains available.
- **Continue the same account on iPhone.** `import-ios` adds a completed plaintext computer backup to the existing managed Android account selected by its confirmed phone number. Viewer keeps one account entry with separate Android and iPhone source histories. The retained source bytes and receipts support offline replay.
- **An iPhone beta check.** Run the new read-only `check-ios-backup` command on a completed, unencrypted local iPhone backup. Regular WhatsApp and WhatsApp Business are selected separately. A compatible result shows aggregate database counts; it does not validate all media or guarantee a successful archive.

## Review and testing status

The code has automated coverage for repeated captures and imports, account isolation, conflict-only outcomes, replay, attachments, contact and avatar refresh, and standalone Android/iOS archive paths. The account selector has been exercised in a browser with synthetic archives; the fork wheel has been tested in fresh local environments. The test evidence and limitations are recorded in the repository's task and verification documentation. Review the draft PR for results from the exact candidate.

Earlier Android field checks established useful archive workflows on the tested device, but did not establish complete attachment recovery. The remaining field acceptance is a routine two-account update and replay check on the intended device and archive layout. An earlier incomplete archive must not be silently migrated or treated as a successful receipt chain. Preserve originals and validate a separate copy first.

**No extraction from a physical iPhone or iPad has yet been verified for this fork.** Synthetic iOS fixtures are not a device-compatibility guarantee. The beta covers standalone viewing and continuation of an existing managed Android account from a completed readable iPhone computer backup. The preflight does not unlock encrypted device backups. The existing password-based standalone archive backend remains available for the owner's known password, but real-device behavior is unverified.

## Try the preview

Use the instructions in [README.md](README.md) to install from the fork review branch or from a locally built wheel. Both CLI tools report `0.80+terminaltitanium.1`. This distinct version identifies the fork; no upstream package or release tag has been changed. The upstream distribution still owns the unqualified PyPI package name.

Use private test copies and close Viewer before updating an archive. The local output contains readable private messages and media. For a beta report, provide tool/device/app versions, the pass/fail step and a brief redacted error category only. Do not share real databases, keys, contact identifiers, screenshots of private chats, full logs or archive paths. See the [iPhone guide](docs/archiver/setup-ios.md) for the exact test steps.

## Upstream attribution

The fork preserves the upstream Archiver, Viewer, backup handling and the GPL-3.0-or-later license. Upstream v0.80 introduced its Viewer navigation overhaul, call history, interactive voice notes, starred and pinned messages, timestamping and related refinements. See the [original upstream v0.80 release notes](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff994382b28656e47946b8c29506972dfcff/RELEASE_NOTES.md) and [upstream project](https://github.com/auanasgheps/whatsapp-backup-tools) for the full history and contributors. This project is independent of WhatsApp.
