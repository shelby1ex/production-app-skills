# HTTP, Browser, and CDN Caching

Layer 1 is the cheapest cache you own: response headers. Get these right before adding Redis.

## Header model in one paragraph

A response is cacheable by **shared caches** (CDN/proxy) only when allowed by `Cache-Control`, and by the **browser** according to `max-age`/`no-cache`/`no-store`. Shared caches honor `s-maxage` (and `public`) over `max-age`. `private` forbids shared caches entirely. `no-store` forbids any storage. `no-cache` allows storage but requires revalidation before reuse. `stale-while-revalidate` (RFC 5861) lets a cache serve stale content while refreshing in the background, up to the given window; `stale-if-error` lets it serve stale content when the origin errors. `Age` tells you how old the served copy is. `ETag`/`Last-Modified` + conditional requests give you safe revalidation (`304 Not Modified`).

## Directive cheat sheet

| Directive | Meaning | Common mistake |
|---|---|---|
| `public` | Any cache may store | Putting it on authenticated/personalized responses |
| `private` | Browser only, not shared CDN | Expecting a CDN to cache it anyway |
| `max-age=N` | Browser freshness lifetime (seconds) | Thinking it limits CDN freshness; it does not override `s-maxage` for CDNs |
| `s-maxage=N` | Shared-cache freshness lifetime; implies proxy-revalidate semantics | Setting it without `public` on responses a CDN should cache |
| `no-cache` | May store, must revalidate every use (with ETag this is efficient `304` traffic) | Confusing with `no-store` |
| `no-store` | Never store anywhere | Using it on assets that should be immutable |
| `immutable` | Browser won't revalidate during freshness lifetime | Using it on non-versioned URLs |
| `stale-while-revalidate=N` | Serve stale up to N s while refreshing in background | Using on data where stale is harmful (balances, one-time tokens) |
| `stale-if-error=N` | Serve stale up to N s if origin returns 5xx | Serving stale auth decisions |
| `must-revalidate` | Once stale, never serve without revalidation | Forgetting it where stale content is unacceptable |

`Vary` tells caches which request headers change the response. `Vary: Accept-Encoding` is handled by most CDNs automatically. Add `Vary: Accept-Language` only when the same URL returns different languages (prefer locale-specific URLs). **Never** use `Vary: Cookie` or `Vary: *` on pages you expect a CDN to cache — they effectively disable shared caching.

## Recipes by response type

| Response | Headers | Notes |
|---|---|---|
| Public page (marketing, catalog listing), may be slightly stale | `Cache-Control: public, s-maxage=300, stale-while-revalidate=60, stale-if-error=86400` | No cookies in body, no `Set-Cookie` |
| Public page, always fresh on publish | `Cache-Control: public, s-maxage=60, stale-while-revalidate=300` + tag purge on publish | Purge after the DB commit |
| Static hashed asset (`/assets/app.3f9a1c.js`) | `Cache-Control: public, max-age=31536000, immutable` | Hash/version in filename; never reuse a URL for new bytes |
| User-uploaded immutable media (versioned key) | `Cache-Control: public, max-age=31536000, immutable` (public assets) or signed URL with short expiry (private assets) | Remove EXIF before publishing |
| Authenticated HTML/JSON | `Cache-Control: private, no-store` | If ETag revalidation is desired: `private, no-cache` |
| Public JSON API (rate-limited, shared data) | `Cache-Control: public, s-maxage=60, stale-while-revalidate=30` + `Vary: Accept` if content-negotiated | Only if no auth/personalization influences the body |
| Mutation responses (`POST/PUT/PATCH/DELETE`) | `Cache-Control: no-store` | Never cached |
| Redirects | `301/308` permanent: long `Cache-Control` if truly permanent; `302/307` with `no-store` unless intentional | Permanent redirects are hard to undo (browser caches them) |
| Errors (`4xx`/`5xx`) | `Cache-Control: no-store` (or brief negative cache for public 404s only) | Never let a CDN cache a 500 for hours |
| `Set-Cookie` responses | Do not send on CDN-cached responses | Cloudflare/Vercel/CloudFront skip or strip caching when cookies are present |

```ts
// Express / Fastify / Next Route Handler — explicit headers per response class
res.setHeader("Cache-Control", "public, s-maxage=300, stale-while-revalidate=60, stale-if-error=86400");
res.removeHeader("Set-Cookie");
```

```ts
// Next.js App Router route handler (dynamic JSON API)
export async function GET() {
  const data = await loadPublicCatalog();
  return Response.json(data, {
    headers: {
      "Cache-Control": "public, s-maxage=60, stale-while-revalidate=30",
    },
  });
}
```

For HTML from an authenticated app shell, a common safe split is: **HTML is `private, no-store`** (or statically generated with no user data), and user-specific data is fetched client-side from authenticated `private, no-store` endpoints. Do not put user data in a shared-cached HTML response.

