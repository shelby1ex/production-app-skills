# Codebase Audit Checklist

Work through every section; mark items as applicable / not applicable with a one-line reason, and cite `file:line` evidence for anything that fails. Items that overlap with companion skills (indexes, pagination, media, caching, Sentry, backups, connectors) are named explicitly — use their checklists for details.

## 1. Authentication and sessions

- [ ] Every non-public route/action/API resolves the caller from a server-verified session/token — not from a header, query param, body userId, cookie that is only base64-encoded, or client-supplied JWT decoded without signature verification.
- [ ] JWT verification pins algorithm (`alg` allowlist), validates `iss`, `aud`, `exp`, `nbf`, and rejects `none`/unsigned tokens; keys fetched from the issuer (JWKS) with caching; no hardcoded secret unless required and strong.
- [ ] Session cookies: `HttpOnly`, `Secure` in production, appropriate `SameSite`, scoped `Path`/`Domain`; session ID rotated on login and privilege change; server-side revocation exists for logout/password change.
- [ ] Password storage uses a modern memory-hard hash (argon2/bcrypt/scrypt) with per-user salt; no MD5/SHA-1/plaintext; password change requires current password or reset token.
- [ ] Login/registration/reset endpoints rate-limited and resistant to user enumeration (generic errors); reset tokens single-use, expire, stored hashed, invalidated after use.
- [ ] OAuth social/SSO: `state` parameter (and PKCE for public clients) verified; redirect URI allowlisted; email linking requires verified email; account linking doesn't let one provider hijack another's account.
- [ ] MFA/step-up flows (if present) cannot be bypassed by calling the next endpoint directly; recovery codes invalidated after use.
- [ ] Admin/internal endpoints require explicit role check in the handler/service (not just hidden navigation or middleware that can be bypassed).
- [ ] Test/seed accounts, default credentials, and debug login backdoors are disabled in production.
- [ ] Logout actually invalidates the session/token server-side (or short-lived token + refresh revocation); client-only cookie deletion is noted as residual risk.

## 2. Authorization and tenant isolation

- [ ] Every object read/write by ID checks ownership/tenant from the authenticated session (`WHERE id = $1 AND tenant_id = $session.tenant_id`), not just "logged in".
- [ ] Every list/search/export/aggregate query is scoped to tenant/user; filters (`where`, `tenantId`, `userId`, `role`) never come from raw request bodies/query strings that can be overridden.
- [ ] Query builders / ORMs: no `findUnique({ where: { id } })` followed by a UI-only ownership check; check-then-act paths re-verify scope at write time.
- [ ] Multi-tenant: tenantId derived from session/membership lookup, not from `x-tenant-id` header without verifying membership; cross-tenant FK references rejected (e.g. assigning a project belonging to another tenant).
- [ ] Database-level guard where practical (RLS enabled and policies correct, or composite unique/FKs including tenant). RLS policies themselves scoped to `auth.uid()`/tenant claim, not `USING (true)`.
- [ ] Bulk/batch endpoints check ownership for every ID, not just the first; admin impersonation is audited and time-limited.
- [ ] Role/permission checks happen server-side in the service layer; role changes require appropriate privilege; users cannot change their own role/plan via mass assignment.
- [ ] Objects referenced by indirect IDs (tokens, slugs, public links, signed URLs) don't leak other tenants' data; public sharing is intentional and revocable.
- [ ] Server actions/route handlers/GraphQL resolvers/cron endpoints all apply the same authorization as REST equivalents. Cron/webhook endpoints authenticate with signatures/shared secrets, not obscurity.

## 3. Input handling and injection

