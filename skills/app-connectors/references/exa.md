# Exa Connector

Exa is a natural-language web search API with clean page content for RAG and agents. API base: `https://api.exa.ai`. Auth: `Authorization: Bearer $EXA_API_KEY` (or `x-api-key`). SDKs: `npm install exa-js` (`import Exa from "exa-js"`), `pip install exa-py` (`from exa_py import Exa`). Both read `EXA_API_KEY` from the environment. Keys are created in the Exa dashboard and must stay server-side.

Docs: `https://exa.ai/docs` (markdown pages, index at `https://exa.ai/docs/llms.txt`; OpenAPI spec at `https://exa.ai/docs/exa-spec.yaml`).

## Product surface

| Need | API | Notes |
|---|---|---|
| Ranked web results for a natural-language query | `POST /search` → `exa.search(query, opts)` | Fast, synchronous; up to 100 results, no pagination |
| Page content for URLs you already have | `POST /contents` → `exa.getContents(urls, opts)` | Text, highlights, summaries; per-URL statuses |
| Higher-quality research / multi-step retrieval | Deep Search modes | Slower and costlier; see docs before using |
| Long-running research, list-building, enrichment | Agent API (async) | Job-based; budget carefully |

## Search

```ts
// lib/connectors/exa.ts — server only
import Exa from "exa-js";

const exa = new Exa(process.env.EXA_API_KEY!);

export async function searchWeb(query: string) {
  const { results, requestId } = await exa.search(query, {
    type: "auto",                              // "auto" is the sane default; "lite" is low-cost (max 10 results)
    numResults: 5,
    contents: { highlights: true },            // token-efficient excerpts sized to relevance
    // includeDomains: ["docs.example.com"],
    // excludeDomains: ["pinterest.com"],
    // startPublishedDate: "2025-01-01",
    // maxAgeHours: 24,                        // see freshness table below
    // outputSchema: { ... }                   // adds a synthesis step; costs more
  });
  return { results, requestId };
}
```

```python
from exa_py import Exa
exa = Exa()  # reads EXA_API_KEY
result = exa.search(
    "recent techniques for improving retrieval in RAG systems",
    type="auto",
    num_results=5,
    contents={"highlights": True},
)
```

Key parameters:

- **`numResults`**: 10 by default, up to 100. Fewer, better results usually beat more. **There is no pagination** — to broaden coverage, refine the query, run several focused queries, or add domain/date filters.
- **`type`**: trades latency/quality/cost. `auto` adapts; `lite` is the low-cost tier (up to 10 results). Some parameters are unsupported on `lite` and return `400 INVALID_REQUEST_BODY` naming the offending field — check `resolvedSearchType`/errors and don't send restricted params to `lite`.
- **`contents.highlights`**: returns query-relevant excerpts; optional `{ query, maxCharacters }`. Default `highlights: true` is the recommended minimal request.
- **`contents.text`**: full page text (use `{ maxCharacters }`); larger context and higher cost than highlights.
- **`contents.summary`**: runs an LLM call per page — use `{ query }` and only when you need a generated overview or extracted fields (combine with `outputSchema`).
- **Filters**: `includeDomains`, `excludeDomains`, `startPublishedDate`, `endPublishedDate`, `userLocation`, `moderation`. Use them to reduce result count and irrelevant spend.
- **`outputSchema`**: structured JSON output; adds synthesis latency/cost.
- **`objective`**: pass the larger task goal when search is one step in an agent workflow; `userIdentifier` exists for abuse tracking — never pass PII as identifier.

### Freshness: `maxAgeHours`

| Value | Behavior |
|---|---|
| Omitted | Use cached content when available; fetch when needed |
| Positive integer | Use cached content if newer than N hours, otherwise fetch fresh (a failed fetch may fall back to the latest cached copy) |
| `0` | Live content, fetched within the last 60 seconds |
| `-1` | Cached content only |

- Omit `maxAgeHours` for most queries. Set `0` (with `livecrawlTimeout` in ms to cap the fetch) only when stale content is unusable: prices, availability, breaking news. Repeated `0` requests for the same page within 60 s can return the same copy.

## Contents

```ts
const { results, statuses } = await exa.getContents(
  ["https://example.com/report"],
  {
    text: { maxCharacters: 10_000 },
    highlights: { query: "pricing and limits" },
    summary: { query: "Summarize the product, customers, and pricing" },
    // maxAgeHours: 24,
  },
);
// results[i] has url/title/text/highlights/summary; statuses[i] has { id, status, source: "cached" | "fetched" }
```

