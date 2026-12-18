# production-app-skills

Agent skills for building and hardening production apps with AI: database indexes, pagination, image CDN delivery, caching, Sentry, backups, a full-codebase audit, and app connectors (Firecrawl, Exa, PostHog, Playwright, Composio).

## Skills

| Skill | Purpose |
|---|---|
| `skills/production-app` | Entry point and baseline checklist across all concerns |
| `skills/database-indexes` | Index design, migrations, and query-plan verification |
| `skills/pagination` | Cursor/keyset pagination and bounded list endpoints |
| `skills/image-cdn` | Upload validation, image processing, CDN delivery |
| `skills/caching` | HTTP/CDN caching, Redis patterns, invalidation |
| `skills/sentry` | Error monitoring setup, source maps, privacy/scrubbing |
| `skills/backups` | Backup strategy, restore drills, runbook |
| `skills/full-codebase-audit` | Whole-codebase audit with coverage ledger |
| `skills/app-connectors` | Firecrawl, Exa, PostHog, Playwright, Composio integrations |

## Install

Copy or symlink a skill folder into your agent's skills directory:

- OpenCode: `~/.config/opencode/skills/<name>/` or `.opencode/skills/<name>/`
- Claude Code: `~/.claude/skills/<name>/`

## License

MIT — see [LICENSE](LICENSE).
