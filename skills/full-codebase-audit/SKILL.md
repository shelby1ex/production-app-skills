---
name: full-codebase-audit
description: "Audit an entire first-party codebase (not just a diff) for production readiness: security (authentication, authorization/IDOR, tenant isolation, injection, SSRF, uploads, secrets), data integrity, race conditions, error handling, caching, performance, dependencies, configuration/infra, tests, privacy, and operational readiness. Produces a coverage ledger plus severity-rated, evidence-based findings with file:line locations, concrete fixes, verification steps, and explicit not-inspected areas. Use when asked to audit, review, or assess the whole app or codebase, before launch, after a large change, or when an AI agent is asked to check its own work."
---

# Full Codebase Audit

"Looks good" is not an audit. An audit is a **complete, evidenced assessment of the whole first-party codebase**: what was inspected, what wasn't, what is broken, how bad it is, how to prove the fix. It covers correctness and security first, then the production baseline (indexes, pagination, media, caching, Sentry, backups, connectors), and it never claims cleanliness it cannot show.

## Core rules

1. **Whole codebase, not the latest diff.** Audit every first-party file or explicitly justify sampling. Reviewing only changed files misses pre-existing tenant leaks, missing indexes, and insecure defaults — state which files were batch/skimmed vs read line-by-line.
2. **Coverage ledger first.** Produce a file-level or area-level ledger with counts and inspection method before writing findings. Reconcile totals with the inventory so "audited everything" is verifiable — or clearly scoped.
3. **Evidence for every finding.** Each finding needs severity, exact `file:line`, the relevant code, a concrete failure/attack path, impact, confidence, and a verification step. No finding without evidence; if you suspect something but couldn't confirm, label it "Needs verification" and say why.
4. **Verify, don't trust the framework.** Check framework defaults for the installed version (auth middleware matchers, CSRF, ORM parameterization, server-only modules). A route behind middleware is not safe if the matcher misses it or a rewrite/direct handler bypasses it.
5. **Trace authorization end-to-end.** For every route/handler/action/query: who can call it, how the caller is authenticated, how the target object's owner/tenant is checked, and what happens when IDs come from params, body, headers, or batch arrays. UI-only or client-side checks are findings.
6. **Prioritize by impact, not by file order.** Start with trust boundaries: auth/session, authz/tenant isolation, injection/SQL/commands, file uploads, webhooks/integrations, server secrets, payments/data mutations, then the rest.
7. **Use automated tools as inputs, never as the audit.** Run dependency scanners, linters, secret scanners, typecheck/tests if available; read their output and verify each hit. A clean `npm audit` says nothing about IDOR.
8. **Check the production baseline too.** Indexes, pagination bounds, image/CDN handling, caching correctness, monitoring/PII, backups, connectors — use the companion skills' checklists and report gaps as findings.
9. **Don't inflate severity or count style nits as vulnerabilities.** Severity is impact × exploitability × data sensitivity; a missing `alt` tag is Low, a hardcoded production key is Critical. Merge duplicates by root cause.
10. **Do not silently modify code during an audit.** If fixes are requested, make minimal fixes, add regression tests, rerun checks, mark each finding fixed with verification evidence; leave unfixed findings listed with residual risk. Never report a fix as verified without running the check.

## Workflow

### 1. Inventory and scope

- Identify the repo commit (`git rev-parse HEAD`), runtime(s), frameworks, package manifests/lockfiles, entry points (routes, pages, handlers, server actions, jobs, webhooks, CLI), and data stores.
- Run the bundled inventory script to build the coverage ledger and hotspot list:

```bash
python scripts/audit_inventory.py . --out audit-inventory.md
# or JSON for tooling: python scripts/audit_inventory.py . --json > audit-inventory.json
```

  It excludes dependencies/build output, classifies files into areas (auth, api, data, ui, jobs, config, tests, docs), counts LOC, and greps high-signal risk patterns. Review its exclusions and add any skipped first-party directory.
- Exclude generated code, vendored dependencies, build artifacts, minified assets, snapshots/fixtures (unless they contain secrets) — and list them in "Not inspected".
- Load `references/audit-checklist.md`; adapt items to the stack (skip irrelevant ones, note skipped).

