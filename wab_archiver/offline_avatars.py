"""Apply the collection's independent avatar packages to an account under the publication lock."""

import sqlite3
import sys
from pathlib import Path

from wab_archiver import capture, offline_selection
from wab_archiver.avatar_store import apply_avatar_observations
from wab_archiver.offline_avatar_packages import capture_avatars, load_avatar_packages


def apply_saved_avatars(target: Path, device_dir: Path, account: str) -> dict:
    observations = load_avatar_packages(device_dir, account)
    return apply_avatar_observations(target, account, observations)


def run_avatar_command(args) -> int:
    from wab_archiver import offline_import

    root = Path(args.root).expanduser().resolve()
    try:
        capture._resolve_device_dir(str(root), args.device)
        if args.command == "capture-avatars":
            package = capture_avatars(
                root,
                args.mac_device,
                args.device,
                args.account,
                profile_dir=Path(args.profile_dir).expanduser(),
                chat_database=Path(args.chat_database).expanduser() if args.chat_database else None,
                mappings=Path(args.avatar_map).expanduser() if args.avatar_map else None,
                confirmed_owner=args.confirmed_owner,
            )
            print(f"Saved avatar package: {package}")
            return 0
        offline_selection._account_name(args.account, {}, root)
        target = (
            Path(args.archive).expanduser().resolve(strict=True)
            if args.archive
            else offline_selection._safe_child(root, f"wab/{args.account}")
        )
        # Portable collections can refer to the same standalone archive. Serialize
        # the visible change at the destination shared by every writer.
        with offline_selection._publication_lock(target):
            state = offline_import._load_state(target, args.device, args.account)
            if state["pending"] or not state["history"]:
                raise ValueError(
                    "Avatar updates require a published account with no pending import"
                )
            if not offline_selection._safe_child(target, offline_import._WORKING_DB).is_file():
                raise ValueError("Managed working database is missing")
            device_dir = offline_selection._safe_child(root, f"sources/{args.device}")
            result = apply_saved_avatars(target, device_dir, args.account)
        print(
            f"Updated avatars: {result['updated']}. Avatar images copied: {result['images_copied']}. "
            f"Ambiguous: {result['ambiguous']}. Message media files copied: 0."
        )
        return 0
    except (OSError, ValueError, sqlite3.Error, capture.CaptureError) as exc:
        print(f"Avatar operation failed: {exc}", file=sys.stderr)
        return 1
