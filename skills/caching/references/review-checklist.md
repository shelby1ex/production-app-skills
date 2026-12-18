# Caching Review Checklist

A fast, evidence-based audit for an existing codebase. Pair with the `full-codebase-audit` skill when doing a whole-app review.

## 1. Inventory (grep first)

```bash
# HTTP/CDN headers and directives
grep -rnE "Cache-Control|s-maxage|stale-while-revalidate|stale-if-error|Surrogate-Key|Cache-Tag|CDN-Cache-Control|Vary|ETag|If-None-Match|no-store|no-cache|immutable" \
  --include="*.ts" --include="*.tsx" --include="*.js" --include="*.py" --include="*.rb" --include="*.php" --include="*.conf" --include="*.yml" --include="*.yaml" .

# App caches
grep -rnE "redis|memcach|cache\.get|cache\.set|Cache::|Rails\.cache|fetch\(|@cache|cache_page|lru|LRU|memoize|node-cache|keyv|\"use cache\"|unstable_cache|cacheLife|cacheTag|revalidateTag|revalidatePath|updateTag|revalidate:" \
  --include="*.ts" --include="*.tsx" --include="*.js" --include="*.py" --include="*.rb" --include="*.php" .

# Client caches
grep -rnE "staleTime|gcTime|cacheTime|QueryClient|useQuery|useSWR|useInfiniteQuery|invalidateQueries|queryClient\.clear" --include="*.ts" --include="*.tsx" .
```

For every cache found, fill in: **layer** (browser/CDN/Nginx/framework/Redis/in-process/client), **key**, **scope** (public/tenant/user), **TTL**, **invalidation trigger**, **failure behavior**, **owner**. A cache you can't fill in is a finding.

## 2. Exposed or cross-user data (Critical)

- [ ] No route returns authenticated/personalized content with `Cache-Control: public` or no `Cache-Control` when a CDN or shared proxy could cache it.
- [ ] No CDN/proxy rule caches `/api/*` or HTML routes that read `Authorization`, session cookies, or `Set-Cookie` without auth in the cache key (most should bypass).
- [ ] App cache keys for private data include tenant + user (+ role/permission version when relevant) and every variant dimension (locale, currency, timezone, format).
- [ ] Two users/tenants with identical logical requests map to different literal keys (test or inspect keys in Redis/logs).
- [ ] Client data cache is cleared/scoped on logout and account switch (`queryClient.clear()`, SWR cache reset, per-user keys).
- [ ] Cached values don't contain secrets, full session objects, or unnecessary PII.
- [ ] `Vary` is absent (`Vary: *`, `Vary: Cookie`) or correct where responses are shared-cached.

## 3. Correctness and invalidation (High)

- [ ] Every mutable cached entry has a TTL (no `TTL = -1`/`rememberForever` on mutable data) **and** an invalidation path.
- [ ] Invalidation happens **after** the source-of-truth commit; failures are retried or queued (not silently dropped); TTL bounds the damage.
- [ ] Multi-key dependencies use versioned keys or tags rather than fragile manual delete lists.
- [ ] Read-your-own-writes paths (settings, profile, billing, admin edits) don't rely on a long TTL or SWR stale window; they are invalidated immediately or read fresh.
- [ ] Schema/shape changes bump a cache key version — no migration of cached JSON in place.
- [ ] Errors (4xx/5xx, timeouts, auth failures) are not stored with a normal TTL; negative caching only for public 404s with short TTL.
- [ ] ETag/304 logic varies by all inputs that change the body; no shared ETag across users.
- [ ] `"use cache"` / `unstable_cache` functions take all scope inputs (user/tenant/filters) as arguments/key parts and don't read request APIs inside shared cache scopes.
- [ ] `updateTag`/`revalidateTag(tag, "max")`/`revalidatePath` calls exist after mutations and target the right tags (not just the list page, also detail/pages that embed the data).
- [ ] Client mutations invalidate client query keys too, not only server caches.

## 4. Stampede and expiry (Medium)