- [ ] SQL: parameterized queries everywhere; raw SQL escape hatches (`$queryRawUnsafe`, `$executeRawUnsafe`, `sql.raw`, `sequelize.query` with interpolation, Python `.raw()`/`.extra()`/f-strings, Go `fmt.Sprintf` into query, string concatenation) reviewed line by line.
- [ ] NoSQL (Mongo/Firestore): request body not passed directly as filter/update; operator injection (`$ne`, `$gt`, `$where`, `$regex`) blocked; select/projection/update operators allowlisted.
- [ ] ORM mass assignment: `req.body` spread into `create`/`update`/`fill` allowing `role`, `isAdmin`, `tenantId`, `credits`, `price`, `verified`; explicit allowlists used.
- [ ] OS commands: no user input reaching `exec`/`spawn` with shell, `eval`, `new Function`, `child_process.exec`, Python `shell=True`/`os.system`, Rails `system`/backticks. If unavoidable, arguments array + allowlist.
- [ ] Templates/HTML: no server-side template injection from user input (e.g. Jinja2 `render_template_string`, Handlebars compile, `EJS` dynamic templates); XSS: React/Vue escaping intact (`dangerouslySetInnerHTML`, `innerHTML`, `v-html`, `|| raw` reviewed); HTML sanitized with a maintained library if rich text is required.
- [ ] Paths and files: user-controlled paths passed to `fs.readFile`, `sendFile`, `res.download`, `path.join(uploadDir, name)` are validated against traversal (`..`, absolute paths); filenames never taken raw from uploads.
- [ ] SSRF: every server-side fetch of a user-supplied URL validates scheme, resolves DNS and blocks private/loopback/link-local/metadata IPs, caps redirects, or delegates to a safe proxy. Same for webhooks, image import, link previews, PDF generators, connector calls.
- [ ] Open redirects: `redirect`/`returnTo`/`next` params restricted to relative paths or an allowlist.
- [ ] Deserialization: no `pickle.loads`, `yaml.load` (use `safe_load`), `node-serialize`, Ruby `Marshal.load`, PHP `unserialize` on untrusted data.
- [ ] Prototype pollution: recursive merge of request bodies into objects (`lodash.merge`, `Object.assign` deep utils) reviewed; JSON schema validation / allowlists applied.
- [ ] Email/header injection: user input in headers / `to`/`cc`/`replyTo`, CRLF stripped; CSV/Excel exports guard against formula injection (`=`, `+`, `-`, `@` prefixes).
- [ ] ReDoS: catastrophic regex on user input; JSON body size limits set at proxy and framework; multipart field limits; array length caps.
- [ ] Validation at every trust boundary: API handlers, server actions, webhooks, queue consumers, CLI imports, third-party callbacks — schema validation (zod/pydantic/joi/validator) on parsed data, not cast/`as` only.

## 4. API surface and browser boundaries

- [ ] Rate limits on authentication, password reset, email/SMS sending, file upload, paid/LLM calls, search/export endpoints, and webhooks; keyed by user/IP and backed by shared store where multi-instance.
- [ ] CSRF: cookie-authenticated state-changing endpoints protected by SameSite + CSRF token or origin checks; GET handlers don't mutate state; JSON-only APIs still check Origin/Referer when cookies are used.
- [ ] CORS: no `Access-Control-Allow-Origin: *` with credentials; origin allowlist strict (no regex/suffix bypasses, no `null` origin, no reflection of arbitrary Origin).
- [ ] Webhooks/integrations: signature verified over raw body with constant-time compare; timestamp tolerance; replay protection/idempotency key; handler acknowledges fast and processes async; failures retried safely.
- [ ] Pagination: no unbounded list endpoints; limit capped server-side; cursor/offset stable; filters scoped. See `pagination` skill.
- [ ] Errors: generic messages to clients; stack traces, SQL errors, internal IDs, framework debug pages not leaked; global exception handler installed; correct status codes (401 vs 403, 404 for unauthorized resources when appropriate).
- [ ] HTTP method/route checks: each handler restricts methods; debug endpoints, GraphQL introspection/playground, API docs, source maps, and health details restricted in production.
- [ ] GraphQL (if used): depth/complexity limits, disabled introspection in prod, per-field authz, batching limits.
- [ ] WebSocket/SSE: connection authenticated; per-channel/room authorization; server doesn't broadcast tenant data across subscriptions.

## 5. Data layer and integrity

