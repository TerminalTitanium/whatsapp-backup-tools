# T05 — Offline full-backup selection and preparation

**Status.** `accepted` after independent review on November 30, 2026. The operator assigned T05 on the same date. [Scope and acceptance criteria](../implementation-plan.md#t05--offline-full-backup-selection-and-preparation-wab-03)

**Baseline.** `690a26b` on `development/whatsapp-rework-2`, plus the reviewed uncommitted Samsung capture corrections. The six-file capture diff SHA-256 at task start was `56f73687fd9fadeeb869871a0567335fc3630b7a9f5ecaff08109b50218faf50`. [Capture review](T04-performance-review.md#independent-re-review)

## Assignment

Prepare one saved full database and an operator-confirmed account from a finalized Android capture. Authenticate encrypted input with its selected local key, check the SQLite database and Android schema, and yield a disposable working copy. Keep exact-base confirmations and validated key references in the snapshot. Begin each preparation with an empty increment selection. T06 owns account archive publication and the public import command. T07 owns incremental application and replay.

## Implementation and verification

Call `list_bases(root, device, snapshot)` to list named msgstore candidates from a finalized complete or incomplete capture. Pass the exact snapshot-relative path to `prepare_base`. An explicitly selected renamed database can also qualify after validation. Both functions are in [offline_selection.py](../../wab_archiver/offline_selection.py).

```python
with prepare_base(root, device, snapshot, base_path, account=folder, key_file=local_key) as item:
    # T06 consumes item.database while this context is open.
    ...
```

The service checks the saved root, original and local paths, size and SHA-256. It validates a private copy, then atomically publishes the exact-base confirmation in `manifest.json` under `base_confirmations`. Each record includes the operator-confirmed account, media roots, empty increment selection and order, and the relative path to its validated key when applicable. A repeat can omit the account and key file. Confirmation publication serializes competing writers to the same snapshot and checks the selection again. The caller owns the key supplied on first use. The snapshot stores its own copy of the original bytes.

The installed wa-crypt-tools 0.1.0 logs an authentication failure and can return plaintext. The offline adapter uses its format parser and key derivation with the library AES-GCM authentication operation. A private decoder process contains dependency diagnostics that can include key material. Both decrypted and plaintext copies must pass SQLite `quick_check` and the shared Android Archiver schema check. Encrypted preparation holds the selected ciphertext and decrypted payload in memory. [Database preparation](../../wab_archiver/offline_database.py)

**Implementation checkpoint.** These Git blob IDs identify the uncommitted T05 files at review. Reproduce each ID with `git hash-object <path>`.

| File | Git blob |
| --- | --- |
| `wab_archiver/offline_database.py` | `692c59b9b519456715886964f6045e82b9dd6e7b` |
| `wab_archiver/offline_selection.py` | `5fc82da7c9d2a9c775472af7f6d52208d8274170` |
| `tests/archiver/test_offline_database.py` | `88c1067df56a67728fba3e7d89c878e7d10a4ecf` |
| `tests/archiver/test_offline_selection.py` | `afa464cb43e2bc4857373a4bf51759f48a0a2030` |
| `tests/e2e/test_offline_base_preparation.py` | `8aac44d8f7d4a0f8c99893aa2c7388c0140efc99` |

**Verification.** On macOS with Python 3.12.13 and wa-crypt-tools 0.1.0, the following focused suites passed all 124 tests. Ruff lint and format checks passed for the five files. The end-to-end regression captures two synthetic crypt15 databases with the same filename, confirms distinct accounts with different keys, rejects the other account's key, and reopens the first database from the saved confirmation. It checks the capture evidence and source bytes after both preparations. Component tests cover native crypt14/15 and text keys, corrupt authentication tags, invalid schemas and SQLite pages, same-size source changes, a saved database in an incomplete capture, conflicting attributions, concurrent updates and a failed manifest publication.

```sh
python -m pytest -q tests/archiver/test_offline_database.py tests/archiver/test_offline_selection.py tests/e2e/test_offline_base_preparation.py tests/archiver/test_decryption.py tests/common/test_schema_validator.py tests/archiver/test_capture.py
```

Only synthetic inputs were used. The Mac verification exercised POSIX locking. T06 must verify ownership and progression before updating any existing account archive. T07 handles confirmed increments.

## Independent review

**Verdict.** `accepted` at the five blob IDs above, with all T05 findings closed. The reviewer independently matched the checkpoint, ran the six suites (124 passed in 2.83 s), and confirmed Ruff lint, Ruff format and `git diff --check`. A separate synthetic capture with one plaintext base and one native-key crypt15 base retained distinguishable account contents, reusable confirmations and unchanged source files. The adjacent increment was ignored. A Windows import issue found during review was corrected before the final checkpoint. Native Windows execution remains unverified.
