---
name: pagination
description: "Design and implement pagination for any list endpoint, feed, table, or infinite scroll: cursor/keyset pagination with stable ordering, offset pagination only for small bounded admin tables, hard server-side limits, fetch-based infinite scroll, numbered pages, and race-free client state. Covers SQL (Postgres, MySQL, SQLite), MongoDB, REST, TanStack Query v5, Next.js App Router URL state, React, and React Native/Expo. Use when building feeds, search results, admin tables, APIs, or fixing duplicates, skipped rows, slow pages, or unbounded queries."
---

# Pagination

An unpaginated list is a production outage waiting for data. Every endpoint or query that can return more than one row is paginated, bounded, deterministically ordered, and scoped by authorization on the server.

## Core rules

1. **No unbounded collections.** Every list has a server-side `limit` (default 20–50, hard max 100 or similar). Never trust the client's limit; missing → default, out-of-range → clamp or `400` with a clear error.
2. **Deterministic total order.** Add a unique tiebreaker (usually `id`) to every sort. Without it, ties reorder between requests and rows duplicate or vanish across pages.
3. **Cursor (keyset) by default** for public feeds, large tables, and data that changes. **Offset only** for small, bounded admin tables where page jumps and total counts are genuinely required — and still with a hard max on offset (for example `OFFSET` ≤ 10,000) or a guard that rejects absurd depths.
4. **Cursors are opaque and untrusted input.** Base64url-encoded JSON or HMAC-signed tokens. Decode, validate types/shapes/ranges, reject malformed cursors with `400`. A cursor is a position, **not** an authorization token: ownership/tenant filters are always applied in the query.
5. **Bind cursors to the filter set.** Either encode a hash of normalized filters/sort in the cursor and reject mismatches, or validate that the cursor's sort matches the requested sort. Otherwise a cursor from "all posts" can be replayed against "my posts" with confusing results.
6. **Return `nextCursor` (and `prevCursor` if supported) plus `hasMore`** — not just an array. Compute `hasMore` by fetching `limit + 1` rows rather than running a separate `COUNT(*)` on large tables.
7. **Index for the pagination order.** The keyset predicate and sort must be served by one index, in the right column order and directions. See the `database-indexes` skill first; a cursor query over an unindexed sort is still a slow sort.
8. **Pagination never replaces authorization.** Every page re-checks the tenant/user/role filter server-side.
9. **Deep page-adjacent data is not consistent.** Document that cursor pagination can show/omit rows that change while a client is paging; for consistent exports or reports use a snapshot (repeatable-read transaction) or an async export job.

## Decision: cursor vs offset

| Situation | Use |
|---|---|
| Public feed, timeline, search results, mobile infinite scroll | Cursor/keyset on `(sort_col, id)` |
| Large table (> ~100k rows) or high write rate | Cursor/keyset |
| "Load more" / infinite scroll UI | Cursor/keyset |
| API used by external clients, Stripe-style | Cursor (opaque token) |
| Small admin table (< ~10k rows), bounded filter, numbered pages + total count | Offset with `LIMIT/OFFSET`, hard depth cap |
| User needs "jump to page 47" | Offset (or a different data model) |
| Export or report of potentially all rows | Async background job → signed file link, not page-walking |
| Search engine (Elasticsearch/OpenSearch) deep paging | `search_after` with PIT; not `from`/`size` |

## Cursor pagination contract

Request:

```
GET /api/posts?limit=20&cursor=<opaque>&status=published
```

(or `POST /api/posts/list` with a JSON body for complex filters; keep cursor/limit in the body consistently).

Response:

```json
{
  "data": [ ... ],
  "pageInfo": {
    "nextCursor": "eyJ2IjoxLCJjcmVhdGVkQXQiOiIyMDI2...",
    "prevCursor": null,
    "hasMore": true
  }
}
```

