[← Back to Archiver Overview](index.md) • [CLI Reference](command-reference.md) • [Main Readme](../../README.md)

# iPhone and iPad backup testing (beta)

This release includes the existing standalone iOS archive and Viewer workflow and a new read-only backup check. The workflow has been exercised with synthetic iOS backup fixtures; **no extraction from a physical iPhone has yet been performed or verified for this release**. iPhone and iPad owners are invited to test their own local backups and report compatibility.

The managed Android `capture`, `import`, and `replay` commands do not support iOS input. Do not combine an iOS test archive with an existing managed account or archive from another device.

## 1. Select a completed local backup

Use your own iPhone or iPad backup created with Finder on macOS or Apple Devices / iTunes on Windows. See [Apple's official backup instructions](https://support.apple.com/en-us/118426). Wait until backup creation is finished before running the tools. Do not change any device or backup security settings just to run the check. Prefer working with a protected local copy of an existing backup.

Select the individual backup directory containing `Manifest.plist` and `Manifest.db`, rather than the parent directory containing multiple backups. See [Apple’s backup location instructions](https://support.apple.com/en-gb/108809). Typical locations include:

| Operating system | Tool | Parent backup directory |
|---|---|---|
| macOS | Finder | `~/Library/Application Support/MobileSync/Backup/` |
| Windows | Apple Devices / iTunes | `%USERPROFILE%\Apple\MobileSync\Backup\` or `%APPDATA%\Apple Computer\MobileSync\Backup\` |

The standalone archive requires a readable WhatsApp `ChatStorage.sqlite` database in the backup. It cannot read encrypted or incompatible application databases. Device-level backup encryption and WhatsApp in-app backup encryption are distinct.

## 2. Run the read-only compatibility check

After installing the project, replace the example path with the actual selected backup directory:

```text
wab-archiver check-ios-backup --ios-backup "/path/to/completed/backup"
```

For WhatsApp Business, add `--business`. A backup may contain both apps; the check chooses regular WhatsApp by default and Business only when explicitly requested. Neither account's results are combined.

For an unencrypted backup, the check validates the selected app's required iOS schema and prints aggregate chat and message counts and whether `ContactsV2.sqlite` is present. It does not write an archive, copy files, print contact identifiers or message text, or check media completeness. A readable result does not establish archive compatibility or complete data coverage. An incompatible database, incomplete backup, or separately stored nonempty chat database write-ahead log yields a nonzero exit status; please report that outcome.

For an encrypted device backup, the check detects encryption and stops with a nonzero exit status without unlocking it. The existing standalone archive command has a password-based backend for the owner's known backup password; that capability has not been validated on a physical iPhone in this release. Do not upload your backup or share any password.

## 3. Build a standalone test archive

Choose a **new, empty local destination outside the backup directory and outside any existing archive**. Keep the destination private: it contains readable messages, media and diagnostic files. Replace both paths below.

```text
wab-archiver archive --ios-backup "/path/to/completed/backup" --output "/path/to/iphone-test-archive"
```

Add `--business` for a separate WhatsApp Business test archive. Never use the same output for both apps.

The existing archive command also accepts `--ios-password` for a device backup encrypted with a password you know. If you choose to test that option, keep the password local (command-line arguments may be visible in shell history and process listings). The read-only preflight cannot verify encrypted backups. There is no support for password recovery or inaccessible application-encrypted databases.

Note that the archive command's `--dry-run` is not the same as the read-only backup check: it can prepare database copies and write diagnostic files. Use the read-only check if you only want a compatibility result without an archive.

## 4. Open and inspect the archive

```text
wab-viewer "/path/to/iphone-test-archive"
```

The Viewer opens a local web interface. Check whether:

- A recent chat and a group chat appear, with the expected message direction and timestamps.
- A phrase known to occur in the backup appears in search results.
- A photo or document available in the backup can be opened.
- Contact names and optional iOS-specific details, such as reactions, appear where expected.

If the output appears incomplete, compare it with your own WhatsApp history privately. A backup may omit data; missing media is not proof of a tool failure.

## 5. Report your beta test

Please use the project's issue tracker with the following information, in English:

- Tool version (`wab-archiver --version`), host OS, iOS version, and WhatsApp version (regular or Business).
- Whether the local device backup was encrypted (no password).
- Which step passed or failed: check, archive, chat list, search, or attachments.
- The error category or a brief redacted error excerpt. Aggregate message/chat counts are optional; share only if comfortable.

Do **not** attach backup files, databases, archive folders, reports, full logs, screenshots containing conversation content, recovery keys, passwords, phone numbers, device identifiers, or local file paths. Replace private information with placeholders. No real iPhone compatibility claim will be made from synthetic tests alone.
