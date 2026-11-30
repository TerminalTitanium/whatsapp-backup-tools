"""Capture one device and update explicitly selected account archives."""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from . import capture, offline_account, offline_import, offline_selection


def add_parser(subs):
    parser = subs.add_parser("update", help="Capture a connected Android and update its archives.")
    parser.add_argument("--root", required=True, help="Existing collection folder.")
    parser.add_argument("--device", required=True, help="Device label used by capture.")
    parser.add_argument(
        "--base", action="append", help="Saved full-backup path. Repeat for multiple accounts."
    )
    parser.add_argument(
        "--account",
        nargs=2,
        action="append",
        metavar=("BASE", "PHONE"),
        help="Attribute a selected base to its owner's international phone number.",
    )
    parser.add_argument(
        "--key-file",
        nargs=2,
        action="append",
        metavar=("BASE", "FILE"),
        help="Read a selected encrypted base's key from this file.",
    )
    parser.add_argument(
        "--media-root",
        nargs=2,
        action="append",
        metavar=("BASE", "ROOT"),
        help="Select an inventory root for this base. Repeat for multiple roots.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--increment",
        nargs=2,
        action="append",
        metavar=("BASE", "INCREMENT"),
        help="Apply this saved increment with its selected base.",
    )
    group.add_argument(
        "--no-increments", action="store_true", help="Select base-only for all selected bases."
    )
    parser.add_argument(
        "--increment-key",
        nargs=2,
        action="append",
        metavar=("INCREMENT", "FILE"),
        help="Supply a separate key for a selected increment.",
    )
    parser.add_argument(
        "--confirm-next",
        action="store_true",
        help="Confirm new selections follow the current archives.",
    )
    parser.add_argument(
        "--verify-media", action="store_true", help="Perform full capture media verification."
    )
    parser.add_argument("--debug", action="store_true")


def _choose(paths, prompt, option, *, allow_empty=False):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError(f"Supply {option} for unattended selection.")
    for number, path in enumerate(paths, 1):
        print(f"  {number}. {offline_account._one_line(path, 500)}", file=sys.stderr)
    answer = offline_account._read_line(prompt)
    if allow_empty and answer.lower().strip() == "none":
        return []
    choices = answer.replace(",", " ").split()
    if not choices or any(
        not choice.isascii() or not choice.isdecimal() or not 1 <= int(choice) <= len(paths)
        for choice in choices
    ):
        raise ValueError("Enter numbers from the displayed list.")
    return [paths[int(choice) - 1] for choice in choices]


def _unique(pairs, name):
    result = dict(pairs or ())
    if len(result) != len(pairs or ()):
        raise ValueError(f"Repeated {name} for one path.")
    return result


def _previous(root, device, base):
    """Reuse only an exact active base on this device with a unique recorded owner."""
    archives = offline_selection._safe_child(root, "wab")
    if not archives.is_dir():
        return None
    matches = []
    for target in archives.iterdir():
        if target.name.startswith(".") or target.is_symlink() or not target.is_dir():
            continue
        path = offline_selection._safe_child(target, offline_import._STATE)
        if not path.is_file():
            continue
        state = offline_import._read(path)
        if (
            state.get("device") != device
            or state.get("account") != target.name
            or state.get("pending")
            or not state.get("history")
        ):
            continue
        last = state["history"][-1]
        old = last["base"]
        if (old["sha256"], old["local_path"]) == (base.sha256, base.local_path):
            matches.append((target.name, last))
    if len(matches) == 1:
        return matches[0]
    return None


def _options(
    root, args, manifest, base, accounts, keys, explicit_increments, increment_keys, media_roots
):
    from .offline_replay import _saved_key

    path = base.local_path
    owner = accounts.get(path)
    key = keys.get(path)
    previous = _previous(root, args.device, base)
    if previous and owner not in (None, previous[0]):
        raise ValueError(
            "The selected account differs from the confirmed owner of this exact backup."
        )
    same = previous is not None
    choices = explicit_increments.get(path)
    roots = media_roots.get(path)
    candidates = {
        p: item
        for p, item in offline_selection._bases(manifest, increments=True).items()
        if item.root == base.root
    }
    remembered_keys = {}
    if same:
        owner, last = previous
        prior = offline_selection._snapshot_dir(root, args.device, last["base"]["snapshot"])
        if key is None:
            key = _saved_key(prior, last["key_ref"])
        if roots is None:
            roots = last["media_roots"]
        known = {item["local_path"]: item for item in last["selected_increments"]}
        if choices is None and {p: item.sha256 for p, item in candidates.items()} == {
            p: item["sha256"] for p, item in known.items()
        }:
            choices = last["applied_order"]
        for p, item in known.items():
            if p in candidates and candidates[p].sha256 == item["sha256"] and item.get("key_ref"):
                remembered_keys[p] = _saved_key(prior, item["key_ref"])
    if base.relative_path.lower().endswith((".crypt14", ".crypt15")) and key is None:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise ValueError("Supply --key-file BASE FILE for this encrypted backup.")
        key = Path(offline_account._read_line("Local key file path:")).expanduser()
    if args.no_increments:
        choices = []
    elif candidates and choices is None:
        choices = _choose(
            list(candidates),
            "Select increments by number, or enter none:",
            "--increment BASE INCREMENT or --no-increments",
            allow_empty=True,
        )
    return dict(
        account=owner,
        key_file=key,
        increments=choices,
        media_roots=roots,
        increment_keys={
            p: increment_keys.get(p, remembered_keys.get(p))
            for p in choices or ()
            if p in remembered_keys or p in increment_keys
        },
        confirm_next=args.confirm_next,
        expected_previous=last["receipt"] if same else None,
        debug=args.debug,
    )


