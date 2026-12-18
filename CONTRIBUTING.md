# Contributing

Thanks for improving these skills. The repository is documentation and tooling for AI coding agents — accuracy, evidence, and clear trigger descriptions matter more than volume.

## Adding or editing a skill

- One folder per skill: `skills/<name>/SKILL.md`. Folder name = frontmatter `name` = lowercase kebab-case.
- Frontmatter requirements:
  - `name`: matches the folder.
  - `description`: a single line, ≤ 1024 characters, starts with what the skill does and ends with explicit trigger guidance (`Use when ...`). Mention concrete tools, stacks, and symptoms users search for.
- Body conventions (`SKILL.md`): H1 title, short problem statement, numbered **Core rules**, a workflow/recipes with concrete code, a **Definition of done** checklist, **Anti-patterns**, and a **References** list linking to `references/…` (links are resolved relative to `SKILL.md`).
- Put depth in `references/*.md` (loaded on demand) and reusable files in `assets/` or `scripts/`. Every reference/asset/script should be linked from a Markdown file in the same skill (the validator warns otherwise).
- From a reference file, link siblings by filename (`privacy-scrubbing.md`) and the skill root as `../SKILL.md`; do not link into another skill's files — name the skill instead (`caching` skill).
- Use LF line endings (`.gitattributes` handles checkout; the validator enforces no CRLF in text files except `.ps1`/`.bat`/`.cmd`). UTF-8 only.
- Do not include unfinished placeholder markers in committed content (the validator rejects them).

## Accuracy rules

- Verify vendor-specific commands, flags, defaults, and version constraints against current official docs before writing them; prefer linking the official docs page rather than copying large passages.
- Never claim a verification was performed in docs/examples. Where relevant, state how to verify and what "not verified" looks like.
- Redact secrets/PII in all examples.
- Keep scripts dependency-free where possible (Python scripts must use the standard library only; shell scripts should pass `bash -n` and avoid hardcoded credentials).

## Validate before committing

```bash
python scripts/validate_skills.py
python -m py_compile scripts/validate_skills.py skills/full-codebase-audit/scripts/audit_inventory.py
python skills/full-codebase-audit/scripts/audit_inventory.py . --out /tmp/audit-inventory.md
bash -n skills/backups/assets/backup-postgres.sh
```

Fix all errors; warnings (e.g. unreferenced asset, missing `Use when` phrase) should be fixed too unless justified in the PR.

## Pull requests

- Describe what changed and why; list the verification you ran.
- Keep unrelated rewrites out of a PR.
- By contributing you agree your changes are licensed under the repository's MIT license (see [LICENSE](LICENSE)).
