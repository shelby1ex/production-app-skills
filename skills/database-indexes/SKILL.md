---
name: database-indexes
description: "Design, add, and verify database indexes for app queries, list endpoints, joins, filters, sorting, and uniqueness. Covers Postgres, MySQL, SQLite, MongoDB, Prisma, Drizzle, TypeORM, Django, Rails, Laravel, and SQLAlchemy; composite index column order, partial/covering/expression and vector indexes, safe concurrent migrations, EXPLAIN analysis, and unused-index cleanup. Use when adding queries or migrations, fixing slow lists, or auditing database performance."
---

# Database Indexes

Indexes exist to serve **queries**, not columns. Start from the access paths the app actually executes, add the smallest set of indexes that makes them fast, prove it with a query plan, and remove indexes nothing uses.

## Core rules

1. **One index per real query shape.** Equality filters first, then range/sort columns, then the unique tiebreaker used for pagination. Order matters: `(tenant_id, status, created_at)` serves `tenant_id` + `status` + `created_at`; `(created_at, tenant_id)` does not.
2. **Index every foreign key** (Postgres does not do this automatically) and every column used in `JOIN ... ON` unless already covered by another index's left prefix.
3. **Lists need matching composite indexes.** A list endpoint with filter + sort + cursor needs an index whose leading columns are the filters and whose remaining columns match the sort/cursor order — including `DESC` directions when the database requires it.
4. **Uniqueness belongs in the database.** Use unique indexes/constraints for emails, slugs, `(tenant_id, external_id)`, etc. For soft deletes, use a partial unique index `WHERE deleted_at IS NULL`.
5. **Do not guess selectivity.** Verify on realistic data; a sequential scan is correct for small tables. Do not add indexes for columns that are never filtered, sorted, or joined on.
6. **Every index costs writes and storage.** Prefer 3–6 well-chosen indexes over 20 speculative ones. Drop redundant/unused indexes.

## Workflow

### 1. Inventory the access paths

Find every collection/read path and normalize its "shape": table, equality predicates, range predicates, sort order, joins, selected columns, expected rows per call.

- Search code for ORM list calls (`findMany`, `where`, `orderBy`, `.filter(`, `paginate`, `limit`), raw SQL, and join/lookup code.
- For existing apps, add real workload evidence: slow query log, Postgres `pg_stat_statements`, MySQL performance_schema, Mongo profiler/`$indexStats`, SQLite `.eqp on` / `EXPLAIN QUERY PLAN`.
- Include background jobs, admin tables, exports, webhooks, and "counts" — they are easy to miss.

### 2. Inspect existing indexes before designing new ones

- A leading-prefix index already serves some queries: `(a, b)` covers `WHERE a = ?` and `WHERE a = ? AND b = ?`, but not `WHERE b = ?`.
- Look for exact duplicates, prefix-redundant indexes, and duplicate unique constraints. Drop the redundant one (usually the shorter).
- Use the engine-specific inspection queries in `references/postgres.md` or `references/mysql-sqlite-mongodb.md`.

### 3. Design each index

| Query shape | Index pattern (Postgres example) |
|---|---|
| `WHERE tenant_id = $1 ORDER BY created_at DESC LIMIT 20` | `(tenant_id, created_at DESC, id DESC)` |
| `WHERE tenant_id = $1 AND status = 'paid' ORDER BY created_at DESC` | `(tenant_id, status, created_at DESC, id DESC)` — filters first, then sort |
| `WHERE tenant_id = $1 AND created_at >= $2` (range on time, no sort) | `(tenant_id, created_at)` |
| Keyset next page: `WHERE tenant_id = $1 AND (created_at, id) < ($2, $3) ORDER BY created_at DESC, id DESC` | `(tenant_id, created_at DESC, id DESC)` |
| `WHERE customer_id = $1` (FK lookup) or `JOIN ... ON customer_id` | `(customer_id)` unless already the left prefix of another index |
| Active rows only: `WHERE deleted_at IS NULL AND tenant_id = $1` | Partial index `... WHERE deleted_at IS NULL` and repeat the predicate identically in queries |
| Unique active email (case-insensitive) | `UNIQUE (lower(email)) WHERE deleted_at IS NULL`; query with the same `lower(email)` expression |
| `WHERE attrs @> '{"color":"red"}'` on `jsonb` | `USING GIN (attrs jsonb_path_ops)` |
| `WHERE name ILIKE '%widget%'` | `pg_trgm` extension + `USING GIN (name gin_trgm_ops)` |
| Full-text search `@@ to_tsquery(...)` | GIN on `to_tsvector(...)` matching the query expression exactly (or a stored generated column) |
| Similarity search `ORDER BY embedding <=> $1 LIMIT 10` | `USING hnsw (embedding vector_cosine_ops)` (pgvector) |
| Append-only huge table range scans (`events` by `created_at`) | `USING BRIN (created_at)` — tiny index, coarse; not for point lookups |

