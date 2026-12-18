# Stack blueprints

How the production baseline maps onto common stacks. These are starting points, not rigid rules: reuse what the project already uses. Always load the dedicated skill for the concern you are implementing.

## Next.js / React + Postgres (Vercel, Neon, Supabase, RDS)

| Concern | Default implementation |
|---|---|
| Data + indexes | Drizzle or Prisma against Postgres; add composite indexes in schema + migration; FK indexes; inspect `EXPLAIN (ANALYZE, BUFFERS)` |
| Pagination | Route Handlers / Server Actions returning `{ items, nextCursor }`; keyset on `(created_at, id)`; TanStack Query `useInfiniteQuery` or URL search params for server-rendered lists |
| Images | `next/image` or `<picture>` with a CDN; upload direct to S3/R2/Cloudinary via presigned/signed request; `sharp` worker or provider transforms |
| Caching | Public pages: `s-maxage` + `stale-while-revalidate` or explicit Next.js revalidation; `fetch` is **not** cached by default in current Next.js (verify version); authenticated data: `private, no-store`; Redis (Upstash) only for measured hot reads |
| Sentry | `@sentry/nextjs`; client/server/edge config + `instrumentation.ts` + `onRequestError`; `withSentryConfig` from `@sentry/nextjs/config`; CI `SENTRY_AUTH_TOKEN` |
| Backups | Neon/Supabase PITR window or RDS automated backups + cross-region copy; S3/R2 versioning + replication or backup bucket; restore test into a branch/temp DB |

Pitfalls: Server Components calling `headers()`/`cookies()` become dynamic; check bundle for leaked server env vars; Next.js image optimizer does not replace a CDN for user uploads; Vercel function payload/body limits.

## Expo / React Native + Supabase (or custom API)

| Concern | Default implementation |
|---|---|
| Data + indexes | Supabase Postgres with RLS; indexes for every policy/filter/sort; composite `(user_id, created_at desc, id desc)` |
| Pagination | Prefer an RPC/API returning keyset pages; PostgREST `range` offset only for small lists; `useInfiniteQuery`; `FlashList`/`FlatList` with `onEndReached` guarded by `hasNextPage && !isFetchingNextPage` |
| Images | `expo-image` with sized CDN URLs, `cachePolicy="memory-disk"`, `blurhash` placeholder, `contentFit`; upload direct via signed URL or Supabase Storage; transform/resize via provider |
| Caching | HTTP cache on API; device cache via TanStack Query persistence/AsyncStorage/MMKV for non-sensitive data; never cache tokens in plaintext; stale times reasoned per screen |
| Sentry | `@sentry/react-native`; Expo plugin `@sentry/react-native/expo`; `Sentry.wrap(RootLayout)`; EAS env `SENTRY_AUTH_TOKEN`; test with a Release build |
| Backups | Supabase PITR/daily backups on paid tiers (verify current plan); Storage versioning / second bucket; export auth users; restore test |

Pitfalls: service-role key must never ship in the mobile bundle; RLS policies are only as good as their indexes; camera photos are HEIC/large; offline mutation conflicts; Sentry native crashes need a release build, not Expo Go.

## MERN / Node API + MongoDB Atlas + S3/CloudFront + Redis

| Concern | Default implementation |
|---|---|
| Data + indexes | Mongoose schemas; compound indexes using ESR (equality, sort, range); unique indexes; `explain("executionStats")`; avoid `$where` and unbounded `$in` |
| Pagination | Cursor on `(createdAt, _id)` with range query + matching compound index; skip/limit only for small admin tables |
| Images | Presigned S3 PUT with size/type conditions → Lambda/worker (`sharp`) → derivatives in S3 → CloudFront with immutable cache headers; never buffer uploads in the API process |
| Caching | CDN for public GETs; Redis cache-aside for expensive aggregations; cache keys with tenant/scope; invalidate after writes; Redis outage falls back to Mongo |
| Sentry | `@sentry/node` loaded via `--import ./instrument.js` before app code; `@sentry/react` on frontend with Vite plugin source maps; `mongooseIntegration` automatic |
| Backups | Atlas continuous cloud backups/PITR + restore to a temp cluster; S3 versioning + cross-region replication; backup bucket in a separate account |

Pitfalls: document validation is not authorization; Mongo `$lookup` across tenants; regex searches unindexed; unbounded arrays; no unique constraint on email/slug; Redis without TTL causing memory pressure.

## Django / Rails / Laravel + managed MySQL or Postgres

