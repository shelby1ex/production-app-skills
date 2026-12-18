# Framework Caching Recipes

Applies the rules in `../SKILL.md` to each stack. Always check the installed framework version first — caching APIs change between majors.

## Next.js (App Router)

Two models exist in the wild. Identify which one the app uses before editing.

| Model | How to recognize | How caching is opted into |
|---|---|---|
| **Cache Components** (Next.js 16 default for new apps, `cacheComponents: true`) | `cacheComponents` in `next.config.*`, `"use cache"` directives | Explicit `"use cache"` + `cacheLife` + `cacheTag` |
| **Previous model** (Next.js 15 without the flag) | no `cacheComponents`, uses `fetch` options / segment config | Explicit `fetch(..., { next: { revalidate, tags }, cache: "force-cache" })`, `export const revalidate`, or `unstable_cache` |

In both models, `fetch` is **not cached by default** (since Next.js 15), Route Handlers are uncached by default, and `cookies()`/`headers()` make the surrounding render dynamic.

### Model A — Cache Components (`cacheComponents: true`)

```ts
// next.config.ts
import type { NextConfig } from "next";
const nextConfig: NextConfig = { cacheComponents: true };
export default nextConfig;
```

```ts
// app/lib/posts.ts — cached data function
import { cacheLife, cacheTag } from "next/cache";

export async function getTenantPosts(tenantId: string) {
  "use cache";                              // must be first statement; function must be async
  cacheLife("hours");                       // be explicit — omitting it applies "default" implicitly
  cacheTag(`tenant:${tenantId}:posts`);     // invalidation handle(s); args/derived values are fine
  return db.query.posts.findMany({
    where: eq(posts.tenantId, tenantId),
    orderBy: [desc(posts.createdAt), desc(posts.id)],
    limit: 20,
  });
}
```

```ts
// app/(app)/posts/actions.ts — invalidate AFTER the DB commit
"use server";
import { updateTag, revalidateTag } from "next/cache";
import { redirect } from "next/navigation";

export async function createPost(tenantId: string, input: NewPost) {
  const created = await db.insert(posts).values({ ...input, tenantId }).returning();
  // Read-your-own-writes: next read waits for fresh data; clears client prefetch cache.
  updateTag(`tenant:${tenantId}:posts`);
  redirect(`/posts/${created[0].id}`);
}

// In a Route Handler / webhook (no updateTag there):
// revalidateTag(`tenant:${tenantId}:posts`, "max");   // stale-while-revalidate, recommended profile
```

- **Cache keys:** Next hashes (1) function location, (2) serializable props/arguments, (3) implementation + imported modules + Next version, (4) `process.env` values read by the cached code, (5) dev HMR. **Pass tenant/user/locale as arguments** so scope is part of the key. Capturing a user ID in a closure or module variable does NOT put it in the key.
- **Runtime APIs:** `cookies()`, `headers()`, and `searchParams` cannot be read inside a shared `"use cache"` scope. Read them in the component/route, then pass the resulting IDs/values as arguments. If refactoring is impractical, `"use cache: private"` allows runtime APIs inside the cache scope but is **not persisted in a server cache across production requests** (dev only, keyed by request cookies/headers; client router may keep output for the profile's `stale` time).
- **`"use cache: remote"`** stores entries in a remote cache handler (configured via `cacheHandlers` or provided by the host) for shared, durable caching across instances. Use only where in-memory `use cache` misses too often; it adds network latency and cost, and is a poor fit for unique-per-request keys or already-fast local lookups.
- **`cacheLife` profiles** (preset timings; override in `next.config` if needed):

| Profile | `stale` (client) | `revalidate` (server background) | `expire` (hard) | Typical use |
|---|---|---|---|---|
| `default` | 5 min | 15 min | never | fallback when none set |
| `seconds` | 30 s | 1 s | 1 min | real-time data |
| `minutes` | 5 min | 1 min | 1 hour | frequently updated |
| `hours` | 5 min | 1 hour | 1 day | multiple updates per day |
| `days` | 5 min | 1 day | 1 week | daily content |
| `weeks` | 5 min | 1 week | 30 days | weekly content |
| `max` | 5 min | 30 days | 1 year | legal pages, archives |

  Custom: `cacheLife({ stale: 60, revalidate: 300, expire: 3600 })`.
- **Invalidation:**
  - `updateTag(tag)` — only in Server Actions; immediately expires the tag; the next request waits for fresh data (read-your-own-writes) and the current route re-renders with the response.
  - `revalidateTag(tag, profile)` — stale-while-revalidate; requires the second argument in this model (recommended `"max"`, or `{ expire: 0 }` for immediate expiry). Single-argument `revalidateTag(tag)` is deprecated.
  - `revalidatePath("/posts")` — when a whole route needs refresh and tags don't fit.
  - Call invalidation **after** the DB write commits; in webhooks/external systems call `revalidateTag`.
- **Tags:** `cacheTag("a", "b")` — up to 128 tags per call, 256 chars each; tag from args (`tenant:${id}:posts`) not from unbounded raw user input.
- Don't use `cacheLife` at module scope or in shared utilities; keep it in the cached function so behavior is visible.

### Model B — Previous model (no `cacheComponents`)

```ts
// fetch opt-in with tags + revalidate
const res = await fetch(`https://api.example.com/products?tenant=${tenantId}`, {
  next: { revalidate: 300, tags: [`tenant:${tenantId}:products`] },
});