Column-order rules:

- **Equality → range → sort → tiebreaker.** Columns compared with `=` go first (any order among equality columns is usually fine; put the most selective or most reused first when in doubt).
- Only one range column benefits from index ordering; columns after a range/sort column generally cannot be used for further lookups (they can still be included for index-only scans).
- **Sort direction matters for mixed-direction queries.** If the query is `ORDER BY a DESC, b ASC`, create the index with matching directions. Postgres can scan a B-tree backwards for a fully reversed order, but not mixed orders. For `ORDER BY a DESC, b DESC`, a plain `(a, b)` index can be scanned backwards, but matching `(a DESC, b DESC)` is clearer and required in more cases.
- **Always add a unique tiebreaker** (`id`) as the final sort column so pagination is deterministic.
- **Include only what helps:** Postgres `INCLUDE (col)` enables index-only scans for payload columns; wide included columns bloat the index. MySQL InnoDB secondary indexes already contain the primary key; use a composite covering index deliberately.
- **Expression indexes only help when the query repeats the expression.** `lower(email)` index is unused by `WHERE email = $1` (unless the column collation is already case-insensitive).
- **MongoDB uses ESR:** Equality, Sort, Range — with sort directions matching the query.

### 4. Write a safe migration

- **Postgres:** use `CREATE INDEX CONCURRENTLY IF NOT EXISTS ...` on any populated production table. It cannot run inside a transaction block — use a dedicated non-transactional migration. If it fails it leaves an `INVALID` index; check `pg_index.indisvalid` and drop/recreate. `CREATE UNIQUE INDEX CONCURRENTLY` fails if duplicates exist; clean data first.
- **MySQL 8:** prefer `ALGORITHM=INPLACE, LOCK=NONE` for secondary indexes; verify support and test on a production-sized copy. For very large busy tables use `pt-online-schema-change` or `gh-ost` rather than a blocking DDL.
- **SQLite:** `CREATE INDEX IF NOT EXISTS ...`; writes block during creation, so keep migrations short and test on a real-sized DB. No `CONCURRENTLY`.
- **MongoDB:** create indexes with the driver/`createIndexes` migration; on replica sets use a rolling maintenance window for large builds. Unique indexes fail on existing duplicates.
- **Two-step removal:** before dropping an index, confirm it is unused over a representative window (include a full business cycle, e.g. month-end jobs). Remove query usage first, deploy, observe, then drop. Do not add a new index and drop the presumed replacement in the same deploy without plan evidence.
- Run migrations as committed files; never create indexes ad hoc in production consoles.

### 5. Verify with real query plans

Use `EXPLAIN` / `ANALYZE` on the exact production SQL and realistic parameters. Do not accept "looks indexed."

- **Postgres:** `EXPLAIN (ANALYZE, BUFFERS) SELECT ...;` Look for `Index Scan`, `Index Only Scan`, or `Bitmap Index Scan`; compare `rows=` estimate to `actual rows=`; check for large `Sort Method: external merge` (disk spill); keep `rows removed by filter` low.
- **MySQL 8.0.18+:** `EXPLAIN ANALYZE SELECT ...;` — check `type` (`ref`/`range`/`const`/`eq_ref` good; `ALL` = full scan), `key`, `rows`, `filtered`, `Using index`.
- **SQLite:** `EXPLAIN QUERY PLAN SELECT ...;` — look for `SEARCH ... USING INDEX` (or `USING COVERING INDEX`), avoid `SCAN` on large tables, watch `USE TEMP B-TREE FOR ORDER BY`.
- **MongoDB:** `db.collection.find(...).explain("executionStats")` — winning plan should be `IXSCAN`, `totalKeysExamined` and `totalDocsExamined` should be close to `nReturned`.

