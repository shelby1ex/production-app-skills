# MySQL, SQLite, and MongoDB index recipes

## MySQL 8 (InnoDB)

### Inspecting indexes

```sql
SHOW INDEX FROM orders;

SELECT table_name, index_name, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS columns,
       non_unique, cardinality
FROM information_schema.statistics
WHERE table_schema = DATABASE() AND table_name = 'orders'
GROUP BY table_name, index_name, non_unique;

-- Table and index sizes
SELECT table_name, index_name, ROUND(stat_value * @@innodb_page_size / 1024 / 1024, 1) AS size_mb
FROM mysql.innodb_index_stats
WHERE database_name = DATABASE() AND stat_name = 'size'
ORDER BY stat_value DESC;
```

### Design notes

- InnoDB secondary indexes implicitly include the primary key at the end, so `INDEX (tenant_id, created_at)` on a table with PK `id` effectively covers `(tenant_id, created_at, id)`. This helps keyset pagination and covering reads, but the PK must still be unique and stable.
- Equality filters first, then range/sort. MySQL can scan an index backwards for fully reversed order, but a mixed-direction `ORDER BY a DESC, b ASC` requires matching index directions (supported in MySQL 8: `INDEX (a DESC, b ASC)` / Drizzle `.on(t.a.desc(), t.b.asc())`).
- Functional indexes: MySQL 8 supports expression indexes with required parentheses:

```sql
CREATE INDEX users_email_lower_idx ON users ((lower(email)));
-- or generated column + index:
ALTER TABLE users ADD COLUMN email_lower VARCHAR(320) GENERATED ALWAYS AS (lower(email)) STORED,
  ADD INDEX users_email_lower_idx (email_lower);
```

- MySQL does **not** support partial indexes (`WHERE`). Emulate with a generated column: `active_key TINYINT GENERATED ALWAYS AS (deleted_at IS NULL) STORED` and put `active_key` first or combine it into a unique index on `(active_key, email)`. Alternatively keep deleted rows out of the unique column (set email to NULL / archive row on delete).
- Prefix indexes (`INDEX (name(20))`) are a last resort for long strings; they cannot be used for covering reads or full ordering and may have low selectivity.
- `FULLTEXT` indexes work on InnoDB for `MATCH ... AGAINST`; tokenization/min token length (`innodb_ft_min_token_size` default 3) affects results. For CJK use the `ngram` parser.
- `SPATIAL` indexes need `NOT NULL` geometry columns.

### Reading plans

```sql
EXPLAIN ANALYZE
SELECT id, status, total_cents, created_at
FROM orders
WHERE tenant_id = 42 AND status = 'paid' AND deleted_at IS NULL
ORDER BY created_at DESC, id DESC
LIMIT 21;
```

- `type`: `const`/`eq_ref`/`ref`/`range`/`index` are index-assisted; `ALL` is a full table scan. `index` means full index scan — often still a red flag unless it's a tiny table or intentionally scanning in order.
- `key`: index chosen; `possible_keys`: candidates. `rows` × `filtered` estimates examined rows. `Extra`: `Using index` = covering; `Using filesort` = sort not satisfied by index; `Using temporary` = temp table (often `GROUP BY`/`DISTINCT`).
- `EXPLAIN ANALYZE` executes the query; only run on read-only queries or safe clones.

### Schema changes on large tables

```sql
-- Secondary index, online if the engine supports it (verify in staging)
ALTER TABLE orders
  ADD INDEX orders_tenant_status_created_id_idx (tenant_id, status, created_at DESC, id DESC),
  ALGORITHM=INPLACE, LOCK=NONE;
```

- `ALGORITHM=INPLACE, LOCK=NONE` avoids table copy for many secondary index builds and allows concurrent DML; it can still wait on metadata locks and consume I/O. Test on a production-sized copy.
- For very large/busy tables, use `pt-online-schema-change` or `gh-ost`, or build the index during a low-traffic window with a timeout.
- `ALTER TABLE ... ADD INDEX` with `ALGORITHM=INSTANT` is not generally available for adding indexes (instant DDL is for other operations); don't assume it.
- `ANALYZE TABLE orders;` after bulk loads.
- Invisible indexes: `ALTER TABLE orders ALTER INDEX idx_name INVISIBLE;` lets you test dropping an index without actually dropping it. Useful for validating that nothing depends on it.
- Duplicate indexes: `(a)` is redundant if `(a, b)` exists as a left prefix (except unique or differently ordered/typed indexes). Use `sys.schema_redundant_indexes` and `sys.schema_unused_indexes` (sys schema enabled by default) to find candidates; check the stats reset time before dropping.

