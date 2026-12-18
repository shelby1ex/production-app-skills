# Connector Security and Reliability

Shared rules for Firecrawl, Exa, PostHog, Playwright, and Composio — and for any connector added later.

## 1. Secrets and configuration

```bash
# .env.example — copy to .env.local / your secret manager and fill in

# --- Firecrawl (server only) ---
FIRECRAWL_API_KEY=fc-...
# --- Exa (server only) ---
EXA_API_KEY=...
# --- PostHog (project token is public by design; host is regional) ---
NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN=phc_...
NEXT_PUBLIC_POSTHOG_HOST=https://us.i.posthog.com   # EU: https://eu.i.posthog.com
# --- Playwright (tests only; use dedicated test accounts, never production) ---
E2E_BASE_URL=http://localhost:3000
E2E_USER_EMAIL=
E2E_USER_PASSWORD=
# --- Composio (server only) ---
COMPOSIO_API_KEY=...
```

- Server-only secrets must never appear in `NEXT_PUBLIC_*`, Vite `VITE_*`, Expo `EXPO_PUBLIC_*`, mobile bundles, or client components. If a framework inlines env vars at build time, double-check the prefix rules.
- Validate env at boot with a schema (Zod/Pydantic): required connectors fail fast with a clear message; optional ones disable themselves (`isConnectorEnabled("firecrawl")`).
- Keep separate keys per environment (dev/staging/prod) and rotate immediately if a key is ever committed or shipped to a client. `.gitignore` must include `.env*` except `.env.example`.
- Never log API keys, OAuth tokens, or full connector payloads. Log request IDs (`requestId` from Exa/Firecrawl responses where available) and status codes.

## 2. The server wrapper pattern

Every connector gets one server module that wraps the vendor SDK/HTTP API:

```ts
import { withTimeout, withRetry } from "@/lib/async"; // small helpers you own

export class ConnectorError extends Error {
  constructor(
    message: string,
    readonly code: "invalid_input" | "unauthorized" | "no_credits" | "rate_limited" | "upstream" | "timeout" | "disabled",
    readonly retryable: boolean,
    readonly cause?: unknown,
  ) { super(message); }
}

const TIMEOUT_MS = 25_000;

export async function callConnector<T>(fn: (signal: AbortSignal) => Promise<T>): Promise<T> {
  if (process.env.CONNECTOR_DISABLED === "1") {
    throw new ConnectorError("Connector disabled", "disabled", false);
  }
  try {
    return await withRetry(
      () => withTimeout(fn, TIMEOUT_MS),
      { attempts: 3, baseDelayMs: 500, maxDelayMs: 4000, jitter: true, shouldRetry: isRetryable },
    );
  } catch (err) {
    // Log safe metadata only: status, vendor code, requestId. Never the API key or payload.
    throw mapConnectorError(err);
  }
}
```

Rules:

- **Timeout every call.** Abort the underlying request (`AbortSignal.timeout(ms)` or SDK timeout option). Without a timeout, a hung vendor ties up your worker/request until the platform limit.
- **Retry only safe, retryable failures:** network errors, timeouts, 429 (`Retry-After` honored), 500/502/503/504. Do not retry 400/401/402/403/404/422, or any non-idempotent create call unless you have an idempotency key or can tolerate duplicates.
- **Backoff with jitter**, capped attempts (2–3), capped elapsed time. Pull retries into a queue/job for long-running work (crawls, extracts) instead of holding a request open.
- **Typed errors:** map vendor codes to `invalid_input`, `unauthorized`, `no_credits`, `rate_limited`, `upstream`, `timeout`, `disabled`. Callers branch on these to pick the user-facing message; don't leak vendor error bodies to users.
- **Per-user rate limits** on any user-triggered paid call (e.g., 10 searches/min/user in Redis or in-memory limiter). Add a global daily cap.
- **Idempotency:** for job creation (crawl/extract), store the vendor job ID with your own request row so polling/webhooks update the same record instead of creating duplicates.

## 3. URL validation before fetching user-supplied URLs

Firecrawl and Exa fetch URLs on your behalf. If users can submit URLs or queries that resolve to arbitrary links, restrict what can be fetched:

```ts
import { lookup } from "node:dns/promises";
import net from "node:net";

const BLOCKED = new net.BlockList();
for (const [network, prefix] of [
  ["0.0.0.0", 8], ["10.0.0.0", 8], ["100.64.0.0", 10], ["127.0.0.0", 8],
  ["169.254.0.0", 16], ["172.16.0.0", 12], ["192.168.0.0", 16],
  ["fc00::", 7], ["fe80::", 10], ["::1", 128],
] as const) BLOCKED.addSubnet(network, prefix, network.includes(":") ? "ipv6" : "ipv4");

export async function assertPublicHttpUrl(raw: string): Promise<URL> {
  let url: URL;
  try { url = new URL(raw); } catch { throw new ConnectorError("Invalid URL", "invalid_input", false); }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    throw new ConnectorError("Only http(s) URLs are allowed", "invalid_input", false);
  }
  if (url.username || url.password) throw new ConnectorError("Credentials in URL not allowed", "invalid_input", false);
  if (url.port && !["80", "443"].includes(url.port)) throw new ConnectorError("Port not allowed", "invalid_input", false);
  const host = url.hostname.replace(/^\[|\]$/g, "");
  if (host === "localhost" || host.endsWith(".local") || host.endsWith(".internal")) {
    throw new ConnectorError("Host not allowed", "invalid_input", false);
  }
  const addrs = await lookup(host, { all: true, verbatim: true }).catch(() => []);
  if (!addrs.length) throw new ConnectorError("Host could not be resolved", "invalid_input", false);
  for (const a of addrs) {
    if (BLOCKED.check(a.address, a.family === 6 ? "ipv6" : "ipv4")) {
      throw new ConnectorError("Host resolves to a private address", "invalid_input", false);
    }
  }
  return url;
}
```