// Expensive non-fetch work (legacy wrapper; still fine in this model)
import { unstable_cache } from "next/cache";
const getProducts = unstable_cache(
  async (tenantId: string) => db.query.products.findMany({ where: eq(products.tenantId, tenantId) }),
  ["products"],
  { revalidate: 300, tags: ["products"] },
);

// Invalidation from Server Actions / Route Handlers
import { revalidateTag, revalidatePath } from "next/cache";
revalidateTag(`tenant:${tenantId}:products`);   // single-arg form in this model
// revalidatePath("/products");
```

- Route segment config: `export const revalidate = 300` (whole segment) or `export const dynamic = "force-dynamic"` (opt out). `unstable_cache` keys come from the explicit key parts **plus** captured variables — include tenant/user IDs in the key array or arguments.
- Never cache data derived from `cookies()`/`headers()` in a shared entry; pass the user ID explicitly into `unstable_cache`/fetch key parts.

### Route Handlers and `next/image`

- Set explicit `Cache-Control` on Route Handler responses (`public, s-maxage=...` for public data; `private, no-store` for authenticated). Handlers are not cached by default, and Route Handler caching with `GET` changed across versions — don't rely on implicit caching.
- `images.minimumCacheTTL` (default `14400` seconds = 4 h) controls how long optimized images are cached; raise it if your source images are content-versioned. `images.qualities` must list any `quality` prop you use (default `[75]`), and `formats` defaults to `["image/webp"]` — see the `image-cdn` skill.
- CSP/ad-blockers don't affect server caching, but browser HTTP caches do: API responses fetched client-side with `cache: "no-store"` bypass the browser cache.

## Express / Fastify / NestJS

### Express

```ts
import express from "express";
const app = express();
app.set("etag", "strong");        // default is weak; strong for hashed JSON is fine
app.disable("x-powered-by");

// Public, shared-cacheable JSON
app.get("/api/public/catalog", async (req, res) => {
  const data = await loadCatalog();
  res.setHeader("Cache-Control", "public, s-maxage=60, stale-while-revalidate=30");
  res.json(data);                 // ETag generated automatically by res.json
});

// Authenticated routes: middleware on the router, not per handler
app.use("/api/me", (req, res, next) => {
  res.setHeader("Cache-Control", "private, no-store");
  next();
});
```

- Errors: set `Cache-Control: no-store` in the error handler for 4xx/5xx.
- `compression` middleware adds `Vary: Accept-Encoding`; keep it enabled.
- For public pages in front of an app server, an Nginx micro-cache (`proxy_cache_lock`, `proxy_cache_use_stale`) is often simpler than app-level caching.

### Fastify

```ts
import Fastify from "fastify";
import etag from "@fastify/etag";

const app = Fastify();
await app.register(etag, { weak: false });

app.get("/api/public/catalog", async (req, reply) => {
  reply.header("Cache-Control", "public, s-maxage=60, stale-while-revalidate=30");
  return loadCatalog();
});

app.register(async (scope) => {
  scope.addHook("onSend", async (_req, reply, payload) => {
    reply.header("Cache-Control", "private, no-store");
    return payload;
  });
  scope.get("/api/me", async (req) => currentUser(req));
}, { prefix: "/api/me" });
```

- `@fastify/caching` handles server-side caching of responses (in-memory or with a store adapter); use it per-route with explicit TTL keys, or keep cache-aside logic in services where invalidation is clearer.

### NestJS

- Set headers per controller/handler: `@Header("Cache-Control", "private, no-store")` on authenticated controllers; explicit `public, s-maxage=...` on public ones.
- `@nestjs/cache-manager`'s `CacheInterceptor` caches GET responses and can be applied per controller (`@UseInterceptors(CacheInterceptor)`) — never globally on mixed public/auth controllers. Scope keys per route/user with a key function (e.g., `TrackBy`) or keep caching in services.
- Configure a real store for multi-instance deployments (Keyv/Redis store with `cache-manager`), and set `ttl` + `max` bounds.
- Keep HTTP-layer cache headers and app-level cache separate: headers for CDN/browser, cache-manager/service cache for data; both need invalidation after writes.

## Rails

```ruby
# app/controllers/posts_controller.rb
class PostsController < ApplicationController
  def index
    @posts = Post.where(tenant_id: Current.tenant_id).order(created_at: :desc).limit(20)
    # 200 + ETag/Last-Modified; 304 automatically when unchanged
    fresh_when(etag: [Current.tenant_id, @posts], last_modified: @posts.maximum(:updated_at))
  end

  def show
    @post = Post.find(params[:id])
    expires_in 5.minutes, public: false        # or no_store for strictly private pages
    fresh_when(@post)
  end
