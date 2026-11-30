# iPhone beta backup preflight

Status: **accepted** for the synthetic beta scope.

## Scope and implementation

The release request adds a testable iPhone entry point without claiming that the newer managed Android workflow accepts iOS inputs. The existing standalone `archive --ios-backup` and Viewer code remains available. New `check-ios-backup --ios-backup PATH [--business]` checks the selected completed plaintext device backup in read-only mode, with no output directory or archive creation. It reports aggregate message and chat session counts and optional contacts database presence, never printing message text, local paths, or phone numbers on runtime failures. The command selects exactly one app domain and rejects duplicate or cross-app chat database identifiers, malformed/missing files and a nonempty separate write-ahead log. Encrypted device backups are detected, not unlocked by the new check.

The iPhone beta guide states the standalone archive/Viewer steps, separate destinations, privacy considerations, and redacted compatibility reporting. It avoids advising users to weaken device security. The existing known-password encrypted-archive backend remains unchanged, and its physical-device behavior remains unverified.

## Baseline and affected files

Git base: `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3`, plus the retained pre-production working-tree snapshot; no commit was created for this task. The isolated implementation was prepared against that snapshot. Affected files: `wab_archiver/main.py`, `wab_archiver/ios_preflight.py`, `tests/e2e/test_ios_backup_preflight.py`, `docs/archiver/setup-ios.md`, and `docs/archiver/command-reference.md`.

## Verification

- Ruff lint and formatting checked on changed Python files.
- `python -m pytest -q tests/e2e/test_ios_backup_preflight.py tests/archiver/test_ios_handler.py tests/e2e/test_e2e_archiver_simulation.py tests/archiver/test_cli_and_restore.py`: **229 passed** on Python 3.12, including synthetic standard/Business app isolation, unchanged backup contents and file mtimes, actual standalone archive→Viewer chat/message retrieval, malformed databases, byte-level unreadability, app and domain selection, duplicate/shared IDs, encrypted input, and pending WAL handling.
- Apple’s primary online backup and backup-location documentation was checked for links used by the guide.

## Independent review

The independent reviewer found that truncated XML could escape the shareable error handler and that a backup explicitly marked unfinished could pass. The corrected public command handles malformed plists, rejects a Status.plist with an unfinished state, and checks both write-ahead and rollback journals. Independent review accepted the corrected implementation after 91 iOS tests (including 17 public preflight and archive/Viewer cases), plus separate subprocess checks of finished, unfinished and malformed inputs. Sources and timestamps remained unchanged in the independent synthetic check.

Reviewed SHA-256: `wab_archiver/ios_preflight.py` = `973fab1d78d4d1185678cf2c58bf44cf553e4ab901997a8c2229eeebb5f8550e`; `tests/e2e/test_ios_backup_preflight.py` = `8c8b690b80f7a3cd7eddad25038806b1014de60833a54129de6687544cc60b04`.

## Remaining work

Collect voluntary real-device beta reports. No extraction from a physical iPhone was performed; synthetic tests do not prove physical-device compatibility, media completeness, or encrypted device backup compatibility. Managed iPhone capture/import/replay remains outside this task.

December 1 follow-up: [T15](T15-managed-iphone-continuation.md) adds a separate managed entry point for completed, readable iPhone backups belonging to an existing Android account.