- [ ] Schema constraints: FKs, `NOT NULL`, unique constraints on natural keys (including partial unique for soft deletes), CHECK constraints; app-only uniqueness is a race condition.
- [ ] Money/credits/stock updates are atomic (DB transaction, `UPDATE ... WHERE balance >= amount`, row locks/optimistic concurrency); no read-modify-write in app code without a guard.
- [ ] Multi-step mutations wrapped in transactions; external side effects (email, payments, webhooks) after commit or via outbox — not inside a transaction that can roll back.
- [ ] Race conditions in signup (duplicate email), coupon redemption, booking/scheduling overlaps, "first user becomes admin", file upload finalization; idempotency keys on payment/order endpoints.
- [ ] Indexes exist for list/filter/sort/join queries (see `database-indexes` skill); no unbounded `findMany()`/`SELECT *` on growing tables.
- [ ] Migrations: committed, reviewable, safe on populated tables (concurrent index creation, no long locks), backfills batched, rollback/forward-fix plan; no manual prod-only schema changes.
- [ ] Soft delete: deleted rows excluded from reads/aggregates/uniqueness; exports/admin views respect it; scheduled hard-delete/PII purge exists if policy requires.
- [ ] Backups: automated, offsite, restore tested or clearly marked unverified (see `backups` skill).
- [ ] Data retention: PII inventory, deletion/export endpoints (GDPR/CCPA if applicable), audit logs for sensitive admin actions, no secrets/PII in logs.

## 6. Secrets, configuration, and headers