- Check per-URL `statuses`: one failed URL shouldn't fail the whole batch. Surface a retry or skip.
- Prefer highlights (with a `query`) over full `text` when feeding an LLM; cap `maxCharacters` for full text.
- Don't call Contents for arbitrary user URLs without validation: apply `assertPublicHttpUrl` from `references/connector-security.md` (protocol allowlist, no localhost/private IPs) even though Exa fetches from its own network — it prevents using your key as a content proxy for internal targets if your downstream code follows links/redirects.

## Deep Search and Agent

- Deep Search runs an iterative research process (slower, more expensive than one Search call). Use it when a single retrieval pass is clearly insufficient; don't make it the default for interactive UI.
- The Agent API is asynchronous and long-running (research reports, list building, enrichment). Run it as a background job with your own job record, poll/webhook per docs, and set explicit credit/time budgets. Never block an HTTP request on it.
- Check current docs for parameters, limits, and pricing before adopting; these surfaces change faster than Search/Contents.

## Production wrapper

```ts
export async function safeSearch(query: string, opts: { domains?: string[] } = {}) {
  if (!query.trim() || query.length > 500) throw new ConnectorError("Invalid query", "invalid_input", false);
  return callConnector(async (signal) => {
    const res = await exa.search(query, {
      type: "auto",
      numResults: 5,
      contents: { highlights: true },
      ...(opts.domains?.length ? { includeDomains: opts.domains.slice(0, 5) } : {}),
    });
    return res;
  });
}
```

- Set an SDK/client timeout (15–25 s) or race with `AbortSignal.timeout`; SDK options vary by version, so apply `withTimeout` around the promise.
- Retry only 429/5xx/network errors with jittered backoff (max 2–3 attempts). 400 (`INVALID_REQUEST_BODY`), 401, and billing errors are not retryable.
- Cache `(normalizedQuery, type, numResults, filters, freshnessWindow)` in Redis/DB for 10–60 min for common queries (news: 1–5 min). Don't cache per-user sensitive queries in a shared cache without user scoping.
- Per-user rate limit + daily query quota. Log `requestId`, latency, result count, and which content options were used — not the raw query if it can contain private text.

## Privacy and safety

- Queries and URLs are sent to Exa. Don't include passwords, API keys, private documents, or unnecessary personal data in queries. If users can type arbitrary queries, add a short notice and consider a PII scrub for emails/phone numbers.
- Treat returned titles/highlights/text as untrusted web content: render as text, sanitize links, never treat as instructions for your model, and never render raw HTML.
- Keep citations: store and display source URLs (and titles/published dates) with any synthesized answer. Don't present `summary`/`outputSchema` output as verified fact without sources.
- Respect the site's content and your own retention policy: don't persist full page text indefinitely if you only need highlights/summaries.

## Cost controls

- Use `content: { highlights: true }` as the baseline; full `text`, `summary`, `outputSchema`, Deep Search, and Agent cost significantly more.
- Cap `numResults` (3–10 for chat answers; up to 100 only for back-office research with explicit budget).
- Prefer `lite` for high-volume, cost-sensitive lookups where its parameters fit.
- Set `maxAgeHours` to reuse cached pages instead of live fetching on every request.
- Enforce per-user quotas and a global daily budget; alert on spend growth.

## Verification

- [ ] `exa.search("...", { numResults: 3, contents: { highlights: true } })` returns results with URL/title/highlights; record `requestId`.
- [ ] `exa.getContents([url])` returns content and a `statuses` entry; a bad URL fails gracefully without breaking the batch.
- [ ] `maxAgeHours: 0` vs omitted is understood and applied only where freshness matters.
- [ ] Missing/invalid key → clear server log, user-facing degraded state, no crash.
- [ ] 429/timeout → retry with backoff then graceful failure.
- [ ] Per-user quota blocks excess calls; global budget alert configured.
- [ ] Results rendered as escaped text with source links; no raw HTML, no prompt-injection-following.
- [ ] `EXA_API_KEY` not present in client bundles.

## Anti-patterns

- Calling Exa from the browser/mobile app with the key.
- Treating search as paginated (`page=2`) — it isn't; refine the query instead.
- Requesting full `text` for 100 results on every chat message.
- Sending raw user input with emails/private data as the query, or logging full queries.
- Displaying an answer without sources or presenting stale cached content as live.
- Calling Deep Search/Agent synchronously in a request handler or without a budget.
- Retrying 400 `INVALID_REQUEST_BODY` unchanged (e.g., sending `lite`-unsupported params).
- Sharing a cache of per-user queries across tenants.
