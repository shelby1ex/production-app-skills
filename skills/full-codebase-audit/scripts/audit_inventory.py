#!/usr/bin/env python3
"""Inventory a codebase for a full-codebase audit.

Walks the first-party files (excluding dependencies, build output, and binaries),
classifies them into audit areas, counts lines, and scans for high-signal hotspot
patterns. Stdlib only; no files are modified.

Usage:
    python scripts/audit_inventory.py [ROOT] [--json] [--out FILE]
                                       [--max-bytes N] [--top N]

Examples:
    python scripts/audit_inventory.py . --out audit-inventory.md
    python scripts/audit_inventory.py . --json > audit-inventory.json

Exit codes:
    0  inventory produced (even if hotspot hits were found)
    2  invalid root path or arguments

Note: hotspot hits are LEADS, not findings. Matched text is never printed so that
secrets are not copied into reports/logs; open each `path:line` to inspect.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "jspm_packages",
    "vendor", "dist", "build", "out", ".next", ".nuxt", ".output", ".svelte-kit",
    ".astro", ".vercel", ".netlify", ".turbo", ".parcel-cache", "coverage",
    "__pycache__", ".venv", "venv", "virtualenv", "site-packages", ".tox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache", ".idea", ".vscode",
    "target", ".gradle", "Pods", "DerivedData", ".terraform", ".terragrunt-cache",
    "playwright-report", "test-results", "blob-report", ".playwright",
    "storybook-static", "htmlcov", ".nyc_output", ".docusaurus", ".angular",
}

EXCLUDED_FILENAMES = {
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
    "bun.lock", "bun.lockb", "poetry.lock", "Pipfile.lock", "uv.lock",
    "Cargo.lock", "composer.lock", "Gemfile.lock", "go.sum", "flake.lock",
    "packages.lock.json", "Podfile.lock", "mix.lock", "pubspec.lock",
}

EXCLUDED_SUFFIXES = {
    ".min.js", ".min.css", ".map", ".lock", ".pyc", ".pyo", ".class", ".jar",
    ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a", ".obj", ".pdb",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff", ".avif",
    ".svg", ".pdf", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".tar", ".rar", ".7z",
    ".woff", ".woff2", ".ttf", ".eot", ".otf", ".mp3", ".mp4", ".mov", ".wav",
    ".ogg", ".webm", ".webp", ".wasm", ".db", ".sqlite", ".sqlite3", ".snap",
}

LANGUAGE_BY_EXT = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".py": "Python", ".rb": "Ruby", ".erb": "Ruby", ".php": "PHP", ".go": "Go",
    ".rs": "Rust", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".swift": "Swift",
    ".cs": "C#", ".c": "C", ".h": "C", ".cpp": "C++", ".cc": "C++", ".hpp": "C++",
    ".vue": "Vue", ".svelte": "Svelte", ".astro": "Astro", ".html": "HTML", ".htm": "HTML",
    ".css": "CSS", ".scss": "SCSS", ".sass": "SCSS", ".less": "Less",
    ".sql": "SQL", ".prisma": "Prisma", ".graphql": "GraphQL", ".gql": "GraphQL",
    ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".ps1": "PowerShell",
    ".yml": "YAML", ".yaml": "YAML", ".toml": "TOML", ".json": "JSON", ".jsonc": "JSON",
    ".md": "Markdown", ".mdx": "Markdown", ".txt": "Text", ".rst": "reStructuredText",
    ".tf": "Terraform", ".tfvars": "Terraform", ".hcl": "HCL", ".ini": "INI", ".conf": "Config",
    ".xml": "XML", ".dart": "Dart", ".ex": "Elixir", ".exs": "Elixir", ".lua": "Lua",
}

AREA_LABELS = {
    "auth": "Auth / sessions / middleware",
    "api": "API routes / controllers / server actions",
    "data": "Data layer / schemas / migrations",
    "ui": "UI / client code / pages",
    "jobs": "Jobs / queues / webhooks / notifications",
    "config": "Config / infra / CI / manifests",
    "tests": "Tests",
    "docs": "Docs",
    "other": "Other",
}

AUDIT_ORDER = ["auth", "api", "data", "jobs", "config", "ui", "other", "tests", "docs"]

# Path keyword heuristics (checked in AREA_PRIORITY order).
AREA_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("tests", re.compile(
        r"(^|/)(tests?|__tests__|e2e|__mocks__|cypress|playwright|spec|specs|fixtures|testdata)(/|$)"
        r"|(^|/)(test_[^/]+|[^/]+_test)\.py$|\.(test|spec)\.[cm]?[jt]sx?$|\.snap$", re.I)),
    ("docs", re.compile(r"(^|/)(docs?|documentation)(/|$)|(^|/)(readme|changelog|contributing|license|agents|claude)(\.[a-z]+)?$", re.I)),
    ("config", re.compile(
        r"(^|/)(\.github|\.gitlab|\.circleci|config|configs|infra|infrastructure|terraform|k8s|helm|charts|deploy|deployment|docker|ci|scripts|ops)(/|$)"
        r"|(^|/)(dockerfile[^/]*|docker-compose[^/]*|makefile|justfile|procfile|vercel\.json|netlify\.toml|fly\.toml|render\.yaml|railway\.(json|toml))$"
        r"|\.(config|conf)\.[cm]?[jt]s$|(^|/)(package\.json|tsconfig[^/]*\.json|pyproject\.toml|setup\.(py|cfg)|requirements[^/]*\.txt|pipfile|cargo\.toml|go\.mod|gemfile|composer\.json|build\.gradle(\.kts)?|pubspec\.yaml|\.env[^/]*|\.editorconfig|\.eslintrc[^/]*|\.prettierrc[^/]*)$"
        r"|\.(ya?ml|tf|tfvars|hcl|ini|toml|cfg)$", re.I)),
    ("auth", re.compile(
        r"(^|/|[._-])(auth|authn|authz|authenticate|authentication|authorize|authorization|login|logout|signin|signout|signup|register|registration|session|sessions|oauth|oidc|sso|saml|jwt|rbac|acl|permissions?|guards?|middleware|passport|nextauth|clerk|lucia|better-auth|csrf|cors|policies|rls|password|passwords|reset-password|tokens?)([._/-]|$)", re.I)),
    ("data", re.compile(
        r"(^|/)(db|database|databases|models?|schema|schemas|migrations?|prisma|drizzle|repositories|repository|queries|sql|entities|entity|orm|seeds?|rls|storage|supabase|firestore|mongoose)(/|$)"
        r"|\.(sql|prisma|graphql|gql)$|(^|/)(schema\.[a-z]+|seed\.[a-z]+)$", re.I)),
    ("jobs", re.compile(
        r"(^|/|[._-])(jobs?|workers?|queues?|crons?|tasks?|consumers?|subscriptions?|triggers?|schedules?|scheduler|background|emails?|mailers?|notifications?|webhooks?)([._/-]|$)", re.I)),
    ("api", re.compile(
        r"(^|/)(api|routes?|controllers?|handlers?|endpoints?|trpc|routers?|resources|serializers?|actions?|resolvers?|rpc|rest|controllers?|use-cases|usecases|services?)(/|$)"
        r"|(^|/)(route|handler|controller|action)\.(ts|tsx|js|jsx|mjs|cjs|py|rb|php|go)$", re.I)),
    ("ui", re.compile(
        r"(^|/)(components?|pages|app|screens?|views|templates?|styles|css|public|frontend|hooks|stores?|contexts?|layouts?|widgets|static|assets|client|web|mobile)(/|$)"
        r"|\.(tsx|jsx|vue|svelte|astro|css|scss|sass|less|html|htm)$|(^|/)(page|layout|error|loading|not-found|global-error)\.(tsx|jsx|js)$", re.I)),
]

# Hotspot rules: (id, description, regex). Hits are leads only; matched text is never printed.
HOTSPOT_RULES: List[Tuple[str, str, re.Pattern]] = [
    ("todo", "TODO/FIXME/HACK/XXX markers",
     re.compile(r"\b(?:TODO|FIXME|HACK|XXX)\b")),
    ("debug", "debug leftovers (console.log, debugger, pry, var_dump)",
     re.compile(r"\b(?:console\.log\(|debugger;?|binding\.pry|\bdd\(|var_dump\(|printStackTrace\()")),
    ("secrets", "hardcoded secret-looking literals / private keys / known key prefixes",
     re.compile(r"(?i)(api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|client[_-]?secret)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk_live_|rk_live_|sk_test_[A-Za-z0-9]{16,}|ghp_|gho_|github_pat_|xox[baprs]-)[0-9A-Za-z_]{10,}|\bAKIA[0-9A-Z]{16}\b")),
    ("eval_exec", "dynamic execution, shell commands, unsafe deserialization",
     re.compile(r"\b(?:eval\(|new Function\(|vm\.runIn|child_process|execSync\(|spawnSync\(|shell\s*=\s*True|os\.system\(|pickle\.loads?\(|yaml\.load\(|unserialize\()")),
    ("raw_sql", "raw/unsafe SQL escape hatches",
     re.compile(r"(?i)(\$queryRawUnsafe|\$executeRawUnsafe|sql\.raw\(|\.raw\(|\.extra\(|sequelize\.query\(|DB::raw\(|whereRaw\(|selectRaw\(|fmt\.Sprintf\([^)]*\b(?:select|insert|update|delete)\b|createNativeQuery\(|createQuery\()")),
    ("raw_html", "unsanitized HTML injection sinks",
     re.compile(r"(?:dangerouslySetInnerHTML|innerHTML\s*=|outerHTML\s*=|insertAdjacentHTML\(|document\.write\(|v-html|\|\|\s*raw\b|mark_safe\(|html_safe|autoescape\s*=\s*False|\{!!)")),
    ("client_env_secret", "client-visible env prefix holding a secret-like name",
     re.compile(r"(?i)\b(?:NEXT_PUBLIC|VITE|EXPO_PUBLIC|REACT_APP)_[A-Z0-9_]*(?:SECRET|PRIVATE|SERVICE_ROLE|PASSWORD|DB_URL|DATABASE_URL|AUTH_TOKEN|API_KEY)[A-Z0-9_]*\b|\bSUPABASE_SERVICE_ROLE\b")),
    ("authz_scope", "ID lookups / request-supplied scope or role (verify ownership filter)",
     re.compile(r"(?i)\b(?:findUnique|findById|get_object_or_404|findOne)\(\s*\{\s*where\s*:\s*\{\s*id\b|\breq\.(?:query|params|body)\.(?:userId|tenantId|organizationId|orgId|role|isAdmin)\b|\b(?:userId|tenantId|organizationId|role|isAdmin)\s*[:=]\s*req\.(?:query|params|body)\b")),
    ("ssrf_url", "user-influenced URL fetch / redirect / URL construction",
     re.compile(r"(?i)\bfetch\(\s*(?:url|req\.|request\.|body\.|query\.|params\.|input|targetUrl)\b|\b(?:requests|httpx)\.(?:get|post)\(\s*(?:url|request\.|data\[)|new URL\(\s*(?:req\.|request\.|body\.|query\.|params\.)")),
    ("unbounded_query", "unbounded query patterns (check limit/pagination)",
     re.compile(r"(?i)\.findMany\(\s*\)|\.objects\.all\(\)|\.Get\(\)\s*$|SELECT\s+\*\s+FROM\b|\.find\(\s*\)\s*;")),
    ("cache", "cache header / revalidation usage (check scope + TTL)",
     re.compile(r"(?i)cache-control|s-maxage|stale-while-revalidate|stale-if-error|surrogate-key|revalidateTag|revalidatePath|cacheLife|unstable_cache|['\"]use cache['\"]")),
    ("auth_surface", "authentication/authorization primitives (review coverage)",
     re.compile(r"(?i)\b(?:requireAuth|requireUser|getServerSession|getSession|current_user|login_required|permission_required|permission_classes|AllowAny|csrf_exempt|verifyToken|jwt\.verify|setupFastifyErrorHandler|withSentryConfig|export async function middleware)\b")),
]


def classify(rel_posix: str) -> str:
    """Classify a file path into an audit area using path heuristics."""
    for area, pattern in AREA_PATTERNS:
        if pattern.search(rel_posix):
            return area
    ext = os.path.splitext(rel_posix)[1].lower()
    if ext in {".tsx", ".jsx", ".vue", ".svelte", ".astro", ".html", ".htm", ".css", ".scss", ".sass", ".less"}:
        return "ui"
    if ext == ".sql":
        return "data"
    return "other"


def is_excluded_file(name: str) -> bool:
    if name in EXCLUDED_FILENAMES:
        return True
    lower = name.lower()
    if any(lower.endswith(sfx) for sfx in EXCLUDED_SUFFIXES):
        return True
    if lower.endswith(".min.js") or lower.endswith(".min.css") or lower.endswith(".bundle.js"):
        return True
    return False


def walk_files(root: Path) -> Iterable[Tuple[str, Path]]:
    """Yield (relative posix path, absolute path) for non-excluded files."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDED_DIRS and not d.startswith(".next") and not d.startswith(".venv")
        )
        for name in sorted(filenames):
            if is_excluded_file(name):
                continue
            abs_path = Path(dirpath) / name
            rel = abs_path.relative_to(root).as_posix()
            yield rel, abs_path


