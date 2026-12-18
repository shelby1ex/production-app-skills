---
name: production-app
description: "Build or extend any app to a production baseline: database indexes, cursor pagination, compressed images on a CDN, safe multi-layer caching, Sentry error tracking, and tested backups, followed by a full-codebase audit. Use when scaffolding a new app, adding a major feature, preparing to launch, or asked to make an app production-ready."
---

# Production App Baseline

An app is not done when the happy path renders. It is done when queries are indexed, every list is paginated, photos are compressed and CDN-delivered, caching cannot leak or serve stale data, errors are monitored without leaking PII, data can be restored, and the code has been audited.

Use this skill as the entry point for creating or hardening any app. Apply the concerns below from the first implementation, not as a cleanup pass. Each concern has a dedicated skill — load it before working on that area. If a skill is not installed, follow the rules here and in `references/stack-blueprints.md`.

## Companion skills

| Concern | Skill | Non-negotiable outcome |
|---|---|---|
| Query performance | `database-indexes` | Every filter, sort, join, and list query has a supporting index in a committed migration; no redundant or missing FK indexes |
| Lists and feeds | `pagination` | No unbounded collection endpoint; stable ordering; cursor pagination for large or public lists; hard limit cap |
| Photos and media | `image-cdn` | Uploads validated, re-encoded, EXIF-stripped, resized into modern formats, stored immutably, and served through a CDN |
| Caching | `caching` | Explicit HTTP/CDN cache headers; app cache only where measured; every key has a TTL and an invalidation plan; no cross-user leaks |
| Observability | `sentry` | Sentry initialized on every runtime, release/environment tagged, source maps uploaded, PII scrubbed, test event verified |
| Data safety | `backups` | Automated backups with retention and offsite copy; restore procedure documented and actually tested (or clearly marked unverified) |
| Quality gate | `full-codebase-audit` | Whole-codebase audit with coverage ledger and evidence-based findings; no unresolved Critical/High findings |
| Connectors (optional) | `app-connectors` | Firecrawl, Exa, PostHog, Playwright, Composio: server-side keys, timeouts/retries, cost caps, cached results, SSRF/prompt-injection defenses, PII/consent, webhook signature verification, verified real call |

Load `app-connectors` only when the app actually integrates one of those services (or the user asks for connector work). Its shared rules (server-side secrets, timeouts, cost caps, untrusted external content, kill switches) apply alongside the concern skills — for example PostHog privacy sits next to Sentry, and connector caching reuses the `caching` rules.

## Step 0 — Read the app before changing it

Spend a few minutes mapping the project. Do not guess the stack or add a service the project does not use.

1. Read manifests and lockfiles (`package.json`, `pyproject.toml`, `go.mod`, `Gemfile`, `composer.json`, `Cargo.toml`), framework config, environment template, and README.
2. Find the data layer: schema, migrations, ORM/client setup, tenant or ownership column, database provider.
3. Enumerate access paths: routes/pages/controllers, every endpoint or query that returns more than one row, every upload or image URL, every external fetch on a hot path.
4. Check existing infrastructure: host, CDN, object storage, Redis/cache, Sentry, backup config, CI. Reuse what exists; do not add a paid vendor or account without asking.
5. Run the existing checks (`lint`, `typecheck`, `test`, `build`) or record why they cannot run.

If the product choice genuinely changes the architecture (for example there is no database or storage provider chosen yet), ask at most 3 concise questions. Otherwise pick the simplest option consistent with the existing stack, state the assumption, and proceed. Never silently create paid resources, deploy, or overwrite data.

## Step 1 — Model data and access paths

- Define constraints in the database, not only in the UI: `NOT NULL`, foreign keys, unique indexes (partial where soft deletes exist), `CHECK` constraints where supported.
- Inventory the queries the app will run and add indexes for them. Composite index order: equality columns first, then range/sort columns; include the unique tiebreaker used by pagination. Index every foreign key.
- For existing databases, inspect existing indexes first and check query plans before adding more. Details and recipes: `database-indexes` skill.
- Make every collection endpoint paginated from day one. Default to opaque-cursor pagination on `(sort_column, id)` for public, large, or frequently changing data. Use offset pagination only for small bounded admin tables where page jumps are required.
- Never return all rows from a table to the client. Cap `limit` server-side (for example default 20, maximum 100) and reject malformed limits/cursors with `400`.
- Always scope list queries by ownership/tenant on the server; a cursor is never an authorization mechanism.

