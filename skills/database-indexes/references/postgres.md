# Postgres indexes — deep dive

## Inspecting indexes

```sql
-- Indexes on a table with definitions and sizes
SELECT i.relname AS index_name,
       pg_size_pretty(pg_relation_size(ix.indexrelid)) AS size,
       pg_get_indexdef(ix.indexrelid) AS definition,
       ix.indisunique, ix.indisvalid,
       s.idx_scan, s.idx_tup_read, s.idx_tup_fetch
FROM pg_index ix
JOIN pg_class i ON i.oid = ix.indexrelid
JOIN pg_class t ON t.oid = ix.indrelid
LEFT JOIN pg_stat_user_indexes s ON s.indexrelid = ix.indexrelid
WHERE t.relname = 'orders'
ORDER BY i.relname;
```

```sql
-- Invalid indexes left behind by failed CONCURRENTLY builds
SELECT c.relname AS index_name, n.nspname AS schema
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT i.indisvalid;
```

```sql
-- Unused indexes (check stats reset time first; stats reset on crash/restart)
SELECT pg_postmaster_start_time(), stats_reset FROM pg_stat_database WHERE datname = current_database();

SELECT schemaname, relname AS table_name, indexrelname AS index_name,
       idx_scan, pg_size_pretty(pg_relation_size(indexrelid)) AS size
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelid NOT IN (SELECT conindid FROM pg_constraint WHERE contype IN ('p','u','x'))
ORDER BY pg_relation_size(indexrelid) DESC;
```

```sql
-- Missing foreign-key indexes: FK columns that are not the leading column of any index
SELECT conrelid::regclass AS table_name,
       a.attname AS fk_column,
       conname AS constraint_name
FROM pg_constraint c
JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) ON true
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
WHERE c.contype = 'f'
  AND NOT EXISTS (
    SELECT 1
    FROM pg_index i
    WHERE i.indrelid = c.conrelid
      AND i.indisvalid
      AND i.indkey[0] = k.attnum  -- FK column is the leading key
  )
ORDER BY 1, 2;
```

Note: a composite FK needs an index whose leading columns cover the FK columns in the same order. Review multi-column FKs manually.

```sql
-- Find exact duplicate indexes (same table, columns, opclasses, predicate)
SELECT indrelid::regclass AS table_name,
       array_agg(indexrelid::regclass) AS indexes,
       pg_get_indexdef(indexrelid) AS sample_definition
FROM pg_index
WHERE indisvalid
GROUP BY indrelid, indkey, indclass, indoption, pg_get_expr(indpred, indrelid), pg_get_indexdef(indexrelid)
HAVING count(*) > 1;
```

The query above only finds identical definitions; prefix-redundant indexes (`(a)` vs `(a, b)`) need manual review. Remember: a shorter index can still be needed if it is `UNIQUE`, has a different opclass/sort order, or is much smaller for hot lookups.

```sql
-- Top statements by total time (requires pg_stat_statements extension)
SELECT calls, round(total_exec_time) AS total_ms, round(mean_exec_time, 2) AS mean_ms,
       rows, left(query, 140) AS query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;
```

## Reading `EXPLAIN (ANALYZE, BUFFERS)`

```sql
EXPLAIN (ANALYZE, BUFFERS, VERBOSE)
SELECT id, status, total_cents, created_at
FROM orders
WHERE tenant_id = '...' AND status = 'paid' AND deleted_at IS NULL
ORDER BY created_at DESC, id DESC
LIMIT 21;
```

What to look for:

- `Index Scan using orders_tenant_status_created_id_idx` → index used for both filter and order; no separate `Sort` node.
- `Index Only Scan` → all needed columns come from the index (Postgres 11+ `INCLUDE`); heap fetches depend on the visibility map being up to date.
- `Bitmap Index Scan` + `Bitmap Heap Scan` → often good for medium selectivity or combining indexes (`BitmapAnd`/`BitmapOr`).
- `Seq Scan` on a large table with a selective filter → suspicious; check stats, type casts, function on the column, or missing index.
- `Rows Removed by Filter: 48000` → index is not selective enough or column order is wrong.
- `Sort Method: external merge Disk: ...` → sort spilled to disk; the index did not satisfy the `ORDER BY`.
- `actual rows` far from `rows` (estimates) → stale stats or correlated columns; run `ANALYZE`, consider `CREATE STATISTICS` for correlated columns.
- `Buffers: shared hit=... read=...` → I/O cost. Compare before/after on the same data.
- `loops=` in nested loops → per-loop cost; an index on the inner join key is essential.

For write statements (`INSERT/UPDATE/DELETE ... RETURNING`), wrap in `BEGIN; EXPLAIN (ANALYZE, BUFFERS) ...; ROLLBACK;` on a safe environment, or use a clone. Never run `EXPLAIN ANALYZE` on a production write path.