def scan_text(text: str) -> Tuple[Dict[str, int], List[Tuple[int, str]]]:
    """Count rule hits and record up to 25 (line, rule_id) positions per file."""
    counts: Dict[str, int] = {}
    positions: List[Tuple[int, str]] = []
    for rule_id, _desc, regex in HOTSPOT_RULES:
        n = 0
        for match in regex.finditer(text):
            n += 1
            if len(positions) < 25:
                line_no = text.count("\n", 0, match.start()) + 1
                positions.append((line_no, rule_id))
        if n:
            counts[rule_id] = n
    return counts, positions


def build_inventory(root: Path, max_bytes: int, top: int) -> dict:
    areas: Dict[str, dict] = {
        name: {"files": 0, "loc": 0, "nonblank": 0, "hotspot_hits": 0, "files_with_hotspots": 0,
               "extensions": Counter(), "languages": Counter(), "hotspot_files": []}
        for name in AREA_LABELS
    }
    skipped = {"binary": 0, "large": 0, "unreadable": 0, "symlink": 0}
    rule_totals: Dict[str, int] = {rule_id: 0 for rule_id, _d, _r in HOTSPOT_RULES}
    rule_files: Dict[str, int] = {rule_id: 0 for rule_id, _d, _r in HOTSPOT_RULES}
    hotspots: List[dict] = []
    file_rows: List[dict] = []
    total_files = 0

    for rel, abs_path in walk_files(root):
        if abs_path.is_symlink():
            skipped["symlink"] += 1
            continue
        try:
            size = abs_path.stat().st_size
            if size > max_bytes:
                skipped["large"] += 1
                continue
            with open(abs_path, "rb") as fh:
                raw = fh.read()
        except (OSError, PermissionError):
            skipped["unreadable"] += 1
            continue
        if b"\x00" in raw[:8192]:
            skipped["binary"] += 1
            continue
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        loc = len(lines)
        nonblank = sum(1 for ln in lines if ln.strip())
        area = classify(rel)
        ext = os.path.splitext(rel)[1].lower() or "(none)"
        lang = LANGUAGE_BY_EXT.get(ext, "Other")
        counts, positions = scan_text(text)
        hits = sum(counts.values())

        entry = areas[area]
        entry["files"] += 1
        entry["loc"] += loc
        entry["nonblank"] += nonblank
        entry["hotspot_hits"] += hits
        if hits:
            entry["files_with_hotspots"] += 1
            entry["hotspot_files"].append((rel, hits, sorted(counts)))
        entry["extensions"][ext] += 1
        entry["languages"][lang] += 1

        total_files += 1
        for rule_id, count in counts.items():
            rule_totals[rule_id] += count
            rule_files[rule_id] += 1
        for line_no, rule_id in positions:
            hotspots.append({"file": rel, "line": line_no, "rule": rule_id})
        file_rows.append({"file": rel, "area": area, "loc": loc, "nonblank": nonblank,
                          "hits": hits, "rules": sorted(counts)})

    total_loc = sum(a["loc"] for a in areas.values())
    total_nonblank = sum(a["nonblank"] for a in areas.values())
    total_hits = sum(a["hotspot_hits"] for a in areas.values())

    hotspot_files_sorted = sorted(
        (row for row in file_rows if row["hits"]), key=lambda r: (-r["hits"], r["file"])
    )

    ledger = []
    for name in AREA_LABELS:
        a = areas[name]
        ledger.append({
            "area": name,
            "label": AREA_LABELS[name],
            "files": a["files"],
            "loc": a["loc"],
            "nonblank": a["nonblank"],
            "files_with_hotspots": a["files_with_hotspots"],
            "hotspot_hits": a["hotspot_hits"],
            "top_extensions": ", ".join(f"{e} ({c})" for e, c in a["extensions"].most_common(3)) or "-",
            "top_languages": ", ".join(f"{l} ({c})" for l, c in a["languages"].most_common(3)) or "-",
        })

    return {
        "root": str(root),
        "summary": {
            "files_scanned": total_files,
            "loc": total_loc,
            "nonblank_lines": total_nonblank,
            "hotspot_hits": total_hits,
            "files_with_hotspots": len(hotspot_files_sorted),
            "skipped": skipped,
            "rules": len(HOTSPOT_RULES),
            "areas": len(AREA_LABELS),
        },
        "ledger": ledger,
        "rule_totals": [
            {"rule": rid, "description": desc, "hits": rule_totals[rid], "files": rule_files[rid]}
            for rid, desc, _r in HOTSPOT_RULES
        ],
        "top_files": [
            {"file": r["file"], "area": r["area"], "loc": r["loc"], "hits": r["hits"], "rules": r["rules"]}
            for r in hotspot_files_sorted[:top]
        ],
        "hotspots": sorted(hotspots, key=lambda h: (h["file"], h["line"], h["rule"])),
        "audit_order": AUDIT_ORDER,
        "areas": {k: {kk: (dict(vv) if isinstance(vv, Counter) else (sorted(vv) if kk == "hotspot_files" else vv))
                      for kk, vv in v.items()} for k, v in areas.items()},
    }


