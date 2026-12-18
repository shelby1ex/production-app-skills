# production-app-skills

Agent skills for building and hardening production apps with AI. Each skill is a self-contained folder (`SKILL.md` + lazy-loaded `references/`, `assets/`, `scripts/`) following the open agent-skills convention (`name` + trigger-rich `description` frontmatter), so it works in OpenCode, Claude Code, and other skills-compatible agents.

An app isn't done when the happy path renders. It's done when queries are indexed, lists are paginated, images are compressed and CDN-delivered, caching can't leak, errors are monitored without PII, backups are restore-tested, connectors are safe, and the whole codebase has been audited.

## Skills

| Skill | Use it for |
|---|---|
| [`production-app`](skills/production-app/SKILL.md) | **Start here.** Orchestrator: ordered workflow, baseline rules, definition of done, report format, stack blueprints |
| [`database-indexes`](skills/database-indexes/SKILL.md) | Composite/partial/covering indexes, ORM schemas + migrations, `EXPLAIN` verification, cleanup (Postgres, MySQL, SQLite, MongoDB) |
| [`pagination`](skills/pagination/SKILL.md) | Cursor/keyset pagination, bounded list endpoints, stable ordering, client patterns (infinite lists, URL state, React Native) |
| [`image-cdn`](skills/image-cdn/SKILL.md) | Upload validation, sharp processing, EXIF stripping, responsive AVIF/WebP/JPEG variants, immutable keys, CDN delivery, private media signing |
| [`caching`](skills/caching/SKILL.md) | HTTP/CDN cache headers, ETags, Redis/app cache patterns, invalidation after commit, stampede protection, framework recipes, review checklist |
| [`sentry`](skills/sentry/SKILL.md) | SDK setup on every runtime, source maps, releases/environments, sampling, alerts, data-collection opt-outs and scrubbing (JS v11+/Python v3+ defaults) |
| [`backups`](skills/backups/SKILL.md) | RPO/RTO, managed PITR checks, self-managed engine recipes, object storage, offsite/immutable copies, restore drills, runbook + Postgres script |
| [`full-codebase-audit`](skills/full-codebase-audit/SKILL.md) | Whole-codebase audit: coverage ledger, checklist, hotspot patterns, evidence-based findings, severity rubric, report template, inventory script |
| [`app-connectors`](skills/app-connectors/SKILL.md) | Firecrawl, Exa, PostHog, Playwright, Composio: server-side wrappers, timeouts/retries, cost caps, caching, SSRF/prompt-injection defenses, PII/consent, webhook verification |

Each `SKILL.md` links to its deep references (`skills/<name>/references/*.md`) and assets/scripts. Only the entry file is loaded until a reference is needed.

## Install

Copy the skill folders into your agent's skills directory (keep each folder and its `references/`, `assets/`, `scripts/` intact).

**OpenCode** — global `~/.config/opencode/skills/` or per-project `.opencode/skills/`:

```powershell
$src = ".\skills"                      # repo root
$dst = "$HOME\.config\opencode\skills"
New-Item -ItemType Directory -Force -Path $dst | Out-Null
Get-ChildItem $src -Directory | ForEach-Object {
  Copy-Item $_.FullName (Join-Path $dst $_.Name) -Recurse -Force
}
```

```bash
# macOS / Linux
cp -R skills/* ~/.config/opencode/skills/
```

**Claude Code** — `~/.claude/skills/<name>/` or per-project `.claude/skills/<name>/`:

```bash
mkdir -p ~/.claude/skills && cp -R skills/* ~/.claude/skills/
```

**Any other agent:** point it at `skills/<name>/SKILL.md` or paste the skill folder into its skills/context directory. To use one project's copy only, commit the skill folders under your repo's agent skills directory.

Then ask for production work in plain language — e.g. "make this app production-ready", "add image uploads with a CDN", "audit the whole codebase" — or invoke a skill by name (`production-app`, `backups`, …). Start with `production-app`; it routes to the companion skills.

## How the pieces fit

- `production-app` is the orchestrator: read the app, model data/access paths, media pipeline, caching, Sentry, backups, optional connectors, then a full-codebase audit. It defines the **minimum definition of done** and the report table (concern / what changed / verification / remaining risk).
- Companion skills are stack-agnostic rules with concrete recipes for common stacks: Next.js/React, Node/Express/Fastify/NestJS, React Native/Expo, Django/Flask/FastAPI, Rails, Laravel, Go/Rust APIs, SQLite/local-first.
- `app-connectors` bundles five connectors with one reference per service plus a shared security reference (`references/connector-security.md`).
- Every skill ends with verification steps or a checklist, plus anti-patterns. The rule across the repo: **never fabricate verification** — "not verified" with a reason is an acceptable result.

## Repository layout

```
skills/
  production-app/            orchestrator + references/stack-blueprints.md
  database-indexes/          SKILL.md + references/{postgres,mysql-sqlite-mongodb,orm-recipes}.md
  pagination/                SKILL.md + references/{sql-recipes,client-patterns}.md
  image-cdn/                 SKILL.md + references/{providers,processing-pipeline,delivery-patterns}.md
  caching/                   SKILL.md + references/{http-cdn,redis-patterns,frameworks,review-checklist}.md
  sentry/                    SKILL.md + references/{stack-setups,privacy-scrubbing,operations}.md
  backups/                   SKILL.md + references/{engines,managed-services,restore-drill}.md + assets/{backup-postgres.sh,restore-drill-template.md}
  full-codebase-audit/       SKILL.md + references/{audit-checklist,hotspot-patterns,finding-quality}.md + assets/audit-report-template.md + scripts/audit_inventory.py
  app-connectors/            SKILL.md + references/{connector-security,firecrawl,exa,posthog,playwright,composio}.md
scripts/validate_skills.py   repository validator (stdlib only)
.github/workflows/validate.yml
AGENTS.snippet.md            snippet to drop into a project's AGENTS.md
CONTRIBUTING.md
LICENSE                      MIT
```

## Validation

Requires Python 3.9+ (CI uses 3.12). No third-party dependencies.

```bash
python scripts/validate_skills.py                 # frontmatter, links, fences, encoding, placeholders, Python/JSON syntax
python skills/full-codebase-audit/scripts/audit_inventory.py skills   # smoke-test the inventory script
bash -n skills/backups/assets/backup-postgres.sh  # bash syntax check (Git Bash/WSL/Linux)
```

The validator checks that each skill's frontmatter `name` matches its folder, `description` is a single line ≤ 1024 chars with a `Use when…` trigger, Markdown fences are balanced, relative links exist (resolved from the file containing them), text files are UTF-8/LF, Python compiles, and no unfinished placeholder markers remain. GitHub Actions runs the same checks on push/PR.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Keep changes focused, verify commands against current docs, and run the validator before opening a PR.

## License

MIT — see [LICENSE](LICENSE).
