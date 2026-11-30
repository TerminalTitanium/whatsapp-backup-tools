"""Connect a confirmed source for an earlier selection to its retained message slot."""

import json
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from shared.db import classify_media_type

from . import offline_mac_media, offline_reports, preservation


def matched_slots(index, device_dir, prepared, target):
    if not index.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='offline_report_gaps'"
    ).fetchone():
        return
    gaps = [json.loads(row[0]) for row in index.execute("SELECT details FROM offline_report_gaps")]
    matches = offline_mac_media.load_retained_mappings(device_dir, prepared, gaps)
    if not matches:
        return
    previous = defaultdict(list)
    for gap in gaps:
        if key := offline_reports._retained_key(gap):
            previous[key].append(gap)
    for saved in offline_reports._retained_messages(target):
        key = offline_reports._retained_key(saved)
        exact = [g for g in previous.get(key, ()) if offline_reports._same_slot(g, saved)]
        if len(exact) != 1:
            continue
        gap = exact[0]
        if mac := matches.get(gap["attachment_identity"]):
            yield saved, gap, mac


def publish(target, links):
    if not links:
        return
    with closing(preservation.open_preservation_db(str(target))) as db, db:
        for saved, path in links:
            rid = saved["rowid"]
            row = db.execute(
                "SELECT archive_path, original_path, service_metadata FROM preserved_messages WHERE rowid=?",
                (rid,),
            ).fetchone()
            if row is None:
                raise ValueError("Retained message disappeared during media publication")
            current, original, metadata = row
            detail = json.loads(metadata or "{}")
            parts = detail.get("attachments")
            if parts:
                slots = [
                    p
                    for p in parts
                    if (p.get("kind"), p.get("media_row_id"), p.get("original_path"))
                    == (saved.get("kind"), saved.get("media_row_id"), saved.get("original_path"))
                ]
                if len(slots) != 1 or slots[0].get("archive_path") not in (None, "", path):
                    raise ValueError("Retained album attachment differs from its confirmed mapping")
                slots[0].update(
                    archive_path=path,
                    media_type=classify_media_type(saved["original_path"], path),
                    media_name=Path(saved["original_path"] or path).name,
                )
                first = next(p for p in parts if p.get("archive_path"))
                db.execute(
                    "UPDATE preserved_messages SET archive_path=?,original_path=?,service_metadata=? WHERE rowid=?",
                    (
                        first["archive_path"],
                        first.get("original_path"),
                        json.dumps(detail, ensure_ascii=False),
                        rid,
                    ),
                )
            else:
                if current not in (None, "", path) or (original or "") != (
                    saved["original_path"] or ""
                ):
                    raise ValueError("Retained attachment differs from its confirmed mapping")
                db.execute(
                    "UPDATE preserved_messages SET archive_path=? WHERE rowid=?", (path, rid)
                )
