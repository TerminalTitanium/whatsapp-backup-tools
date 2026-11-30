# T15 · Continue a managed Android account from an iPhone backup

**Status**  Accepted after independent review on December 1, 2026.

## Requirement and verified behavior

An operator may archive several independent WhatsApp accounts from one physical device. When one of those accounts moves to an iPhone with the same international number, the new capture belongs inside that account's existing working archive. The operator approved this extension to WAB-03 and WAB-04. The [first-run guide](../first-run.md#when-you-move-to-an-iphone) and [command reference](../archiver/command-reference.md#continue-a-managed-account-from-an-iphone) cover normal use and recovery.

- `import-ios` selects regular WhatsApp or WhatsApp Business from a completed, plaintext local computer backup. The operator explicitly confirms the owning number in a terminal or with `--account`. Available native current and previous owner fields must agree. A conflicting existing attribution stops publication.
- The original `wab/<number>/` keeps its Android working database, attachment paths and ordered Android receipts. It gains source-specific iPhone archives, each with an app, device label, confirmed account, UTC import time and content ID. Exact repeats reuse the published capture. Changed captures can overlap in messages and media.
- Viewer shows one account entry and a **Source history** picker. Both the collection and the account folder open directly. Each selected source supplies its own chat list, media, settings and search. Stop Viewer before updates and restart it to discover new captures.
- The managed collection retains selected local iPhone database/media inputs and independent owner confirmations. Replay checks the evidence and rebuilds each native archive. Use full replay from the current account or explicit Android receipts and `--include-ios` after the working archive is lost. Save the entire collection, including hidden source directories.

## Engineering and review checkpoints

The 307-file local portability checkpoint was verified before implementation. Its source fingerprint was `c8a3e5e12085e266f263acad4ae56a9f8a1b81cd32cf95486797e5def3498195`. The original primary Git base was `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3`. The corresponding public candidate was `e0d4898ad1ea0699e26ddff0f1205d70c936abd0`, tree `442b907fe0bc0609c27d54545b71378be9f509e2`. The subsequent public parent `93b63a27b5585e055626626c022f86ed5a094019` closed a synthetic SQLite fixture before deleting its directory on Windows.

The independently accepted runtime/test manifest below has SHA-256 `ec5ba953d65aec06c9e2da97bb789dceac2ba2b29e026122915f8e390429ee00` using UTF-8, two spaces after each hash and LF line endings. The Windows fixture is included. The review covers these exact contents.

```text
4b5d2705acea4cfbe98a44e665dbd804ca6bfc8315c31480fdb012a86340cc60  tests/archiver/test_offline_avatar_packages.py
e5e218dd8eb06f63054946e86eaf87460632aa3845b37ee8f814c58a1916dd56  tests/e2e/test_managed_ios.py
64b8d44101c28b1ef7ff2be83d3eee60143350125f9bef8e9d02eae91d86dac5  wab_archiver/main.py
3ddca8c3580adbbf5eec1b5626074dfb3631b4b8843559983deaaae7d22731a3  wab_archiver/managed_ios.py
563618858a923ec438376da369033b2f24fe1689e65770a269ce8b76e779733d  wab_archiver/offline_replay.py
2d17f1c5639c8174588593b45ebeb6786030751d8394f5c993191a46ea01763f  wab_viewer/archive_collection.py
dd270782f6f7187bd2e5a7f230d9996cbd8ef0dce9eb66334988989b56c46985  wab_viewer/chat_viewer/css/01_layout_shell.css
4e24bd30f2f65216686882e1ad0de75fac9e71e58d0581962bb26c8cd5692c77  wab_viewer/chat_viewer/template.py
f9eb3079d65d3bf790dbbaecb4e9233bf6ed29dd6e8073ed4f96d85cea62516d  wab_viewer/context.py
12ef2b4a8d80f2a230c7cc95aebda13844459e3a6c3aa168c4bf6a5b7eb27ede  wab_viewer/main.py
69370d21f06e1aa8620d6a53addad9197b85d70dd4d501c56f01698e4b615e43  wab_viewer/routes/media.py
```

## Verification

- Both complete local suites passed on macOS. Python 3.11.13 and Python 3.12.13 each passed 2,002 tests with one optional UI test deselected. Ruff lint and formatting passed for affected Python files.
- Synthetic subprocess tests exercised public imports and replay after removal of the working archive and original iPhone backup. Tests checked the exact account path, separate regular and Business histories, copied attachment bytes, missing media followed by later recovery, unchanged input, changed backup status during the owner prompt, conflict rejection, interruption and retry, subsequent Android rollback/publication, incomplete retained sources and conflicting receipt ownership.
- Independent review found and verified corrections for missing source packages, a local variable reused during full replay, and a completed Finder backup changing during operator confirmation. The reviewer matched all 11 frozen file hashes, passed 54 focused tests and exercised both CLI entry points and recovery. Five headless Chrome navigation and image checks switched between two accounts and both native platforms. The independent verdict was **accepted**.
- The walkthrough and figures use synthetic examples. The release notes, command reference, iPhone setup, Viewer guide, specification and implementation plan describe the separate source histories.

## Field limits

Physical iPhone extraction and device-encrypted managed iPhone inputs remain unverified or unsupported respectively. A known-password standalone iPhone archive remains available. Account-number changes, an iPhone-only managed account, direct device transfer and a deduplicated cross-platform chat timeline remain outside T15. Each distinct iPhone capture retains a complete snapshot of its supported native content and can require additional disk space. If every copy of the evidence for a capture is lost, recovery requires an independent backup.
