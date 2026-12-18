# Redis Application Cache Patterns

Reference patterns for cache-aside, scoped keys, invalidation, stampede protection, failure isolation, and Redis operations. Examples use node-redis v4 (`redis.set(key, value, { EX, NX })`, `redis.eval(script, { keys, arguments })`) — ioredis takes positional args (`redis.set(key, value, "EX", ttl, "NX")`, `redis.eval(script, 1, key, arg)`).

## Client setup with short timeouts

```ts
// lib/cache/redis.ts
import { createClient } from "redis";
import { withTimeout } from "@/lib/async";

export const redis = createClient({
  url: process.env.REDIS_URL,
  disableOfflineQueue: true,                 // fail fast when disconnected instead of buffering commands
  socket: {
    connectTimeout: 1000,
    reconnectStrategy: (retries) => Math.min(retries * 100, 2000),
  },
});

redis.on("error", (err) => {
  // Log message + code only — never the full command/payload.
  console.warn({ err: err.message }, "redis connection error");
});

export const cacheCommand = <T>(fn: () => Promise<T>) =>
  withTimeout(fn(), 150, `redis command timed out`);   // 50–200 ms; fall back to DB on timeout
```

- `disableOfflineQueue: true` matters: without it, commands sent during a Redis outage queue in memory and hang requests until reconnect.
- Connection errors must be handled (`redis.on("error")`) or the process crashes on unhandled error events.
- In serverless/edge, reuse the client across invocations via a module-level promise; don't open a connection per request.

## Cache-aside helper

```ts
type CacheOptions<T> = {
  key: string;
  ttlSeconds: number;
  load: () => Promise<T>;
  metrics?: { hit: () => void; miss: () => void; error: () => void };
};

export async function cacheAside<T>({ key, ttlSeconds, load, metrics }: CacheOptions<T>): Promise<T> {
  try {
    const raw = await cacheCommand(() => redis.get(key));
    if (raw !== null) {
      try {
        metrics?.hit();
        return JSON.parse(raw) as T;
      } catch {
        // Corrupt/old-shape value: delete and treat as miss.
        await cacheCommand(() => redis.del(key)).catch(() => {});
      }
    }
  } catch (err) {
    metrics?.error();
    console.warn({ key }, "cache read failed; falling back to source");
  }

  metrics?.miss();
  const value = await load();                      // source of truth; errors propagate to caller (never cached)

  try {
    const jitter = Math.floor(ttlSeconds * 0.1 * Math.random());
    await cacheCommand(() => redis.set(key, JSON.stringify(value), { EX: ttlSeconds + jitter }));
  } catch {
    metrics?.error();
    // Cache write failed: return the loaded value anyway.
  }
  return value;
}
```

Rules encoded above:

- **Never cache loader errors.** If `load()` throws (including "not found" unless deliberately negative-caching), the error propagates and nothing is written.
- **Parse errors are misses**, and the corrupt key is deleted. Catch `JSON.parse` and schema validation; bump the value's schema version in the key when shapes change.
- **Cache writes/reads fail open.** A Redis outage degrades latency, not availability.
- **TTL jitter** spreads expirations (up to 10% extra).
- **Values stay small** (roughly ≤100 KB). Store large blobs in object storage/DB and cache the reference/derived small object instead.

## Key design and normalization

```
{app}:{env}:{resource}:{scope}:{qualifier}:v{schema}
```

- Normalize before building the key: lowercase enums, sort filter lists, drop `undefined`/empty values, clamp limits, round timestamps to the cache bucket.
- Private data: include `tenant:{id}` and `user:{id}` (and `role` when permissions change the payload). If you can't confidently list every dimension, put the whole serialized request scope in the key.
- Reference data: include locale, currency, time zone, and API/schema version when they change the body.
- Never build keys from raw user input without length/charset limits (Redis keys are binary-safe, but long keys waste memory and can collide with delimiter characters — encode or hash long components).
- Redis Cluster: multi-key commands and Lua scripts need all keys in the same slot. Use hash tags: `app:{tenant:42}:catalog:v3`, `app:{tenant:42}:perms:user:7:v3`.

## Invalidation

### Versioned keys (preferred for multi-key dependencies)

```ts
// Read the current version for a scope, then include it in every derived key.
async function scopedKey(scope: string, name: string): Promise<string> {
  const ver = (await cacheCommand(() => redis.get(`${scope}:ver`))) ?? "0";
  return `${scope}:${name}:v${ver}`;
}

// After commit: bump the version. Every derived key becomes unreachable at once; old keys expire via TTL.
await db.transaction(async (tx) => {
  await tx.update(user).set({ name }).where(eq(user.id, userId));
});
await cacheCommand(() => redis.incr(`${scope}:ver`));   // scope = `app:prod:user:${userId}`
```

Version bumping requires one small read (`GET ver`) per request; that read can itself be cached in-process for a few seconds if hot.

### Tag sets (invalidate a known collection)