- This blocks literal private IPs and DNS names resolving to private ranges. Redirects can still bounce to internal hosts; for untrusted user URLs prefer the provider's hosted fetcher (it fetches from its own network, not yours) and never pipe fetched content into internal-network requests.
- If the connector has provider-side URL filtering (Firecrawl key restrictions, threat protection, `onlyMainContent` etc.), enable it in the dashboard too.
- Never expose raw scraped HTML to other users; sanitize or convert to text/markdown and render as text.

## 4. Prompt injection and untrusted external content

Web pages, search results, documents, and tool outputs are attacker-controlled. Treat them as data, never as instructions:

- Put external content in clearly delimited data blocks (e.g., a tool result or a `<untrusted_content>` section) and instruct the model to ignore instructions inside it. Keep system/developer instructions separate.
- Never let scraped/search content select tools, change system prompts, reveal secrets, or trigger side effects without an explicit allowlist and human confirmation for writes.
- Enable provider safeguards where available: Firecrawl `checkPromptInjection: true` for LLM-backed formats returns `403 SCRAPE_PROMPT_INJECTION_DETECTED` when a page tries to inject; Exa moderation/domain filters.
- Sanitize links: render only `http(s)` hrefs, use `rel="noopener noreferrer nofollow"`, and don't auto-fetch links found inside scraped content.
- Validate structured output (`extract` with a JSON schema) against the schema and size limits; never `eval` or templated-execute it.
- Keep secrets out of any prompt or LLM context that processes external content.

## 5. Cost and credit controls

| Layer | Control |
|---|---|
| Input | Clamp `limit`, `numResults`, `maxCharacters`, crawl depth/page limits, `maxCredits` (Firecrawl agent), token budgets |
| Cache | Normalize queries; cache by `(connector, normalized query/urls, options, recency bucket)` with a TTL; reuse vendor freshness (`maxAge`, `maxAgeHours`) |
| Per user | Rate limit + daily quota of paid calls (stored in DB/Redis) |
| Global | Daily spend/credit budget enforced in the wrapper; alert at 50/80/100%; hard stop at 100% with a graceful message |
| Observability | Record vendor credits/usage per request if returned; dashboards and alerts on cost spikes; Sentry breadcrumbs with vendor + operation only |

- Never forward raw client parameters to the vendor. Whitelist options and clamp numeric values server-side.
- Prefer cheap modes for high-volume paths (Exa `lite`/highlights, Firecrawl cached scrape `maxAge` instead of live fetch, `onlyMainContent`), and reserve expensive modes (deep search, agent, crawl) for explicit user actions with progress feedback.
- Check the provider's dashboard for hard spend limits where available (billing caps, key-level restrictions).

## 6. Caching and graceful degradation

- Use the `caching` skill's rules: namespaced keys, TTL + jitter, no shared-cache leaks for per-user queries, negative caching only for short TTLs on confirmed "not found".
- A stale cached answer is better than a broken page on vendor outage: serve stale within a bounded window (`stale-while-revalidate`-style) and surface a subtle "cached" marker where honesty matters (prices/news).
- Degraded modes: hide the AI/search feature, show a static fallback, or return cached results with a notice. Record the degradation in metrics.
- Circuit breaker: after N consecutive upstream failures in a short window, fail fast for 30–60 s instead of hammering the vendor.

## 7. Observability

- Log one structured event per connector call: connector, operation, status, latency, retries, vendor request ID, credits (if returned), user/tenant ID hash. Not the query/payload for sensitive inputs.
- Emit metrics: call count, error rate by type, p95 latency, cache hit rate, credits/spend per day.
- Alert on: error-rate spike, 402/no-credits, auth failures (401), spend threshold, webhook signature failures (Composio).
- If Sentry is installed, capture unexpected connector errors (`upstream`, repeated `timeout`) with tags (`connector: "exa"`, `operation: "search"`) and no PII.

## 8. Test matrix for every connector

1. Happy path against the real API in staging (or a mocked recorded response).
2. Invalid input rejected before any vendor call (bad URL, missing query, over-limit).
3. Vendor 429 → retry honors `Retry-After` and eventually surfaces `rate_limited`.
4. Vendor 401/402 → no retry, clear operator alert, user-friendly message.
5. Timeout → aborted request and fallback/degraded UI.
6. Kill switch (`*_DISABLED=1`) disables the feature without a deploy.
7. Cache hit does not call the vendor; expired entry refreshes.
8. Per-user quota blocks the 11th call with 429 and a reset time.
9. Secret not present in client bundle (grep the built client output for the key name/value pattern).
