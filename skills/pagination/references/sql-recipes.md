# SQL, MongoDB, and Cursor Recipes

All examples assume a `posts` table with `id`, `tenant_id`, `status`, `created_at` (`NOT NULL`), and `title`. Each query is paired with the index that serves it; if that index does not exist, the pagination is still slow. See the `database-indexes` skill.

## 1. Keyset (cursor) pagination

### Postgres — single sort column + tiebreaker

```sql
-- Index
CREATE INDEX CONCURRENTLY IF NOT EXISTS posts_tenant_created_id_idx
  ON posts (tenant_id, created_at DESC, id DESC);

-- Next page: $1 tenant, $2 cursor.created_at, $3 cursor.id, $4 limit + 1
SELECT id, title, created_at
FROM posts
WHERE tenant_id = $1
  AND (created_at, id) < ($2, $3)
ORDER BY created_at DESC, id DESC
LIMIT $4;
```

Row comparison `(created_at, id) < ($2, $3)` is the compact form and works when every column sorts in the same direction. It maps directly to the composite index above.

### Postgres — mixed sort directions

`ORDER BY created_at DESC, id ASC` cannot use a row comparison. Expand the predicate:

```sql
-- Index
CREATE INDEX CONCURRENTLY IF NOT EXISTS posts_tenant_created_desc_id_asc_idx
  ON posts (tenant_id, created_at DESC, id ASC);

SELECT id, title, created_at
FROM posts
WHERE tenant_id = $1
  AND (created_at < $2 OR (created_at = $2 AND id > $3))
ORDER BY created_at DESC, id ASC
LIMIT $4;
```

The predicate, the `ORDER BY`, and the index must all agree: descending time, ascending tiebreaker means "older, or same time with larger id".

### Postgres — filtered list

```sql
-- Index: filters first, then sort columns
CREATE INDEX CONCURRENTLY IF NOT EXISTS posts_tenant_status_created_id_idx
  ON posts (tenant_id, status, created_at DESC, id DESC);

SELECT id, title, created_at
FROM posts
WHERE tenant_id = $1 AND status = $2
  AND (created_at, id) < ($3, $4)
ORDER BY created_at DESC, id DESC
LIMIT $5;
```

### MySQL 8

```sql
-- Index
CREATE INDEX idx_posts_tenant_created_id
  ON posts (tenant_id, created_at DESC, id DESC);

SELECT id, title, created_at
FROM posts
WHERE tenant_id = ? AND (created_at, id) < (?, ?)
ORDER BY created_at DESC, id DESC
LIMIT ?;
```

- Descending index key parts require MySQL 8.0+. On 5.7, create an ascending index `(tenant_id, created_at, id)` and the optimizer can scan it backward for an all-descending order.
- For mixed directions use the expanded `(created_at < ? OR (created_at = ? AND id > ?))` form.
- `LIMIT ?` accepts the bound `limit + 1` from the application.

### SQLite

```sql
CREATE INDEX IF NOT EXISTS idx_posts_tenant_created_id
  ON posts (tenant_id, created_at DESC, id DESC);

SELECT id, title, created_at
FROM posts
WHERE tenant_id = ? AND (created_at, id) < (?, ?)
ORDER BY created_at DESC, id DESC
LIMIT ?;
```

SQLite supports row values and `DESC` index keys (3.15+ for row values, 3.3+ for DESC index columns). Store timestamps as integer Unix milliseconds (or ISO-8601 UTC text with fixed width) so comparisons are exact and index-friendly. See `database-indexes` for why `datetime()`/`strftime()` wrappers break the index.

### Previous page (backward keyset)

For chat, notifications, or "newer" buttons. Reverse the comparison and the order, fetch `limit + 1`, then reverse the slice in the application.

```sql
-- Going newer than cursor ($2, $3); uses the same (…, created_at DESC, id DESC) index
SELECT id, title, created_at
FROM posts
WHERE tenant_id = $1
  AND (created_at, id) > ($2, $3)
ORDER BY created_at ASC, id ASC
LIMIT $4;
```

- Newest-first page 1 has no cursor.
- `prevCursor` is built from the **first** row of the current page (after reversing), `nextCursor` from the last.
- A backward query only returns rows that exist at request time; deleted rows disappear silently, which is expected.

## 2. Nullable sort columns

`ORDER BY created_at DESC NULLS LAST` with a nullable column is the most common source of subtly broken keysets: SQL row comparisons containing `NULL` evaluate to `NULL`, not `true`, and a cursor containing `null` needs explicit handling.

Prefer one of these instead:

1. **Make the column `NOT NULL`** with a default or backfill.
2. **Add a sortable surrogate** — for example a `bigint` identity or UUIDv7/ULID primary key ordered by creation time; keyset on `id` alone, index `(tenant_id, id DESC)`.
3. **Use a generated column** for the ordering key:

```sql
ALTER TABLE posts
  ADD COLUMN sort_at timestamptz GENERATED ALWAYS AS (COALESCE(published_at, 'epoch'::timestamptz)) STORED;

CREATE INDEX CONCURRENTLY posts_tenant_sort_idx ON posts (tenant_id, sort_at DESC, id DESC);
```

Then keyset on `(sort_at, id)` exactly as above. Keep the expression in sync between query, index, and cursor.

If you must order a nullable column directly, the NULL-safe pattern for `DESC NULLS LAST` is:

```sql
-- Index must include the same NULLS order
CREATE INDEX CONCURRENTLY posts_tenant_pub_idx
  ON posts (tenant_id, published_at DESC NULLS LAST, id DESC);

SELECT id, published_at
FROM posts
WHERE tenant_id = $1
  AND (
    published_at < $2
    OR (published_at = $2 AND id < $3)
    OR (published_at IS NULL AND $2 IS NOT NULL)
    OR (published_at IS NULL AND $2 IS NULL AND id < $3)
  )
ORDER BY published_at DESC NULLS LAST, id DESC
LIMIT $4;
```

This is verbose and easy to get wrong — test it with NULLs at page boundaries. The generated-column approach is usually better.

## 3. Cursor precision: the timestamp truncation bug

Postgres `timestamptz`/`timestamp` stores **microseconds**, while JavaScript `Date` only holds **milliseconds** (and many JSON encoders emit millisecond ISO strings). If you read `created_at` as a JS `Date`, serialize it into a cursor, then compare with `(created_at, id) < (cursorDate, id)`, rows in the same millisecond are skipped or duplicated.

Pick one fix and be consistent:

- Store sort timestamps at millisecond precision: `timestamp(3)` / `timestamptz(3)` (Prisma's `DateTime` uses `timestamp(3)` on Postgres by default), and still round-trip the DB value.
- Or fetch the cursor value in its exact DB representation and send it back untouched — e.g. Postgres `created_at::text` or a driver type parser returning strings, Drizzle `timestamp(..., { mode: "string" })`, Prisma raw select. Treat cursor key values as **opaque strings** in the client; only the server parses them.
- Or keyset on an integer/ID column only: auto-increment `bigint`, UUIDv7, ULID. Integer sequences have no precision loss, and UUIDv7/ULID encode milliseconds in the value.

Whatever you choose, test with rows inserted inside the same millisecond.

## 4. Offset pagination (bounded admin tables)

```sql
SELECT id, email, created_at
FROM users
WHERE tenant_id = $1
ORDER BY created_at DESC, id DESC
LIMIT $2 OFFSET $3;
```

- Compute `offset = (page - 1) * limit` in the server from validated integers.
- Cap `page` / `offset` (for example `offset <= 10000`); return `400` or a "refine your filters" message beyond it. `OFFSET 150000 LIMIT 20` makes the database walk 150,020 index entries.
- Keep the same deterministic `ORDER BY` as cursor mode; add the tiebreaker here too.
- For totals, cap the count so a huge table cannot stall the request:

```sql
SELECT count(*) FROM (SELECT 1 FROM users WHERE tenant_id = $1 LIMIT 10001) t;
-- returns at most 10001; render "10,000+" when it hits the cap
```

- MySQL/SQLite use the same `LIMIT ? OFFSET ?` syntax (SQLite requires `LIMIT` before `OFFSET`; `OFFSET` alone is a syntax error).
- Do not use offset for public feeds. Inserts shift rows and users see duplicates. If the UI must have page numbers on a large table, use cursor for the data and show "next/previous" or accept offset limitations explicitly.

## 5. Sorting on a non-unique text column

For `ORDER BY name ASC, id ASC` with case-insensitive semantics:

```sql
CREATE INDEX CONCURRENTLY users_tenant_name_idx
  ON users (tenant_id, lower(name), id);

SELECT id, name
FROM users
WHERE tenant_id = $1
  AND (lower(name), id) > (lower($2), $3)
ORDER BY lower(name), id
LIMIT $4;
```

The cursor stores the **original** `name` (or the normalized lowercase value) plus `id`; the server applies the same `lower()` expression to the cursor value. Make sure the `lower()` call matches the index expression exactly, and test with non-ASCII/locale-sensitive names — prefer a normalized column if the database collation differs.

## 6. MongoDB keyset pagination

```js
// Index: { tenantId: 1, createdAt: -1, _id: -1 }
const filter = { tenantId };
if (cursor) {
  filter.$or = [
    { createdAt: { $lt: cursor.createdAt } },
    { createdAt: cursor.createdAt, _id: { $lt: cursor.id } },
  ];
}

const docs = await db.collection("posts")
  .find(filter, { projection: { title: 1, createdAt: 1 } })
  .sort({ createdAt: -1, _id: -1 })
  .limit(limit + 1)
  .toArray();
```

- Decode cursor values into real types before querying: `createdAt` → `new Date(str)` (reject `Invalid Date`), `_id` → `new ObjectId(str)` (validate 24-hex; or keep the field type you use).
- `_id` is unique and serves as the tiebreaker. Natural ObjectIds are roughly time-ordered, but never rely on that instead of an explicit sort.
- Do **not** use `skip()` on large or live collections; it walks the skipped documents just like SQL `OFFSET`.
- Aggregation pipelines use the same `$match` shape, then `$sort` and `$limit: limit + 1`, and need the same index (placed first in the pipeline). Remember `allowDiskUse` is not a fix for a missing index.
- Check `explain("executionStats")`: the winning plan should be `IXSCAN`, `totalKeysExamined` close to `nReturned`.

## 7. Search engines (Elasticsearch / OpenSearch)

Use `search_after` with a deterministic sort and a point-in-time snapshot for deep/consistent paging; `from + size` is capped by `index.max_result_window` (default 10,000) for good reason.

```json
{
  "size": 20,
  "pit": { "id": "<pit-id>", "keep_alive": "1m" },
  "sort": [{ "created_at": "desc" }, { "id": "asc" }],
  "search_after": [1734567890123, "post_abc"]
}
```

- `search_after` values are the sort values of the last hit, in sort order.
- Keep the PIT id as part of the cursor state and refresh it on every response.

## 8. Cursor encoding and validation (TypeScript + Zod)

```ts
import { z } from "zod";

const CursorSchema = z.object({
  v: z.literal(1),
  s: z.string().max(64),                 // sort/filter signature
  k: z.array(z.union([z.string(), z.number().finite(), z.null()])).max(8),
}).strict();

export type Cursor = z.infer<typeof CursorSchema>;

export function encodeCursor(c: Cursor): string {
  return Buffer.from(JSON.stringify(c), "utf8").toString("base64url");
}

export function decodeCursor(raw: string): Cursor {
  if (raw.length > 2048) throw new BadRequest("Cursor too long");
  let json: unknown;
  try {
    json = JSON.parse(Buffer.from(raw, "base64url").toString("utf8"));
  } catch {
    throw new BadRequest("Malformed cursor");
  }
  const parsed = CursorSchema.safeParse(json);
  if (!parsed.success) throw new BadRequest("Malformed cursor");
  return parsed.data;
}
```

Rules that go with this:

- `s` is a short signature of the normalized filter + sort (e.g. `sha256` prefix of `status=published&sort=created_at_desc`). Reject when it does not match the current request. That stops a cursor from one filter/sort being replayed against another.
- `k` holds the boundary values in sort order, in their exact DB/transport representation (ISO string with full precision, numeric string for bigint, etc.).
- Validate decoded values against the column types (date parses, bigint within range, UUID format) before interpolating into a query. In raw SQL always use bound parameters; never concatenate cursor values.
- Python equivalent: `base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))`, `json.loads`, then Pydantic validation; `base64.urlsafe_b64encode(...).rstrip(b"=")` for encoding.
- Signing (HMAC) is optional. It proves the cursor came from your server, but it does not authorize anything — the tenant filter in the query does.

## 9. Response shapes

Cursor envelope (recommended):

```json
{
  "data": [{ "id": "post_123", "title": "..." }],
  "pageInfo": { "nextCursor": "eyJ2Ijox...", "prevCursor": null, "hasMore": true }
}
```

Offset envelope for bounded admin tables:

```json
{
  "data": [{ "id": "user_1", "email": "..." }],
  "page": { "limit": 25, "offset": 0, "total": 482, "totalCapped": false }
}
```

Avoid returning both cursors and offsets for the same list. If a framework already defines an envelope (JSON:API, Relay connections, Stripe-style `has_more` + `data`), follow it.

## 10. Verification queries and tests

- Run `EXPLAIN (ANALYZE, BUFFERS)` / `EXPLAIN ANALYZE` / `EXPLAIN QUERY PLAN` for the exact list query at the first page, a deep cursor, and the last page. Expect an index scan with `rows` close to `limit + 1` and no large sort.
- Seed at least 1,000 rows with **deliberately duplicated sort values** (same `created_at` for 50 rows), then walk pages collecting ids. Assert: no duplicates, no missing ids versus the full ordered set, `hasMore` is true until the final page, and the final `nextCursor` is `null`.
- Delete and insert rows between pages and confirm the cursor still resumes without crashing. (Cursor pagination makes no cross-page snapshot promise; it must just stay well-defined.)
- Test `limit=0`, `limit=101`, `limit=abc`, `cursor=%%%`, cursor from another tenant/filter, cursor with a future date, both `offset` and `cursor`, and missing params.