```ts
// Add key to tag set when writing cache entry (pipeline for atomicity of the pair's intent)
const tagKey = `tag:posts`;
await redis.multi()
  .set(cacheKey, JSON.stringify(value), { EX: ttlSeconds })
  .sAdd(tagKey, cacheKey)
  .expire(tagKey, ttlSeconds * 10)          // tag set history stays bounded
  .exec();

// Invalidate tag after commit (SMEMBERS + DEL in batches; never KEYS *)
async function invalidateTag(tag: string) {
  const members = await cacheCommand(() => redis.sMembers(`tag:${tag}`));
  if (members.length) await cacheCommand(() => redis.del(members));
  await cacheCommand(() => redis.del(`tag:${tag}`));
}
```

Tag sets can grow and can lose members if a write fails halfway; prefer versioned keys when invalidation must be exact. Do not use `KEYS *` or `FLUSHDB` in application code.

### Delete-after-commit and the double-delete race

A reader can fetch the old DB row just before your commit and write it into the cache just after your `DEL`. Mitigations, in order of preference:

1. **Versioned keys** — the reader's write lands under the old version and is unreachable.
2. **Delayed double delete** — `DEL` after commit, then again after ~500 ms–2 s (schedule via a queue/`setTimeout` in a worker). Covers most race windows.
3. **Write-through with commit ordering** — only when the cache write is part of the same reliable flow; usually not worth it.

### Reliable invalidation

If the `DEL`/`INCR` call fails after commit, retry with backoff; if still failing, enqueue an outbox job. TTL is the safety net, not the primary mechanism, for user-visible writes. For critical multi-store consistency, use a transactional outbox table written in the same DB transaction as the change, with a worker performing invalidation.

## Stampede protection

### In-process single-flight (collapses concurrent misses per instance)

```ts
const inflight = new Map<string, Promise<unknown>>();

export function singleFlight<T>(key: string, fn: () => Promise<T>): Promise<T> {
  const existing = inflight.get(key);
  if (existing) return existing as Promise<T>;
  const p = fn().finally(() => inflight.delete(key));
  inflight.set(key, p);
  return p;
}

// Usage in cacheAside miss path:
const value = await singleFlight(key, load);
```

### Distributed lock (collapses misses across instances)

```ts
import { randomUUID } from "node:crypto";

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

const RELEASE_LOCK = `
if redis.call("get", KEYS[1]) == ARGV[1] then
  return redis.call("del", KEYS[1])
else
  return 0
end`;

export async function withLock<T>(
  lockKey: string,
  ttlSeconds: number,
  fn: () => Promise<T>,
  opts: { waitMs?: number; pollMs?: number } = {},
): Promise<{ acquired: true; value: T } | { acquired: false }> {
  const token = randomUUID();
  const deadline = Date.now() + (opts.waitMs ?? 0);
  while (true) {
    const ok = await cacheCommand(() => redis.set(lockKey, token, { NX: true, EX: ttlSeconds }));
    if (ok === "OK") break;
    if (Date.now() >= deadline) return { acquired: false };
    await sleep(opts.pollMs ?? 100);
  }
  try {
    return { acquired: true, value: await fn() };
  } finally {
    // Compare-and-delete so a lock that expired and was re-acquired by someone else is not deleted.
    await cacheCommand(() => redis.eval(RELEASE_LOCK, { keys: [lockKey], arguments: [token] })).catch(() => {});
  }
}
```

- Lock TTL must exceed the computation time (or extend/heartbeat it); a lock that expires mid-computation lets two workers compute concurrently — acceptable if the write is idempotent, not acceptable if not.
- Losers should wait briefly then **serve stale or read through**; never spin forever. Budget total wait to something like 2–3 s, then fall back to computing directly.
- If Redis is down, `SET NX` throws → fall back to computing (or single-flight locally). Don't let the lock make the cache a hard dependency.

### Stale-while-revalidate envelope

```ts
type Envelope<T> = { v: T; soft: number; hard: number };   // epoch ms

export async function swrCache<T>(
  key: string,
  softSeconds: number,
  hardSeconds: number,
  load: () => Promise<T>,
): Promise<T> {
  const raw = await cacheCommand(() => redis.get(key)).catch(() => null);
  const now = Date.now();
  if (raw) {
    const env = JSON.parse(raw) as Envelope<T>;
    if (now < env.soft) return env.v;
    if (now < env.hard) {
      // Serve stale immediately; refresh in background (single-flight per instance; lock across instances if needed).
      void singleFlight(`refresh:${key}`, async () => {
        const fresh = await load();
        const next: Envelope<T> = { v: fresh, soft: Date.now() + softSeconds * 1000, hard: Date.now() + (softSeconds + hardSeconds) * 1000 };
        await redis.set(key, JSON.stringify(next), { EX: softSeconds + hardSeconds + 60 });
      }).catch((err) => console.warn({ key, err: err?.message }, "swr refresh failed"));
      return env.v;
    }
  }
  const value = await singleFlight(key, load);
  const env: Envelope<T> = { v: value, soft: now + softSeconds * 1000, hard: now + (softSeconds + hardSeconds) * 1000 };
  await cacheCommand(() => redis.set(key, JSON.stringify(env), { EX: softSeconds + hardSeconds + 60 })).catch(() => {});
  return value;
}
```

