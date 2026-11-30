[← Back to Archiver Overview](index.md) • [Configuration](configuration.md) • [Recipes & Restore](recipes.md) • [Main Readme](../../README.md)

# Command Reference

Comprehensive reference for all `wab-archiver` CLI subcommands, arguments, flags, and output artifacts.

> 💡 **Quick Links:**
> - To set up repeatable runs using a config file, see the **[Configuration Guide](configuration.md)**.
> - For real-world command examples and recipes, see **[CLI Recipes, Workflows & Restore](recipes.md)**.

---

## CLI Synopsis

```bash
wab-archiver [SUBCOMMAND] [OPTIONS]
```

If no subcommand is specified, `archive` is invoked by default.

### Available Subcommands

| Subcommand | Description |
|---|---|
| `archive` *(default)* | Ingest, decrypt, organize, and archive WhatsApp media and databases |
| `import-ios` | Add a readable local iPhone capture to an existing confirmed managed Android account |
| `check-ios-backup` | Read-only compatibility check for a completed local plaintext iPhone backup (beta) |
| `import` | Build or update one Viewer archive from a captured Android snapshot offline |
| `refresh-contacts` | Update the display names of one managed Android account from its saved device address book |
| `update` | Capture an Android device once and process selected account archives |
| `replay` | Rebuild one Viewer archive from its ordered offline import receipts |
| `restore` | Reconstruct the flat `Media/` tree and `Databases/msgstore.db` from an archive |
| `update-metadata` | Retroactively inject EXIF and container timestamps into existing archived media |
| `config generate` | Write an `example-config.toml` template to the package folder |

---

## Update one or more Android archives

Close Viewers using the accounts to be updated. Connect the authorized Android phone to the Mac, then run:

```sh
wab-archiver update --root "$COLLECTION" --device "$DEVICE"
```

The collection directory must already exist. The command captures once and lists numbered full backups when several are present. Select the bases and any increments that belong to each. A previously unrecognized encrypted base needs a local key file. An authenticated preview lets you identify the owner. A byte-identical active base at the same saved path on this device can reuse the confirmed account, key and media roots. A new backup for an existing account requires confirmation of succession.

For unattended operation, pass `--base PATH` once per selected backup. Associate inputs explicitly with `--account BASE PHONE`, `--key-file BASE FILE`, `--media-root BASE ROOT` and `--increment BASE INCREMENT`. Use `--increment-key INCREMENT FILE` for a separately encrypted increment. Use `--no-increments` to select base-only for every selected backup, and `--confirm-next` when the new input order is known. See `wab-archiver update --help`.

Find the aggregate result at `sources/<device>/logs/<capture>/update-summary.json`. It includes the discovered and saved databases, transfer counts, timings and a separate outcome with receipts and CSV locations for each processed account. Check the report coverage when using a cross-account unreferenced count. An interrupted capture prevents automatic import. A failed account returns a nonzero overall result while other selected accounts can complete. Retry a failed selection with the offline import command against that saved snapshot.

On Windows, stop the Viewer before updating, moving, or replacing an archive. If an Android source filename cannot be represented on the destination filesystem (for example a Windows reserved name), capture records that path and returns an incomplete result. Keep the original source available and use a filesystem that can store the name. A raw source filename is never silently rewritten.

An otherwise successful capture or import with conflicting incoming content returns zero and records `complete-with-conflicts`. Existing files survive, omitted attachments remain visible in the reports, and later imports can proceed. Confirmed local corruption, failed transfers and publication errors still fail. Replay reproduces recorded omissions using the original receipt and missing-attachment CSV. Keep both CSVs and all saved source inputs.

For a previously **published incomplete** import, repeat its exact offline selection on a disposable copy before advancing:

```sh
wab-archiver import --root "$COPY" --device "$DEVICE" --snapshot "$ORIGINAL_SNAPSHOT" --base "$ORIGINAL_BASE"
```

The original snapshot remembers its confirmed account, key references, media roots and increments. If these were changed, supply the original selection explicitly. A successful repeat writes a new receipt and retains the original evidence. An old incomplete receipt cannot be passed to replay as a successful selection. If the legacy archive reports ambiguous folder ownership, preserve that archive and use an independently reconstructed, validated copy. No additional media search is required.

## Check a local iPhone backup (beta)

