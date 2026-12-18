# Finding Quality, Severity, and Verification

The audit's credibility depends on findings being real, specific, and prioritized. Use this reference for every finding.

## Severity rubric

Assign both **impact** and **likelihood** implicitly; when in doubt, lower severity and explain the precondition rather than overstating. Severity is about the risk to this app in production, not about how hard it is to fix.

| Severity | Criteria | Examples | Expected response |
|---|---|---|---|
| **Critical** | Remotely exploitable with no/low preconditions for major impact: full auth bypass, cross-tenant data access, RCE, SQL injection on reachable endpoint, committed live production secret, unauthenticated destructive operation, payment bypass, full data loss | Public endpoint `SELECT ... WHERE id = '${req.query.id}'`; admin API with no auth; `.env` with Stripe live key and DB URL committed; restore/backup runbook and backups entirely absent for primary DB | Block release; fix now; rotate secrets; purge affected cache/data |
| **High** | Exploitable by an authenticated/ordinary user or requires modest preconditions, with serious impact; or breaks a core production guarantee | IDOR on invoices (`GET /api/invoices/:id` without owner filter); stored XSS in user content; SSRF to cloud metadata; webhook handler without signature verification for payments; secret key in `NEXT_PUBLIC_*`; unbounded expensive query reachable by any user; no backups/verified restore for financial data | Block release; fix in the same change; add regression test |
| **Medium** | Real weakness requiring specific conditions, or reliability/performance/operational risk | Missing rate limit on login; session not revoked on logout; missing composite index on a list that will grow; stale public cache after writes; Sentry collecting request bodies/GenAI content with user PII; missing test on critical flow; missing CSP | Fix in current cycle or document accepted risk with owner/date |
| **Low** | Defense-in-depth or hygiene with limited direct impact | Missing `X-Content-Type-Options`; verbose but non-sensitive error; outdated dependency with no reachable vulnerable path; dead `console.log`; missing `alt` text | Backlog |
| **Info** | Observation/suggestion, not a defect | Refactor opportunity, naming, docs gap | Optional |

Calibration notes:

- **Defense-in-depth is not High** unless the missing layer is the only thing preventing a realistic exploit. Missing CSP alone is usually Low/Medium; reflected XSS without CSP is still High because the XSS itself is the finding.
- **Auth missing on an internal-only route** is High only if reachable from untrusted networks/users; verify network exposure before rating. If uncertain, label "Needs verification" and rate conservatively with the assumption stated.
- **Dependency CVEs:** severity depends on reachability and the installed version. `npm audit` saying "critical" for an unused build-time package is not automatically Critical. Check the lockfile version, whether the vulnerable function is called, and whether the input is user-controlled.
- **No backups / unverified backups:** High for any app with real user data; Critical if data loss is irreversible and monetary/legal.
- **Theoretical race conditions** without a concrete interleaving and impact: Medium at most, or Info if only reachable under already-trusted admin actions.

## Confidence labels

| Label | Meaning | When to use |
|---|---|---|
| **Confirmed** | Reproduced by running code/tests, or the code path is unambiguous and directly reachable | You traced route → handler → sink and verified protections are absent; ideally wrote/ran a failing test or request |
| **Likely** | Code path is clear from reading, but runtime confirmation wasn't possible (no running app, missing infra, auth needed) | State exactly what would confirm it |
| **Needs verification** | Real concern indicated by partial evidence (config, pattern, dependency) but a key premise is unconfirmed | State the premise and the exact check needed; don't inflate severity |

Never label something **Confirmed** if you only saw a pattern match from grep. Never leave a suspicion unlabeled.

## Finding format

Every finding uses the same structure (also in the report template):

````markdown
### AUD-003 — [High] Invoice endpoint lacks ownership check (IDOR)
- **Location:** `src/app/api/invoices/[id]/route.ts:18` (also `src/services/invoices.ts:41`)
- **Confidence:** Confirmed
- **Category:** Authorization / Tenant isolation
- **Evidence:**
  ```ts
  // src/app/api/invoices/[id]/route.ts:18-24
  const session = await auth();
  if (!session) return new Response("Unauthorized", { status: 401 });
  const invoice = await prisma.invoice.findUnique({ where: { id: params.id } });
  return Response.json(invoice);            // no tenantId/userId filter
  ```
- **Failure path:** Any signed-in user requests `/api/invoices/<another-tenant-invoice-id>` and receives invoice PDF URL, amount, and customer email. IDs are CUIDs; the attacker can obtain IDs from shared links, emails, or exports.
- **Impact:** Confidential customer billing data across tenants; compliance exposure.
- **Fix:** Query with `findFirst({ where: { id: params.id, tenantId: session.tenantId } })`, return `404` when null. Apply the same filter to `getInvoicePdf()` service and add a helper `getInvoiceForTenant(tenantId, id)` used by all handlers.
- **Verification:** Add integration test creating two tenants/users; user A requesting user B's invoice gets `404`; owner gets `200`. Run `npm test -- invoices`.
````