def run_update(args, version):
    started = time.monotonic()
    root = Path(args.root).expanduser().resolve()
    snapshots = []
    summary = {"status": "incomplete", "device": args.device, "accounts": []}
    summary_path = None
    try:
        code = capture.run_capture(
            str(root),
            args.device,
            args.debug,
            version,
            args.verify_media,
            on_snapshot=snapshots.append,
        )
        if not snapshots:
            raise ValueError(
                "Capture did not allocate a snapshot. See the capture diagnostics above."
            )
        manifest_path = Path(snapshots[0])
        manifest = offline_import._read(manifest_path)
        snapshot = manifest["snapshot"]
        log_dir = manifest_path.parents[2] / "logs" / snapshot
        summary_path = log_dir / "update-summary.json"
        summary["capture"] = {
            "snapshot": snapshot,
            "manifest": str(manifest_path),
            "log": str(log_dir / "run.log"),
            "status": manifest["status"],
            "databases": [
                {"path": row["original_path"], "saved": row["status"] == "saved"}
                for row in manifest["databases"]
            ],
            "database_counts": manifest["summary"],
            "media_counts": manifest["media"]["counts"],
            "media_bytes_transferred": manifest["media"]["bytes_transferred"],
            "elapsed_seconds": manifest["elapsed_seconds"],
            "problems": manifest["incomplete_reasons"],
        }
        if code:
            raise ValueError("Capture was incomplete. No account import was started.")
        candidates = offline_selection._bases(manifest)
        selected = args.base
        if not selected:
            if not candidates:
                raise ValueError("Capture contains no saved full backups.")
            selected = (
                list(candidates)
                if len(candidates) == 1
                else _choose(list(candidates), "Select full backups by number:", "--base PATH")
            )
        if len(selected) != len(set(selected)):
            raise ValueError("A full backup was selected more than once.")
        for path in selected:
            if path not in candidates:
                candidates.update(offline_selection._bases(manifest, path))
            if path not in candidates:
                raise ValueError(f"Unknown saved base: {path}")
        accounts = _unique(args.account, "--account")
        keys = _unique(args.key_file, "--key-file")
        increments = defaultdict(list)
        for path, inc in args.increment or ():
            increments[path].append(inc)
        roots = defaultdict(list)
        for path, media in args.media_root or ():
            roots[path].append(media)
        if (accounts.keys() | keys.keys() | roots.keys() | increments.keys()) - set(selected):
            raise ValueError("An option names a base outside the selected set.")
        increment_keys = _unique(args.increment_key, "--increment-key")
        if increment_keys.keys() - {p for paths in increments.values() for p in paths}:
            raise ValueError(
                "--increment-key requires the corresponding --increment BASE INCREMENT."
            )
        for path in selected:
            result = {"base": path, "account": accounts.get(path), "status": "incomplete"}
            summary["accounts"].append(result)
            receipts = []
            try:
                options = _options(
                    root,
                    args,
                    manifest,
                    candidates[path],
                    accounts,
                    keys,
                    increments,
                    increment_keys,
                    roots,
                )
                code = offline_import.run_import(
                    root, args.device, snapshot, path, on_receipt=receipts.append, **options
                )
                if not receipts:
                    raise ValueError("Import did not allocate a receipt.")
                receipt = offline_import._read(receipts[0])
                result.update(
                    receipt=str(receipts[0]),
                    status=receipt["status"],
                    account=receipt.get("account"),
                    elapsed_seconds=receipt.get("elapsed_seconds"),
                    stage_seconds=receipt.get("stage_seconds"),
                )
                details = receipt["summary"]
                for field in (
                    "copied",
                    "copied_bytes",
                    "skipped",
                    "missing",
                    "conflicts",
                    "errors",
                    "unreferenced",
                    "report_outcomes",
                    "reports",
                ):
                    if field in details:
                        result[field] = details[field]
                if "report_scope" in details:
                    result["report_coverage"] = details["report_scope"]["status"]
                if code:
                    result.update(
                        status="incomplete",
                        problem=receipt.get("problem", "Import did not complete."),
                    )
            except (OSError, ValueError) as error:
                result["problem"] = str(error)
        states = {manifest["status"], *(row["status"] for row in summary["accounts"])}
        if "incomplete" not in states:
            summary["status"] = (
                "complete-with-conflicts" if "complete-with-conflicts" in states else "complete"
            )
    except (OSError, ValueError, KeyboardInterrupt) as error:
        summary["problem"] = str(error) or "Update interrupted."
    summary["elapsed_seconds"] = round(time.monotonic() - started, 3)
    if summary_path:
        try:
            offline_import._write(summary_path, summary)
            print(f"Update summary: {summary_path}")
        except OSError as error:
            summary.update(status="incomplete", problem=f"Could not save update summary: {error}")
    print(json.dumps(summary, indent=2))
    return int(summary["status"] == "incomplete")