- [ ] No hardcoded credentials, API keys, private keys, tokens in source, tests, fixtures, Dockerfiles, CI YAML, or committed `.env`; if git history is available, scan it (`gitleaks detect -v`).
- [ ] `.gitignore` covers `.env*` (except `.env.example`), keys, build artifacts; `.env.example` lists variable names with no real values.
- [ ] Server-only secrets never reach clients: check `NEXT_PUBLIC_*`, `VITE_*`, `EXPO_PUBLIC_*`, `REACT_APP_*`, `PUBLIC_*`; grep build output/client bundles for secret names when feasible. `SUPABASE_SERVICE_ROLE_KEY`, DB URLs, Stripe secret keys, Sentry auth tokens, connector keys must be server-only.
- [ ] Framework server-only guards (`import "server-only"`, `"use server"` files don't export secrets, Next.js middleware not relying on client checks).
- [ ] Debug/dev flags off in production (`DEBUG=True`, `NODE_ENV`, `debug: true`, verbose error pages, GraphQL playground, profilers, `/__debug__`).
- [ ] Security headers: HSTS, CSP (no `unsafe-inline`/`unsafe-eval` without need), `X-Content-Type-Options: nosniff`, frame ancestors/X-Frame-Options, Referrer-Policy, Permissions-Policy; `x-powered-by` off (minor).
- [ ] Cookies/sessions config as above; HTTPS enforced/redirect; secure `SameSite` defaults.
- [ ] File storage/buckets: no public write/list; uploads served with safe `Content-Type` and `Content-Disposition`; user content not hosted on the app's cookie domain if avoidable.
- [ ] Infrastructure config: database/Redis not publicly exposed (`0.0.0.0/0`), security groups/scoped tokens, Docker runs non-root, base images pinned, CI workflow token permissions least-privilege (no `pull_request_target` with untrusted checkout), secrets not echoed in CI logs.

## 7. File uploads and media

- [ ] Upload auth required (or intentionally public with rate limit); per-user quotas; size cap enforced at proxy/storage policy and app; pixel/dimension cap before decode.
- [ ] Content type validated by magic bytes + allowlist (not `file.type`/extension); SVG rejected or sanitized; archive files handled safely.
- [ ] Stored privately under generated keys (not user filename/path); served via signed URLs or CDN; EXIF/GPS stripped; no user HTML/JS served from app origin.
- [ ] Image derivatives/compression/CDN delivery per `image-cdn` skill; `next/image` remote patterns not wildcarded.
- [ ] Antivirus/content scanning for documents if untrusted uploads are shared with other users (note if absent).

## 8. Background jobs, queues, and connectors

- [ ] Enqueue after commit; jobs idempotent (retries don't double-charge/send); dedupe keys; dead-letter/retry limits; timeouts per job.
- [ ] Queue payloads contain IDs, not secrets/PII; job logs sanitized.
- [ ] Cron/scheduled jobs: auth/lock so only one instance runs (or idempotent), failure alerting (Sentry Crons or healthcheck), missed-run detection.
- [ ] Outbound HTTP: timeouts, bounded retries with jitter, no retry on non-idempotent 4xx, circuit breaker where needed; response size limits.
- [ ] Connectors (Firecrawl, Exa, PostHog, Playwright, Composio — see `app-connectors`): server-side keys, cost caps, SSRF validation, untrusted-content handling (prompt injection), PostHog identify/reset lifecycle and masking, Composio session user scoping/tool allowlists/webhook verification, Playwright not targeting prod with real accounts.

## 9. Caching and performance

- [ ] Public cache headers only on non-personalized responses; authenticated responses `private, no-store` (or `private, no-cache` with correct ETag); no `Set-Cookie` on CDN-cached responses. See `caching` skill.
- [ ] App cache keys include tenant/user + variant dimensions; TTLs present; invalidation after commit; cache failures don't break requests; no `KEYS *`/`FLUSHALL`.
- [ ] N+1 queries on list pages; unbounded concurrency (`Promise.all` over unbounded arrays); missing timeouts on DB/network calls.
- [ ] Bundle/asset bloat is a Low/Info performance note unless it breaks budgets.

## 10. Error handling, logging, and observability

- [ ] No swallowed errors (`catch {}`, empty `.catch(() => {})` on critical paths); critical failures produce user-visible fallback state.
- [ ] Unhandled rejections / async errors in route handlers are captured (Express 4 async errors, Next.js route try/catch, background workers).
- [ ] Error tracker (Sentry per `sentry` skill): initialized on every runtime, env/release set, source maps uploaded, data collection explicitly configured, PII scrubbed, alerting configured and owned.
- [ ] Logging: no passwords/tokens/cookies/full card numbers in logs; structured logs with request IDs; log retention sane.
- [ ] Health endpoint(s) exist; monitoring/alerting documented; on-call/failure escalation known.

## 11. Dependencies and supply chain

- [ ] Lockfile committed; `npm ci`/`pip install -r` reproducible builds; dependency count reasonable.
- [ ] `npm audit --omit=dev`, `pip-audit`, `govulncheck`, `bundle audit`, `cargo audit`, `composer audit` run; Critical/High advisories with reachable vulnerable paths fixed or documented with mitigation.
- [ ] Abandoned/unmaintained packages on security-sensitive paths (auth, crypto, parsing, admin) noted.
- [ ] Install scripts/postinstall reviewed for unexpected packages (or `ignore-scripts` with explicit allowlist in CI); dependency confusion/private registry config safe.
- [ ] Docker base images pinned & non-root; CI actions pinned to SHAs or trusted majors; `permissions:` minimized; secrets not printed.

## 12. Tests and CI

- [ ] Critical paths have automated tests: auth, authorization/tenant isolation, payments, webhooks, data mutations, critical list/pagination.
- [ ] Tests don't depend on production services/real credentials; test fixtures don't contain real user data.
- [ ] CI runs lint, typecheck, tests, build, and dependency audit on PRs; failing checks block merge; E2E or smoke tests exist for core flows.
- [ ] Test coverage gaps on high-risk modules are listed as findings (Medium/Low), not glossed over.

## 13. Operational readiness and privacy

- [ ] Deploy process documented/reproducible; env vars documented in `.env.example`; migrations run in deploy or explicit step.
- [ ] Backups + restore runbook (or "backup not verified" flagged) per `backups` skill.
- [ ] Privacy: PII fields inventoried, consent/cookie behavior matches analytics config (PostHog defaults), user deletion/export supported if required, third-party data processors documented; Sentry/analytics/connector data flows minimized.
- [ ] Rate limits/cost controls on expensive and paid APIs; usage caps and spend alerts; kill switches for connectors/features.
- [ ] Domain/DNS/TLS/redirects: HTTPS enforced, HSTS, canonical host, no dangling DNS to unclaimed services (subdomain takeover), cookie domain scoped.
