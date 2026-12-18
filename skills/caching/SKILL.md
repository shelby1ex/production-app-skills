---
name: caching
description: "Design, implement, and audit safe multi-layer caching for any app: HTTP/CDN Cache-Control headers, ETags, Redis/Memcached application caches, in-process caches, and framework data caches (Next.js Cache Components, TanStack Query, Rails, Django, Laravel, Express/Fastify/NestJS). Covers cache keys and tenant/user scoping, TTLs, invalidation after commit, versioned keys and tags, single-flight and stampede protection, stale-while-revalidate, negative caching, and graceful degradation when the cache is down. Use when adding caching, fixing stale or leaked data, or reducing latency and load."
---

# Caching

Caching is a correctness problem disguised as a performance feature. Every cache entry must answer three questions before it is written: **what is the key**, **how long does it live**, and **what invalidates it**. If any answer is "it's fine", don't add the cache.

Caching has layers. Start at the edge/browser with HTTP headers (cheap, safe when scoped correctly), add a shared application cache only for measured expensive reads, and keep per-request/in-process caching for tiny hot lookups. Never let caching change who is allowed to see what.

## Non-negotiable rules

1. **Private data is never stored in a shared cache without scope.** Authenticated, per-user, or per-tenant responses get `Cache-Control: private, no-store` (or an app cache key that includes the tenant/user/role and all variant dimensions). A missing scope dimension in a key is a data leak, not a stale bug.
2. **Every key includes every dimension that changes the result:** resource identity, normalized parameters, tenant/owner/user when private, locale, currency, time zone (if rendered), role/permission tier, API/schema version, and format variant (`Accept`/`Accept-Language`). If two requests can return different bodies, their keys must differ. When in doubt, include more.
3. **Every entry has a TTL and a size bound.** No infinite TTLs except immutable content-addressed values. Redis must have `maxmemory` + a deliberate eviction policy. In-process maps need a max size and LRU/expiry.
4. **Invalidate after the source of truth commits, never before.** Write to the DB, then delete/update the cache (or bump a version). Deleting first opens a race where a concurrent reader repopulates the old value. For multi-key dependencies, prefer versioned keys or tags over manual key lists.
5. **Cache misses must be cheap to recover from; cache outages must not take the app down.** Wrap shared cache calls so connection errors/timeouts fall back to the source of truth, log the failure, and never cache error responses.
6. **Never cache secrets, auth decisions, CSRF tokens, error pages, or 4xx/5xx responses** (unless deliberately negative-caching a 404 with a short TTL and no user-specific data).
7. **Beware the stampede.** A hot key expiring under load causes a thundering herd on the DB. Use single-flight/locking, stale-while-revalidate, TTL jitter, or probabilistic early refresh.
8. **Cache only what is measured or clearly expensive.** An indexed 2 ms query does not need Redis; adding it adds a network hop, an invalidation bug, and an outage mode. Look at query plans/timings first.

## Layer 1 — HTTP caching (always do this first)

Response headers are the cheapest, safest cache. Get them explicit on every route.

| Response type | Headers |
|---|---|
| Public, shared across users, can be slightly stale | `Cache-Control: public, s-maxage=300, stale-while-revalidate=60, stale-if-error=86400` |
| Public, immutable hashed asset | `Cache-Control: public, max-age=31536000, immutable` |
| Authenticated / personalized HTML or JSON | `Cache-Control: private, no-store` (or `private, no-cache` if you rely on ETag revalidation) |
| Static HTML with per-user header (shell + client fetch) | `Cache-Control: public, s-maxage=60, stale-while-revalidate=300` **only** if no user data is in the HTML |
| API mutation (POST/PUT/PATCH/DELETE) | No caching; `Cache-Control: no-store` on responses containing sensitive data |
| Error responses | `Cache-Control: no-store` |