def render_markdown(inv: dict, top: int) -> str:
    s = inv["summary"]
    out: List[str] = []
    out.append("# Audit Inventory")
    out.append("")
    out.append(f"- **Root:** `{inv['root']}`")
    out.append(f"- **Files scanned:** {s['files_scanned']} ({s['loc']} lines, {s['nonblank_lines']} non-blank)")
    out.append(f"- **Hotspot hits:** {s['hotspot_hits']} in {s['files_with_hotspots']} files (leads only — matched text is never printed; inspect each location)")
    sk = s["skipped"]
    out.append(f"- **Skipped (not text-inspected):** binary {sk['binary']}, large {sk['large']}, unreadable {sk['unreadable']}, symlink {sk['symlink']}")
    out.append("- **Exclusions:** dependency folders, build output, lockfiles, minified bundles, and binary assets (see `EXCLUDED_DIRS` in the script). Add any skipped first-party directory to the audit scope manually.")
    out.append("")
    out.append("## Coverage ledger")
    out.append("")
    out.append("| Area | Files | LOC | Non-blank | Files w/ hotspots | Hotspot hits | Top extensions |")
    out.append("|---|---:|---:|---:|---:|---:|---|")
    for row in inv["ledger"]:
        out.append(f"| {row['area']} — {row['label']} | {row['files']} | {row['loc']} | {row['nonblank']} | {row['files_with_hotspots']} | {row['hotspot_hits']} | {row['top_extensions']} |")
    out.append(f"| **Total** | **{s['files_scanned']}** | **{s['loc']}** | **{s['nonblank_lines']}** | **{s['files_with_hotspots']}** | **{s['hotspot_hits']}** | |")
    out.append("")
    out.append("Add `Files inspected line-by-line`, `Sampled`, and `Not inspected (reason)` columns when completing the audit report so inspection coverage reconciles with the file totals above.")
    out.append("")
    out.append("## Suggested audit order")
    out.append("")
    for i, area in enumerate(inv["audit_order"], start=1):
        row = next(r for r in inv["ledger"] if r["area"] == area)
        if row["files"]:
            out.append(f"{i}. **{area}** — {row['files']} files, {row['loc']} LOC, {row['hotspot_hits']} hotspot hits")
    out.append("")
    out.append("## Hotspot rule totals")
    out.append("")
    out.append("| Rule | Description | Hits | Files |")
    out.append("|---|---|---:|---:|")
    for r in sorted(inv["rule_totals"], key=lambda x: (-x["hits"], x["rule"])):
        out.append(f"| `{r['rule']}` | {r['description']} | {r['hits']} | {r['files']} |")
    out.append("")
    out.append(f"## Top {top} hotspot files")
    out.append("")
    out.append("| File | Area | LOC | Hits | Rules |")
    out.append("|---|---|---:|---:|---|")
    for r in inv["top_files"]:
        out.append(f"| `{r['file']}` | {r['area']} | {r['loc']} | {r['hits']} | {', '.join(f'`{x}`' for x in r['rules'])} |")
    out.append("")
    out.append("## Hotspot locations (capped at 25 per file; no matched text shown)")
    out.append("")
    if not inv["hotspots"]:
        out.append("_No hotspot pattern matches._")
    else:
        by_file: Dict[str, List[dict]] = defaultdict(list)
        for h in inv["hotspots"]:
            by_file[h["file"]].append(h)
        for file in sorted(by_file):
            entries = ", ".join(f"L{h['line']} `{h['rule']}`" for h in by_file[file])
            out.append(f"- `{file}` — {entries}")
    out.append("")
    out.append("---")
    out.append("")
    out.append("Hotspot counts are heuristics to prioritize reading, not findings. Verify each location in context (see `references/hotspot-patterns.md` and `references/finding-quality.md`).")
    out.append("")
    return "\n".join(out)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build an audit coverage ledger and hotspot scan for a codebase.")
    parser.add_argument("root", nargs="?", default=".", help="Repository root to scan (default: current directory)")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of markdown")
    parser.add_argument("--out", help="Write output to FILE instead of stdout")
    parser.add_argument("--max-bytes", type=int, default=2_000_000, help="Skip text files larger than this (default 2,000,000)")
    parser.add_argument("--top", type=int, default=15, help="Number of hotspot files to list (default 15)")
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    root = Path(args.root).resolve()
    if not root.exists() or not root.is_dir():
        print(f"error: root is not a directory: {args.root}", file=sys.stderr)
        return 2
    if args.max_bytes < 1:
        print("error: --max-bytes must be positive", file=sys.stderr)
        return 2
    if args.top < 0:
        print("error: --top must be >= 0", file=sys.stderr)
        return 2

    inv = build_inventory(root, args.max_bytes, args.top)
    if args.json:
        output = json.dumps(inv, indent=2, ensure_ascii=False) + "\n"
    else:
        output = render_markdown(inv, args.top)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
