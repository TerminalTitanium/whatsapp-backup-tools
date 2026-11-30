# Previous Implementation Audit

**Status:** ready-for-review — focused research completed on 2026-11-29.

**Assignment:** [Research prompt](previous-implementation-audit-prompt.md).

**Revisions:** upstream WAB v0.80 (`U` = `0ad5ff994382b28656e47946b8c29506972dfcff`); previous implementation (`P` = `4a30070620faf8b1a38e53163eafc89fb8e92cb5`, `origin/feature/preserve-device-databases`). Current branch `development/whatsapp-rework-2` is at `db9062e0a39fc27a66ff9a42d72c64d47fde787d`. References below use `U` and `P` to identify the file's revision.

## Verdict

The old implementation has credible sources of extra latency, particularly during **import of a new snapshot**: repeated full-file verification, a second encrypted database copy, and staging and bookkeeping that grow with the existing archive. The operator's experience is consistent with these costs; their actual duration is unmeasured. Preserving additional database files and media roots is legitimate extra capture work; upstream already pulls all media in the selected root unless filtered.

| Workflow | Upstream | Previous implementation |
| --- | --- | --- |
| Capture | Archiver retrieves active backup, increments and contacts; optionally pulls media into persistent staging. Database inputs from USB are temporary. | `wab-capture` saves an independent device snapshot and shared media. |
| Update | Same Archiver command updates the existing output using local or USB inputs. | `wab-prepare` creates a second, account-specific snapshot; `wab-import` stages the archive and invokes Archiver. |
| View | `wab-viewer` opens an archive. | Same Viewer entry point; added name/avatar presentation and version-qualified attachment lookup. |

Evidence: `U:wab_archiver/main.py:2828–2893`, `U:wab_archiver/adb_extractor.py:298–339,522–605`, `U:docs/viewer/index.md:17–25`; `P:docs/android-archive-quickstart.md:21–42,75–94`.

## Prioritized findings

### 1. High — Import defeats much of the fast media-capture benefit

Every new full import calls `media_view`, which SHA-256-checks **every** media object listed in the account snapshot, including unreferenced files (`P:wab_capture/importer.py:33–54,220–247`). The Archiver then calls `bind_snapshot`, which reads referenced candidates again (SHA-256 cached only within the call), enumerates attachments twice and rebuilds their bindings (`P:wab_archiver/main.py:3086–3115`, `P:wab_capture/versions.py:43–107,133–179`). Upstream already hashes source and destination variants when deciding whether to skip a copy (`U:wab_archiver/main.py:171–185,719–753`); this cost is not new.

**Likely impact:** repeated reads proportional to captured media volume, even when little changes. The exact already-imported snapshot shortcut avoids full import (`P:wab_capture/importer.py:188–195`), but a newly dated snapshot normally does not. **Recommendation:** use ordinary Archiver resolution and copy/index behavior. Consolidate integrity checks around new or changed files, retain explicit full verification, and do not rewrite attachment paths merely to support automatic media-version storage.

### 2. High — Capture makes redundant inventory and history passes

The old default mode already skips transfer and hashing when remote size/stat and saved local size/stat match (`P:wab_capture/source.py:148–167`). It does **not** hash all remote media by default. Nevertheless, each capture discovers directories twice, inventories and hashes all database files twice on the device, and enumerates media twice (`P:wab_capture/raw.py:156–222`, `P:wab_capture/adb.py:33–43,207–222,261–262`). Database pulls verify SHA-256 locally, then `_copy_databases` verifies it again (`P:wab_capture/adb.py:303–322`, `P:wab_capture/raw.py:36–66`). Media synchronization walks the local media directory per root; `_annotate_paths` reads every historical raw and account manifest (`P:wab_capture/source.py:95–112,131–136`, `P:wab_capture/raw.py:69–97`). Missing/stale metadata can trigger an individual remote checksum subprocess for an existing path (`P:wab_capture/source.py:168–202`). Explicit full verification hashes remote media twice.

**Likely impact:** extra phone I/O and local work scaling with file counts and history. Per-file transfer subprocesses also exist upstream (`U:wab_archiver/adb_extractor.py:663–668`). **Recommendation:** keep metadata-based reuse, staged/verified publication and meaningful detection of interrupted transfers and changes. Consolidate duplicate checks and avoid routine scans of historical manifests. Follow WAB-02: log conflicts and mark capture incomplete instead of automatically storing version objects while reporting `RAW COMPLETE` (`P:wab_capture/source.py:188–205`, `P:wab_capture/raw.py:240–257`).

### 3. Medium-high — Preparation duplicates source databases and validation

