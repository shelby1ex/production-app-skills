---
name: app-connectors
description: "Integrate and harden production connectors for apps and AI agents: Firecrawl (web scrape/crawl/search/extract), Exa (neural web search and contents), PostHog (analytics, session replay, feature flags, experiments, error tracking), Playwright (E2E browser tests, auth state, CI traces, agent-driven UI verification), and Composio (user-scoped tool sessions, OAuth connected accounts, tools, triggers/webhooks). Covers server-side API keys, timeouts and retries, cost/credit caps, caching, SSRF and prompt-injection defenses, PII/consent, feature-flag defaults, webhook signature verification, and test flakiness. Use when adding or auditing any of these five connectors in a web, mobile, or backend app."
---

# App Connectors

Adding a connector is not `npm install` plus an API key in the browser. Each connector below has the same production obligations: **secrets stay server-side, every call has a timeout and a failure path, spend is capped, untrusted web/tool output is treated as hostile, personal data is minimized, and someone can verify it works.**

This skill covers five connectors used in AI-enabled apps:

| Connector | Role | Reference |
|---|---|---|
| **Firecrawl** | Turn URLs/sites into clean markdown, structured JSON, search results, or crawled datasets | [references/firecrawl.md](references/firecrawl.md) |
| **Exa** | Natural-language web search and page content for RAG/agents | [references/exa.md](references/exa.md) |
| **PostHog** | Product analytics, session replay, feature flags, experiments, error tracking | [references/posthog.md](references/posthog.md) |
| **Playwright** | End-to-end browser tests, CI verification, agent-driven UI checks | [references/playwright.md](references/playwright.md) |
| **Composio** | Per-user agent sessions, OAuth connections to 1,000+ apps, tool execution, triggers | [references/composio.md](references/composio.md) |

Shared rules that apply to all five (and any future connector): [references/connector-security.md](references/connector-security.md).

## Rules for every connector

1. **Secret keys live only on the server** in environment variables/secret manager, never in `NEXT_PUBLIC_*`, mobile bundles, or git. Public tokens (PostHog project token, Composio Connect Link user flow) are the exception and must still be least-privilege.
2. **Wrap every vendor call in a server-side client module** with: timeout, bounded retries with jittered backoff for retryable errors only, typed error mapping, per-user rate limit, and a cost/credit guard. Never call a paid API directly from a component or mobile screen with a secret key.
3. **External content is untrusted input.** Web pages, search results, and tool responses can contain prompt injection, XSS, malicious links, or instructions aimed at your LLM. Do not interpolate them into system prompts, HTML, or shell commands. Render text safely, cite sources, and keep the model's action permissions separate from content it reads.
4. **Validate any user-supplied URL** before handing it to a fetching connector (Firecrawl, Exa contents): allow only `http(s)`, resolve DNS and reject loopback/private/link-local/metadata addresses, cap redirects, or delegate to the provider's URL safety and don't expose raw content blindly.
5. **Bound the spend.** Cap result counts, crawl pages, output tokens, and crawl depth; add per-user and global daily limits; alert on spend/usage anomalies; prefer cached content over fresh fetches (Firecrawl `maxAge`, Exa `maxAgeHours`, your own response cache).
6. **Cache expensive, repeatable reads** with a TTL and a normalized key (query, options, locale, recency window). Never cache a failure for the full TTL.
7. **Minimize personal data.** Don't send emails, names, secrets, or private user content to search/scrape/indexing connectors; configure PostHog masking, opt-out, and EU/US region deliberately; keep connector logs to IDs/metadata, not payloads.
8. **Make failures graceful.** Timeouts, 429s, 402 insufficient credits, and vendor outages should produce a user-visible degraded state (fallback content, retry button, or feature off), log to Sentry with the request ID, and never crash the request or loop retries.
9. **Verify with a real call** in staging (or explicitly record "not verified" when no key is available). A connector with no test request and no error-path check is not integrated.
10. **Keep a kill switch / flag** to disable any connector without a deploy (env var, feature flag, or config) and document the env vars the operator must set.

## Workflow

### 1. Detect which connectors the project uses or needs

- Grep for packages/env: `firecrawl`, `FIRECRAWL_API_KEY`, `exa-js`, `exa_py`, `EXA_API_KEY`, `posthog`, `POSTHOG`, `@playwright/test`, `playwright`, `@composio`, `composio`, `COMPOSIO_API_KEY`.
- If the app is new and the user asked for one of these connectors, use the relevant reference's setup path; don't install all five "just in case".
- If the app already uses a different vendor for the same job (e.g., another analytics tool, another scraper, another automation platform), do not add a duplicate — audit the existing one or ask.

### 2. Read the connector reference and integrate on the server first

- Create one module per connector (e.g., `lib/connectors/firecrawl.ts`, `lib/connectors/exa.ts`, `lib/connectors/posthog-server.ts`, `lib/connectors/composio.ts`) and one client-safe module where the connector requires browser/mobile SDK initialization (PostHog only).
- Add env vars to `.env.example` with comments and validate them at startup (fail fast if required; allow disabling optional connectors).

### 3. Add the failure, cost, and privacy controls listed above

