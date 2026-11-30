# WhatsApp Backup Tools Development Plan

**Status:** Reviewed requirements for development planning. Implementation is subject to approval.
**Date:** November 28, 2026.
**Capture requirements clarified:** November 29, 2026, by the operator after the [T03/T04 review](tasks/T03-T04-review.md). The clarifications below take precedence over the original implementation guidance.
**Media performance clarified:** November 30, 2026, after the actual Samsung capture exposed the cost of per-file remote verification. Ordinary media synchronization must use the fast transfer path for new as well as previously saved files; the WAB-02 clarification below supersedes earlier mandatory per-file media-digest guidance. Database verification is unchanged.
**Repository:** [TerminalTitanium/whatsapp-backup-tools](https://github.com/TerminalTitanium/whatsapp-backup-tools).
**Upstream:** [auanasgheps/whatsapp-backup-tools](https://github.com/auanasgheps/whatsapp-backup-tools).
**Baseline version:** v0.80, commit 0ad5ff994382b28656e47946b8c29506972dfcff.
**License:** GPL-3.0-or-later.

## 1. Objective

Create a convenient local application for regularly archiving the user's own WhatsApp data. Store source data separately from the working archive used for viewing. Use the existing WhatsApp Backup Archiver and WhatsApp Backup Viewer. Build a straightforward, easy-to-understand archive update workflow on top of these components.

The first release targets Android devices connected to a Mac via USB. A single phone may contain data belonging to multiple accounts. Each working archive belongs to a single account.

Priorities:

1. Integrity of previously saved source data.
2. Speed of subsequent extractions and imports.
3. Ease of operation by a single operator.
4. Preservation of existing WAB functionality.
5. Minimal changes to the existing codebase.

## 2. Core Model

**The unit of extraction is the device. The unit of archiving is the account.**

A snapshot is a timestamped package of files available on the device during a single extraction session.

Sources is the local source data repository. Its files serve as input for processing. WAB is the working archive. Viewer reads the working archive.

A single device extraction creates one snapshot. A snapshot may contain backups from multiple accounts. Database selection and account attribution take place after extraction. Each account is processed by a separate WAB instance.

Workflow:

~~~mermaid
flowchart TD
    A["Android: USB"] --> B["Extraction"]
    B --> C["Device snapshot"]
    B --> D["Device media"]
    C --> E["Database and account selection"]
    E --> F["WAB Archiver"]
    D --> F
    M["Additional Mac files"] --> F
    F --> H["Account A working archive"]
    F --> I["Account B working archive"]
    F --> J["CSV reports and log"]
    H --> K["WAB Viewer"]
    I --> L["WAB Viewer"]
~~~

Regular updates must require minimal user intervention. Extraction and subsequent processing must remain available as separate operations. Once the source files have been saved, the phone can be disconnected.

## 3. Storage Structure

Proposed physical layout. Metadata filenames and the exact identifier formats are to be refined during codebase research.

~~~text
WhatsApp-Archive/
├── sources/
│   ├── <android-device>/
│   │   ├── device.json
│   │   ├── snapshots/
│   │   │   └── <UTC-timestamp>/
│   │   │       ├── databases/
│   │   │       ├── contacts/
│   │   │       ├── keys/
│   │   │       └── manifest.json
│   │   ├── media/
│   │   ├── contacts/                 # Cumulative address book, latest known values
│   │   └── logs/
│   │       └── <run-id>/
│   │           ├── run.log
│   │           ├── missing_media_report.csv
│   │           └── unreferenced_media_report.csv
│   └── <mac-device>/
│       ├── avatars/
│       │   └── <UTC-timestamp>/
│       └── media/                    # Additional source attachments
└── wab/
    ├── <account-folder-A>/           # Standard WAB working archive
    └── <account-folder-B>/           # Standard WAB working archive
~~~

Directory purposes:

- sources/<device>/ belongs to a specific device. Use a persistent folder name associated with the device identifier or an operator-confirmed label.
- device.json contains the device's persistent identifier when available and a label meaningful to the operator.
- snapshots/ contains the results of extractions. Snapshot names use UTC, for example 2026-11-28T120000Z. Another extraction within the same second receives a unique name.
- databases/ contains the original retrieved database files. Preserve the original filenames and information about their source paths.
- contacts/ within a snapshot contains the address book available at the time of extraction.
- The device's contacts/ directory contains accumulated known contacts with the latest meaningful values. Missing or deleted phone contacts do not erase earlier known information.
- keys/ contains operator-provided keys for the selected databases in this snapshot. Keys are stored locally in key.txt alongside the source databases, in separate subdirectories if necessary. Each key is unambiguously associated with a specific file.
- manifest.json contains information about extraction results and selected databases. Record the original path, size, and SHA-256 of each database. Once the account has been identified, the confirmed mapping of the specific database to its working archive folder, the selected incremental backups, and a reference to the corresponding local key must be recorded. Do not store secrets in the manifest.
- The device's media/ directory is a cumulative copy of the available source media, with relative paths preserved.
- logs/ contains the results of individual runs.
- The Mac's avatars/ directory contains separately timestamped extractions of available avatars.
- wab/<account-folder>/ retains the standard WAB working archive structure, SQLite index, databases used by Viewer, chat media, and supporting files.

Names and relative paths must remain unambiguous when multiple source directories are present. All real data must reside outside the application's Git repository.

For the first release, unusual file-versus-directory ancestor collisions may remain unresolved if existing bytes are preserved and the unsaved path is reported as an incomplete capture. Ordinary distinct filenames and source roots must still be preserved.

Once extraction is complete, do not modify the snapshot's source files. Keys and account attribution metadata may be added after extraction without changing the retrieved databases and address books.

If an existing archive with the android-source/ and wab-main/ layout needs to be used, agree on the transition to the target layout separately, after checking the stored paths and attachment availability. Do not rename existing directories before reaching that agreement.

## 4. Functional Requirements

### WAB-01. Extraction from Android

The operator connects the device via USB. The application identifies available WhatsApp directories. Files are retrieved through read-only access and saved as local copies on the Mac.

Use the existing authorized-device check and an operator-confirmed device label when the persistent identity is unavailable; reject a known contradictory identity. The operator keeps the same phone connected throughout a capture. Automatic reassociation or detection of a mid-session phone substitution is not required.

A single session must:

1. Create a timestamped device snapshot.
2. Save all available files from the discovered Databases directories. This includes full databases, dated backup copies, incremental backups, crypt14, and crypt15.
3. Save the available contact address book.
4. Extend the cumulative media/ directory.
5. Record information about the saved files and extraction results.

Preserve all distinct source filenames and paths, even if two retrieved databases have identical contents. When filenames from different source directories collide, store them unambiguously.

A missing key or an inability to identify an account must not prevent the source files from being saved. Reprocessing must not require reconnecting the phone.

An incomplete extraction must have an explicit status. A corrupted or partially transferred file must not be considered successfully copied. Previously saved files must remain unaffected.

Report a disconnected or unauthorized device explicitly. If the phone is connected but no databases are found or saved, or a listing fails, report the actual discovery/transfer failure rather than claiming success or disconnection. Missing optional roots are normal. No exhaustive permission diagnostics are required; address actual root-access problems if encountered during real-device testing. Zero new media on an unchanged capture is not an error.

### WAB-02. Cumulative Device Media

The shared media directory is used when processing all accounts on this device.

- Save a new file at its original relative path.
- Skip an already saved file when a match is established using the available comparison criteria.
- A file disappearing from the phone must not cause its local copy to be deleted.
- If different content is detected at an occupied path, do not overwrite the previously saved file. Explicitly log the conflict and the fact that the new file was not saved automatically. A capture that otherwise succeeds finishes as `complete-with-conflicts`. The conflicting incoming bytes remain unsaved. Known damage or loss of a previously saved local file, an interrupted transfer or another operational failure still makes the capture incomplete.
- Do not treat a matching filename alone as sufficient proof of file identity.

A normal subsequent run must not copy all media again or perform unnecessary full hashing of the accumulated directory. Provide a separate full verification mode for checking file contents. In fast mode, the verification result is limited to what the comparison criteria used can establish.

**Normal media transfer (2026-11-30 clarification).** Initial, resumed and subsequent ordinary captures must not require a separate device checksum command or separate full-content read/hash on either side to accept a new media file. Reuse the existing fast transfer mechanism; successful transfer, expected size and available path/metadata evidence are sufficient for an ordinary copy. Record that evidence accurately, without claiming independent content verification or detection of same-size corruption. Retain existing verified digests; a digest already provided by the transfer may be recorded without an extra pass. Failed or truncated transfers and confirmed local corruption fail explicitly; report incoming conflicts while continuing the capture; targeted checks are appropriate for actual suspect or conflicting files, not an automatic whole-collection hash pass. `--verify-media` performs full content verification on request. Keep strict database transfer validation unchanged. Measure new-file transfer performance against the original fast WAB transfer under comparable conditions, as well as the unchanged repeat; synthetic test success alone is not performance acceptance.

Full verification must retain any established local integrity failure even when device evidence is unavailable. Local media not accounted for by the inventory or a verified device comparison must be reported as unverified/incomplete, not silently omitted. Any extra local enumeration for this check belongs only to explicit full verification.

### WAB-03. Account Identification and Working Archive Selection

The operator clarified the account selection workflow on November 30, 2026. The account's international phone number identifies a new working archive. The selected database must be associated with its owner before publication.

Expected behavior:

1. The operator selects a full backup, or the application proposes an unambiguous choice. Select incremental backups only when their association with that database and account has been confirmed.
2. Specify the corresponding local key for the selected full backup. A previously confirmed key may be reused after verifying that it matches the database.
3. The application verifies successful decryption, database validity, and the presence of reliable evidence of ownership.
4. If the account's own identifier is established, the application uses it to identify an existing working archive or name a new one.
5. If no reliable identifier is available, show the operator the selected database path, message count and latest message time and excerpt when available. List existing archive numbers. Ask which phone number owns the database. Accept an existing number or a new international number and store it as `+<country code><national number>`. The operator may also supply the number explicitly for unattended import.
6. Remember the mapping for that exact database. Keep earlier confirmed archive names usable. A new unidentified database requires a fresh choice. The selection must not default to the only existing archive. An archive update still requires confirmation of progression when reliable chronology is unavailable.

Successful decryption confirms that the key matches the database. It does not prove that the database belongs to a particular phone number. The filename and file size are not account identifiers.

If the account's own identifier is unavailable, the user is the source of truth for database attribution. The application verifies only what it can actually establish.

Use `wab/<international-phone-number>/` for each newly assigned account. A device label, decryption key label, file size or arbitrary nickname cannot supply the account name. Process multiple selected accounts independently. A single source snapshot is sufficient if it contains their databases.

The account choice is independent of the source platform. On December 1, 2026 the operator approved continuation from Android to iPhone within the existing account folder. A completed readable computer backup from the confirmed same number adds an iPhone source to that account. Regular WhatsApp and WhatsApp Business are selected independently. Native owner evidence must agree with the operator when present. Retain the previous Android history, attachment paths and receipts. Exact iPhone repeats reuse a capture. Both native histories must open in Viewer under one account, with offline replay from local inputs. Other accounts on either device remain independent. WhatsApp supports changing the number of an existing account. A future Viewer workflow should let the operator explicitly associate the old and new numbers while retaining archive history. [WhatsApp Help Center](https://faq.whatsapp.com/1166321223998129/)

If the required database is unavailable, the operator manually switches accounts in WhatsApp, creates a fresh backup using the standard WhatsApp backup functionality, and performs another extraction. If both databases are available, switching accounts is unnecessary.

The first run must not depend on any pre-existing archives or databases on the Mac. Previously confirmed copies may be used for optional comparison; verify exact file matches using size and SHA-256.

### WAB-04. Working Archive Updates

Use the existing WAB Archiver to process the selected database and associated media. The snapshot and cumulative media directory remain source data.

Archiver creates or extends wab/<account-folder>/. It copies attachments referenced by message records into the working archive. Do not copy previously imported attachments again unnecessarily. Reimporting the same database must neither increase the number of messages or attachment copies nor change the contents of previously saved attachments. Files not used by the working archive remain in sources/<device>/media/.

Process new data through normal sequential imports. The saved source packages, keys, and confirmed mappings make it possible to repeat this sequence against a new working archive. Use standard database processing, including the supported order of applying incremental backups. During the audit, establish the behavior of the existing mode for preserving previously known messages.

Do not modify the bytes of source databases or media. Perform decryption and processing using working files. Source and working files must not share a mutable file through a hard link. Ordinary attachment copying preserves file contents; existing WAB features that modify EXIF metadata must not be enabled by default.

Viewer opens a specific working archive or a collection of independent archive roots. The first fork release requires switching accounts within one running Viewer. Every request, search, attachment link and settings change belongs to its selected archive. Opening a single archive directly remains supported.

### WAB-05. Stable Chat and Attachment Paths

Research the contact and group identifiers available in the source database. Use an existing stable WhatsApp identifier when its suitability has been established.

Assign a new chat's folder on its first import. Determine its exact naming rule after researching the database. The path must be unambiguously associated with a confirmed identifier obtained directly from the WhatsApp database. Prefer a clear, simple rule without custom identifiers where native identifiers are sufficient. A human-readable initial name is permitted. Store the identifier-to-folder mapping in the existing WAB index. When updating an existing archive, preserve previously assigned paths.

During an update:

- Changing a contact or group name updates its display name.
- Do not rename an already assigned folder.
- Saved attachments remain at their existing paths.
- New attachments are placed in the same folder.
- Changing the sender name of a group message must not create a duplicate of an already saved attachment.

Inspect not only the renaming functions but also the path calculation performed for each file. Stability must apply to the entire path, not just the folder name.

### WAB-06. Contacts and Display of Unknown Numbers

Save the available address book in each device snapshot without changing earlier snapshots. At the device level, maintain a cumulative address book: add newly identified contacts and update reliably identified contacts only with new meaningful values. Retain known contacts and values when the new export omits them (including deletion from the phone), is empty, or contains a placeholder. A failed or partial retrieval must not update the cumulative copy. Use the previous cumulative copy and the new valid export rather than scanning all earlier snapshots.

During import, a new reliable name updates the current display name. If a record is missing, empty, or contains a system placeholder, preserve the previously known meaningful name.

Display priority:

1. Latest known meaningful name.
2. Confirmed international phone number with a leading + sign.
3. Neutral unknown-contact label.

An internal LID must not be presented as a phone number. The on-disk folder name must not substitute for the current display name in Viewer.

Contact updates must be available without another extraction or recopying the entire media directory.

### WAB-07. Local Avatars

The first avatar source is the Mac. Research available local image files and information that can establish their association with an account, contact, or group.

Save extracted avatars as separately timestamped packages in sources/<mac-device>/avatars/. Process them independently of Android snapshots. Alongside each image, save its confirmed association with an account and a contact or group identifier, as well as available information about its source. A timestamped package makes it possible to reapply these mappings without accessing the original Mac cache.

- A new confirmed image becomes the current avatar in the working archive.
- A missing image does not remove the current avatar.
- Ambiguous attribution must not result in an image being assigned automatically.
- Viewer displays the current local avatar. If no avatar is available, use the existing initials display.
- Updating avatars must not trigger another copy of message media.

### WAB-08. Supplementing Media with Mac Files

Use source attachments found on the Mac to fill gaps in a specific working archive.

Start matching with missing_media_report.csv and its corresponding message database. If a previously prepared mapping table is available (for example, attachment-map.tsv), use it as input for verification.

When a match is confirmed, use WAB's standard additional media directory if the expected original path is known. If the path is unavailable, investigate whether a specific message can be explicitly linked to the supplied file.

A matching filename or a local numeric message ID alone does not prove a match. When attribution is ambiguous, the operator specifies the mapping or leaves the attachment missing.

Preserve the original Mac file. After a successful import, the attachment can be opened from the corresponding message in Viewer.

Store the confirmed mapping alongside the source data. A simple mapping table is sufficient: account, specific snapshot and database, message identifier within that database, original path if available, saved Mac file, available hash, and the basis for the match. Reuse this table on subsequent imports without repeating the manual search.

### WAB-09. Missing and Unreferenced Media Reports

At the end of every working archive processing run, regenerate two CSV reports. Store them together in that run's reports directory. If extraction is performed separately without archive processing, generate an extraction log.

| File | Contents |
| --- | --- |
| missing_media_report.csv | Messages whose required attachments could not be found. |
| unreferenced_media_report.csv | Source media files for which no match was found in the processed working archives. |

For each missing attachment, report the account, a reference to the corresponding database or snapshot, the message identifier in that context, the original path if available, and any available identifiers, hashes, and other information useful for locating the file.

For unreferenced media, report the source device or directory, the file path, and the reason it was not used. These files remain in the source media directory.

Distinguish files already referenced by an existing archive from files for which no match has been found at all. A file that was not copied again is not necessarily unreferenced.

Consider all associated working archives for the device, including those processed previously, not just those modified during the current run. If information is available for only a subset of accounts, explicitly state the scope of verification. Log a copying error for a referenced file; do not classify that file as unreferenced. Save the current result even if a report is empty. Reuse existing WAB reporting wherever possible.

### WAB-10. Progress, Logging, and Daily Operation

Display the current stage, the number of processed files, and the outcome.

Minimum final summary:

- Which databases were discovered and successfully saved.
- How much media was discovered, copied, and skipped.
- How many conflicts and errors occurred.
- Which accounts were processed.
- How many attachments were imported, missing, or unreferenced.
- Where the two CSV reports were written.

Secret keys must not appear in the log. A local capture log may contain the ADB device identifier. In the event of a partial failure, the summary must clearly identify the incomplete operation.

Target user workflow: connect the phone, run a standard application command, select the account and key if necessary, receive a summary, and open the resulting archive. After initial setup, reduce the number of actions to the necessary minimum.

Use `wab-archiver update --root ROOT --device LABEL` to capture the phone once and import the selected bases. Provide a per-account result, elapsed times, counts and report locations alongside the aggregate result. A failure in one account must be distinguishable from other successful publications. Capture, offline import and offline replay remain available independently. It must work as a standard part of the application on a clean Mac after dependency installation.

## 5. Confirmed Source Code Reference Points in v0.80

These references identify areas where changes may be required. The developer must verify them against the current checkout and provide the current line numbers in the report.

| Area | Fact and location |
| --- | --- |
| Contact and group names | The contacts and groups tables already store the folder and name separately. [archive_db.py:27–36](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/archive_db.py#L27-L36) |
| Renaming | sync_group_names and sync_folder_names rename directories and update paths in the index. [archive_db.py:290–425](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/archive_db.py#L290-L425) |
| Path calculation | _route_group includes the sender name in the filename. _route_contact calculates the contact folder name. [main.py:618–656](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/main.py#L618-L656) |
| Copying | _copy_or_skip copies referenced attachments, skips known files, handles collisions, and uses hard links when that mode is enabled. [main.py:668–828](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/main.py#L668-L828) |
| Media extraction | The existing ADB module uses a filename index, completed extraction state, and content verification. A conflict may cause a file to be skipped. [adb_extractor.py:522–647](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/adb_extractor.py#L522-L647) |
| Attachment mapping | The index uses original_path and archive_path. Viewer relies on this mapping when reading messages. [archive_db.py:37–48](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/archive_db.py#L37-L48), [sql_builder.py:1758–1770](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_viewer/queries/sql_builder.py#L1758-L1770) |
| iOS backups | Standard WAB functionality reads Manifest.db and maps relative paths to physical backup files. [backup_reader.py:192–230](https://github.com/auanasgheps/whatsapp-backup-tools/blob/0ad5ff9/wab_archiver/backup_reader.py#L192-L230) |

During research, also examine shared/db.py, shared/hashing.py, shared/schema_validator.py, shared/metadata_writer.py, the preservation module, existing JID resolution and name display mechanisms in wab_viewer, entry points in pyproject.toml, and tests/. If wab_capture is present in the current checkout, include it in the audit. Do not assume that previous custom modifications are present in the baseline version.

## 6. Development Plan

### Stage 0. Research and Technical Plan

Work in read-only mode.

- Verify the current commit, branch, and repository structure.
- Establish existing capabilities for file capture, decryption, application of incremental backups, import, and viewing.
- Research methods for determining the account's own identifier.
- Identify existing contact and group identifiers suitable for stable paths.
- Examine the logic for repeated copying, file collisions, and contact display.
- Examine available interfaces for additional media and avatar updates.
- Present a concise report with facts from the code and references to files and line numbers. Identify assumptions separately.
- Ask the operator no more than five genuinely necessary questions, one per message, starting with the most important.
- Propose a concrete design, the modules affected, and the sequence of changes. For significant unresolved questions, present two or three options, including trade-offs and risks to the data. Recommend an option and justify the choice. If a transition from the previous layout is relevant, propose a separate verification and migration plan for it.
- Wait for an explicit "OK" before implementation.

### Stage 1. Android → Local Sources → Separate Account Archives

WAB-01, WAB-02, WAB-03, WAB-04, and the basic portion of WAB-10.

Create or adapt the standard device extraction functionality. Separate capture from subsequent processing. Integrate account identification and preparation of WAB input. Verify independent imports of two databases from a single snapshot. Ensure normal subsequent runs and clear logging.

Result: The operator can save source data on the Mac, disconnect the phone, and open an independent archive for each selected account.

### Stage 2. Stable Paths and Contacts

WAB-05, WAB-06.

Correct the assignment and use of folders and attachment filenames. Separate current display names from stored paths. Implement correct phone number display. Use the existing SQLite index and verify repeated imports.

Result: Name changes do not alter previously stored paths. Contacts can be updated separately.

### Stage 3. Reports and Additional Mac Sources

WAB-07, WAB-08, WAB-09, and the remaining portion of WAB-10.

Regenerate both CSV reports on each run. Supplement the working archive with confirmed Mac attachments. Integrate current local avatars into Viewer. Verify separate updates of the address book and avatars.

Result: The operator can see which data was successfully processed, which attachments are missing, and which source files remain unreferenced.

### Stage 4. First Release Acceptance

Run tests using synthetic data, including regression tests for standard WAB workflows. Verify installation on a clean Mac. Prepare concise instructions for initial setup and regular updates. Conduct user acceptance testing on the user's own phone after the synthetic tests.

## 7. Acceptance Criteria

| Scenario | Expected result |
| --- | --- |
| Initial Note 9 extraction | The application saves all six available database files in the known user scenario, along with available media. The number of files is not hardcoded. |
| Two databases on one device | A single snapshot contains both databases. After disconnecting USB, the user can decrypt the selected databases and open two separate archives. No pre-existing archives on the Mac are required. |
| Required database unavailable | The operator manually creates a fresh backup for the required account and performs a new extraction. The previous snapshot remains available. |
| Full database and incremental backups | Only incremental backups with a confirmed association with the selected database and account are imported. |
| Incorrect key | The source database remains saved. The correct key can be supplied without another extraction. |
| Unidentified owner | The operator sees a database preview and known account numbers, then enters the owner's number. A new number creates a separate archive. An exact repeat reuses the confirmed mapping. |
| Repeated extraction with no changes | A new timestamped snapshot is created. Zero new media files are transferred. Previously known names, avatars, and attachments remain available. |
| Reimport of the same snapshot | The number of messages and attachment copies does not increase. Existing attachment paths and contents remain unchanged. |
| Interrupted extraction | Previously saved data is unaffected. Incomplete operations are explicitly reported in the log. |
| File collision | The previously saved file remains unchanged. An otherwise successful operation reports the omitted incoming content as `complete-with-conflicts`. A saved import receipt binds each omitted attachment to its reported identity; later updates and offline replay can proceed without manual media recovery. Operational errors still fail, and a legacy incomplete receipt requires a new checked publication. Two distinct source paths with identical filenames are not considered a match based solely on the filename. |
| Contact or group rename | Viewer displays the new name. Existing directories and attachments remain at their previous paths. New attachments are placed in the existing directory. |
| Group message sender name change | An already imported group attachment retains its path and is not duplicated. |
| Name changes and one new attachment | After the second import, the changed names are displayed in Viewer. Only the new attachment has been added to the media. Existing file paths and bytes remain unchanged. |
| Address book update | Each snapshot retains its own retrieved address book. The cumulative device address book adds new contacts and uses new meaningful names; missing, deleted or empty entries do not erase known information. A failed retrieval leaves the cumulative copy unchanged. |
| Unknown phone number and LID | A confirmed phone number is displayed instead of Unknown. An unverified LID is not converted into a phone number. |
| Avatar update | The new confirmed avatar replaces the current one. An empty package does not erase it. Message media is not copied again. An avatar is not assigned to another account without confirmation. |
| Missing attachment | The report identifies the message and its known original path. After a confirmed addition from the Mac, the file opens from that specific message. The stored mapping is reused. The resolved gap disappears from the report on the next run. |
| Unreferenced media | Files remain in the source directory. The report is regenerated on the next run, taking all associated processed accounts into account. Previously imported files are not marked as unreferenced. If a file is subsequently referenced, it is removed from the current report. |
| Source data integrity | On synthetic data, the SHA-256 hashes of stored source databases and media match before and after processing. |
| Archive rebuild | Using synthetic data, perform normal sequential imports of saved packages into a new working directory without the phone. Obtain the expected conversations and available attachments. |
| Viewer switching | Switch between two archives inside one Viewer. Concurrent tabs keep their selected chat data, media, search and account settings. |
| Same-number move to iPhone | Preserve the existing managed account folder and its Android history. Open distinct iPhone captures in Viewer and reproduce them offline from confirmed local sources. Repeated identical input adds no source. |
| iPhone beta | Provide a read-only check of a completed local iPhone backup and a documented application-specific archive and Viewer trial. Disclose synthetic test coverage and the absence of a real iPhone extraction. |
| Fork delivery | Prepare English release notes, a workflow diagram, screenshot locations and independently reviewed GitHub draft PR. Publishing a tag or release requires a separate operator decision. |
| Regressions | The existing Viewer opens the archive, performs searches, and displays attachments. Standard iOS backup support remains intact. |

For performance, record stage durations, file counts, and reported transfer payload bytes on the first and subsequent runs. Accounting for additional bytes from failed retry attempts or USB wire-level traffic is not required. Do not set arbitrary time targets before measurements are available.

## 8. Further Development

The managed archive workflow targets Android on a Mac via USB, with additional local Mac inputs. The fork includes multi-archive Viewer navigation and iPhone beta support for standalone local backups and same-number Android-to-iPhone continuation. Real iPhone extraction has not been verified.

Subsequent stages:

- Snapshots of WhatsApp conversations on the Mac.
- Other migration directions, changed phone numbers and unified cross-platform chat timelines.

Plan implementation of these capabilities separately. Preserve the functionality of existing upstream iOS support.

## 9. Repository Workflow Rules

The project's primary repository is the public fork TerminalTitanium/whatsapp-backup-tools. Acceptance of a PR by upstream is not a prerequisite for the fork to function.

- Before implementation approval: read-only access and planning only. The base branch is master.
- After receiving "OK": implement in a separate branch based on master. Small commits. One logical change per commit. Include tests alongside the code.
- Commit author: Terminal Titanium <31609285+TerminalTitanium@users.noreply.github.com>.
- Do not add Co-Authored-By.
- Do not modify upstream license headers or authorship. Preserve GPL licensing.
- Before the first commit, check .gitignore, working file paths, and the staged diff.
- Real WhatsApp databases, backups, exports, keys, media, avatars, and logs must not be committed to Git. Use only synthetic data from tests/fixtures for tests. Ignore rules must not hide required synthetic fixtures.
- Work with real source data only through authorized local copies, in read-only mode. Do not disclose personal data or keys during research.
- After verifying the changes, push the working branch to the user's own fork. Prepare an upstream PR separately, at the owner's discretion.
- In cases of uncertainty, report which facts have been established and which require verification.

## 10. Initial Developer Prompt

> You are a software engineer working on the TerminalTitanium/whatsapp-backup-tools fork. Follow this document. Use the established WAB v0.80 baseline and the actual state of master as your starting point. The objective is reliable, fast, and simple local archiving of the user's own WhatsApp data.
>
> At this point, perform only Stage 0 from Section 6. Examine the repository in read-only mode. Identify which requirements are already satisfied by upstream and where changes are needed. Pay particular attention to WAB-03 (account identification) and WAB-05 (stable paths). Do not assume a specific WhatsApp schema without verification. Present facts with references to files and line numbers. Distinguish assumptions from facts. Ask the necessary questions one at a time.
>
> Then propose a concrete technical plan based on the existing components, a list of modules to modify, tests, and a sequence of small commits. Ensure that the agreed acceptance criteria are satisfied. Substantiate proposed timelines and performance targets with facts. Follow the rules in Section 9.
>
> Do not change anything in the codebase or repository until I explicitly say "OK". Do not start implementation merely because the plan has been prepared.