```sql
SELECT * FROM sys.schema_redundant_indexes WHERE table_schema = DATABASE();
SELECT * FROM sys.schema_unused_indexes WHERE object_schema = DATABASE();
```

## SQLite

### Inspecting indexes

```sql
PRAGMA index_list('orders');
PRAGMA index_info('orders_tenant_status_created_id_idx');
PRAGMA index_xinfo('orders_tenant_status_created_id_idx');
```

### Design notes

- B-tree indexes support equality, range, ordering, `DESC`, partial indexes (`WHERE`), and expression indexes (`CREATE INDEX ... ON users (lower(email))`). Queries must repeat the expression exactly for expression indexes.
- A `UNIQUE` index/constraint on `(email) WHERE deleted_at IS NULL` gives soft-delete-safe uniqueness. SQLite treats `NULL` values as distinct in unique indexes, which is usually what you want for nullable columns.
- The `rowid`/`INTEGER PRIMARY KEY` is the table's key; secondary indexes store the rowid. Queries that select only indexed columns + rowid can be covered. `WITHOUT ROWID` tables store rows in the primary key B-tree — good for small narrow key-value tables, poor for wide tables or tables with large secondary indexes.
- `PRAGMA foreign_keys = ON;` is required per connection to enforce FKs; FKs still need indexes on the child columns for fast parent deletes/updates and joins.
- `LIKE` is case-insensitive for ASCII by default; a plain B-tree index helps `LIKE 'prefix%'` only when the column uses `COLLATE NOCASE` (or the pattern is case-sensitive with `PRAGMA case_sensitive_like = ON`). For `%substring%`, use FTS5 or trigram-ish workarounds; B-tree cannot help.
- FTS5 virtual table + triggers (or contentless/external content) for full-text search; keep it in sync with triggers inside transactions.
- `ANALYZE;` collects stats for the query planner; run after large schema/data changes. `PRAGMA optimize;` on connection close or periodically is a light-touch alternative.
- WAL mode (`PRAGMA journal_mode = WAL;`) improves reader/writer concurrency, not index design.

### Reading plans

```sql
EXPLAIN QUERY PLAN
SELECT id, status, total_cents, created_at
FROM orders
WHERE tenant_id = 42 AND status = 'paid' AND deleted_at IS NULL
ORDER BY created_at DESC, id DESC
LIMIT 21;
```

Look for `SEARCH orders USING INDEX orders_tenant_status_created_id_idx (tenant_id=? AND status=? AND created_at>?)` and no `USE TEMP B-TREE FOR ORDER BY`. `SCAN orders` is a full table scan. `USING COVERING INDEX` means all selected columns came from the index.

Example index for the query above:

```sql
CREATE INDEX IF NOT EXISTS orders_tenant_status_created_id_idx
ON orders (tenant_id, status, created_at DESC, id DESC)
WHERE deleted_at IS NULL;
```

SQLite quirks:

- An index on `(tenant_id, created_at DESC)` can be scanned backwards for `ORDER BY tenant_id ASC, created_at ASC` only if direction is fully reversed; mixed directions need matching directions. With `id DESC` as a final tiebreaker, include it in the index and in the cursor predicate.
- `OR` across columns often prevents index use; rewrite as `UNION ALL` when needed.
- Affinity/cast mismatches (`WHERE tenant_id = '42'` on an INTEGER column) can still use the index in SQLite because of column affinity, but keep parameter types consistent across engines.
- Avoid `SELECT *` on wide tables with covering-index ambitions; it forces table lookups.
- Bulk load: create indexes **after** inserting large batches when building a fresh DB; for live DBs create indexes during low traffic (writes block).
- `.backup` / `VACUUM INTO` for backups (see the `backups` skill); never copy a live WAL database file directly.

## MongoDB

### Inspecting indexes and plans

```js
db.orders.getIndexes();

db.orders.find(
  { tenantId: ObjectId("..."), status: "paid", deletedAt: null }
).sort({ createdAt: -1, _id: -1 }).limit(21).explain("executionStats");
```

Look at `queryPlanner.winningPlan` (expect `IXSCAN` possibly under `FETCH`), `executionStats.totalKeysExamined`, `totalDocsExamined`, `nReturned`. For selective queries these should be close. If `totalDocsExamined >> nReturned`, the index is not covering the filter/sort well.