end
```

```erb
<!-- app/views/posts/index.html.erb — fragment caching (Russian doll) -->
<% cache [Current.tenant_id, "posts/index/v2", @posts.maximum(:updated_at)] do %>
  <%= render partial: "post", collection: @posts %>
<% end %>
```

- `cache @post do ... end` derives a key from `model_name` + `id` + `updated_at`; `belongs_to ..., touch: true` cascades invalidation to parents. Bump a version segment (`"v2"`) when the template output changes shape in ways timestamps don't capture.
- Never put `current_user`-dependent output in a shared fragment unless the user ID (and permission version) is part of the cache key; set `config.action_controller.perform_caching` properly per environment (dev caching off by default — test with `bin/rails dev:cache` or in staging).
- Low-level cache: `Rails.cache.fetch("tenant:#{id}:catalog:v3", expires_in: 10.minutes, race_condition_ttl: 10.seconds) { ... }` (`race_condition_ttl` lets one process recompute while others serve slightly stale). Use versioned keys (`Rails.cache.increment`) or `delete_multi` after commit.
- Store: Solid Cache (Rails 8 default) or Redis via `config.cache_store`; configure size limits/size-based eviction. Don't mix cache data with Active Job/Session stores in an evicting Redis.

## Django

```python
# views.py
from django.views.decorators.cache import cache_page, cache_control, never_cache
from django.views.decorators.http import condition

@cache_page(60 * 5)
@cache_control(public=True, s_maxage=300, stale_while_revalidate=60)
def catalog(request):
    ...

def etag_func(request, *args, **kwargs):
    return f"catalog:{request.tenant_id}:{catalog_version()}"

@condition(etag_func=etag_func)
def catalog_etag(request, *args, **kwargs):
    ...
```

- `cache_page` caches the whole rendered response in the configured cache backend; it does not bypass auth/permissions — layer a permission check first or only use on public views. To get per-tenant caching, vary the cache key (`@vary_on_cookie` / `@vary_on_headers("Accept-Language")`) and be aware that `SessionMiddleware`/auth can add `Vary: Cookie`, which disables CDN caching for that URL. Prefer separate URLs/tenants or keep session cookies off public pages.
- `cache_control(...)` kwargs map underscores to hyphens: `s_maxage` → `s-maxage`, `stale_while_revalidate` → `stale-while-revalidate`.
- `@condition` returns `304` when ETag/Last-Modified match.
- Low-level: `cache.get_or_set("key", loader, timeout=300)` (prefer `cache.add`/`get` + `set` when you need to handle loader errors separately — never cache exceptions). Configure `CACHES` with `KEY_PREFIX` (app/env) and `VERSION` (bump to invalidate the key space on schema changes); Redis backends: built-in `django.core.cache.backends.redis.RedisCache` or `django-redis`.
- Template fragments: `{% load cache %}{% cache 600 sidebar request.tenant_id request.user.id %}...{% endcache %}` — include every varying dimension in the fragment name.
- DRF: apply `@method_decorator(cache_page(60 * 5), name="dispatch")` on public read-only viewsets; keep authentication/permission classes ahead of the cache, and don't cache views whose output depends on the authenticated user.

## Laravel

```php
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\DB;

// Cache-aside with typed TTL
$catalog = Cache::remember("tenant:{$tenantId}:catalog:v3", now()->addMinutes(10), function () use ($tenantId) {
    return Product::where('tenant_id', $tenantId)->orderByDesc('created_at')->limit(20)->get();
});

// Stale-while-revalidate (fresh 30s, stale served up to 600s while refreshing)
$stats = Cache::flexible("tenant:{$tenantId}:stats:v2", [30, 600], fn () => computeStats($tenantId));

// Tags require Redis/Memcached (not file/database stores)
Cache::tags(["tenant:{$tenantId}", 'catalog'])->remember("catalog:{$tenantId}", 600, fn () => loadCatalog());

// Invalidate after commit
DB::transaction(function () use ($product) {
    $product->update([...]);
    DB::afterCommit(fn () => Cache::forget("tenant:{$product->tenant_id}:catalog:v3"));
});

