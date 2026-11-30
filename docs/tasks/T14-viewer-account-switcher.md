# T14 — Viewer account switcher

**Status:** accepted for the single-Viewer archive-switching implementation and real A/B check. No commit, merge, push, migration of actual private archives or publication performed.

## Scope and implementation

- One server started using `wab-viewer --collection /path/to/wab` discovers immediate non-symlink account folders with an archive index DB, in sorted order. Explicit fixed roots: `wab-viewer /archive/A --archive /archive/B`; repeat `--archive` for more. Existing single-root command and URL remain unchanged.
- UI header shows the managed archive owner (or archive folder name), with account dropdown links and active selection. Each archive has a stable canonical-path-derived opaque URL, independent of configuration order. Links perform full navigation, so account-scoped JavaScript state, background requests, tabs, refreshes, and browser history do not depend on a mutable server-wide active account.
- Each configured mount lazily initializes at most once and uses its own existing Viewer application/context, SQLite files, managed connection leases, indexes, thumbnails, preferences, avatars and media. Voice playback session preference is also scoped to the archive in collection mode.
- Collection selection takes only fixed mount identifiers, not a request filesystem path. The path includes the configured `--base-path`. Unknown mounts are not found; unavailable/missing roots have a recovery page with links to other configured roots; an empty collection presents a meaningful empty state.
- Collection mode requires independently contained DB paths; shared physical mutable database files, outside-root preserved/iOS sidecar DBs, and nested archive roots are rejected. Existing per-root supported external Contacts/Groups media remains supported when owned by only one archive; overlapping media roots and paths resolving to a different archive are denied in collection mode (including filesystem thumbnail fallback). Existing single-root lookup behavior remains unchanged.
- Configuration is fixed until restart. Normal first-open initialization can update the selected archive's existing Viewer cache/index files, as in single-root mode; merely discovering/listing an archive does not open its databases. Stop the server before archive updates; no runtime rescan on account switch. Do not mix multiple configured roots which share physical databases or external media directories.

## Verification

Run from isolated source tree overlaid from the accepted pre-production checkpoint, using Python 3.12.13:

```shell
python -m pytest -q tests/viewer/test_archive_collection.py
python -m pytest -q tests/viewer tests/preservation/test_viewer_preserved_integration.py
python -m pytest -q -m ui tests/viewer/test_archive_collection.py
```

- 10 targeted tests passed (1 UI test deselected by default), including managed accounts with matching native IDs, index/search separation, account-specific preferences and avatar/media bytes, missing/unconfigured/nested/shared roots, concurrent initialization, account mount stability and reverse proxy prefix, retained thumbnail fallback, mixed Android/iOS collection, and legacy single-root media behavior.
- 694 Viewer/preservation integration tests passed (1 UI test deselected), in 15.13 seconds.
- Actual Chrome/CDP browser smoke using normal CLI `python -m wab_viewer --collection ... --base-path /nested` with two standalone synthetic managed account structures: 1 passed (10 deselected), in 5.14 seconds. Verified picker account A → B → A, account-labelled and distinct rendered chat content, refresh, simultaneous second tab and history back/forward. No private databases, media, screenshots or account paths were used.
- Ruff lint and format checks passed for all changed/new Python files. No new dependencies.
- No Windows physical browser or real-account A/B acceptance performed. The independent review below supplements the implementation checks.

## Exact source baseline and handoff

Git baseline: `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` (accepted dirty source snapshot retained in `.local-checkpoints/2026-11-30-pre-production/`; source tree SHA-256: `a07ad42af3a27c4870c88ff82907abef16997e7e0afbcd386964a2631a3145a2`). Implemented in a separate local checkout from that checkpoint. The following file fingerprints identify the changes for independent review and promotion. “New” means absent from the checkpoint.

| Path | Baseline SHA-256 | Implementation SHA-256 |
| --- | --- | --- |
| `wab_viewer/archive_collection.py` | `New` | `e7b7ed913fabb52fd9d6a50240397e983e81f6cb39e429b74d2d778960130f0a` |
| `wab_viewer/main.py` | `4cc2258a7ebaf8e6c50536b10d6b7515094a28b6b511b368b76cbd2467488e82` | `e252e03a34fa53e82fd9d276ff1773921676c26394412de58a3a93e68995fcc5` |
| `wab_viewer/context.py` | `ccc211f06ff5f3ecd15795490ceaff45c21d1820e0265456c1c26bf7425be79f` | `fe5d58069d1435491b18dcf8f499bce3d3a6ab2e50f502da5b454e29f2fb879b` |
| `wab_viewer/routes/chats.py` | `96bdf9c3e2b547d665fa12b9cfb5d7201ccaf7d020fbde0bcbead8d4bb8b6f3a` | `64b0d8c07d1fb96136010e4dd4ea5882507546223b20f5dbaff92a408ec6c5c2` |
| `wab_viewer/routes/media.py` | `8822ce37553b673beed5e23d00b8b0f73fcc986d2671d095d5b1c796b4d0645f` | `76b874ccee3b62a1730b23ea4aa688185619d450286ddff82f84e6ef13940486` |
| `wab_viewer/chat_viewer/template.py` | `6d39c14e23205f22fd1978c63b5ca2320168f80ce5754e37a2e08efcc2cf1818` | `7345b74642bd2ee90725cca516c8c4c1ede93533330d82869fcab072577e8c0a` |
| `wab_viewer/chat_viewer/css/01_layout_shell.css` | `cb5fe95855cf89d4d089b036977133636149dcd011d4f595999b7443b9e05d9f` | `53be08cb881339346f89426f4fd1f8330f32bdee2173fd4ae8e400375b6ce33f` |
| `wab_viewer/chat_viewer/js/10_player_voice_notes.js` | `5e32408f580982d6867165b17fa53981e198721ecd9570a87b36120c0177ecf1` | `8ca29f04d63bf90c890dbbc4d13d204357af8e77f6e5c69d0fbd4525a78d0c22` |
| `tests/viewer/test_archive_collection.py` | `New` | `00440c7838b47bf1cf681080176ecf45019d24ec3cee3477a98e172318318a2c` |


## Independent review

The independent reviewer accepted T14 at combined runtime/test/packaging checksum-list SHA-256 `d5aa954e05350e59d5671fec0f44721d65f32554db5e9e0c723b12ad767950f9`. The focused reviewer run passed 80 tests and deselected one optional headed case. On isolated copies of the real archives, one CLI Viewer switched A → B → A, served distinct native chat and search results, and returned a correctly decoded JPEG with verified bytes from each archive. The T14 implementer separately verified refresh, browser history and concurrent tabs using Chrome. No blocking source findings remained.