- Cursor payload: `{ v: 1, sort: "created_at_desc", values: [...boundary values for each order column...], filtersHash: "..." }`. Version it so the format can change.
- Encode as base64url without padding; optionally HMAC-sign if clients must not tamper (they can always tamper with their own requests, so signing is for integrity, not security).
- Cursor is the **last item's sort key values**, not just an id. Never "look up the row by id to find its cursor values" as the only mechanism — that breaks when the row is deleted and leaks an existence oracle; carrying the values avoids both.
- SQL predicate for descending order on `(created_at, id)`: `WHERE (created_at, id) < ($cursorCreatedAt, $cursorId)` with `ORDER BY created_at DESC, id DESC`. See `references/sql-recipes.md` for single-column, mixed-direction, nullable, and previous-page forms.
- Do not mix `offset` and `cursor` in one request; reject both being present or make one take precedence explicitly and document it.
- Return `400` for: non-decodable cursor, unsupported cursor version, non-matching sort, invalid `limit` (non-integer, negative, > max — decide clamp vs reject and be consistent), wrong types for cursor values.

## Hidden traps that cause "random" missing or duplicated rows

- **No tiebreaker.** `ORDER BY created_at DESC` alone: rows with equal timestamps shuffle across pages. Always `..., id DESC`.
- **Tiebreaker direction must match the scan.** For descending pages, the tiebreaker in the query and index is `id DESC`. (Postgres accepts a row comparison `(created_at, id) < (...)` only when both columns sort in the same direction; for mixed directions use the expanded OR form.)
- **Offset drift.** `OFFSET 20` on a table receiving inserts shifts the window: users see duplicates. Cursor fixes this.
- **Counting on every request.** `SELECT COUNT(*)` over a big filtered table is a full scan per page. Use `limit + 1` for `hasMore`. If a total is truly required, only for offset admin tables with bounded filters; cache or estimate for large ones.
- **NULL sort columns.** `NULLS LAST` ordering needs `NULLS LAST` in the index and in cursor predicates; row comparisons with NULL evaluate to NULL (not true/false). Prefer `NOT NULL` sort columns, or see the NULL recipe in `references/sql-recipes.md`.
- **Changing sort values (hot ranking).** If the sort score changes while paging, keysets drift. Freeze the ranking (snapshot, search_after + PIT, or materialize the sorted result for a short TTL).
- **Client re-fetching page 1 on every mount** and showing duplicates in infinite scroll — see the dedupe rules in `references/client-patterns.md`.
- **OR across columns in the cursor predicate** defeating the index. The expanded OR form must be paired with the matching composite index, verified by `EXPLAIN`.
- **`SELECT *` + huge columns.** Fetch the columns the list needs; list responses shouldn't drag large text/JSON/image blobs. Never return the full row when a DTO is enough.

## Workflow

### 1. Inventory every list surface

- Search for all collection reads: `findMany`, `findAll`, `.all()`, `.get()`, `SELECT` without `LIMIT`, `paginate`, `offset`, `page`, `limit`, ORM relations (nested includes of to-many), admin tables, exports, search, autocomplete, background jobs iterating rows, webhooks backfill.
- Include endpoints that "only return a few" today — they grow.
- Include GraphQL connections (Relay `first`/`after`) or offset lists; mobile endpoints; `GET /users` style endpoints; CSV exports.

### 2. Choose the mode per endpoint

- Public, large, or changing → cursor. Admin, small, numbered → offset with cap.
- Decide sort columns and tiebreaker. Default sort `created_at DESC, id DESC`; for name sorts `lower(name) ASC, id ASC` (needs an expression index or citext/normalized column).
- Define the response envelope (`data` + `pageInfo`, or `items` + `nextCursor`). Match existing API conventions if present; otherwise pick one and use it everywhere.

### 3. Implement server side

