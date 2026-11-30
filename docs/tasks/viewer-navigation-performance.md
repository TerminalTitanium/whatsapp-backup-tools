# Viewer navigation performance correction

**Status:** `accepted` after independent review and repeated field verification. Separate follow-up to the accepted T12 working tree; no change to T12 scope or planned T13.

**Assignment.** Investigate and reduce the operator-observed 3–5 second delay opening a conversation and 1–2 second delay opening Contact Info. Measure actual click-to-render and route timings on an isolated copy of the account archive, including first visits and subsequent navigation. Preserve normal messages, calls, pagination, search, contact refresh, avatars and archive identity isolation. Do not change captures, imports, source archives or media bytes to make navigation faster.

## Baseline and findings

The independent field investigation used an isolated copy of the larger Note9 account with 58,369 native JID rows. It selected an anonymized 34,329-message contact, a 14,296-message group and a 114-message contact. Baseline Chrome measurements on one tab included first visible message delays of 4,700 / 4,043 / 3,138 ms and populated Info delays of 3,686 / 4,595 / 2,680 ms. The measured older-page delays were 521 / 1,104 / 2,566 ms. A corresponding isolated Flask profile showed that a fresh thread's heavy contact `/api/messages` took 1,308 ms, of which 1,221 ms was contact-identity resolution; the same connection repeated it in 25 ms. The development server uses one new worker thread per request, so selecting a chat triggers multiple simultaneous full contact resolutions, not just one timeline query.

The heavy contact's statistics query took approximately 1,838–1,917 ms on an initialized connection. The group aggregate and top-sender queries each took about 665–705 ms. `EXPLAIN QUERY PLAN` showed a correlated scan of `message_association` for each source message. The archive had 1,164 association rows, 92 qualifying HD parents. Substituting the equivalent noncorrelated set predicate reduced the isolated contact aggregate to 41.5 ms and group aggregate to 14.5 ms. Initial 50-message SQL pages fell from 6–9 to 1–2 ms; full decoded rows and counts were identical. It requires no source index migration, so it does not invalidate otherwise valid FTS/recent caches.

An intermediate implementation still showed occasional multi-second cold delays. Worker instrumentation attributed new-connection cost to concurrent Python SQLite `executemany` materialization of large temporary identity tables, and unexpected repeated initialization despite no contact publication. In a separate 8-thread, 8,000-read probe of a shared unchanged SQLite connection under the installed Python 3.12, 6,219 revision reads were correct, 1,086 falsely reported missing schema, 613 missing rows and 82 wrong values. Disabling statement caching on that shared connection produced 8,000 correct reads. The failure matters for both timing and reliable archive metadata.

## Implementation

- Managed Android requests lease an app-local SQLite source connection exclusively for their lifetime. An idle pool retains at most four connections; failed requests and overflow leases are closed. Warm requests avoid rebuilding lookup tables. Different revisions or different Viewer instances never share an active connection or contact lookup snapshot. A contact-only publication preserves an in-flight request's original resolution and is observed by the next request.
- Resolve native contact identity rows once per app/revision and materialize private temporary lookup tables per connection. Serialize only cold initialization (not active reads), and recheck the idle pool after waiting so returned connections can be reused instead of rebuilt. Existing identity rules and native mappings are unchanged. The existing shared archive and Viewer cache connections no longer cache prepared statements, addressing the reproduced Python concurrency fault; exclusively leased connections retain normal statement caching.
- Replace the correlated Android HD-parent exclusion with a noncorrelated list subquery of qualifying non-null parent IDs. The null guard preserves the prior semantics; missing or unqualified children still do not suppress a message. A potentially larger database can require scanning more associations once per query, instead of an indexed lookup on every requested message; the actual field tests measured improvement for both large statistics and small timeline pages without writing source DDL.
- The lazy FTS worker uses the managed timeline's already-resolved physical chat predicate rather than repeating whole-database contact preparation. Existing direct and legacy search paths retain their resolution logic. No change to normal source-stamp invalidation or FTS contents.
- Remove the process-global call prefilter keyed by Python connection identity (which could outlive a discarded connection). The existing indexed, exact chat-specific call query remains. The avatar map reuses the first normalization of each native JID rather than parsing it twice; live image refresh, verification and ownership rules are unchanged.

## Verification and field results

Synthetic regressions guard fresh-thread reuse, distinct simultaneous leases, the idle cap, failure discard, app isolation, refresh consistency, concurrent shared metadata reads, FTS reuse with a phone and unrelated same-digit LID, and the HD query plan including NULL/missing associations and unchanged chat statistics. Existing suites cover Android and iOS timelines, calls, media, search, preservation, managed contacts and avatars.