```bash
wab-archiver check-ios-backup --ios-backup "/path/to/completed/backup"
```

Add `--business` to select the Business app instead of regular WhatsApp. This command does not create an archive or copy files. It reports the selected app's required iOS schema and aggregate chat/message counts, plus the presence of the optional contacts database. It returns a nonzero status for unsupported, encrypted, inaccessible or incomplete input. Media availability and full archive compatibility are not checked. See the [iPhone beta testing guide](setup-ios.md) for the standalone archive and Viewer steps. No physical iPhone extraction has been verified for this release.

## Continue a managed account from an iPhone

```sh
wab-archiver import-ios --root "$COLLECTION" --device my-iphone --ios-backup "$IPHONE_BACKUP"
```

Use a completed, unencrypted local computer backup. The prompt lists existing accounts. Check the phone number in the selected iPhone app's Settings before entering it. For unattended use, pass that number with `--account`. Add `--business` for WhatsApp Business. A matching supported native owner preference is recorded when present. A conflicting owner or known attribution stops the import. Select a stable `--device` label to record which iPhone supplied the capture.

The account continues at `wab/<number>/`. Its Android data stays at the original paths. Each distinct iPhone capture has a native archive under `.wab-import/ios/<capture-id>/` and a receipt identifying the app, owner, source label and UTC import time. The ID covers the selected app domain, retained database and media contents and their relative paths. A repeat with identical selected contents reuses that source. Missing attachments remain visible through the native iOS missing-media report when the database names them. A later capture can supply additional media.

Viewer's **Source history** picker opens each capture inside the same selected account. Search and chats use the chosen native database. When both platforms contain a conversation, each source retains its copy. Keep `sources/.ios-captures/`, `sources/.ios-confirmations/`, all Android source folders and the account folder when backing up the collection.

A full `replay` from a surviving managed account rebuilds all its retained iPhone captures alongside its Android history. To recover after losing the working account, supply successful Android receipt IDs in their original order and add `--include-ios`. Supply one `--receipt` for each Android selection.

```sh
wab-archiver replay --root "$COLLECTION" --device my-android --account "$ACCOUNT" \
  --receipt "$FIRST_ANDROID_RECEIPT" --include-ios --output "$FRESH_DIRECTORY"
```

The destination must be fresh. Replay verifies the saved iPhone file contents against their capture hashes and compares the saved confirmations with the source receipts. When both an entire working archive and all evidence for a particular capture have been lost, completeness can only be checked against an independent collection backup.


## Import a captured Android account

List the saved full-backup paths in a finalized snapshot. This works after disconnecting the phone.

```bash
wab-archiver import --root ~/whatsapp-archive --device phone --snapshot 2026-11-30T120000Z
```

Use an exact path from the list. For an encrypted database, supply its local key file. Omit `--key-file` for plaintext databases.

```bash
wab-archiver import --root ~/whatsapp-archive --device phone --snapshot 2026-11-30T120000Z \
    --base databases/whatsapp/msgstore.db.crypt15 \
    --key-file ~/keys/backup.key --no-increments
```

On a first import in a terminal, the program identifies the selected file, counts its messages and previews the latest available message after decryption. It lists existing account numbers. Enter the owner's international number, including the leading `+` and country code. You can enter a new number even when an archive already exists. The message excerpt is shown only in the local terminal.

For unattended operation, supply the number with `--account`. For example, `--account +12025550126` creates or selects `~/whatsapp-archive/wab/+12025550126/`. Open that folder in Viewer. Close Viewer before updating an account. An exact repeat can omit the confirmed account and key. Older databases with a stored folder assignment retain it on repeat and replay.

`--no-increments` confirms a base-only selection when the same source root contains saved incremental backups.

When you enter an existing number for a different base in the terminal, the program asks whether that base follows the account's current history. Press Enter to cancel or answer yes to proceed. With an explicit `--account`, use `--confirm-next` to approve that progression. Android imports and replay use the original Android source device label. The separate `import-ios` command records the iPhone source label.

Media defaults to the base's origin root. Repeat `--media-root ID` to confirm specific roots. The import records unresolved attachments. Run logs, receipts and any attachment reports are stored under `sources/<device>/logs/`.

### Read the media reports