- SQL/Mongo recipes: `references/sql-recipes.md`.
- Validate and parse query params in one schema (Zod, Pydantic, Joi, class-validator, etc.): `limit` coerced from string, integer, min 1, max 100; cursor string max length ~1–2 KB; reject extra `offset` when cursor mode.
- Apply tenant/owner filter in the same query (not a post-filter). Use a partial index or composite index that starts with the scope column if the table is multi-tenant.
- Order by every column in the keyset + tiebreaker, direction consistent with the cursor predicate.
- Fetch `limit + 1`, compute `hasMore`, slice to `limit`, build `nextCursor` from the last item's sort values.
- Optional previous page: reverse the order and predicate, fetch `limit + 1`, reverse the slice client-side, `prevCursor` from first item. Only if the UI has a "newer" action (chat, notifications).
- Write tests that walk multiple pages with **duplicate sort timestamps**, inserts/deletes between pages, and boundary pages; assert the union of pages equals the full sorted set with no duplicates or gaps.

### 4. Implement client side

- Infinite scroll (`useInfiniteQuery` in TanStack Query v5 requires `initialPageParam`; `getNextPageParam` returns `pageInfo.nextCursor ?? undefined`). Recipes in `references/client-patterns.md`.
- Numbered admin tables: offset with `page` in URL state; prefetch adjacent pages; keep filters in URL; reset page to 1 on filter change.
- Deduplicate by item id when rendering paginated lists (defensive against retries and live updates).
- Keep the load-more / sentinel accessible: a real button fallback, loading and error states, `aria-busy`, focus preservation.
- Cancel previous requests / ignore stale responses (`AbortSignal`, query keys include filters + cursor).

### 5. Verify

- Run the list endpoints against seed data with realistic volume (10k–100k rows if possible) and time them at page 1, page 50, last page. Keyset page time must be constant regardless of depth; offset time must not degrade unbounded (depth cap).
- `EXPLAIN ANALYZE` the generated list queries with cursor values — confirm index scan, no large sort, `rows examined ≈ limit`.
- Test malformed cursor, oversized `limit`, negative `limit`, non-numeric cursor, cursor from a different sort/filter, both `cursor` and `offset`.
- For existing APIs, verify contract compatibility or version the change.

## Definition of done

- [ ] Every list/collection endpoint and query is bounded by a server-side limit with a hard max.
- [ ] Deterministic ordering includes a unique tiebreaker in query and index.
- [ ] Cursor pagination for public/large lists; offset only on bounded admin tables with a depth cap.
- [ ] Cursor is opaque, versioned, validated; malformed or mismatched cursors return `400`.
- [ ] Response includes `nextCursor`/`hasMore`; no per-request `COUNT(*)` on large tables.
- [ ] Authorization/tenant scoping is applied on every page in the query itself.
- [ ] Matching composite index exists for every paginated sort/filter, verified with a query plan.
- [ ] Cursor queries stay constant-time with depth; offset depth is capped.
- [ ] Tests cover duplicate sort keys, boundary pages, and mutation between pages.
- [ ] Client uses cursor state correctly: no duplicate keys, no stale responses, accessible load-more, filters reset paging.

## Anti-patterns

- `findAll()` / `SELECT * FROM posts` returned to a client.
- `LIMIT` taken from the client with no maximum.
- `ORDER BY created_at DESC` without `id` tiebreaker.
- Cursor encoded as raw `id` while sorting by `created_at` (or "fetch row by id to get cursor" only).
- Cursor containing `WHERE` clauses or column names that are trusted.
- `OFFSET` pagination on a live feed because "it's simple".
- `COUNT(*)` on every list request for a page count UI.
- Loading all matching IDs to compute `hasMore`.
- Passing `include` of a to-many relation on a list without limiting the relation (nested unbounded lists).
- Infinite scroll that appends without dedupe and shows React duplicate-key warnings.
- Page state in component memory only, lost on back navigation or share.
- Server trusting `page`/`cursor` to imply the user's tenant; forgetting `where tenantId = session.tenantId` on page 2.

## References

- [references/sql-recipes.md](references/sql-recipes.md) — Postgres/MySQL/SQLite keyset SQL (single, composite, mixed direction, NULL-safe, prev page), offset caps, MongoDB, count strategies, cursor encode/decode.
- [references/client-patterns.md](references/client-patterns.md) — TanStack Query v5 infinite scroll, Next.js App Router URL state, numbered admin pagination, React Native/Expo (FlatList), abort/race handling, accessibility.
