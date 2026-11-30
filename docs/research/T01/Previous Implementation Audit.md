# Previous Implementation Audit

**Status:** ready-for-review — consolidated research, 2026-11-29.

**Sources:** [research assignment](previous-implementation-audit-prompt.md), [Codex audit](previous-implementation-audit-codex.md), [Claude audit](previous-implementation-audit-claude.md), and the development plan (WAB-01–10). Findings below were checked against the relevant Git objects.

**Revisions examined:**

- `U` — upstream WAB v0.80, `0ad5ff994382b28656e47946b8c29506972dfcff`.
- `P` — primary previous implementation, `4a30070620faf8b1a38e53163eafc89fb8e92cb5` (`origin/feature/preserve-device-databases`).
- `M` — earlier implementation, `abcf03c758ba391da67d364e3e1b5e5829b679a8` (the supplied bundle's `master` and `HEAD`), examined to explain the change in media capture.
- Current baseline — `development/whatsapp-rework-2`, `db9062e0a39fc27a66ff9a42d72c64d47fde787d`; only `AGENTS.md` differs from `U` in the committed tree.

## Verdict

The previous implementation introduced credible sources of latency: repeated content verification, duplicated database preparation, and filesystem and metadata work that grows with the archive's size and history. The earlier revision `M` hashes media during every capture; the primary revision `P` already has a metadata-based fast path, but full imports still perform extensive redundant checks. The operator's experience is consistent with these costs, not proof of their relative duration. The revision actually used by the operator is unknown. Terminal output is principally a usability issue; significant runtime overhead was not established.

| Workflow | Upstream (`U`) | Previous implementation (`P`) |
| --- | --- | --- |
| Capture | `wab-archiver archive` pulls an active base, increments and available contacts into a temporary directory; optional media pull uses persistent staging. | `wab-capture` preserves all discovered database files, available contacts and shared device media independently of account selection. |
| Update | The same command processes local or USB inputs and updates the archive in place. | `wab-prepare` creates a separate account snapshot; `wab-import` stages and publishes a working archive. |
| View | `wab-viewer` opens a selected archive. | Same Viewer entry point, with added identity/avatar presentation and version-qualified attachment lookup. |

Evidence: `U:wab_archiver/main.py:2828–2893`, `U:wab_archiver/adb_extractor.py:234–339,522–605`, `U:docs/viewer/index.md:17–25`; `P:docs/android-archive-quickstart.md:21–94`.

## Prioritized findings

### 1. High — Full imports re-read media unnecessarily

**Evidence:** Every new full import verifies the size and SHA-256 of every media entry in the account snapshot's selected root, including unreferenced files (`P:wab_capture/importer.py:33–54,220–247`; `P:wab_capture/prepare.py:199–206,362–375`). Then `bind_snapshot` hashes referenced candidates again, scans attachments twice, rebuilds bindings and rewrites paths. Its hash cache lasts only for that invocation (`P:wab_capture/versions.py:43–107,133–179`). Upstream already hashes source files and existing destination variants for copy/skip decisions (`U:wab_archiver/main.py:171–185,719–753`).

**Likely impact:** extra reads proportional to the captured media volume, repeated for accounts sharing a root. Re-import of the exact same snapshot has a shortcut, but a newly captured snapshot normally does not (`P:wab_capture/importer.py:188–195`).

**Recommendation:** retain upstream attachment resolution and copy/index logic. Verify new, changed or suspect source files where necessary; reserve full content verification for an explicit mode. Do not introduce automatic media versions and rewritten attachment paths into routine imports (WAB-02, WAB-04).

### 2. High — Capture and media bookkeeping repeat work as collections grow

**Evidence:** `M` hashes every listed phone media file and re-hashes matching existing local paths; its account loop repeats capture (`M:wab_capture/adb.py:29–36,128–136`; `M:wab_capture/source.py:130–155,284–287`; `M:wab_capture/cli.py:38–67`). In contrast, `P` can skip unchanged files without transfer or hashing when sizes and recorded remote mtime/ctime/inode and local mtime/ctime match. Missing or changed metadata can trigger an individual remote checksum subprocess and local hashing for an existing file (`P:wab_capture/source.py:148–202,212–216`; `P:wab_capture/adb.py:217–259`). It still discovers directories and lists media twice to check consistency, walks the local media store per root, stores full media listings in raw and account manifests, and scans historical manifests to track path reuse and retained media (`P:wab_capture/raw.py:69–97,156–240`; `P:wab_capture/source.py:95–112,224–258`; `P:wab_capture/prepare.py:215–219,362–382`). Explicit full verification hashes remote media twice.

**Likely impact:** extra phone and local I/O, subprocesses and history-dependent metadata processing. New media transfers themselves are not a regression: upstream also invokes a pull per file.

**Recommendation:** extend the upstream delta mechanism at device scope. Its existing pull state is archive-specific and skips completed paths without checking size or local presence (`U:wab_archiver/main.py:2861–2870`; `U:wab_archiver/adb_extractor.py:472–497,591–668`). Strengthen reuse using verified path, size and reliable metadata; do not treat filename alone as identity. Keep necessary transfer and capture-consistency checks, but consolidate redundant passes and avoid routine history scans. Use a compact current media inventory and small snapshot manifests. Under WAB-02, preserve existing bytes, log conflicting paths and mark capture incomplete instead of saving automatic versions and reporting `RAW COMPLETE` (`P:wab_capture/source.py:188–205`; `P:wab_capture/raw.py:240–257`).

### 3. Medium-high — Database preparation duplicates source files and validation

**Evidence:** Capture hashes database files on the device before and after transfer and verifies them locally twice (`P:wab_capture/raw.py:36–66,170–171,210–213`; `P:wab_capture/adb.py:207–212,261–262,303–322`). Preparation copies selected encrypted files into a second persistent snapshot, checks their digests and authenticates them; increments receive additional ZIP validation. The checks occur before the existing-snapshot shortcut. Import verifies the selected files again before normal WAB database processing (`P:wab_capture/prepare.py:166–179,287–319,353–400`; `P:wab_capture/importer.py:56–65,209–246`; `P:wab_archiver/main.py:2594–2614`).

**Likely impact:** extra reads, processing and persistent storage. Saving all distinct original database paths is legitimate additional capture work under WAB-01, not itself waste. Note that `P` captures crypt14 databases but its preparation step supports only crypt15 (`P:docs/android-archive-quickstart.md:44–46`).

**Recommendation:** keep one immutable device snapshot with native filenames, sizes and SHA-256 values, and attach confirmed account/backup/increment assignments and local key references to its metadata. Reuse upstream validation, decryption and increment processing with disposable working files. Preserve explicit checks of integrity and uncertain ownership: successful authentication does not establish account identity (WAB-03).

### 4. Medium-high — Managed updates stage the entire existing archive

**Evidence:** Each full import with a previously managed archive walks the complete tree, hard-links managed media payloads, copies mutable files (including databases and indices), exchanges directories and removes the old tree. Legacy adoption copies the archive once. It also records all current native message keys and attachment bindings for each new snapshot; contact history accumulates observations and recomputes the latest names (`P:wab_capture/publish.py:11–54`; `P:wab_capture/importer.py:81–122,220–257`; `P:shared/contact_history.py:85–118`).

**Likely impact:** filesystem and ledger work grows with the archive and import history even when little has changed. This is not a byte-for-byte copy of all media on every managed update. Atomic publication serves a genuine recovery purpose.

**Recommendation:** start from upstream's in-place update, copy/index and preservation behavior. Keep necessary failure recovery and confirmed-import provenance without requiring whole-archive staging or a per-snapshot message ledger. Ensure source files remain independent of mutable working files (WAB-04).

### 5. Medium — More operator actions and noisy progress

**Evidence:** One device capture can cover multiple accounts, but preparation and import are separate per-account steps; listing is optional. A newly unassigned database requires an account decision and increments need selection. Existing labels and keys can be reused. Optional compatibility mode prompts for account switching and repeats capture (`P:docs/android-archive-quickstart.md:25–94`; `P:wab_capture/prepare.py:108–163,239–271`; `P:wab_capture/cli.py:24–54`). Capture emits new progress lines at roughly four-second intervals and a heartbeat every 15 seconds to console and log, rather than upstream's rate-limited in-place display (`P:wab_capture/source.py:138–147`; `P:wab_capture/raw.py:133–153`; `P:wab_capture/cli.py:91–103`; `U:wab_archiver/progress.py:194–264`).

**Recommendation:** aim for one routine update entry point while preserving separate capture and offline import. Process available accounts from the same device snapshot; reuse confirmed assignments and request a decision only when necessary. Reuse upstream progress, with detailed logs and concise stage counts, conflicts and final results (WAB-03, WAB-10).

## Keep, reconsider, leave behind

- **Keep from upstream:** existing `archive`, `restore` and `update-metadata` behavior, configuration, ADB diagnostics and partial-transfer recovery, database/increment processing, message preservation, media resolution, copy/skip index, reports, Viewer and iOS support. Preserve source bytes; do not enable metadata writing to media by default.
- **Reconsider selectively:** independent device snapshots, metadata-based reuse, verified file publication, explicit account assignments and a contact-only update. For WAB-05, investigate both stable chat folder mappings and first attachment filenames, not folder renaming alone (`P:wab_archiver/archive_db.py:279–293,326–374`; `P:wab_archiver/main.py:947–961`). For WAB-06/07, consider meaningful names, distinguishing phone numbers from internal IDs, and confirmed local avatars (`P:wab_viewer/routes/chats.py:41–75,166–209`). These are candidates for simplification, not a validated design.
- **Leave behind:** mandatory preparation copies, automatic content-addressed versions, version-qualified path rewriting, full-media checks on import, routine whole-archive staging, per-snapshot message ledgers, repeated full history scans, and opaque account folder IDs where confirmed native identifiers or operator-chosen names suffice. Keep Mac avatar and supplemental media processing independent of Android capture.

## Verification and remaining uncertainties

Compared the local Git revisions and relevant call paths, confirmed bundle heads without importing the bundle, and checked the development plan. No source code, tests, dependencies, branches or history were changed; no commit was created. No connected device, real backup contents or keys were accessed. Claude's synthetic hash and manifest timings were not reproduced and do not establish actual disk, USB or end-to-end performance. No new benchmark or full test suite was run; the findings are code-supported potential costs, not measured bottlenecks.

The later phone experiment should determine which distinct database/media roots and accounts are visible (including storage aliases), whether inventories change during capture, and which metadata observations reliably identify unchanged files across runs. Measure first and repeat capture and import separately against upstream, recording elapsed time, file counts and bytes transferred or checked. Establish which account and increment associations can actually be confirmed. Until then, both the bottleneck ranking and safe fast-skip conditions remain provisional.