Also useful: `db.orders.aggregate([{ $indexStats: {} }])` for per-index usage (`accesses.ops`), `db.currentOp()` / `$indexStats` to identify unused indexes.

### Design notes

- **ESR rule:** Equality fields first, then Sort fields, then Range fields. Example: `{ tenantId: 1, status: 1, createdAt: -1, _id: -1 }` serves `{ tenantId, status }` + sort `{ createdAt: -1, _id: -1 }`.
- Sort direction and index direction must match (or be the exact inverse for a full reverse scan). Mixed sorts (`createdAt: -1, score: 1`) need the index declared with that direction pattern.
- `_id` is unique; append `_id` to sort specs for deterministic pagination and to the index if it's your final tiebreaker.
- Partial indexes: `{ partialFilterExpression: { deletedAt: null } }`; queries must include the predicate (e.g. `deletedAt: null`) to use the index. Great for soft deletes and sparse fields (`{ email: { $exists: true } }`).
- Case-insensitive uniqueness: use a collation on the index and query with the same collation:

```js
db.users.createIndex(
  { email: 1 },
  { unique: true, collation: { locale: "en", strength: 2 }, name: "users_email_ci_unique" }
);
// Query must also specify the collation:
db.users.findOne({ email: "A@Example.com" }).collation({ locale: "en", strength: 2 });
```

Alternatively store a normalized lowercase `emailLower` field and index it uniquely.

- Text indexes: one text index per collection; `$text` search; no leading-wildcard/trigram semantics. For substring/fuzzy/autocomplete use Atlas Search (Lucene) or a dedicated search engine.
- TTL indexes: `{ expireAfterSeconds: 0 }` on a Date field for sessions/tokens/OTP; TTL monitor runs roughly every 60 seconds, so expiry is not exact — still check expiry in code.
- Wildcard indexes (`{ "$**": 1 }`) are for unpredictable schemas; they are large and cannot cover all query shapes. Prefer explicit indexes for known fields.
- `$expr`, `$where`, `$regex` without anchored prefix, `$ne`, `$nin` (large arrays), and negations often cannot use indexes efficiently; design queries around equality/range prefixes.
- Sharding: for sharded clusters, indexes must include the shard key (or start with it) unless the query targets a single shard; unique indexes require the shard key prefix.

### Schema/migration examples

```js
// Mongoose
orderSchema.index(
  { tenantId: 1, status: 1, createdAt: -1, _id: -1 },
  {
    name: "orders_tenant_status_created_id",
    partialFilterExpression: { deletedAt: null },
  }
);
orderSchema.index({ customerId: 1 }, { name: "orders_customer_id" });
userSchema.index(
  { tenantId: 1, emailLower: 1 },
  { unique: true, name: "users_tenant_email_unique" }
);
```

```js
// Raw driver, idempotent migration
await db.collection("orders").createIndex(
  { tenantId: 1, status: 1, createdAt: -1, _id: -1 },
  {
    name: "orders_tenant_status_created_id",
    partialFilterExpression: { deletedAt: null },
  }
);
```

- `createIndex` uses an optimized build on modern MongoDB (4.2+); on replica sets, indexes built on a rolling basis and unique builds can fail on duplicates. Use `{ commitQuorum: "majority" }` / set the maintenance window appropriately for large collections.
- Removing an index: `db.orders.dropIndex("orders_customer_id")`; verify with `$indexStats` over a full business cycle first.
- Do not rely on Mongoose `autoIndex` in production: disable it and create indexes explicitly via migrations so builds are reviewed and not triggered on every app start.

### MongoDB keyset pagination query

```js
const page = await db.collection("orders").find({
  tenantId,
  status: "paid",
  deletedAt: null,
  $or: [
    { createdAt: { $lt: cursor.createdAt } },
    { createdAt: cursor.createdAt, _id: { $lt: cursor.id } },
  ],
}).sort({ createdAt: -1, _id: -1 }).limit(limit + 1).toArray();
```

The matching compound index `{ tenantId: 1, status: 1, createdAt: -1, _id: -1 }` with `partialFilterExpression: { deletedAt: null }` supports the filter, sort, and range. Note `deletedAt: null` matches documents where the field is `null` or missing, which is compatible with the partial filter expression. See the `pagination` skill for cursor validity and encoding.