Each managed import writes two UTF-8 CSV files beside its receipt in `sources/<device>/logs/import-…/`. Both files include column headers even when they have no data rows. A repeat creates a new run directory. A replay writes a pair for each step and copies the latest processed pair to its run directory. The replay receipt identifies that step.

- `missing_media_report.csv` identifies the account, snapshot, database, applied input digests, message, attachment and any available original path or SHA-256. Read `outcome` and `reason` to distinguish absent data, conflicting candidates, a confirmed source that failed to copy, and an attachment outside the Android copy rules. A blank original path means the message database did not supply one. For retained messages, check the row's source database and scope before looking up the message ID.
- `unreferenced_media_report.csv` lists files in the saved device inventory that lack a confirmed reference in the checked account archives. The device, source root and relative path identify the inventory entry. A candidate with unresolved evidence carries a separate reason. A confirmed source remains referenced across repeats and copy failures.

In the receipt, `summary.report_outcomes` counts the missing-report rows by outcome, and `summary.report_scope` names the checked accounts and any coverage gaps. A partial result describes the accounts and sources that were available. The historical `summary.missing` counts unresolved entries encountered by the original copy loop. The detailed CSV can also include requirements with no original file path and attachments retained from earlier selections. The optional `summary.orphan_media_rows` counts native media rows whose parent message is absent. They have no message ID to use for attachment recovery.

### Recover missing attachments from the Mac

Start with the affected account's `missing_media_report.csv`. Supply one or more Mac directories that contain possible originals. A match by SHA-256 also works if the filename changed or the message has no Android source path.

```bash
wab-archiver recover-media --root ~/whatsapp-archive --device phone --account +12025550126 \
    --report /path/to/missing_media_report.csv \
    --source "$HOME/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/Message/Media"
```

The command verifies the selected message and attachment against their recorded database and increments. It saves each distinct payload once under `sources/<mac-device>/media/files/` and records the confirmed associations in `confirmed-attachments.tsv` beside that folder. The default Mac device label is `mac`. Keep the complete Mac source directory with the Android sources for offline recovery.

Repeat the account's normal `import` command to apply the matches and generate a new missing report. The saved package also supplies attachments during a fresh replay. The original Mac directories can be disconnected after matching.

For a specific operator choice, pass `--attachment-map choices.tsv`. Use the tab-separated columns `attachment_identity` (copied exactly from the report) and `source_file` (a file inside a selected directory). The command checks available native content evidence before recording the choice. An older table with `archive_input_path` and `sha256` can supply candidate paths for verification. Filename-only matches require an explicit choice.

### Capture and refresh local avatars

On the Mac, select the group container for the signed-in WhatsApp installation. Supply the Android device label and the account that should receive its avatars. The native reader checks WhatsApp's own account JID in the group's preferences and pairs each profile-picture database record with its exact cache filename.

```bash
group="$HOME/Library/Group Containers/group.net.whatsapp.WhatsApp.shared"
wab-archiver capture-avatars --root ~/whatsapp-archive --device phone --account +12025550126 \
    --chat-database "$group/ChatStorage.sqlite" --profile-dir "$group/Media/Profile"
wab-archiver refresh-avatars --root ~/whatsapp-archive --device phone --account +12025550126
```

If the native preferences lack an account identity, use `--confirmed-owner +12025550126` only when you have independently established the owner. Conflicting native ownership evidence stops the capture. To use a folder of explicitly identified images, supply `--profile-dir /path/to/images --avatar-map mappings.tsv`. The TSV header is `jid` and `file`, separated by a tab, with optional third column `observed_at`. Each row has a full contact or group JID and an image path relative to the selected folder. Optional `observed_at` values use ISO 8601 timestamps with a time zone. The mapping and the selected account together confirm the association. For example, on a machine with a portable image folder and this tool installed, run the following commands using your collection, device label and confirmed account.

```text
wab-archiver capture-avatars --root COLLECTION --device phone --account +12025550126 --mac-device portable --profile-dir IMAGES --avatar-map mappings.tsv
wab-archiver refresh-avatars --root COLLECTION --device phone --account +12025550126
```

The package index is `manifest.json`. A machine receiving a previously captured package can copy its complete timestamped directory under the same `sources/<mac-device>/avatars/` path and run just the refresh command. The avatar-only refresh reads the saved files and the managed account state.