### 2. Automated evidence pass

Run what the project supports and record exact commands + results (pass/fail/count):

```bash
# Tests, types, lint, build
npm test -- --run; npx tsc --noEmit; npm run lint; npm run build   # or stack equivalent
# Dependencies
npm audit --omit=dev; pip-audit; govulncheck ./...; bundle audit check --update; cargo audit
# Secrets
gitleaks detect --no-git -v            # working tree; add git history scan when allowed: gitleaks detect -v
# Static analysis (pick what's installed; don't invent results)
semgrep --config auto --error . ; bandit -r . ; brakeman -q ; gosec ./...
```

If a tool isn't installed or fails to run, record that as "not run (reason)" — do not claim its results. Treat tool output as leads to verify in code.

### 3. Read the code, high-risk first

For each area, read files completely and note what you checked. Use `references/hotspot-patterns.md` for greppable patterns and review questions. Minimum reading list:

- **Auth/session:** login, registration, password reset, OAuth/SSO callbacks, session/JWT verification, middleware/proxy/matchers, logout, role checks, admin routes.
- **Every route/API/server action:** method, auth, authorization/ownership filter, input validation, error responses, rate limits, pagination bounds, transaction boundaries.
- **Data layer:** schema/migrations, raw queries, ORM escape hatches, transactions, unique constraints, indexes for hot queries, soft-delete handling, tenant columns and default scopes.
- **Inputs and sinks:** uploads, URLs fetched server-side, redirects, templates/HTML, commands, file paths, deserialization, email/HTML generation, webhooks.
- **Secrets/config/infra:** env usage, client-exposed env prefixes, Docker/CI/IaC configs, CORS/CSP/security headers, storage bucket policies, `.gitignore`.
- **Background jobs/connectors:** idempotency, retries/timeouts, signature verification, prompt-injection handling, cost caps.
- **Companion baseline:** indexes, pagination, images/CDN, caching headers/keys, Sentry init/PII, backups/runbook, connector security.

For large codebases, split by area across subagents/batches with exact file lists; merge findings and deduplicate. Reconcile inspected file counts against the inventory ledger.

### 4. Validate each candidate finding

Before recording, confirm:

- The code path is reachable (route registered, handler wired, job scheduled) and not dead/test-only code.
- Inputs actually reach the sink without sanitization; check framework protections for the installed version.
- Auth/authorization controls are truly missing or bypassable (not just enforced in another layer you missed — search for middleware, RLS policies, route-group guards, API gateway rules).
- The exploit/failure can be described in concrete steps or a concrete triggering input.
- For suspected secrets: check whether it is a real credential vs a placeholder/public key; never print full secret values in the report (redact to a prefix).

Assign severity and confidence using `references/finding-quality.md`. Drop or downgrade weak claims; mark unconfirmed items clearly.

### 5. Write the report

Use `assets/audit-report-template.md`. Required sections: executive summary, coverage ledger (from inventory + inspection notes), findings summary table, detailed findings (evidence, failure path, impact, fix, verification, confidence), verified-clean areas, not-inspected/limitations, companion baseline status, recommended fix order.

Every finding ID maps to a concrete location. Sort by severity. Include things you verified as safe (concise) so coverage is visible.

### 6. Fix and verify (only if requested or as part of the task)

- Fix Critical/High findings first, then Medium; keep changes minimal and consistent with project idioms.
- Add or update a test that fails before the fix and passes after (authz test for IDOR, injection regression, etc.).
- Rerun affected tests/checks and record command + output summary. Mark finding status `Fixed — verified by <test/command>`; unresolved items keep their severity and residual risk is stated.
- Do not rewrite architecture or change behavior beyond the finding without flagging it.

### 7. Report to the user

Summarize: findings by severity (counts), top risks, what was verified clean, what wasn't inspected, and next steps. Never say "the app is secure/production-ready" — say what was checked and what remains. If any Critical/High finding is unresolved, the app is not production-ready.

## Severity quick reference