The final candidate passed the complete default suite: **1,956 tests in 42.04 seconds**. Ruff lint, repository-wide formatting and Git whitespace checks passed. The independent field reviewer performed three separately started servers on fresh archive copies, each with one active Chrome tab and a fresh browser cache (18 chat switches in total). All ten initially indexed chats remained indexed at startup; the table compares the corresponding baseline measurements with first visits after correction.

| Interaction | Baseline | Final (three runs) |
| --- | ---: | ---: |
| First open, 34,329-message contact | 4,700 ms | 851 / 910 / 941 ms |
| First open, 14,296-message group | 4,043 ms | 110 / 110 / 527 ms |
| First open, 114-message contact | 3,138 ms | 78 / 158 / 78 ms |
| Revisit a chat | 3,840–4,490 ms | 76–196 ms |
| Populated Contact or Group Info | 2,150–4,595 ms | 45–256 ms |
| Older page ready | 500–2,566 ms | 48–119 ms |
| Older message actually visible after further scrolling | not recorded | 101–186 ms |

The final field reviewer observed no browser console exceptions. All 13 compared HTTP JSON payloads matched: initial and older message pages, info and media size for all three conversations, plus the heavy contact's image gallery. An actual archived image returned HTTP 200 with the expected 184,195 bytes and matched disk bytes. The real app's shared archive connection repeated the same eight-thread revision probe with 8,000/8,000 correct reads. These measurements describe this archive and Mac under the tested conditions, not a hard timing guarantee on every archive or under arbitrary load. The remaining one-time heavy contact delay coincides with initial avatar/media and ancillary navigation requests; the tested fresh first opens were all under one second without altering avatar refresh, pre-indexing all chats, or changing source data.

The independent code reviewer accepted all ten final implementation/test blob identities below. The reviewer ran all Viewer tests and the offline replay, native contact names, contact refresh and avatar end-to-end suites: **675 tests passed in 19.14 seconds**. A separate synthetic 8-thread × 1,000-keyed-read probe reproduced the shared statement-cache failure (7,009 correct, 265 missing, 422 incorrect/malformed, and 304 SQL errors with default cached statements; 8,000 correct and zero errors with caching disabled). The reviewer verified distinct active leases, bounded idle resources, revision handling, failed-request cleanup, app isolation and the unchanged query semantics. No outstanding issue prevents acceptance of this Viewer correction. The real archive was not modified by implementation or benchmark; this task does not resolve the outstanding B attachment/replay issues or implement T13. No Git commit, push or merge was performed.

## Working-tree checkpoint

Git HEAD `690a26bbed7af3ec7c505e4ef33cf97f25ae5bd3` (`development/whatsapp-rework-2`). The baseline is the full accepted T12 working tree; earlier uncommitted work is preserved. The exact baseline code and docs were saved in `/tmp/wab-chat-speed-baseline/working-files.tar` (SHA-256 `168dbca9868473efb56d0065acc1d03cbd579dfa3ad9a60201db33bc5c7d944a`). The table identifies all implementation and test changes against that baseline. File identifiers are Git blob hashes, not commits.

| File | Baseline | Accepted checkpoint |
| --- | --- | --- |
| `wab_viewer/context.py` | `34dcfcb45791afcdde4f4cda8a02f5f90bf5e535` | `b5507e8400c480ce6484ce88f7e82035a7967459` |
| `wab_viewer/db_cache.py` | `d2e04699c0940d30c29931870a3cef072b083179` | `e4223cb04b691a6ce8df2e17b12835e8b88f8763` |
| `wab_viewer/fts.py` | `24e1f2ed09a0d135bb01185c9db7222fd84053e7` | `a60bd07a3d683a4e1dec295ecdcff3974e5124bc` |
| `wab_viewer/main.py` | `99d9b2a4d44c16c2422c9c581d4cf0e2407d8926` | `473f1992086468ee17de1f85f37c5473909633b8` |
| `wab_viewer/managed_avatars.py` | `a3c262a48357c879d574dfa197943133e7fe02e8` | `14ba7719f48a4126503900cbe3654b23bddf5901` |
| `wab_viewer/managed_contacts.py` | `a353c5d641f7d0e0f6a61d57d706dab4927689cc` | `f73b6abd46c76dd081ba5aee9caf7201cd31ec9f` |
| `wab_viewer/queries/calls.py` | `fb3205977e6da13541252b57ef6ac1fe0e935b8d` | `40860e198b4e2ddcb3d6873657eca4f8d6a5fd76` |
| `wab_viewer/queries/sql_builder.py` | `b6d5f3aa2e9eaf73474be376b403db169551e8df` | `a42afd155f32071f1f2e3aaaaad028300adfef91` |
| `wab_viewer/routes/messages.py` | `61350b3bef03d88a5a8cd3ee09d217d4ba0e71e8` | `faf7c7f44b8dec62c55c987910b9faf700585c61` |
| `tests/viewer/test_chat_open_performance.py` | new | `74f126858f25b369f1b7514b5a03d785db2251ea` |