Each capture creates a UTC-stamped package in `sources/<mac-device>/avatars/`. The default Mac label is `mac`. Carry that directory with the Android sources for offline import or replay. The manifest records ownership, the source filename, the JID, the observation time and a SHA-256 for each saved image. Native capture prefers a valid request date. A missing date on an unambiguous image uses the capture time. Empty or missing entries preserve the current avatar. Equal-time conflicting observations do not select a new image.

Use `refresh-avatars` to update a published account on its own. Add `--archive /path/to/archive` to update a standalone managed rebuild with the same owner and Android device. Refresh reports avatar changes and copies zero message attachments. Managed import and replay also apply available packages. Viewer shows the local image for confirmed identities and initials for the others.

### Select incremental backups

Pass the complete set you have confirmed belongs to this base and account. Use snapshot-relative paths from the capture manifest. When a new base has saved incremental candidates in its database root, the import prompt also lists their paths. Use `--increment-key PATH KEY_FILE` when a package has a different key. Otherwise the importer authenticates the package with its previously confirmed key or the selected base key.

```bash
wab-archiver import --root ~/whatsapp-archive --device phone --snapshot 2026-11-30T120000Z \
    --base databases/whatsapp/msgstore.db.crypt15 --account +12025550126 --key-file ~/keys/backup.key \
    --increment databases/whatsapp/msgstore-increment-1.db.crypt15 \
    --increment databases/whatsapp/msgstore-increment-2.db.crypt15 \
    --increment-key databases/whatsapp/msgstore-increment-2.db.crypt15 ~/keys/package-2.key
```

Package numbers must run from 1 without gaps. The receipt records both your selection and the order actually applied. To extend the same base, include its previously applied packages and the new ones. On an exact repeat, omit the increment and key options. If a published import reports a conflict, resolve it by repeating the same package selection with the correct sources or media scope before advancing.

The import summary reports `unlinked_addon_receipts` when processing incremental backups. It counts device delivery records whose exact reaction or edit could not be identified. The archive retains their fields separately and reports the count again on replay.

### Refresh contact names offline

After saving a newer contacts export for the same device, run the following command for an existing account.

```bash
wab-archiver refresh-contacts --root ~/whatsapp-archive --device phone --account +12025550126
```

Keep the full `sources/<device>/contacts/` directory when transferring or restoring saved sources. The cumulative file stores names and their observation times. When an unchanged address book is observed again, `wa_contacts.observations.json` records the later observations for that exact file.

The command reads the cumulative address book under `sources/<device>/contacts/`. It reports how many names changed and copies zero media files. A newer meaningful name updates the contact. An empty, placeholder or older observation preserves the last known name. An existing archive with an unfinished import must complete recovery before a contacts-only update.

Open the account in Viewer to check the direct chat header, the sender in a group message and a message search result. A contact without a known name displays its verified international number or `Unknown Contact` when the database cannot identify a phone number. Refreshing display names preserves the assigned paths of chat folders and existing attachments.

### Rebuild from import receipts

Use a new or empty directory for the rebuilt account. By default the command reads the receipt IDs in order from `wab/<account>/.wab-import/state.json`.

```bash
wab-archiver replay --root ~/whatsapp-archive --device phone --account +12025550126 \
    --output ~/rebuilt/+12025550126
```

If the old working archive is unavailable, supply a `--receipt import-…` for each retained step in publication order, starting with the first. Use the run directory names under `sources/<device>/logs/`. Keep the snapshots, saved keys, media, inventory and import reports available. Each T07 receipt identifies the previous step. For older T06 receipts, recover the complete list from the original account state if possible.

Replay uses the folder and filename rules recorded for each import. It also recognizes receipts written before contact refresh was introduced, so newer display rules preserve the historical attachment paths.

Open the output directory directly in Viewer. Replay writes its own report under `sources/<device>/logs/replay-*/` and publishes the rebuilt archive after all steps succeed.

## Subcommand: `archive` (Default)

The `archive` command processes source databases and media folders, maps contacts and group chats, copies or hardlinks media chronologically, and saves decrypted databases for the viewer.

### Syntax

```bash
wab-archiver archive [--wa-root PATH | --ios-backup PATH]
                     [--from-adb] [--msgstore PATH] [--e2e-key KEY]
                     [-c PATH] [--ios-password PASSWORD] [--ios-contacts PATH]
                     [--business] [--pull-media] [--staging PATH]
                     -o PATH [-l PATH] [--timezone TZ] [--config PATH]
                     [--dry-run] [--limit N] [--since DATE]
                     [--link-duplicates] [-P] [--exif-timestamps] [-v]
```