## ETag and conditional requests (304)

- Emit a **strong ETag** for exact bytes when you generate the representation yourself: `ETag: "sha256-<base64url>"`. Weak ETags (`W/"..."`) are fine for semantically equivalent content and are what Express/Fastify generate by default for `res.send`.
- On `If-None-Match` matching the current ETag (or `If-Modified-Since` ≥ `Last-Modified`), return `304` with the same `ETag`/`Cache-Control`/`Vary` and **no body**.
- Pair `Cache-Control: private, no-cache` with an ETag for large authenticated JSON that rarely changes: the browser stores it, revalidates on each use, and gets a cheap `304` instead of a full re-download. (CDNs generally won't cache `private`.)
- Don't compute ETags over responses that vary by user without varying the validator too; an ETag collision across different users would be a data leak.
- Streaming responses and SSE need no-store; never attach an ETag to them.
- If your framework computes ETags by hashing the full body, that cost is usually fine for JSON ≤ a few hundred KB; disable it for large streams.

```ts
// Hand-rolled ETag check in an Express handler
const body = JSON.stringify(payload);
const etag = `"${createHash("sha256").update(body).digest("base64url")}"`;
res.setHeader("ETag", etag);
res.setHeader("Cache-Control", "private, no-cache");
res.setHeader("Vary", "Accept-Encoding");
if (req.headers["if-none-match"] === etag) return res.status(304).end();
res.type("application/json").send(body);
```

## CDN cache keys

The CDN's default key is usually `scheme + host + path + query`. Fix these at configuration level:

- **Strip tracking parameters** from the cache key (`utm_*`, `gclid`, `fbclid`, `mc_cid`, …). Either normalize/redirect in the app or configure a cache key rule. Otherwise every ad click creates a new cache entry (cache-busting by analytics).
- **Include only response-changing query params** in the key (`page`, `sort`, `locale` if in query). Sort/pagination params that don't change HTML (e.g., view-id params consumed by JS only) should be excluded.
- **Cookies and headers:** do not vary the cache key on cookies for public pages; strip cookies at the edge for public routes (or configure bypass only when a session cookie is present). Never let a cache key ignore `Authorization`/session when the response differs by user — best rule: shared caches only see unauthenticated/public responses.
- **Device/format variation:** serve separate URLs for mobile vs desktop or use `Vary` deliberately; some CDNs let you include a device class header in the key.
- **Host/tenant:** multi-tenant custom domains must not collide; keep host in the key or serve one domain.
- **Normalization:** trailing slash redirects, lowercase paths, strip empty params (`?a=1&` vs `?a=1`).

## Purge and invalidation

| Strategy | How | When |
|---|---|---|
| Versioned URLs | New filename/query (`?v=2` or content hash) | Static assets, media derivatives — preferred |
| Tag / surrogate-key purge | Tag response at origin (`Cache-Tag`, `Surrogate-Key`, framework `cacheTag`), call purge-by-tag after commit | Content pages built from DB records |
| Path / URL purge | CDN invalidation API for exact URLs | Small number of URLs after publish |
| Soft purge | Mark stale, serve stale while revalidating (Fastly soft purge, Vercel `revalidateTag(tag, "max")`) | Pages where a moment of staleness is acceptable |
| Hard purge | Delete from cache immediately | Content takedowns, legal/security removals, pricing mistakes |
| Waiting for TTL | Do nothing | Non-urgent data already covered by TTL |

Rules:

- **Purge after the database commit**, never before. Same race as Redis: a reader that repopulated from old data before the commit can leave stale content cached.
- Invalidation APIs fail — wrap calls with retries or an outbox, log failures, and make the TTL short enough that a missed purge self-heals.
- Prefer versioned URLs for anything that can be versioned; they make invalidation unnecessary and are instant worldwide.
- CDN invalidation is not instant everywhere (global propagation can take seconds to tens of seconds; CloudFront invalidation is asynchronous). For legal takedowns, combine purge with short TTLs or origin-level blocking.

## Provider notes

| Provider | Cache status header | Invalidation / features | Gotchas |
|---|---|---|---|
| **Cloudflare** | `CF-Cache-Status` (`HIT`, `MISS`, `EXPIRED`, `STALE`, `BYPASS`, `DYNAMIC`, `REVALIDATED`) | Cache Rules, Tiered Cache, cache tags (plan-dependent), purge by URL/tag/prefix | Default rules do not cache HTML/JSON; responses with `Set-Cookie` aren't cached by default; `Cache-Control: private` bypasses; check "Bypass cache on cookie" rules |
| **AWS CloudFront** | `X-Cache: Hit from cloudfront ...`, `Age` | Cache policies (TTL min/default/max), Origin Request Policies, invalidations (first 1,000 paths/month free, then paid; async) | Origin headers must be forwarded via policy for `Vary` to work; don't forward all headers/cookies unless needed; old invalidations cost money and take time |
| **Fastly** | `X-Cache: HIT/MISS`, `X-Cache-Hits`, `Fastly-Debug-Path` | Surrogate keys (`Surrogate-Key` header), instant purge by key/URL, soft purge, ESI | VCL controls everything; `Surrogate-Key` only works when not stripped; `stale-while-revalidate`/`stale-if-error` supported natively |
| **Vercel** | `x-vercel-cache: HIT/MISS/STALE/BYPASS/PRERENDER` | CDN honors `s-maxage`, `stale-while-revalidate`; `revalidateTag`/`revalidatePath`; Data Cache tags | Cache invalidation propagation can take time; function responses need explicit `s-maxage`; avoid dynamic APIs (cookies/headers) in cached routes |
| **Nginx proxy cache** | `$upstream_cache_status` (`HIT/MISS/EXPIRED/STALE/UPDATING/BYPASS`) | `proxy_cache_path`, `proxy_cache_key`, `proxy_cache_valid`, `proxy_cache_use_stale`, `proxy_cache_lock`, `proxy_cache_background_update` | Default key includes only host+URI; `proxy_cache_lock` prevents stampede; bypass auth routes with `proxy_no_cache`/`proxy_cache_bypass` |
| **Varnish** | `Age`, custom `X-Cache` in VCL | VCL rules, ban/purge, grace/keep for stale serving | Default VCL does not cache cookies/auth; test `varnishlog` |

Nginx example for a safe public-page micro-cache:

```nginx
proxy_cache_path /var/cache/nginx levels=1:2 keys_zone=pages:50m max_size=2g inactive=1h use_temp_path=off;

server {
  location / {
    proxy_cache pages;
    proxy_cache_key "$scheme$host$uri$is_args$args";
    proxy_cache_valid 200 301 302 5m;
    proxy_cache_valid 404 10s;
    proxy_cache_use_stale error timeout updating http_500 http_502 http_503 http_504;
    proxy_cache_background_update on;
    proxy_cache_lock on;
    proxy_cache_lock_timeout 5s;
    add_header X-Cache-Status $upstream_cache_status always;

    # Never cache authenticated areas or endpoints that set cookies
    location ~ ^/(account|admin|api)/ {
      proxy_no_cache 1;
      proxy_cache_bypass 1;
      proxy_pass http://app;
    }
    proxy_pass http://app;
  }
}
```

## Testing headers and cache hits

```bash
# 1. Inspect headers for each route class
curl -sI https://example.com/pricing | grep -iE 'cache-control|age|etag|vary|cf-cache-status|x-cache|x-vercel-cache|set-cookie'

# 2. Request twice — second should show a cache HIT or a higher Age
curl -s -o /dev/null -D - https://example.com/pricing | grep -iE 'cache-control|age|cf-cache-status|x-cache'
sleep 2
curl -s -o /dev/null -D - https://example.com/pricing | grep -iE 'cache-control|age|cf-cache-status|x-cache'

# 3. Authenticated response must never be publicly cacheable
curl -sI -H "Authorization: Bearer $TOKEN" https://example.com/api/me | grep -i cache-control   # expect private, no-store

# 4. Verify ETag / 304
ETAG=$(curl -sI https://example.com/api/public/catalog | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{print $2}')
curl -sI -H "If-None-Match: $ETAG" https://example.com/api/public/catalog | head -1   # HTTP/.. 304
```

- Cache-busting check: append `?utm_source=test` and confirm it does not create a second cache entry (or is normalized).
- In browser DevTools → Network: look at `Size` column "disk cache"/"memory cache", and CDN headers on first load.
- After a publish, verify the purge worked from multiple regions or via the CDN's cache status header.

## Pitfalls

- `Cache-Control: no-cache` used to mean "don't cache" — it actually means "store and revalidate". Use `no-store`.
- `public` + `max-age` on authenticated pages with a CDN in front → cross-user leak. Audit every route that sets `public` or leaves headers unset (some CDNs have default rules that cache HTML/JS/images).
- `s-maxage` without `public` on origins that require it; or `private` expecting CDN caching.
- CDN configured to cache `/api/*` including authenticated endpoints where Authorization is not in the key.
- `Set-Cookie` on public pages (CSRF cookies, A/B cookies, session refresh) silently disabling CDN caching. Split into two responses or set cookies only when needed.
- Forgetting `Vary: Accept-Encoding` after custom caching layers (CDN usually handles this; custom Nginx/Varnish may not).
- Caching 500s/404s for long TTLs; serving a cached error after recovery.
- `immutable` on a URL whose content changes.
- Relying on browser back/forward cache or CDN cache for "my own write is visible now" — use revalidation/purge or per-user uncached fetch for read-your-writes.
- `Expires` without `Cache-Control` (legacy and error-prone).
