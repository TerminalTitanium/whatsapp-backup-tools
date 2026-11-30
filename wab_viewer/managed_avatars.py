"""Resolve local avatar observations onto exact, account-scoped Viewer identities."""

from collections import defaultdict

from wab_archiver.avatar_store import (
    archive_account,
    avatar_filename,
    avatar_image_path,
    read_avatar_manifest,
)
from wab_archiver.offline_chat_paths import phone_from_jid


def current_avatars(ctx):
    if not ctx.caps.managed_android:
        return {}
    account = archive_account(ctx.output_root)
    return read_avatar_manifest(ctx.output_root, account) if account else {}


def _identity(jid):
    # A full phone JID (possibly with an Android device suffix) is typed evidence;
    # a bare numeric username, on the other hand, must never become a phone JID.
    if not jid:
        return None
    if phone := phone_from_jid(jid):
        return phone + "@s.whatsapp.net"
    return jid


def _select(observations, identities):
    candidates = [observations[jid] for jid in identities if jid in observations]
    if not candidates:
        return None
    latest = max(row["observed_ns"] for row in candidates)
    newest = [row for row in candidates if row["observed_ns"] == latest]
    if len({row["sha256"] for row in newest}) != 1:
        # Equal-time conflicting images attributed to explicitly linked aliases are
        # ambiguous. Do not choose one by SQL order, name or file enumeration.
        return None
    return newest[0]


def avatar_lookup(ctx, observations):
    """Resolve chat keys and exact JIDs from native and retained identity evidence.

    Only native phone JIDs or the verified LID-to-phone links in the managed contact
    table share an avatar. Group IDs are local navigation keys, not JIDs.
    """
    result = {"contact": {}, "group": {}, "jid": {}}
    if not observations:
        return result
    conn = ctx.get_wa()
    if conn is None:
        return result

    # Read exact native identity and its confirmed PN mapping once for all chat
    # surfaces. Contacts that participate only in a group may have no direct chat.
    identities = {}
    equivalents = defaultdict(set)
    linked_phones = defaultdict(set)
    native_rows = []
    for rid, jid, phone in conn.execute(
        "SELECT jid_row_id,native_jid,phone FROM _managed_contacts"
    ):
        if identity := _identity(jid):
            native_rows.append((rid, jid, identity))
            linked_phones[identity].add(phone + "@s.whatsapp.net" if phone else identity)
    # Keep the normalized identity from the first pass, instead of re-parsing
    # every native JID on each avatar refresh.
    for rid, jid, identity in native_rows:
        candidates = linked_phones[identity]
        # Duplicate native rows can themselves disagree about a LID link.
        # In that case retain only the explicitly attributed native identity.
        canonical = next(iter(candidates)) if len(candidates) == 1 else identity
        identities[rid] = (jid, canonical)
        equivalents[canonical].update((identity, canonical))

    # Resolve each canonical identity independently; a corrupt/missing newest
    # image must fall back to initials, not to a historical image or another JID.
    filenames = {}
    for canonical, linked in equivalents.items():
        if row := _select(observations, linked):
            filename = avatar_filename(row)
            try:
                path = avatar_image_path(ctx.output_root, filename)
                if path.is_file() and path.stat().st_size == row["size"]:
                    filenames[canonical] = filename
            except (OSError, ValueError):
                continue

    # Retained-only identities might not exist in the current native DB.
    # Exact matching is still possible but no historical phone alias is guessed.
    known_aliases = set().union(*equivalents.values())
    for jid, row in observations.items():
        if jid not in known_aliases:
            filename = avatar_filename(row)
            try:
                path = avatar_image_path(ctx.output_root, filename)
                if path.is_file() and path.stat().st_size == row["size"]:
                    filenames[jid] = filename
            except (OSError, ValueError):
                continue

    canonical_by_jid = {
        alias: canonical for canonical, linked in equivalents.items() for alias in linked
    }
    canonical_by_jid.update({jid: canonical for jid, canonical in identities.values()})
    for jid in set(canonical_by_jid) | observations.keys():
        canonical = canonical_by_jid.get(jid, jid)
        if canonical in filenames:
            result["jid"][jid] = filenames[canonical]

    routes = defaultdict(set)
    for row_id, jid_row_id, subject, key in conn.execute(
        """SELECT c._id,c.jid_row_id,c.subject,a.chat_key FROM chat c
           LEFT JOIN _managed_contacts a ON a.jid_row_id=c.jid_row_id"""
    ):
        jid, canonical = identities.get(jid_row_id, (None, None))
        is_group = subject is not None or (jid and jid.endswith("@g.us"))
        if is_group:
            # Group navigation row IDs may be reused between snapshots. The
            # native identity must agree with the group type.
            routes["group", str(row_id)].add(canonical if jid and jid.endswith("@g.us") else None)
        else:
            routes["contact", str(key or f"chat:{row_id}")].add(canonical)

    # The retained route index contains each distinct native identity (the
    # aggregated preserved_chats view alone can conceal ambiguous row IDs).
    cache = ctx.get_cache()
    if cache.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='retained_chat_routes'"
    ).fetchone():
        for kind, key, jid in cache.execute(
            "SELECT chat_type,chat_key,native_jid FROM retained_chat_routes"
        ):
            identity = _identity(jid)
            if kind not in ("contact", "group"):
                continue
            if kind == "group" and not (identity and identity.endswith("@g.us")):
                identity = None
            if kind == "contact" and identity and identity.endswith("@g.us"):
                identity = None
            routes[kind, str(key)].add(canonical_by_jid.get(jid, identity))

    for (kind, key), candidates in routes.items():
        if len(candidates) == 1 and (canonical := next(iter(candidates))) in filenames:
            result[kind][key] = filenames[canonical]

    return result