A sequential/full scan is not automatically a bug: on a 200-row table or when most rows match, it can be optimal. Judge by plan cost, rows examined, and latency at production-like volume.

Common reasons an index is ignored:

- Function/cast on the column (`WHERE date(created_at) = ...`), type mismatch (text parameter vs `uuid`/`bigint` column), or collation mismatch.
- Leading wildcard `LIKE '%term%'` (needs trigram/FTS), or `OR` across different columns; rewrite as `UNION ALL`.
- Stats out of date or selectivity estimate off; run `ANALYZE` (Postgres) / `ANALYZE TABLE` (MySQL) / `ANALYZE` (SQLite).
- Partial index predicate not repeated in the query (`WHERE deleted_at IS NULL` missing).
- Query needs a different column order than the index provides.

### 6. Clean up and maintain

- Re-run usage stats after a representative window; drop unused indexes and exact/prefix duplicates.
- Rebuild/reindex only with evidence of bloat; routine `REINDEX` is rarely needed.
- Update stats after bulk data loads (`ANALYZE table;` in Postgres, `ANALYZE TABLE` in MySQL, `ANALYZE` in SQLite).
- Record the index rationale next to the schema or migration when it is non-obvious.

## ORM quick reference

Exact snippets for Prisma, Drizzle, TypeORM, Django, Rails, Laravel, SQLAlchemy/Alembic, and Mongoose live in `references/orm-recipes.md`. Key points:

- ORM schema files are the source of truth; indexes belong in schema + generated/committed migration, not only in a manual SQL console.
- If the ORM cannot express `CONCURRENTLY`, partial predicates, expression indexes, or `DESC`/`NULLS` ordering, add a raw SQL migration or customize the generated migration instead of settling for a weaker index.
- Keep migration tool transaction settings in mind: `CREATE INDEX CONCURRENTLY` needs to run outside a transaction.
- After generating a migration, read the SQL. If it creates an index on a large existing table without `CONCURRENTLY`, fix it before merging.

## Definition of done

- [ ] Every list/filter/sort/join access path has an index whose leading columns match the predicates/sort, verified with realistic data.
- [ ] Composite indexes include the pagination tiebreaker; sort directions match the query.
- [ ] All foreign keys are indexed or covered by an existing index's left prefix.
- [ ] Unique constraints enforce natural keys; soft-deleted rows handled with partial unique indexes where needed.
- [ ] Migration is committed and safe for a populated table (concurrent/online where supported).
- [ ] `EXPLAIN`/`EXPLAIN ANALYZE`/`explain()` evidence gathered for the top query shapes; no unexplained full scans on large tables.
- [ ] No exact or prefix-duplicate indexes; unused indexes identified for later removal.
- [ ] Bulk data loads are followed by stats updates.

## Anti-patterns

- Adding an index on every column "just in case".
- Single-column indexes on each filter when the query filters and sorts on several columns together.
- Forgetting the `ORDER BY` columns or direction in the index.
- Indexing `created_at` alone for a multi-tenant list, then wondering why the planner still sorts.
- Relying on `LIKE '%...%'` with a B-tree index.
- Wrapping the column in a function in the query but creating a plain index (or vice versa).
- Adding `CONCURRENTLY` index creation inside a transactional migration and breaking deploys.
- Dropping an index in the same release that stops using it.
- Leaving an `INVALID` Postgres index in place after a failed concurrent build.
- Hiding an authorization bug behind an index: indexes make scoped queries fast, they do not enforce tenant isolation.

## References

- [references/postgres.md](references/postgres.md) — query plans, index types, inspection/maintenance queries, safe migration patterns.
- [references/mysql-sqlite-mongodb.md](references/mysql-sqlite-mongodb.md) — engine-specific index design, plans, and pitfalls.
- [references/orm-recipes.md](references/orm-recipes.md) — schema/migration snippets per ORM and framework.