- Prefer `s-maxage` (shared/CDN) + `max-age` (browser) when both should cache. `stale-while-revalidate` and `stale-if-error` let the CDN serve stale copies during revalidation or origin errors.
- Set `Vary` for anything negotiated at the same URL: `Vary: Accept-Encoding` is automatic at most CDNs; `Vary: Accept` for format negotiation; `Vary: Accept-Language` for translated HTML, or better, separate URLs by locale. Avoid `Vary: Cookie` on shared pages — it usually means your page isn't actually cacheable.
- Shared caches generally must not store responses to requests with `Authorization` unless the response explicitly allows it (RFC 9111). If a CDN is configured to cache authenticated API responses, it must include the auth identity/tenant in the cache key and you must be certain cross-tenant hits are impossible. For most apps: don't cache authorized requests at the CDN.
- Set `Set-Cookie` only on truly personalized responses; CDNs skip caching responses with `Set-Cookie` (or strip it), which silently kills hit rate.
- Conditional requests: emit strong `ETag` (hash of the representation) or `Last-Modified`; respond `304` to `If-None-Match`/`If-Modified-Since`. ETags save bandwidth for unchanged payloads; `no-cache` + ETag means "revalidate before use", not "don't store".
- CDN cache-key hygiene: normalize/strip tracking query params and cookies; only include params that change the response. Purge by URL/tag/surrogate key after content changes (Fastly surrogate keys, Cloudflare cache tags, CloudFront invalidation — invalidation is slow, prefer versioned URLs).
- Use `Age` and cache status headers (`x-cache`, `cf-cache-status`, `x-vercel-cache`, `via`) in smoke tests to prove shared caches actually hit.

Details, CDN examples, and edge cases: `references/http-cdn.md`.

## Layer 2 — Application cache (Redis / Memcached / managed)

Only after Layer 1, and only for specific measured hot reads (expensive aggregates, third-party API calls, permission lookups, rendered fragments).

### Choose a pattern

| Pattern | How | When |
|---|---|---|
| **Cache-aside (lazy)** | Read: get key → miss → query DB → `SET key value EX ttl` → return. Write: commit DB → `DEL key` (or bump version) | Default. Simple, resilient to cache outages |
| **Read-through** | Cache library loads from loader on miss | Same as cache-aside with library support |
| **Write-through** | Write DB and cache in the same path | Only with transactions/outbox; risk of cache containing uncommitted data — usually avoid |
| **Versioned keys** | Keep a `ver` counter per scope; key includes `v{ver}`; invalidation = `INCR ver` | Multi-key invalidation without scanning/deleting; old keys expire via TTL |
| **Tag-based invalidation** | Track tag → key sets (Redis sets) or provider tags (Next.js `cacheTag`) | Fine-grained invalidation, built into some frameworks |
| **Stale-while-revalidate** | Serve stale value, trigger one background refresh when past soft TTL | Hot keys where a few hundred ms of staleness is fine |
| **Write-behind** | Queue writes to DB asynchronously | Rare; durability and ordering are hard. Avoid unless you own the complexity |

### Key design

```
{app}:{env}:{resource}:{id}:{variant...}:v{schemaVersion}
```

Examples:

```
shop:prod:product:123:en:usd:v4                # public catalog item
shop:prod:tenant:42:user:7:permissions:v4      # private, scoped
shop:prod:feed:tenant:42:status:paid:cursor:abc:limit:20:v2
```

- Namespace by app + environment so staging and prod sharing a Redis never collide. Use separate Redis databases/instances where possible.
- Put the version at the end (or in a prefix that you bump) and include a schema version so a deploy that changes the cached shape doesn't deserialize old payloads.
- Private keys include tenant + user + role; if a permission changes, bump the user's permission version.
- Normalize inputs before building the key (sorted query params, lowercased enums, clamped limits) so logically identical requests hit the same entry.
- Redis Cluster: multi-key operations (MGET, pipeline across keys, Lua with several keys) require **hash tags** `{tenant:42}` to keep keys in the same slot. Prefer keys that share a tag per tenant.

### TTLs

- Short (10–60 s): feeds, counts, search results, anything where freshness matters visibly.
- Medium (5–30 min): product/catalog data, user profiles, third-party API responses, rendered fragments.
- Long (hours–days): reference data, config that changes rarely, `immutable` computations. Invalidate on change.
- Always add **jitter** (`ttl + random(0, 10%)`) to avoid synchronized expiry of many keys written together.
- Don't rely on TTL as the only invalidation mechanism for user-visible writes (users expect to see their own change immediately). TTL is a safety net for forgotten invalidations and bounded staleness.

### Invalidation

1. Commit the DB transaction first.
2. Then delete the cache key(s) or `INCR` the version. If the delete fails, retry (with backoff) or enqueue it; the TTL bounds the damage.
3. For relationships, prefer versioned keys: `user:{id}:ver` bumped on any change to the user, so every derived key (`user:{id}:v{n}:profile`, `...:permissions`) becomes unreachable at once. Old entries just expire.
4. **Delete-after-commit double delete:** a common race is a reader fetching the old DB value just before commit and writing it to cache just after your delete. Mitigate with a short delayed second delete (e.g., 500 ms–2 s) or a versioned key, or have readers only write if the value they read is from after the write (compare `updated_at`).
5. Do not enumerate/delete keys with `KEYS *` in production. Use explicit keys, version counters, tag sets, or `SCAN` with care.
6. When a cached object changes shape (deploy), bump a schema version in the key rather than trying to migrate cached JSON.