### Options & Arguments

| Option | Type | Required | Description |
|---|---|---|---|
| `-o`, `--output PATH` | Path | **Yes** | Destination folder for the archive (stores `Contacts/`, `Groups/`, databases, and reports). |
| `--wa-root PATH` | Path | Android / iOS Pre-extracted | Root path of your WhatsApp folder (containing `Media/`). **Repeat the flag** to specify multiple source folders. Mutually exclusive with `--ios-backup` and `--pull-media`. |
| `--ios-backup PATH` | Path | iOS | Path to the iPhone backup directory (containing `Manifest.db`). Mutually exclusive with `--wa-root` and `--from-adb`. |
| `--from-adb` | Flag | ADB Mode | Pull `msgstore.db.crypt15`, daily increments, and contacts automatically from a connected Android device. Mutually exclusive with `--ios-backup`. |
| `--msgstore PATH` | Path | No | Path to `msgstore.db`, `msgstore.db.crypt15`, or `ChatStorage.sqlite`. Defaults to `msgstore.db` in the current folder. |
| `--e2e-key KEY` | String | If Encrypted | 64-character hexadecimal key for `.crypt15` decryption. |
| `-c`, `--contacts PATH` | Path | No | Path to an existing contacts file (CSV formatted as `phone,name` or exported `wa_contacts`). |
| `--ios-password PASSWORD` | String | No | Password for decrypting an encrypted iPhone backup. |
| `--ios-contacts PATH` | Path | No | Path to `ContactsV2.sqlite`. Auto-extracted from `--ios-backup` if omitted. |
| `--business` | Flag | No | Target **WhatsApp Business** (`com.whatsapp.w4b`) instead of regular WhatsApp. |
| `--pull-media` | Flag | No | Pull WhatsApp media files over USB via ADB. Only valid with `--from-adb`. Mutually exclusive with `--wa-root`. |
| `--staging PATH` | Path | If `--pull-media` | Permanent local folder where ADB-pulled media is stored (treated as `--wa-root`). |
| `-l`, `--log PATH` | Path | No | Custom log file path. Defaults to `<output>/wab-archiver.log`. |
| `-v`, `--debug`, `--verbose` | Flag | No | Enable debug-level logging in the log file (defaults to `INFO`). |
| `--timezone TZ` | String | No | [IANA timezone name](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) (e.g. `Europe/Rome`, `UTC`) for folder timestamps and reports. Windows requires `pip install tzdata`. |
| `--config PATH` | Path | No | Path to a TOML config file. Auto-detects `config.toml` in package or current folder if omitted. |
| `--dry-run` | Flag | No | Simulate the run without copying files, writing reports, or modifying archive state. Decrypts database in memory/temp to allow schema queries. |
| `--limit N` | Integer | No | Cap rows processed per chat type. Total rows ≤ N. Useful for quick smoke tests. |
| `--since DATE` | Date | No | Only archive media from messages sent or received on or after this date (`YYYY-MM-DD`). |
| `--link-duplicates` | Flag | No | Hardlink duplicate media across chats instead of copying bytes to save disk space. Automatically falls back to standard copy on unsupported filesystems (e.g. exFAT, FAT32). |
| `-P`, `--preserve-deleted` | Flag | No | Retain messages deleted on the phone ("Delete for Me"), sender-revoked messages ("Delete for Everyone"), and deleted chats into `preserved_messages.db`. |
| `--exif-timestamps` | Flag | No | Inject WhatsApp message timestamps directly into media headers (EXIF `DateTimeOriginal` for JPEG, QuickTime `creation_time` for MP4/MOV) for chronological cloud gallery indexing. |

---

## Subcommand: `restore`

Reconstructs the original flat `WhatsApp/Media/` directory tree and restores the latest `Databases/msgstore.db` directly inside the archive folder.

### Syntax

```bash
wab-archiver restore -o PATH [-l PATH] [-v] [--dry-run] [--config PATH]
```

### Options & Arguments