## Index types and when to use them

| Type | Use for | Notes |
|---|---|---|
| B-tree (default) | Equality, range, sorting, `IN`, `LIKE 'prefix%'` with appropriate operator class | Supports `ASC`/`DESC`, `NULLS FIRST/LAST`, multicolumn, partial, expression, `INCLUDE` |
| Hash | Equality only | Rarely better than B-tree; not for range/sort. Prisma supports `type: Hash` |
| GIN | `jsonb` containment, arrays, full-text `tsvector`, `pg_trgm` `ILIKE`/regex | Larger and slower to update; fast for multi-value lookups. `jsonb_path_ops` is smaller/faster for `@>` only |
| GiST | Geometry/range types, exclusion constraints, trigram KNN, full-text ranking | Lossy index; often needs recheck |
| SP-GiST | Non-balanced structures (e.g., phone prefixes, some text search) | Niche; Prisma supports `type: SpGist` |
| BRIN | Huge append-only tables with physically correlated ranges (timestamps, monotonic IDs) | Tiny index, block-range granularity; not for point lookups |
| HNSW / IVFFlat (pgvector) | Approximate nearest-neighbor vector search | HNSW: `USING hnsw (embedding vector_cosine_ops)` for `ORDER BY embedding <=> $1`; use the opclass matching your distance operator (`vector_l2_ops`, `vector_ip_ops`) |

### Examples

```sql
-- Composite list index with partial predicate (query must include deleted_at IS NULL)
CREATE INDEX CONCURRENTLY IF NOT EXISTS orders_tenant_status_created_id_idx
ON orders (tenant_id, status, created_at DESC, id DESC)
WHERE deleted_at IS NULL;

-- Soft-delete-safe unique email, normalized at query time
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS users_email_active_uidx
ON users (lower(email))
WHERE deleted_at IS NULL;
-- Query: WHERE lower(email) = lower($1) AND deleted_at IS NULL

-- Foreign key index
CREATE INDEX CONCURRENTLY IF NOT EXISTS orders_customer_id_idx ON orders (customer_id);

-- Covering index for an index-only scan
CREATE INDEX CONCURRENTLY IF NOT EXISTS orders_tenant_created_cover_idx
ON orders (tenant_id, created_at DESC) INCLUDE (status, total_cents)
WHERE deleted_at IS NULL;

-- JSONB containment (supports @>, ?, ?|, ?& only; not ->> equality)
CREATE INDEX CONCURRENTLY IF NOT EXISTS products_attrs_gin_idx
ON products USING GIN (attrs jsonb_path_ops);
-- Query: SELECT ... FROM products WHERE attrs @> '{"color":"red"}';

-- Case-insensitive contains / fuzzy search
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX CONCURRENTLY IF NOT EXISTS products_name_trgm_idx
ON products USING GIN (name gin_trgm_ops);
-- Query: WHERE name ILIKE '%widget%';  (also helps similarity % / <->)

-- Full-text search: index expression must match the query expression
CREATE INDEX CONCURRENTLY IF NOT EXISTS posts_search_idx
ON posts USING GIN (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(body, '')));
-- Query: WHERE to_tsvector('english', coalesce(title, '') || ' ' || coalesce(body, '')) @@ websearch_to_tsquery('english', $1)

-- Better alternative: stored generated column + index
ALTER TABLE posts ADD COLUMN search tsvector
  GENERATED ALWAYS AS (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(body, ''))) STORED;
CREATE INDEX CONCURRENTLY IF NOT EXISTS posts_search_tsv_idx ON posts USING GIN (search);

-- BRIN for large append-only events
CREATE INDEX CONCURRENTLY IF NOT EXISTS events_created_at_brin ON events USING BRIN (created_at);

-- pgvector HNSW (cosine)
CREATE INDEX CONCURRENTLY IF NOT EXISTS embeddings_hnsw_cosine_idx
ON embeddings USING hnsw (embedding vector_cosine_ops);
-- Query: ORDER BY embedding <=> $1 LIMIT 10; (set hnsw.ef_search for recall/latency tradeoff)
```

Notes:

- `to_tsvector(regconfig, text)` with a constant regconfig is immutable, so the expression index is allowed. `to_tsvector(text)` without a config is not immutable in the same way across configurations — use the two-argument form.
- For `jsonb` general queries (`@>`, `?`, `?|`, `?&`) use default `jsonb_ops` (GIN). For only `@>` use a smaller/faster `jsonb_path_ops` index. For `attrs->>'key' = 'value'` create an expression index on `(attrs->>'key')` instead; GIN does not serve that.
- Partial unique index + `ON CONFLICT`: if you want `INSERT ... ON CONFLICT (lower(email)) WHERE deleted_at IS NULL DO NOTHING`, the conflict target must match the index expression/predicate.
- `NULLS`: default is `ASC NULLS LAST`, `DESC NULLS FIRST`. If you query `ORDER BY created_at DESC NULLS LAST`, create the index with `created_at DESC NULLS LAST` or make the column `NOT NULL`.