### Single-flight / stampede protection

When a hot key expires, 500 concurrent requests all miss and hit the DB. Options:

- **In-process single-flight:** one promise/`Future` per key per instance (`p-limit`-style map, Go `singleflight`). Simple, collapses load per instance.
- **Distributed lock:** `SET lock:{key} 1 NX EX 10`; winner recomputes, others wait/poll briefly or serve stale. Always set lock TTL and delete only if you own the token (Lua compare-and-delete).
- **Probabilistic early refresh (XFetch):** refresh before expiry with probability increasing as expiry approaches; no locks needed.
- **Stale-while-revalidate:** store `{value, softExpiry, hardExpiry}`; serve stale after `softExpiry` and refresh in the background; hard-expire at `hardExpiry`.
- **Background refresh job:** pre-warm known hot keys (home page, top tenants) before expiry.

Full Redis code patterns, Lua lock, and failure handling: `references/redis-patterns.md`.

### Cache stampede on cache outage

If Redis goes down, every request suddenly hits the DB. Make sure: timeouts on Redis calls are short (e.g., 50–200 ms), failures are caught and logged (not thrown to the user unless the cache is the only data source), and the DB connection pool can survive the extra load (or shed load with rate limits on expensive endpoints). A cache is not a primary datastore — never store only-in-cache data (queues, locks, sessions with no durable backing, job state) in a Redis instance configured as an LRU cache. Use separate Redis instances/roles for cache vs queues/sessions if possible.

## Layer 3 — Framework and client caches

### Next.js (App Router)

Next.js has changed caching defaults across versions — check the installed version before editing.

- **Next.js 16 with Cache Components (`cacheComponents: true`, default for new apps):** opt in per function/component with `"use cache"`, give it a lifetime with `cacheLife("hours")`, tag it with `cacheTag("posts")`, and invalidate tags after mutations:
  - `revalidateTag("posts", "max")` for stale-while-revalidate invalidation (recommended; second profile argument is required in Next 16),
  - `updateTag("posts")` in Server Actions when the user must immediately see their own write (read-your-own-writes),
  - `revalidatePath("/posts")` only when a whole route must refresh and tags don't fit.
  - `"use cache: private"` caches per-session/browser values derived from cookies/headers; `"use cache: remote"` uses a shared cache handler for cross-instance caching. Runtime values passed as arguments become part of the cache key — never capture a user id in a closure and expect it to be part of the key.
- **Previous model (without Cache Components):** `fetch` is **not cached by default** in Next.js 15+; opt in with `cache: "force-cache"` or `next: { revalidate: seconds, tags: [...] }`, and route segment `export const revalidate = 60` / `dynamic = "force-dynamic"`. Route Handlers are uncached by default; `unstable_cache` wraps non-fetch async work (legacy).
- Never cache user-specific data in a shared Next.js cache entry: read cookies/headers outside the `"use cache"` boundary and pass the user id/tenant as an argument, or use `"use cache: private"`.
- Client Router Cache and `staleTimes` are separate from server caching; `router.refresh()` / `revalidateTag` update client caches as documented.

### Client data cache (TanStack Query / SWR)

- Set `staleTime` deliberately (default `0` means refetch on mount). Use `gcTime` (v5; formerly `cacheTime`) for how long unused data stays.
- Query keys must include all parameters (filters, pagination cursor, tenant context) — same rule as server keys.
- On mutation: `invalidateQueries({ queryKey: ["posts"] })` with prefix keys, or `setQueryData` for optimistic updates with rollback on error.
- Don't cache per-user data in keys that lack the user id if the app can switch accounts without a full reload.

Framework recipes (Next.js, Express/Fastify/NestJS, Rails, Django, Laravel, TanStack Query): `references/frameworks.md`.

## Workflow

### 1. Inventory what is cached today

- Grep for `Cache-Control`, `cache`, `redis`, `memcached`, `lru`, `memoize`, `revalidate`, `use cache`, `expires`, `ETag`, `s-maxage`, `Vary`, `CDN`, `invalidate`, `purge`, `cacheKey`.
- List every cache: CDN rules, reverse-proxy (Nginx/Varnish), framework data cache, Redis/Memcached keys, in-process maps, client library. For each: key, TTL, invalidation, scope (public/private), owner.
- Look for leaks first: keys missing tenant/user, authenticated responses with `public`/`s-maxage`, shared cache storing responses that vary by cookies/headers, admin data in a public cache.

### 2. Pick the cache for the problem