| Option | Type | Required | Description |
|---|---|---|---|
| `-o`, `--output PATH` | Path | **Yes** | Destination folder of the archive (must contain `.wa_media_archiver.db`). |
| `-l`, `--log PATH` | Path | No | Custom log file path (defaults to `<output>/wab-archiver.log`). |
| `-v`, `--debug`, `--verbose` | Flag | No | Enable debug-level logging. |
| `--dry-run` | Flag | No | Preview files that would be restored without copying bytes. |
| `--config PATH` | Path | No | Path to a TOML config file (auto-detected if omitted). |

> 📖 For full details and operational behavior, see **[Restore Mode in Recipes](recipes.md#restore-mode)**.

---

## Subcommand: `update-metadata`

Retroactively writes EXIF tags and container creation timestamps into previously archived media files without re-archiving or connecting devices.

### Syntax

```bash
wab-archiver update-metadata -o PATH [--timezone TZ] [--config PATH] [--dry-run] [--force] [-l PATH] [-v]
```

### Options & Arguments

| Option | Type | Required | Description |
|---|---|---|---|
| `-o`, `--output PATH` | Path | **Yes** | Destination folder of the archive (must contain `.wa_media_archiver.db`). |
| `--timezone TZ` | String | No | Target timezone for local EXIF timestamps and `OffsetTimeOriginal` (falls back to `config.toml` or system time). |
| `--config PATH` | Path | No | Path to a TOML config file (auto-detected if omitted). |
| `--dry-run` | Flag | No | Preview files that would be stamped without writing to disk or database. |
| `--force` | Flag | No | Re-evaluate all media files even if previously marked as stamped. |
| `-l`, `--log PATH` | Path | No | Custom log file path (defaults to `<output>/wab-archiver.log`). |
| `-v`, `--debug`, `--verbose` | Flag | No | Enable debug-level logging. |

> 📖 For engine details and cloud gallery compatibility, see **[Retroactive Metadata Backfill in Recipes](recipes.md#5-retroactively-backfill-metadata-on-existing-archives-update-metadata)**.

---

## Subcommand: `config`

Generates an annotated example configuration file template.

### Syntax

```bash
wab-archiver config generate
```

Writes `example-config.toml` to the package folder and exits. See the **[Configuration Guide](configuration.md)** for file format and discovery rules.

---

## Output Files & Artifacts

After execution, the following files and reports are created or updated inside your archive output folder:

| File / Artifact | Type | Description |
|---|---|---|
| `wab-archiver.log` | Log File | Detailed execution log (`INFO` level by default, or `DEBUG` when `-v` is passed). |
| `missing_media_report.csv` | Audit CSV | Media files referenced in the database but not found on disk. Useful for manual recovery from older backups. |
| `duplicate_media_report.csv` | Audit CSV | Media files with identical MD5 hashes shared across chats, organized into visual sections by media type. Includes columns `media_type`, `group_id`, `file_count`, `archived_path`, `md5_hex`, `link_status`, and `original_timestamp`. Written only when duplicates exist. |
| `source_conflicts_report.csv` | Audit CSV | Discrepancies encountered when multiple `--wa-root` roots contain conflicting versions of the same file. Written only when conflicts exist. |
| `adb_conflicts_report.csv` | Audit CSV | Discrepancies when `--pull-media` finds a file with the same name but different content on device vs archive. Written only when conflicts exist. |
| `restore_report.csv` | Audit CSV | Issues encountered during `restore` mode (e.g. missing files). Written only when issues occur. |
| `.wa_media_archiver.db` | SQLite DB | Persistent archiver state database: contact folder map, group folder map, file archive index, and metadata stamping flags. Self-heals and verifies integrity on every open. |
| `preserved_messages.db` | SQLite DB | Retained messages deleted from phone ("Delete for Me"), sender-revoked messages ("Delete for Everyone"), voice/video calls (`preserved_calls`), interactive polls, shared locations, and deleted chats. Written only when `-P` / `--preserve-deleted` is enabled. |

---

## Next Steps

- ⚙️ **[Configuration Guide](configuration.md)** — Set up a reusable `config.toml` file.
- 💡 **[CLI Recipes, Workflows & Restore](recipes.md)** — View practical recipes for Android, iOS, hardlinks, and data recovery.
- 🌐 **[WhatsApp Backup Viewer Guide](../viewer/index.md)** — Browse and search your archived chats in the web viewer.
