# T07 — Confirmed incremental backups and offline replay

**Status.** `accepted` after independent review on November 30, 2026. [T07 acceptance criteria](../implementation-plan.md#t07--confirmed-incremental-backups-and-offline-replay-wab-0304)

**Baseline.** `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` on `development/whatsapp-rework-2`, with the accepted uncommitted T04, T05 and T06 changes. The table below identifies this uncommitted implementation against those checkpoints. [T04 correction](T04-performance-review.md), [T05 preparation](T05-offline-base-preparation.md), [T06 import](T06-offline-account-import.md)

## Implementation

- Offline import accepts an explicit set of increments from the selected snapshot. Each file is bound to the chosen base and account by operator confirmation. Preparation verifies captured size and SHA-256, authenticates each encrypted file, checks package contents and requires a complete sequence starting at 1. It records requested files, actual merge order and per-file key references. The captured packages remain available for subsequent imports and replay.
- The existing merger runs on disposable copies. It also stages messages deleted inside the selected sequence. The account publisher archives their referenced files through normal inventory lookup and attaches their preservation records under the same recovery checkpoint as the live database and index.
- An existing base accepts a longer sequence with the same applied prefix. An exact repeat reuses the published database and attachment mappings. A different base still needs explicit progression. A published stage with unresolved conflicts must be repaired before advancing.
- `wab-archiver replay` builds a fresh Viewer archive from ordered, successful import receipts, using recorded source identities, key references and media scopes. Supply the receipt IDs explicitly if the old working archive is unavailable. Replay prepares the account on the destination volume and publishes it after every step succeeds. Its report identifies any failed step. [Command reference](../archiver/command-reference.md#rebuild-from-import-receipts)

## Review checkpoint

Reproduce each blob ID with `git hash-object <path>`.

| Path | Git blob |
| --- | --- |
| `wab_archiver/main.py` | `d6877d0811c29690259884e0799b54a93b3cacce` |
| `wab_archiver/offline_database.py` | `728f711a7ed8ad6472e55fc6043a4365eb65aea7` |
| `wab_archiver/offline_selection.py` | `f87cc0b54b76a4e05a6948ce197cc34673699009` |
| `wab_archiver/offline_increments.py` | `a6275a6946325f579aa68fe09a68ff13c0159c51` |
| `wab_archiver/offline_forward.py` | `123c951a84675b1d6ac536d0e847fab537503a7c` |
| `wab_archiver/offline_import.py` | `7602d24546a8696d85a7c4a31e7c82550e84ae4b` |
| `wab_archiver/offline_replay.py` | `baa72874b300128dcc0d32947e4dbe3e8954aa9b` |
| `tests/archiver/test_offline_increments.py` | `9349c9a5ca3bf0b192f15754df1e757c3a31050d` |
| `tests/archiver/test_offline_import.py` | `a893d1efe74955315061df31348b9fd687d1ac3f` |
| `tests/e2e/test_offline_increment_replay.py` | `d433c23aa447e00f2a167136927f77314b1c78d9` |

## Verification

The full suite passed **1,767 tests in 33.02 s** on macOS with Python 3.12.13. Ruff lint and formatting passed for all ten files. The public CLI tests use synthetic encrypted packages with independent keys, apply a deliberately reversed selection in sequence order, reject a gap, wrong key and rewind, and reproduce live messages and a deleted photo in Viewer. Both a first-import deletion and a deletion after the original photo was already published are covered. They rebuild using the existing account state and again from explicit receipt IDs after moving the original account away.

```bash
python -m pytest -q
python -m pytest -q tests/archiver/test_offline_{increments,import}.py \
    tests/e2e/test_offline_increment_replay.py tests/e2e/test_increment_multi_cycle.py tests/merger
```

## Independent review

**Verdict.** `accepted` at the ten blobs above. The reviewer ran 386 focused tests and four separate public CLI probes. These verified per-package keys, account isolation, observed source digests, preserved attachment bytes, Viewer access and rejection of a replay that lost a previously available attachment.

The reviewer reproduced a progression from a published, incomplete media-conflict stage to a successful successor whose history could not be replayed. The corrected importer requires repair of the current stage. The reviewer repeated the conflict through the CLI, corrected the media scope, advanced and successfully rebuilt the resulting history. No T07 findings remain open.

## Compatibility and remaining work

T07 receipts name their predecessor. Older T06 receipts lack that field. When the old account state is unavailable, the operator must supply the complete legacy list in order. Replay stops if an existing T06 history already contains an unresolved intermediate publication. A valid key authenticates package contents. Attribution of an increment to a base and account still requires the operator where the format supplies no reliable ownership identifier.

Verification used synthetic data. Real-device acceptance and release verification remain separate. The next planned product area covers stable archive paths and display names under WAB-05/06.

## Subsequent practical check — 2026-11-30

**Initial practical result.** Read-only inspection of an existing Android capture verified the recorded source digests. Two crypt15 full backups authenticated and passed SQLite and Archiver schema checks. Three crypt15 incremental packages authenticated. Their modified chat references, message identifiers and sequence counters consistently matched the larger of the two databases. The provided text keys were incompatible with the crypt14 files. Account phone numbers were not established.

At this checkpoint the offline validator rejected all three authentic packages on `receipt_user`. Across the packages, eleven entity tables fell outside the merger's supported set, including `receipt_device` and `media_refs`. A subsequent correction added support and verified two independent reconstructions from the captured files. [Compatibility correction and practical results](T07-native-increment-compatibility.md)