For each selected account, preparation copies encrypted files from the device snapshot, checks hashes and authenticates them before saving normalized copies in another snapshot directory. Increments undergo additional archive validation. Import verifies those files again, then runs WAB's normal database processing (`P:wab_capture/prepare.py:166–179,287–319,353–400`, `P:wab_capture/importer.py:56–65,209–246`, `P:wab_archiver/main.py:2594–2614`). Repeating preparation does this work before checking whether the destination already exists.

**Likely impact:** extra reads, processing and persistent storage. **Recommendation:** one immutable device snapshot, with confirmed database/account assignments in its metadata. Reuse upstream processing with necessary validation and disposable working files; avoid a second persistent copy and independent preparation pipeline. Keep explicit confirmation of uncertain ownership and increment association; authentication alone does not identify the owner.

### 4. Medium-high — Managed import scales with the entire working archive

Each full update walks and stages the prior archive. Managed payloads are hard-linked; other files, including databases and indices, are copied. Initial legacy adoption copies the archive. Publication exchanges directories and temporary-directory cleanup removes the old tree (`P:wab_capture/importer.py:220–257`, `P:wab_capture/publish.py:11–54`). A separate ledger inserts every current native message and attachment binding for each snapshot (`P:wab_capture/importer.py:81–122`). Contact history also accumulates observations and recomputes latest names (`P:shared/contact_history.py:85–118`).

**Likely impact:** filesystem operations, database space and metadata work growing with archive size. This is **not** a full byte-for-byte media copy on every managed run. Atomic publication is a legitimate recovery safeguard. **Recommendation:** start from WAB's existing update and preservation mechanisms, retaining necessary failure recovery and a minimal record of confirmed imports rather than whole-directory staging and a per-snapshot message ledger by default.

### 5. Medium — More operator actions and less focused progress

Capture, preparation, import and viewing are separate commands. Listing is optional, a new unassigned database requires an account label, and increment selection is explicit. Known labels can reuse saved setup. Optional compatibility mode requests confirmation and repeats capture for another account (`P:docs/android-archive-quickstart.md:25–75,77–94`, `P:wab_capture/prepare.py:108–163,239–271`, `P:wab_capture/cli.py:24–54`). Capture prints a heartbeat every 15 seconds, media status every four seconds, and stage/candidate messages, flushed to console and log (`P:wab_capture/raw.py:133–153,240–265`, `P:wab_capture/source.py:138–147`, `P:wab_capture/cli.py:91–103`). This can clutter the terminal, but does not establish substantial runtime overhead. Upstream already has rate-limited in-place progress and milestone logging (`U:wab_archiver/progress.py:194–264`), and per-missing-file warnings (`U:wab_archiver/main.py:997–1033`).

**Recommendation:** one routine update entry point; standalone capture and offline import remain possible. Ask only for unconfirmed decisions and process multiple available accounts from the same capture. Use upstream progress conventions, with details in the log and concise stage counts, conflicts and completion summary.

## Recommendations for the new implementation

- **Keep from upstream:** Archiver database/increment processing, preservation, media resolution, copy/skip and missing-media reporting; existing index, Viewer, configuration, metadata update mode and iOS support. Preserve existing command behavior.
- **Reconsider small ideas:** independent device capture, metadata-based reuse, verified publication, explicit account assignment, metadata-only updates; stable paths using stored folders **and** first attachment filenames (`U:wab_archiver/archive_db.py:27–48`, `P:wab_archiver/archive_db.py:279–291,326–376`, `P:wab_archiver/main.py:947–961`); meaningful names, distinguishing actual phone numbers from internal IDs and local avatar display (`P:wab_viewer/routes/chats.py:42–75`). Verify identity assumptions separately.
- **Leave behind:** second account snapshots, automatic content-addressed media versions, version-specific path rewriting, mandatory full media verification, whole-archive staging and per-snapshot message ledger as routine prerequisites. Keep Mac input processing independent of device capture. Do not add a parallel identity/history subsystem without demonstrated necessity.

## Verification and remaining uncertainties

Read the development plan (WAB-01–10), compared local Git revisions and traced capture, preparation, full/repeat import and viewing, including CLI documentation. The comparison commit was available locally; bundle extraction and older revisions were unnecessary. No tests or benchmark were needed to establish these repeated operations. No device, private backup contents or keys were accessed; no application files or Git history were changed. No commit was created.

The later phone experiment should establish which distinct database/media directories and account backups are visible, whether apparent roots are aliases, how stable size/stat observations are across unchanged and changed captures, and whether the inventory changes during a normal session. Measure first and repeat capture and import separately (elapsed time, files and bytes transferred/checked). Establish what account and increment associations can genuinely be confirmed. Actual bottleneck ranking and safe fast-skip assumptions remain provisional until then.