Don't use SWR for values where a user must see their own write immediately (settings, permissions, billing) — invalidate/version those and read fresh.

### Probabilistic early refresh (XFetch)

Avoids synchronized expiry without locks: refresh before expiry with a probability that grows as expiry approaches.

```ts
// Call when reading a cached entry that stores its expiry timestamp.
function shouldRefreshEarly(expiryMs: number, recomputeSeconds: number, beta = 1): boolean {
  const timeLeft = (expiryMs - Date.now()) / 1000;
  if (timeLeft <= 0) return true;
  const u = Math.random();                              // (0, 1)
  return timeLeft <= recomputeSeconds * beta * -Math.log(u);
}
```

## Negative caching

- Only for **public, unauthenticated** lookups where "not found" is a legitimate response (e.g., a public profile slug 404).
- Store a sentinel with a short TTL (5–30 s), keyed exactly like the positive entry.
- Never negative-cache authorization failures, login attempts, rate-limit decisions (unless the limiter itself is the mechanism), 5xx errors, or timeouts. Those must fail open or closed by policy, not by cache.

## Redis roles, memory, and eviction

| Redis role | `maxmemory-policy` | Notes |
|---|---|---|
| Pure cache | `allkeys-lfu` (preferred for skewed popularity) or `allkeys-lru` | Still set a TTL on every key; eviction is memory protection, not lifecycle |
| Cache + queues/sessions/locks | **Split into separate instances** | Cache instance: `allkeys-lfu`. Durable instance: `noeviction`, persistence (AOF), alerting on memory |
| Durable data mixed with TTL keys (`volatile-*`) | Avoid | `volatile-lru`/`volatile-ttl` leaves non-TTL data that can't be evicted until OOM; `noeviction` writes then fail |
| `noeviction` datastore | Set `maxmemory` < instance RAM (leave headroom for copy-on-write/AOF), alert at 75% | Write errors must fail the request cleanly, not corrupt |

- Set `maxmemory` on every cache instance to ~75–90% of available memory (account for fragmentation and replicas).
- Use TTLs on every cached key even with `allkeys-lfu`; otherwise stale entries compete for memory forever.
- Persistent state (queues, distributed locks that must not vanish, sessions that aren't in a DB) must not live in an LRU cache: a cache miss there is data loss, not a slow query.
- Redis Cluster: use hash tags per tenant to keep related keys in one slot; declare all keys in Lua `KEYS[]`; avoid cross-slot `MGET`/pipelines without tags.

## Failure isolation and metrics

- Short command timeouts (50–200 ms), `disableOfflineQueue: true`, errors caught and logged at warn/sample level. Never re-raise cache errors to the user unless the cache holds the only copy (it shouldn't).
- Circuit breaker: after N consecutive failures in ~10 s, skip Redis for 15–30 s and retry the connection; avoids piling latency onto every request during an outage.
- Log safe metadata: cache name, key prefix (not full key with user data if sensitive), outcome (`hit`/`miss`/`error`), latency. Don't log values.
- Metrics to emit: `hit`, `miss`, `error`, command latency histogram, Redis memory used / `maxmemory`, `evicted_keys` rate, `keyspace_misses`, connected clients, persistence lag (if durable role).
- Alerts: eviction spike, memory > 85%, auth/connection errors, cache error rate spike, hit-ratio drop post-deploy.
- Load-test the cache-down path once (stop Redis in staging) to confirm latency stays within SLOs and DB connection pool doesn't exhaust; if it does, add request shedding / rate limits on expensive endpoints.

## Testing

- Unit: key builder normalization; TTL jitter range; cache-aside hit/miss/parse-error/loader-error paths.
- Integration with a real Redis (testcontainers/Docker): hit, miss, expiry, version bump, tag invalidation, stale-while-revalidate refresh, lock acquisition/release and expired-lock safety (token compare).
- Tenant isolation: same logical key for two tenants returns different entries; inspect the literal Redis key to confirm scope is present.
- Failure injection: wrong port / command timeout / Redis stopped mid-request → response still succeeds from DB, error metric increments, no unhandled rejection.
- Concurrency: fire 50 parallel cache misses for one key and confirm `load` runs once per instance (single-flight) and DB load is bounded.

## Anti-patterns

- `KEYS *`, `FLUSHALL`, or `FLUSHDB` in app code; `CONFIG SET` at runtime.
- Caching promises instead of resolved values (rejections/cancellations leak).
- Storing a session or job queue only in an LRU cache instance.
- `await`-ing Redis without a timeout in the request path.
- `TTL = -1` (no expiry) on mutable data; infinite TTLs on versioned keys are fine.
- Putting full user records/emails in cached JSON when only IDs/display name are needed.
- Invalidating before commit, or only relying on TTL for user-visible writes.
- Building keys from JSON.stringify of un-normalized objects (property order changes keys).
- Lock without TTL, or deleting a lock without comparing the owner token.
- Retrying cache operations in a tight loop during an outage (retry storm).
- One giant key (e.g., whole catalog) refreshed synchronously by every miss → hot key stampede; split by page/entity and use SWR.