- Public page/asset slow for everyone → HTTP/CDN cache (`s-maxage`, `stale-while-revalidate`), purge/tag on publish.
- Expensive query/API call per user → Redis cache-aside with a fully scoped key and TTL + invalidation.
- Same lookup repeated many times inside one request → `React.cache` / request-scoped memo, not Redis.
- Tiny immutable config per process → in-process cache with TTL, refreshed in background; no per-request Redis hop.
- Client navigation feeling slow → client query cache (`staleTime`), not server Redis.

### 3. Define the cache contract before coding

Write down: key format, scope, value shape + schema version, TTL (+ jitter), invalidation triggers, stampede protection, behavior on cache error, and where the DB commit happens relative to invalidation. Put it in a short comment above the cache helper or in the PR description.

### 4. Implement with failure isolation

- Cache helpers with typed get/set/delete, serialization (JSON/zod or msgpack), and metrics (`hit`, `miss`, `error`, `latency`).
- Wrap Redis commands with timeouts and catch failures; log to Sentry at a sampled/warn level, fall back to DB.
- On read: value present and parses → return; missing → load, set, return. On parse error: treat as miss, delete the corrupt key.
- On write: commit DB first, then invalidate; handle invalidation failure explicitly.

### 5. Test and measure

- Unit/integration: hit, miss, expiry, invalidation after update, corrupt value, Redis error fallback, concurrent misses (single-flight), tenant isolation.
- Verify headers with `curl -sI` for every response type; check CDN hit headers on a second request.
- Measure: cache hit ratio (target >90% for hot caches), p95 latency with/without hit, DB QPS reduction, Redis memory + evictions, stale-read reports from users.
- Load-test the "cache down" path once so you know what happens.

## Definition of done

- [ ] Every cacheable response has explicit `Cache-Control` (and `Vary` where negotiated); authenticated responses are `private, no-store`.
- [ ] Shared caches never contain a response with user-specific data; CDN cache keys exclude cookies/tracking params.
- [ ] Every Redis/app cache entry has a documented key format, TTL (with jitter), and invalidation trigger.
- [ ] Private keys include tenant/user/role; key normalization is tested.
- [ ] Invalidation happens after commit; versioned keys or tags are used for multi-key dependencies.
- [ ] Stampede protection exists for hot keys; TTLs are jittered.
- [ ] Cache errors fall back to the source of truth; no cached 4xx/5xx/auth responses; no secrets in cache.
- [ ] Redis has `maxmemory` + eviction policy appropriate to its role; queues/locks/long-lived state are not in an LRU cache.
- [ ] Cache hit/miss/error metrics exist; hit rate and latency verified.
- [ ] Tests cover hit/miss/invalidation/corruption/outage/tenant isolation.

## Anti-patterns

- Caching an authenticated endpoint with `Cache-Control: public` or at a CDN without user/tenant in the key.
- One Redis for cache + queues + sessions with `allkeys-lru` (locks and jobs silently evicted).
- `KEYS *` or `FLUSHALL` in production code/runbooks.
- Invalidating the cache before the DB commit.
- `TTL = -1` (no expiry) on mutable keys.
- Caching the *result of a failure* (null/empty/exception) for the full TTL, or caching 500s.
- Separate keys for the same logical value (`user:1` and `users:1`) invalidated inconsistently.
- Treating `no-cache` as `no-store` (or vice versa): `no-cache` stores + revalidates, `no-store` never stores.
- `Cache-Control: public` on responses that include a session cookie or `Authorization`-dependent body.
- Using `Vary: *` or `Vary: Cookie` on public pages.
- Recomputing on every request and calling it "caching" because Redis was added but never read.
- Relying on `Date.now()`/`Math.random()` inside a cached Next.js function without `io()`/`connection()`.
- Caching rendered HTML for a logged-in user and serving it to another user (full-page cache without session stripping).
- Forgetting the client cache: server invalidated but TanStack Query holds stale data for `gcTime` — invalidate client keys on mutation too.

## References

- [references/http-cdn.md](references/http-cdn.md) — header recipes, ETag/304 flows, CDN config (CloudFront, Cloudflare, Fastly, Vercel), purge/tags, authenticated caching pitfalls.
- [references/redis-patterns.md](references/redis-patterns.md) — cache-aside helper, versioned keys, tag invalidation, single-flight, Redis lock with Lua, stale-while-revalidate, eviction policies, failure isolation, metrics.
- [references/frameworks.md](references/frameworks.md) — Next.js (Cache Components + previous model), Express/Fastify/NestJS, Rails, Django, Laravel, TanStack Query/SWR.
- [references/review-checklist.md](references/review-checklist.md) — fast audit checklist for an existing codebase.