- Per-user rate limits (reuse the app's existing rate limiter or DB counter) for any user-triggered paid call.
- Timeouts (for example 15–30 s for search/scrape, 60–120 s for crawl/extract) and retries only on 429/5xx/network errors with backoff + jitter.
- Caching table or Redis entries for repeated queries (see the `caching` skill).
- PostHog: event taxonomy doc, privacy settings, identity lifecycle.
- Playwright: tests target staging/local, never production; CI artifacts for traces.
- Composio: sessions keyed by stable user id, tool allowlist, confirmation for writes, verified webhooks.

### 4. Verify

- Firecrawl: one `scrape`, one `search`, one async `crawl` (poll to completion), one `extract` with schema; one invalid URL; one simulated 429/timeout fallback.
- Exa: one `search` with highlights and one `getContents`; confirm `maxAgeHours` behavior in the request; error path when `EXA_API_KEY` is missing/invalid; cost cap on `numResults`.
- PostHog: events visible in the project (Live events), identify/reset on login/logout, a feature flag evaluated with a safe default when PostHog is unreachable, session-replay inputs masked, no PII in event properties.
- Playwright: `npx playwright test` green locally and in CI; trace of a failed test opens with the trace viewer; auth setup project works; `forbidOnly` enabled on CI.
- Composio: a session created for a test user, a read-only tool executed against a connected account, a missing connection returns a Connect Link (not an error), webhook signature verification rejects a tampered payload, and `user_id` isolation is respected.

### 5. Report in the app baseline format

Add connector rows to the production report table (what changed, verification, remaining risk) and list the env vars / dashboard settings the operator must complete (API keys, allowed origins, reverse-proxy host, webhook URL, OAuth redirect URIs, PostHog project region, etc.).

## Definition of done

- [ ] Connector is server-side (or uses only a public client token where required) and its secret env vars are documented in `.env.example`; no secrets in client bundles.
- [ ] A typed wrapper module handles timeout, retry/backoff, error mapping, usage limits, and a disable switch.
- [ ] User-supplied URLs/inputs are validated; external content is not trusted as instructions or rendered as raw HTML.
- [ ] Paid calls have per-user and global caps; results are cached where repeatable; spend/usage is observable.
- [ ] Personal data sent to the connector is minimized; consent/opt-out/masking is configured for analytics; region/hosting choices are explicit.
- [ ] Failure paths are implemented and tested: timeout, 429, 402/no credits, invalid key, vendor outage; the app degrades gracefully and logs to Sentry without payloads.
- [ ] Verification call made in staging or explicitly reported as "not verified" with the reason.
- [ ] Operator follow-ups listed (env vars, dashboard settings, webhook endpoints, CI secrets).

## Anti-patterns

- `NEXT_PUBLIC_FIRECRAWL_API_KEY`, `NEXT_PUBLIC_EXA_API_KEY`, `NEXT_PUBLIC_COMPOSIO_API_KEY`, or any paid vendor key in an Expo app.
- Calling Firecrawl/Exa/Composio directly from the browser and exposing the key in the network tab.
- Rendering scraped/search markdown as raw HTML (`dangerouslySetInnerHTML`) or trusting its instructions.
- No timeout/retry policy around vendor HTTP calls; a stuck vendor hangs your request until the platform kills it.
- Retrying 400/401/402/403 forever; retrying a POST that creates a crawl/extract job without idempotency.
- Uncapped `limit`/`numResults` from client input; unbounded crawl depth; running agents with uncapped credits.
- Caching failures or caching per-user Exa results in a shared cache without scoping.
- Sending user emails or private documents into search queries or event properties.
- PostHog `identify` before consent if the product requires consent; forgetting `reset()` on logout (next user inherits the session).
- Feature flags without a safe default → user sees nothing while flags load or PostHog is down.
- Playwright `waitForTimeout`, tests depending on seeded production data, tests that all share one mutable account in parallel, or `test.only` reaching CI.
- Composio `userID = "default"` or email in production; one session shared across users; unrestricted toolkits for an agent with write access.
- Trusting a Composio webhook without verifying its signature and without `webhook-id` idempotency.
- Leaving `subscribe()` WebSocket in production trigger code.

## References

- [references/connector-security.md](references/connector-security.md) — shared server wrapper pattern, SSRF/URL validation, prompt injection, PII/cost/observability rules, env template.
- [references/firecrawl.md](references/firecrawl.md) — scrape/search/crawl/extract, async jobs and webhooks, caching with `maxAge`, credit/rate limits, errors, prompt-injection check.
- [references/exa.md](references/exa.md) — Search and Contents APIs, `type`/`numResults`/`highlights`/`maxAgeHours`, caching, cost caps, citations, agent usage.
- [references/posthog.md](references/posthog.md) — Next.js/React/Node/React Native setup, identity lifecycle, event taxonomy, privacy/masking/consent, feature flags (client + server local evaluation), error tracking, verification.
- [references/playwright.md](references/playwright.md) — config, auth via storageState, selectors and web-first assertions, test data, API tests, CI with traces/shaders, flaky-test rules, agent browser verification.
- [references/composio.md](references/composio.md) — sessions v3, user id mapping, Connect Links, tool access/approval, providers/MCP, triggers + webhook verification, legacy direct execution, security/audit checklist.