Requirements checklist:

- **Location:** `path:line` for the primary location and every related sink/source; links or paths relative to repo root.
- **Evidence:** quote the smallest relevant snippet (not entire files). Never quote real secrets/PII values — redact (`sk_live_51H…(redacted)`), reference storage location instead.
- **Failure path:** numbered or prose concrete steps/inputs; mention preconditions (logged-in? specific header? feature flag?).
- **Impact:** what an attacker/user/outage achieves, in product terms (data, money, availability, compliance).
- **Fix:** specific change with file/function names; note migration/backfill/rotation steps if needed (e.g., rotate leaked key before removing it from code).
- **Verification:** exact test/command/request that proves the fix; expected result.
- **Status:** `Open`, `Fixed — verified by <test>`, `Accepted risk (owner, date)`, or `Needs verification (<check>)`.

## False-positive checks before recording

1. **Reachability:** route registered? handler exported with the right method? job scheduled? feature flag on? not behind `if (process.env.NODE_ENV !== 'production')`? Check parent layouts/middleware/route groups.
2. **Layered protections:** auth middleware, route guards, RLS policies, DB constraints, reverse-proxy rules, API gateway authorizers, framework CSRF, framework escaping, platform WAF (don't rely on WAF as the only control, but note it).
3. **Data source:** is the value actually attacker-controlled, or server-generated/constant? Trace taint from request to sink.
4. **Framework defaults for the installed version:** e.g., Next.js Route Handlers don't run inside a layout auth check; DRF default permission classes may be set globally in `settings.py` (`DEFAULT_PERMISSION_CLASSES`); Laravel middleware groups; Go has no default auth.
5. **Dead/test/example code:** files under `examples/`, `fixtures/`, `*.test.*`, `scripts/dev-*`, docs, seed data. Note if a real secret appears there (still rotate).
6. **Dependency CVE:** installed version matches vulnerable range? vulnerable code path actually imported/invoked? input controlled? dev-only dependency excluded from runtime?
7. **Severity sanity:** would a senior engineer reading the evidence agree with this severity? If it's a debate, set lower severity and explain.

If a finding fails these checks, drop it or downgrade to "Needs verification" with the specific check.

## Deduplication and grouping

- Group findings by **root cause**, not by occurrence: one missing authz helper used by 6 endpoints is one finding listing all 6 locations (or one finding with an affected-locations list), not six.
- A leaked secret with several files referencing it is one finding.
- Distinct issues in the same file stay separate.
- ID format: `AUD-001`, ordered by severity on output; keep stable IDs when updating the report.

## Writing the fix

- Minimal, consistent with project patterns and the companion skills' rules; don't introduce new dependencies unless necessary.
- Include data/ops actions separately: rotate leaked credentials, invalidate sessions, purge cached data, add DB migration, update environment variables, tighten bucket policy.
- When the fix changes schema or API contracts, describe migration/backfill/compatibility steps and rollback.
- Add the regression test in the same change: for IDOR, a two-tenant test; for injection, a payload test; for webhooks, an invalid-signature test; for caching, a header assertion.

## Reporting fixed findings

After a fix:

- Rerun the relevant test(s) plus the project's lint/typecheck/test suite for affected areas; paste the commands and pass/fail summary.
- Update the finding status to `Fixed — verified by <command/test name>` (or `Fixed — not verified: <reason>` if the check couldn't run; be explicit).
- Keep the original evidence in the report for traceability; add a short "Fix summary" line.
- If the fix is partial (e.g., only 4 of 6 endpoints updated), keep the finding Open with remaining locations listed.

## Report-level honesty

- State what was **not inspected**: files skipped (generated, vendored, binaries, large data), areas sampled, tools unavailable, dynamic/runtime behavior not tested (penetration test not performed), third-party services, cloud console state not visible from code.
- Differentiate "code looks safe for X" from "X was runtime-tested".
- If any Critical/High is open: "Not production-ready; N Critical/High findings remain."
- Avoid absolutes: "no remaining known Critical/High issues in the inspected scope" is accurate; "the app is secure" is not.
- If the audit ran against an incomplete checkout (no infra configs, no migrations), say so.

## Anti-patterns in findings

- Vague titles ("Security issue in API") without location or mechanism.
- Multiple speculative issues bundled into one "Critical" finding to inflate importance.
- Copy-pasted scanner output without version/reachability analysis.
- A fix that only handles the reported URL and misses sibling endpoints using the same query helper.
- Reporting a "fix" without rerunning anything.
- Suggesting disabling a security control (e.g., "disable RLS to fix performance") as a fix.
- Putting actual secret values or PII into the report, chat, or commit message.