// Atomic lock
Cache::lock("reports:{$tenantId}", 10)->block(5, fn () => buildReport($tenantId));
```

```php
// HTTP caching on a public route
Route::get('/catalog', function () {
    $response = response()->view('catalog', ['items' => loadCatalog()]);
    $response->setPublic();
    $response->setMaxAge(0);
    $response->setSharedMaxAge(300);            // s-maxage=300
    $response->setEtag(md5($response->getContent()));
    $response->isNotModified(request());        // returns 304 when ETag/If-None-Match matches
    return $response;
});
```

- Prefer `DB::afterCommit`/model observers with `afterCommit` for invalidation; don't delete cache before the commit.
- `Cache::memo()` (Laravel 11+) gives per-request in-memory memoization to avoid repeated Redis hits within one request.
- Use a cache middleware only on public GET routes; authenticated routes should emit `Cache-Control: private, no-store`.

## Client data caches: TanStack Query v5 and SWR

### TanStack Query v5

```ts
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,          // don't refetch fresh data on every mount
      gcTime: 5 * 60_000,         // unused cache entries kept 5 min (default)
      refetchOnWindowFocus: true,
      retry: (failureCount, error) => {
        const status = (error as { status?: number }).status;
        if (status && status >= 400 && status < 500) return false;   // don't retry auth/validation errors
        return failureCount < 2;
      },
    },
  },
});

// Query key factories: every parameter that changes the response is in the key
export const postKeys = {
  all: ["posts"] as const,
  list: (filters: PostFilters) => [...postKeys.all, "list", filters] as const,
  detail: (id: string) => [...postKeys.all, "detail", id] as const,
};

// Mutation: invalidate AFTER the server confirms, or update optimistically with rollback
const createPost = useMutation({
  mutationFn: (input: NewPost) => api.createPost(input),
  onSuccess: () => queryClient.invalidateQueries({ queryKey: postKeys.all }),
});
```

- **Logout:** `queryClient.clear()` (or remove keys scoped to the user) so the next account on a shared device cannot read cached data. Include user/tenant in keys if the app can switch accounts without a reload.
- **Optimistic updates:** snapshot in `onMutate`, update cache, restore snapshot in `onError`, and `invalidateQueries` in `onSettled`.
- **Next.js App Router:** prefetch/hydrate with `HydrationBoundary` + `dehydrate` so server-fetched data isn't refetched on mount; keep `staleTime` consistent with server cache TTLs.
- **Infinite lists:** `useInfiniteQuery` with `initialPageParam` and `getNextPageParam` returning the cursor; when the server cache is invalidated, `invalidateQueries` refetches the loaded pages.

### SWR

```ts
const { data, mutate } = useSWR(
  userId ? `/api/users/${userId}/posts` : null,     // null key pauses fetching
  (url: string) => fetch(url).then((r) => r.json()),
  {
    revalidateOnFocus: true,
    dedupingInterval: 5000,                         // collapse identical requests within 5s
    keepPreviousData: true,
  },
);
```

- Serialize filters deterministically into the key; include tenant/user.
- After a mutation, call global `mutate(keyPrefix)` (with a filter) or `mutate(key, optimisticData, { rollbackOnError: true, revalidate: true })`.
- Clear the SWR cache on logout (`mutate(() => true, undefined, { revalidate: false })`).

## Other stacks (brief)

- **ASP.NET Core:** `builder.Services.AddOutputCache(...)` + `app.UseOutputCache()` and `[OutputCache(Duration = 60, VaryByQueryKeys = new[] { "page" })]` on public endpoints; `[ResponseCache]`/`Cache-Control` headers for client/CDN caching; put authenticated endpoints in a policy with `NoCache`.
- **Go (`net/http`):** set `Cache-Control` explicitly; compute a strong `ETag` (hash of body/version) and check `If-None-Match` before writing; `http.ServeContent` handles `Last-Modified`/`If-Modified-Since` and range requests for files. Middleware that sets `Vary` and response headers keeps it consistent across handlers.
- **Any ORM/request-scoped layer:** prefer request-scoped memoization (per-request data loader) over Redis for repeated reads within one request; it cannot go stale across requests.

## Cross-framework review questions

1. Is the cached value public or private — and does the code path prove it (auth check before cache read, user/tenant in key)?
2. What is the TTL, and what invalidates the entry? Where is the invalidation relative to the commit?
3. What happens when the cache is slow/down — does the page still render from the source of truth?
4. Does changing a response's shape require a stale entry cleanup (schema version in key)?
5. Are client caches (query cache, SWR, router cache) invalidated or cleared too — not just server/Redis?