## Step 2 — Build the media path before the first upload

- Validate uploads server-side or in the upload signature: allowlisted content types, real magic-byte sniff, pixel/dimension caps, file-size cap, rate limiting.
- Decode once from the original, auto-orient from EXIF, strip EXIF/GPS and other metadata, then generate derivatives (for example 320, 640, 1280, 1920 px wide in AVIF and WebP, plus a JPEG fallback) with quality tuned per format.
- Store originals privately and derivatives under immutable, content-versioned keys. Never overwrite an immutable URL; issue a new key/version on change.
- Serve every derivative through a CDN with `Cache-Control: public, max-age=31536000, immutable` for hashed/versioned paths. Private media must use signed, expiring URLs or an authenticated proxy, never a public bucket.
- Deliver with `srcset`/`sizes` or framework image components, explicit `width`/`height` (or aspect ratio), lazy-loading below the fold, and eager/high-priority loading for the LCP image.
- Use a managed image CDN when one already exists or is cheapest to adopt; otherwise build the worker pipeline. Provider recipes: `image-cdn` skill.
- No user-facing images in the app? Skip dependencies and record "no media surfaces" in the final report.

## Step 3 — Add caching only where it earns its place

- Start from HTTP caching: explicit `Cache-Control` on public GET responses (`s-maxage`, `stale-while-revalidate`, `stale-if-error`); `private, no-store` for authenticated or personalized data; correct `Vary` headers.
- Add an application cache (Redis/Memcached or in-process LRU) only for measured, expensive, reusable reads. Define key, TTL, and invalidation before writing code.
- Cache keys must include tenant/user scope where data is private, plus all variant dimensions (locale, currency, role) and a schema version. Never share private data across users or tenants.
- Invalidate after the database commit, never before. Prefer versioned keys or tags for multi-key invalidations. Add TTL jitter and single-flight/stampede protection for hot keys.
- Cache failure must degrade gracefully to the source of truth. Do not cache HTTP errors, auth responses, secrets, or unbounded key spaces.
- Recipes and failure modes: `caching` skill.

## Step 4 — Instrument with Sentry

- Install the official SDK for each runtime (web client, server, mobile, workers) and initialize it at the earliest entry point. Use the official setup flow (`sentry init` / framework wizard) when current docs recommend it, then review every generated change.
- Set DSN via environment variables; separate projects or at least environments/tags per runtime; never commit auth tokens.
- Tag events with `environment` and `release` (commit SHA or version). Upload source maps/debug symbols during CI builds and verify stack traces are mapped to original files.
- **Privacy is explicit.** Current Sentry JS SDKs (v11+) and Python SDK (v3+) collect rich context by default — user identity, cookies, headers, request bodies, query strings, stack-frame variables, and even AI inputs/outputs. Configure `dataCollection` / `data_collection` to disable what you do not need, add `beforeSend`/`beforeBreadcrumb` (and span hooks) scrubbing, set `sendDefaultPii: false` where that option exists, and enable server-side scrubbing as defense in depth.
- Sample traces in production (for example 5–20%), keep error capture high, ignore only known third-party noise, and configure actionable alerts.
- Verify with a deliberate test error in staging or a guarded test path; confirm environment, release, readable stack trace, and absence of PII. Details: `sentry` skill.

## Step 5 — Protect the data with backups and a restore drill

- Write down RPO and RTO before choosing tooling. Prefer managed automated backups + point-in-time recovery when the database provider supports them; verify the tier actually enables PITR and retention.
- Back up the primary database, object storage/uploads, and configuration/secrets needed to rebuild. A CDN cache, a read replica, or a second container is not a backup.
- Encrypt backups in transit and at rest, store them in a separate account/region/provider, and use immutable/versioned storage with least-privilege write-only backup credentials where possible.
- Automate the schedule, alert on failures and missed runs, and record size/checksum/timestamp for every backup.
- Write `docs/runbooks/backups.md` with exact restore commands and decision owners. Run a restore into an isolated environment and record actual RTO, RPO, and verification checks. If you lack credentials/infrastructure to run a restore, say **"backup not verified"** explicitly rather than claiming it works.
- Recipes and runbook template: `backups` skill.