| Severity | Definition | Examples |
|---|---|---|
| **Critical** | Remotely exploitable or causes major data loss/leak with little/no preconditions | Auth bypass; cross-tenant data access; SQL injection on public endpoint; committed production secret; unauthenticated admin action; destructive SQL/webhook without auth |
| **High** | Exploitable under realistic conditions, or breaks a core production guarantee | IDOR requiring a logged-in user; stored XSS; SSRF to metadata; missing signature verification on financial webhook; secrets in client bundle; unbounded expensive query/endpoint; no backups for primary DB |
| **Medium** | Real weakness needing specific conditions, or reliability/performance risk | Missing rate limit on auth; weak session invalidation; missing index on large list; cache staleness on user-visible writes; PII in Sentry defaults; missing tests on critical path |
| **Low** | Minor hygiene/defense-in-depth | Missing security header (no direct exploit), verbose non-sensitive error, outdated non-exploitable dependency |
| **Info** | Observation or suggestion | Refactor note, documentation gap |

## Definition of done

- [ ] Inventory generated (coverage ledger totals reconcile with repo file count); scope, commit, and exclusions stated.
- [ ] Automated tools run (or recorded as "not run — reason"); results verified in code.
- [ ] Auth, session, authorization/tenant isolation traced for every route, server action, job, and webhook.
- [ ] All input-to-sink paths reviewed (SQL/ORM raw, NoSQL, commands, templates/HTML, uploads, SSRF, redirects, files, deserialization).
- [ ] Secrets/config/client-bundle exposure and dependency risk reviewed.
- [ ] Data layer: transactions/concurrency, constraints, indexes, pagination bounds, migrations reviewed with companion skills.
- [ ] Companion baseline checked: caching, media/CDN, Sentry/PII, backups, connectors (as applicable).
- [ ] Every finding has severity, `file:line`, evidence, concrete failure path, fix, verification step, and confidence.
- [ ] Duplicates merged; speculative items labeled "Needs verification"; severity calibrated.
- [ ] Report includes verified-clean areas, not-inspected list with reasons, and recommended fix order.
- [ ] If fixes made: minimal diffs, regression tests, rerun checks recorded; no unresolved Critical/High silently left out of the summary.

## Anti-patterns

- Auditing only the diff or only recently changed files and calling it a whole-codebase audit.
- Reporting "no issues found" without a coverage ledger or executed checks.
- Findings without `file:line`, or vague warnings ("input validation could be improved") without a concrete failure path.
- Speculating from filenames/imports without reading the implementation; claiming a dependency CVE without checking the installed version and reachability.
- Trusting `middleware.ts` matchers, route layouts, client-side guards, or RLS presence without verifying the actual route/policy.
- Printing secrets/PII from a finding in full in the report (redact; point to secure rotation).
- Dumping raw scanner output as the report; scanners miss business logic (IDOR, race conditions, webhook auth).
- Fixing code during an audit without being asked, or claiming fixes are verified without rerunning tests.
- Declaring the app production-ready while Critical/High findings remain open.
- Skipping the boring files (logout, admin routes, cron jobs, webhooks, seed scripts, IaC) — they are where gaps hide.

## References

- [references/audit-checklist.md](references/audit-checklist.md) — full checklist across auth/session, authorization/tenant isolation, input/injection, API surface, data layer, secrets/config, uploads, jobs/integrations, caching, errors/observability, headers, dependencies/supply chain, tests, ops, privacy.
- [references/hotspot-patterns.md](references/hotspot-patterns.md) — greppable patterns (ripgrep) for dangerous sinks and common bugs across JS/TS, Python, Rails, Laravel, Go, mobile, and infra, with triage questions.
- [references/finding-quality.md](references/finding-quality.md) — severity rubric, confidence labels, evidence/fix/verification format, false-positive checks, dedup, example findings, and fix verification.
- [assets/audit-report-template.md](assets/audit-report-template.md) — report template with coverage ledger, findings, clean areas, limitations, and baseline status.
- [scripts/audit_inventory.py](scripts/audit_inventory.py) — stdlib-only Python inventory: file/LOC coverage ledger by area, hotspot pattern counts, suggested audit order (`--json` supported).