## Safe migration patterns

```sql
-- 1. Run OUTSIDE a transaction (e.g. dedicated migration file with no BEGIN/COMMIT)
CREATE INDEX CONCURRENTLY IF NOT EXISTS orders_tenant_created_id_idx
ON orders (tenant_id, created_at DESC, id DESC);

-- 2. Check validity. If invalid (failed build), drop and retry.
SELECT indisvalid FROM pg_index WHERE indexrelid = 'orders_tenant_created_id_idx'::regclass;
DROP INDEX CONCURRENTLY IF EXISTS orders_tenant_created_id_idx;
```

- `CREATE INDEX CONCURRENTLY` takes longer and waits on long-running transactions; set a `lock_timeout`/`statement_timeout` appropriate to your migration runner so a stuck build fails fast and is retried.
- `CREATE UNIQUE INDEX CONCURRENTLY` cannot be used to add a `UNIQUE` constraint directly; create the unique index concurrently, then (optional) `ALTER TABLE ... ADD CONSTRAINT ... UNIQUE USING INDEX ...`.
- `DROP INDEX CONCURRENTLY` also cannot run in a transaction block. It takes `SHARE UPDATE EXCLUSIVE` locks and waits for old snapshots. Do not use `DROP INDEX CONCURRENTLY` for indexes backing unique/primary constraints.
- Adding a `CHECK`/`NOT NULL` constraint on a large table has its own locking behavior; not an index concern, but check Postgres version-specific `NOT VALID` + `VALIDATE CONSTRAINT` patterns.

### Alembic / SQLAlchemy

```python
from alembic import op
import sqlalchemy as sa

def upgrade():
    with op.get_context().autocommit_block():
        op.create_index(
            "orders_tenant_status_created_id_idx",
            "orders",
            ["tenant_id", "status", sa.text("created_at DESC"), sa.text("id DESC")],
            postgresql_concurrently=True,
            postgresql_where=sa.text("deleted_at IS NULL"),
        )
```

For advanced expressions, `op.execute("CREATE INDEX CONCURRENTLY ...")` inside `autocommit_block()` is clearer.

### Prisma Migrate

Prisma Migrate does not emit `CONCURRENTLY` for you. For a populated production table, create a migration directory manually (or edit the generated SQL) so the migration contains only the `CREATE INDEX CONCURRENTLY ...` statement and is not wrapped in a transaction by your deploy step. Partial and expression indexes that the schema cannot express can also live in a hand-written SQL migration; verify that later `prisma migrate dev` runs do not try to drop them (introspect/rename the migration history accordingly).

### Django

```python
from django.db import migrations, models
from django.contrib.postgres.operations import AddIndexConcurrently

class Migration(migrations.Migration):
    atomic = False
    dependencies = [("shop", "0007_previous")]
    operations = [
        AddIndexConcurrently(
            model_name="order",
            index=models.Index(
                fields=["tenant", "status", "-created_at", "-id"],
                name="order_tenant_status_idx",
                condition=models.Q(deleted_at__isnull=True),
            ),
        ),
    ]
```

### Rails

```ruby
class AddOrdersListIndex < ActiveRecord::Migration[7.1]
  disable_ddl_transaction!

  def change
    add_index :orders,
              [:tenant_id, :status, :created_at, :id],
              name: "orders_tenant_status_created_id_idx",
              where: "deleted_at IS NULL",
              algorithm: :concurrently
  end
end
```

Rails supports `order: { created_at: :desc, id: :desc }` when using the `add_index` options hash; combined with `where:` and `algorithm: :concurrently` works on Postgres.

## Statistics and planner knobs

- `ANALYZE orders;` after bulk loads or large deletes; autovacuum normally keeps stats fresh.
- Extended statistics for correlated columns:

```sql
CREATE STATISTICS orders_tenant_status_stats (dependencies, ndistinct)
ON tenant_id, status FROM orders;
ANALYZE orders;
```

- `SET enable_seqscan = off;` is a diagnostic tool to compare plan shapes — never a production fix.
- `SET LOCAL` inside a transaction for session tuning; don't change global planner settings to hide missing indexes.
- Very large tables: consider partitioning (by range on time or by tenant hash) when single-table indexes no longer fit in memory or maintenance (VACUUM, index rebuilds) becomes unmanageable. Partitioning adds complexity; measure first.
- HOT updates: indexing fewer columns and keeping fillfactor lower where appropriate lets Postgres do HOT updates (no new index entries) when updated columns are not indexed.