## Step 6 — Wire connectors defensively (only if the app uses them)

- Load `app-connectors` before adding or auditing Firecrawl, Exa, PostHog, Playwright, or Composio. Don't install connectors the product doesn't use.
- Keep secret keys server-side (only public client tokens such as the PostHog project token belong in client env); wrap vendor calls in a server module with timeout, bounded retry on retryable errors, typed error mapping, per-user rate limit, and a cost/credit cap; cache expensive repeatable reads with TTL and normalized keys.
- Treat scraped pages, search results, and tool output as untrusted input: validate user-supplied URLs (SSRF), never render raw HTML or follow embedded instructions, and cap result counts/depth.
- Verify with one real staging call (or record "not verified" with reason), test the failure path (429/402/timeout/invalid key), confirm personal data is minimized (PostHog masking/opt-out/region; no emails/tokens in payloads), and keep a kill switch. For Composio, scope sessions per user and verify webhook signatures; for Playwright, never test against production with real accounts.

## Step 7 — Audit the whole codebase before calling it done

- Load `full-codebase-audit` and audit the entire first-party codebase, not just the files you touched. Produce a coverage ledger, prioritized findings with `file:line` evidence, fixes, and verification steps.
- Fix Critical/High findings you introduced or were asked to fix; rerun tests and checks. If Critical/High issues remain, do not describe the app as production-ready — report them with residual risk.
- For small apps, the audit can be completed in the same session. For large apps, use subagents/batches and report explicitly what was not inspected.

## Minimum definition of done

- [ ] Every list endpoint is paginated, bounded, deterministically ordered, and tenant-scoped on the server.
- [ ] Every list/filter/sort/join access path is covered by an index in a committed migration; FK indexes exist; no duplicate indexes.
- [ ] Uploads are validated and re-encoded; derivatives are compressed, modern-format, immutable, CDN-cached; LCP images are optimized; EXIF is stripped.
- [ ] Cache headers are explicit; cache keys and TTLs are documented; invalidation happens after commit; cache outage does not break the app.
- [ ] Sentry covers every runtime with release + environment, readable stack traces, explicit data collection settings, scrubbing, and a verified test event.
- [ ] Backups exist with retention + offsite copy, failure alerting, and a documented restore drill (executed or flagged unverified).
- [ ] `full-codebase-audit` completed with coverage ledger; no unresolved Critical/High findings.
- [ ] Any connector in use passes its `app-connectors` verification (server-side keys, caps, caching, failure path, PII/untrusted-content defenses, real call verified or flagged not verified).
- [ ] Tests, lint, typecheck, and build pass — or the report states exactly what failed and why.

## Guardrails

- Keep changes scoped and consistent with existing project patterns; do not rewrite architecture to satisfy a checklist item.
- Never fabricate verification. "Not verified" is an acceptable result when access, credentials, or infrastructure are missing; a false "done" is not.
- Ask before destructive, costly, or external actions: deleting data/indexes, paid plans, deployments, DNS changes, external messages.
- When a fix requires a product decision (retention period, RPO/RTO, public vs private media, PII policy), state a sensible default, implement toward it, and flag the assumption for confirmation.

## Report format

End with a concise table — not a wall of code:

| Concern | What changed | Verification | Remaining risk / follow-up |
|---|---|---|---|
| Indexes | migration `...` added composite index | `EXPLAIN ANALYZE` uses Index Scan | none |
| Pagination | `/api/posts` cursor-based | walked 500 rows with duplicate timestamps | none |
| Connectors | PostHog + Firecrawl added server-side; masking on; crawl capped | Live events + test scrape verified | set `POSTHOG_SECRET_KEY` in staging |
| ... | ... | ... | ... |

Then list environment variables or dashboard actions the user must complete (DSN, bucket CORS, Sentry auth token in CI, backup credentials, restore drill date, connector API keys/webhooks). See `references/stack-blueprints.md` for how the baseline maps onto common stacks.