| Concern | Default implementation |
|---|---|
| Data + indexes | Django `Meta.indexes` / `db_index`; Rails `add_index`; Laravel `$table->index([...])`; migrations with concurrent index creation where supported |
| Pagination | DRF `CursorPagination` (stable `ordering` required) over `PageNumberPagination` for large sets; Rails `limit`/`offset` or `cursor` pagination gems; Laravel `cursorPaginate()` |
| Images | ActiveStorage/Shrine, Spatie Media Library, or direct presigned upload → object storage → CDN; generate variants in background job |
| Caching | Django cache framework / `cache_page` (careful with cookies/auth); Rails `fresh_when`/`stale?` + fragment caches; Laravel cache + response cache; Redis when multi-instance |
| Sentry | `sentry-sdk` (Django/Flask/FastAPI integrations), `sentry-ruby`, `sentry-laravel`; configure `data_collection` / `send_default_pii: false`; upload debug symbols for native extensions if needed |
| Backups | Managed PITR + snapshots; job/Docker volume uploads to object storage; runbook and restore test |

Pitfalls: auto-increment page numbers still need unique ordering; `cache_page` leaking cookies; N+1 queries hiding index problems; media on ephemeral container disks; default ORM schema without FK indexes.

## Go or Rust API + Postgres + Redis + S3

| Concern | Default implementation |
|---|---|
| Data + indexes | sqlc/sqlx/sqlmigrations or Diesel/sqlx migrations; explicit SQL indexes; `EXPLAIN (ANALYZE, BUFFERS)`; `pgx` pooling |
| Pagination | Keyset SQL with `(created_at, id) < ($1, $2)`; validate cursor struct server-side; `limit+1` for `hasMore` |
| Images | Presigned upload endpoint → background worker (Go `imaging`/libvips bindings or Rust `image` crate) → S3 + CDN; validate magic bytes and dimensions |
| Caching | HTTP cache middleware/CDN; Redis client with timeouts and singleflight (`golang.org/x/sync/singleflight` or equivalent); never cache errors |
| Sentry | `sentry-go` or `sentry` Rust crate; init at main; release from build var; scrub request data |
| Backups | Managed PITR or `pgBackRest`/WAL-G with object storage; S3 versioning/replication; automated restore drill |

Pitfalls: unbounded goroutine fan-out per request; missing context timeouts; caching DB handles across tenants; error wrapping losing stack context; ignoring `rows.Err()`.

## SQLite / local-first / edge SQLite

| Concern | Default implementation |
|---|---|
| Data + indexes | Composite indexes matching queries; `WITHOUT ROWID` only for narrow hot tables; `PRAGMA foreign_keys = ON`; unique indexes incl. partial unique indexes |
| Pagination | Keyset on `(created_at, id)` or `rowid` with `LIMIT ?`; avoid huge `OFFSET`; WAL mode for concurrent readers |
| Images | Local pixel/file size limits; production uploads go to object storage + CDN (SQLite stores only metadata); never store base64 blobs in SQLite rows for large photos |
| Caching | HTTP/CDN caching for static and public read APIs; SQLite page cache is already a cache; avoid duplicate app cache layers |
| Sentry | Client SDK + server/edge function SDK (`@sentry/cloudflare`, `@sentry/node`, etc.); note serverless request-scoped init patterns |
| Backups | Litestream (continuous replication to S3-compatible storage) and/or `sqlite3 .backup`/`VACUUM INTO` on schedule; restore to a fresh database and verify integrity (`PRAGMA integrity_check`) |

Pitfalls: single writer (write serialization), raw file copies of a live DB with WAL, ephemeral filesystems, no multi-instance sharing without replication.

## Connectors (optional — only when the app uses them)

Full rules, security wrapper, and per-connector references live in the `app-connectors` skill.

| Connector | Typical stack fit | Default wiring |
|---|---|---|
| Firecrawl | Research/RAG ingestion in Node or Python APIs | Server-side client module; scrape/search sync, crawl/extract async with polling or webhook; `maxAge` caching; per-user caps |
| Exa | Agents, semantic search, content retrieval | Server-side client; capped `numResults`; `maxAgeHours` caching; cite sources; never expose key |
| PostHog | Web/mobile product analytics, flags, experiments, replay, errors | Public project token in `instrumentation-client.ts`; `posthog-node` on server; reverse proxy + CSP; `identify`/`reset` lifecycle; replay masking; local flag evaluation with server-only `secretKey` and safe defaults |
| Playwright | E2E tests for any web app | Auth setup project + `storageState`; web-first locators; CI artifacts (trace/report); `forbidOnly`; never target production accounts |
| Composio | Agents needing user-scoped OAuth apps and tools | Sessions per internal user ID; toolkit allowlist + approval for writes; signed webhook verification with idempotency; audit log |
