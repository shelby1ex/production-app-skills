#!/usr/bin/env python3
"""Validate the skills repository structure and content.

Checks:
  * Every skill directory has SKILL.md with YAML frontmatter.
  * `name` matches the directory (lowercase kebab-case) and is unique.
  * `description` is a non-empty single-line string within the platform limit (1024 chars).
  * Markdown code fences are balanced.
  * Relative Markdown links resolve to real files (relative to the source file).
  * Text files are valid UTF-8 with LF line endings (except .ps1/.bat/.cmd which may be CRLF).
  * Python files compile; JSON files parse.
  * Unfinished placeholder markers are absent.
  * Warns about reference/asset/script files not mentioned by any Markdown file in the skill.

Usage:
    python scripts/validate_skills.py [--root PATH] [--quiet]

Exit code 0 when there are no errors (warnings are allowed), 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
PLACEHOLDER_RE = re.compile(r"\bTBD\b|\b(?:TODO|FIXME):")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
CRLF_ALLOWED_SUFFIXES = {".ps1", ".bat", ".cmd"}
TEXT_SUFFIXES = {".md", ".py", ".sh", ".yml", ".yaml", ".json", ".txt", ".toml", ".cfg", ".ini", ".example"}
MAX_DESCRIPTION = 1024
MIN_DESCRIPTION = 60


class Issue:
    def __init__(self, path: Path, line: int, message: str, severity: str = "error"):
        self.path = path
        self.line = line
        self.message = message
        self.severity = severity

    def format(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line else str(self.path)
        return f"[{self.severity}] {loc}: {self.message}"


def parse_frontmatter(text: str) -> Tuple[Optional[Dict[str, str]], int, Optional[str]]:
    """Return (fields, body_start_line, error). Minimal single-line YAML parser."""
    if not text.startswith("---\n"):
        return None, 1, "missing YAML frontmatter (file must start with '---')"
    end = text.find("\n---\n", 4)
    if end == -1:
        # allow frontmatter at EOF? require closing delimiter + newline
        if text.endswith("\n---"):
            end = len(text) - 4
        else:
            return None, 1, "unterminated YAML frontmatter (no closing '---')"
    block = text[4:end]
    body_start_line = text.count("\n", 0, end + 5) + 1
    fields: Dict[str, str] = {}
    for offset, raw_line in enumerate(block.split("\n")):
        line_no = 2 + offset
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            return None, line_no, f"invalid frontmatter line: {line!r}"
        key, raw_value = line.split(":", 1)
        key = key.strip()
        raw_value = raw_value.strip()
        if key in fields:
            return None, line_no, f"duplicate frontmatter key: {key}"
        if raw_value in ("|", ">", "|-", ">-", "|+", ">+"):
            return None, line_no, f"frontmatter '{key}' must be a single-line value (block scalars are not supported)"
        if raw_value.startswith('"'):
            try:
                value = json.loads(raw_value)
            except json.JSONDecodeError as exc:
                return None, line_no, f"invalid double-quoted value for '{key}': {exc}"
        elif raw_value.startswith("'"):
            if len(raw_value) < 2 or not raw_value.endswith("'"):
                return None, line_no, f"unterminated single-quoted value for '{key}'"
            value = raw_value[1:-1].replace("''", "'")
        else:
            value = raw_value
        fields[key] = str(value)
    return fields, body_start_line, None


def check_fences_and_links(md_path: Path, rel_root: Path, issues: List[Issue], root: Path) -> int:
    """Check a Markdown file. Returns number of relative links checked."""
    text = md_path.read_text(encoding="utf-8")
    lines = text.split("\n")
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_open_line = 0
    links_checked = 0

    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        fence_match = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if fence_match:
            marker = fence_match.group(1)
            rest = fence_match.group(2).strip()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_open_line = idx
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and rest == "":
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and rest != "":
                # Closing fence with trailing info string is invalid; treat as content.
                continue
        if in_fence:
            continue

        if PLACEHOLDER_RE.search(line):
            issues.append(Issue(md_path, idx, "unfinished placeholder marker found"))

        for m in LINK_RE.finditer(line):
            target = m.group(1).strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            if not target or target.startswith("#"):
                continue
            if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
                continue  # http:, https:, mailto:, etc.
            path_part = target.split("#", 1)[0]
            if not path_part:
                continue
            if path_part.startswith("/"):
                issues.append(Issue(md_path, idx, f"absolute link not allowed: {target}"))
                continue
            resolved = (md_path.parent / path_part).resolve()
            links_checked += 1
            try:
                resolved.relative_to(root.resolve())
            except ValueError:
                issues.append(Issue(md_path, idx, f"link escapes repository root: {target}"))
                continue
            if not resolved.exists():
                issues.append(Issue(md_path, idx, f"broken relative link: {target}"))

    if in_fence:
        issues.append(Issue(md_path, fence_open_line, "unterminated code fence"))
    return links_checked


def iter_files(root: Path) -> List[Path]:
    result: List[Path] = []
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            result.append(path)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the skills repository.")
    parser.add_argument("--root", default=None, help="Repository root (default: parent of scripts/)")
    parser.add_argument("--quiet", action="store_true", help="Only print errors/warnings and the summary")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    skills_dir = root / "skills"
    issues: List[Issue] = []

    if not skills_dir.is_dir():
        print(f"[error] skills directory not found: {skills_dir}")
        return 1

    skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not skill_dirs:
        issues.append(Issue(skills_dir, 0, "no skill directories found"))

    seen_names: Dict[str, Path] = {}
    total_links = 0
    total_md = 0

    for skill_dir in skill_dirs:
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.is_file():
            issues.append(Issue(skill_dir, 0, "missing SKILL.md"))
            continue
        try:
            text = skill_file.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            issues.append(Issue(skill_file, 0, f"not valid UTF-8: {exc}"))
            continue
        fields, start_line, err = parse_frontmatter(text)
        if err:
            issues.append(Issue(skill_file, start_line, err))
            continue
        name = fields.get("name", "")
        description = fields.get("description", "")
        if not name:
            issues.append(Issue(skill_file, 1, "frontmatter missing 'name'"))
        elif name != skill_dir.name:
            issues.append(Issue(skill_file, 1, f"frontmatter name '{name}' does not match directory '{skill_dir.name}'"))
        elif not NAME_RE.match(name):
            issues.append(Issue(skill_file, 1, f"name '{name}' must be lowercase kebab-case"))
        if name:
            if name in seen_names:
                issues.append(Issue(skill_file, 1, f"duplicate skill name '{name}' (also in {seen_names[name].name})"))
            seen_names[name] = skill_dir
        if not description:
            issues.append(Issue(skill_file, 1, "frontmatter missing 'description'"))
        else:
            if "\n" in description:
                issues.append(Issue(skill_file, 1, "description must be a single line"))
            if len(description) > MAX_DESCRIPTION:
                issues.append(Issue(skill_file, 1, f"description is {len(description)} chars (limit {MAX_DESCRIPTION})"))
            if len(description) < MIN_DESCRIPTION:
                issues.append(Issue(skill_file, 1, f"description is too short ({len(description)} chars; min {MIN_DESCRIPTION})"))
            if not re.search(r"\b(use when|use for|use this|use to)\b", description, re.I):
                issues.append(Issue(skill_file, 1, "description should include explicit trigger guidance (e.g. 'Use when ...')", "warning"))
        expected_keys = {"name", "description"}
        extra = set(fields) - expected_keys
        if extra:
            issues.append(Issue(skill_file, 1, f"unexpected frontmatter keys: {sorted(extra)}", "warning"))

        # Every skill markdown link target is resolved from the file that contains it.
        # Referenced files should be mentioned by at least one markdown file in the skill.
        md_texts: List[str] = []
        for md in sorted(skill_dir.rglob("*.md")):
            total_md += 1
            total_links += check_fences_and_links(md, root, issues, root)
            md_texts.append(md.read_text(encoding="utf-8"))
        joined = "\n".join(md_texts)
        for sub in ("references", "assets", "scripts"):
            sub_dir = skill_dir / sub
            if not sub_dir.is_dir():
                continue
            for asset in sorted(p for p in sub_dir.rglob("*") if p.is_file()):
                if "__pycache__" in asset.parts:
                    continue
                if asset.name not in joined and asset.relative_to(skill_dir).as_posix() not in joined:
                    issues.append(Issue(asset, 0, f"{sub} file is not referenced by any Markdown file in '{skill_dir.name}'", "warning"))

    # Root Markdown files
    for md_name in ("README.md", "CONTRIBUTING.md", "AGENTS.snippet.md"):
        md_path = root / md_name
        if md_path.is_file():
            total_md += 1
            total_links += check_fences_and_links(md_path, root, issues, root)

    # Generic text file checks
    text_checked = 0
    py_checked = 0
    json_checked = 0
    for path in iter_files(root):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        raw = path.read_bytes()
        if suffix not in CRLF_ALLOWED_SUFFIXES and b"\r" in raw and (
            suffix in TEXT_SUFFIXES or path.name.startswith(".env") or path.name in (".gitattributes", ".gitignore", "LICENSE")
        ):
            line_no = raw[: raw.find(b"\r")].count(b"\n") + 1
            issues.append(Issue(path, line_no, "CRLF line ending in a file that should use LF"))
        if suffix in TEXT_SUFFIXES or path.name in (".gitattributes", ".gitignore"):
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                issues.append(Issue(path, 0, f"not valid UTF-8: {exc}"))
                continue
            text_checked += 1
            line_no_lookup = None
            m = PLACEHOLDER_RE.search(content)
            if m and suffix != ".md":
                line_no = content.count("\n", 0, m.start()) + 1
                issues.append(Issue(path, line_no, "unfinished placeholder marker found"))
            if suffix == ".json":
                try:
                    json.loads(content)
                    json_checked += 1
                except json.JSONDecodeError as exc:
                    issues.append(Issue(path, exc.lineno, f"invalid JSON: {exc.msg}"))
            if suffix == ".py":
                try:
                    compile(content, str(path), "exec")
                    py_checked += 1
                except SyntaxError as exc:
                    issues.append(Issue(path, exc.lineno or 0, f"Python syntax error: {exc.msg}"))

    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity == "warning"]

    for issue in warnings + errors:
        print(issue.format())

    if not args.quiet or errors or warnings:
        pass
    print("")
    print(f"Skills: {len(skill_dirs)} ({', '.join(d.name for d in skill_dirs)})")
    print(f"Markdown files checked: {total_md} (relative links checked: {total_links})")
    print(f"Text files checked: {text_checked} (Python compiled: {py_checked}, JSON parsed: {json_checked})")
    print(f"Result: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