- [ ] Hot keys (home page, top tenants, catalog) have stampede protection: single-flight, distributed lock with token + TTL, SWR, or probabilistic early refresh.
- [ ] TTLs have jitter or are staggered; many keys written together don't all expire at the same second.
- [ ] No lock without TTL; lock release compares the owner token (Lua/compare-and-delete); losers have bounded wait and a fallback.
- [ ] Cache warming/pre-compute exists for known hot keys where needed.
- [ ] No giant single key (whole catalog/home page) that every miss recomputes synchronously.

## 5. Failure behavior and Redis operations (High/Medium)

- [ ] Redis/cache client has short command/connect timeouts and offline queue disabled (fail fast, not hang).
- [ ] Cache read/write errors are caught, logged without payloads, and fall back to the source of truth; no user-facing error from cache failure alone.
- [ ] No retry storm against a failing cache; circuit breaker or fast-fail is present.
- [ ] Parse errors in cache values are treated as misses and the corrupt key is deleted.
- [ ] `KEYS *`, `FLUSHALL`, `FLUSHDB` are absent from application code; `SCAN` only in admin tooling.
- [ ] `maxmemory` and eviction policy set; pure cache uses `allkeys-lfu`/`allkeys-lru`; queues/sessions/locks are not in an evicting cache; durable Redis uses `noeviction` with memory alerts.
- [ ] Redis Cluster: multi-key ops and Lua scripts use hash tags and declare keys in `KEYS[]`.
- [ ] Redis down tested in staging: latency stays within SLO, app still serves from DB (or sheds load per policy).

## 6. HTTP/CDN details (Medium)

- [ ] Public pages can actually hit the CDN: no session cookie set on them, tracking params normalized, cache status headers show `HIT` on a second request (`curl -sI` twice).
- [ ] Hashed assets are `public, max-age=31536000, immutable`; non-hashed assets are not.
- [ ] Purges/invalidation fire after publish; tag purge or versioned URLs are used; failure is retried.
- [ ] `Set-Cookie` never appears on a CDN-cached response.
- [ ] Nginx/proxy cache: `proxy_cache_lock on`, `proxy_cache_use_stale`, bypass rules for `/api`/`/admin`/cookie sessions.
- [ ] Unknown routes/404s and 500s are not cached long-term at the CDN.

## 7. Observability and tests (Medium)

- [ ] Hit/miss/error/latency metrics exist for each app cache; Redis memory/evictions/latency monitored with alerts.
- [ ] Tests cover: hit, miss, expiry, invalidation after update, corrupt value, cache outage fallback, tenant isolation, concurrent miss (single-flight).
- [ ] Header tests (`curl -sI`/integration tests) assert `Cache-Control`, `Vary`, no `Set-Cookie` on public pages, and authenticated `private, no-store`.
- [ ] Cache hit ratio/DB QPS measured before and after any new cache layer.

## Severity guide

| Severity | Examples | Action |
|---|---|---|
| **Critical** | Cross-user/tenant data in a shared cache or CDN; cached authenticated response with `public`; secrets in cache values | Fix before release; purge leaked entries |
| **High** | Stale user-visible data with no invalidation; cache outage takes down requests; invalidation before commit; KEYS/FLUSH in prod; auth failures cached | Fix in same change |
| **Medium** | Missing stampede protection on hot key; no TTL jitter; unstructured Redis eviction roles; CDN not hitting due to cookies/tracking params | Fix or document with rationale |
| **Low** | Missing hit/miss metrics; redundant second cache layer not measured; minor header polish | Schedule |

## Fix order

1. Remove or scope any shared cache that can leak private data (purge affected entries).
2. Make cache failures fail open (timeouts, catch, fallback) — restore availability guarantees.
3. Fix invalidation ordering and add versioned keys/tags for user-visible writes.
4. Add stampede protection and TTL jitter for hot keys.
5. Clean up Redis roles/eviction; split durable data out of evicting caches.
6. Fix CDN key/cookie/Vary issues and verify hits with headers.
7. Add metrics and tests to keep it from regressing.
