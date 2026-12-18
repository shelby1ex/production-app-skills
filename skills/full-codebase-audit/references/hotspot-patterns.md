# Audit Hotspot Patterns

Greppable starting points. Hits are **leads**, not findings — open each file, trace reachability and framework protections, then record evidence.

## Universal sweep

```bash
# Inventory (uses the bundled script)
python scripts/audit_inventory.py . --out audit-inventory.md

# Changed-vs-all reminder
git rev-parse HEAD; git status --short

# Secrets (working tree; use gitleaks for git history when allowed)
gitleaks detect --no-git -v
rg -n --hidden -g '!node_modules' -g '!.git' -g '!dist' -g '!build' \
  -e '-----BEGIN [A-Z ]*PRIVATE KEY-----' -e 'sk_live_[0-9A-Za-z]+' -e 'AKIA[0-9A-Z]{16}' \
  -e '(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*["'"'"'][^"'"'"']{10,}["'"'"']'

# Debug leftovers
rg -n -g '!node_modules' -g '!dist' -g '!build' -e 'console\.log\(' -e 'debugger' -e 'binding\.pry' -e '\bprint\(' -e 'dd\('

# Dependency audits (pick stack)
npm audit --omit=dev ; pnpm audit --prod ; pip-audit ; govulncheck ./... ; bundle audit check --update ; cargo audit ; composer audit
```

## Authentication and authorization

```bash
# Ownership-unaware lookups in handlers (follow with an authz check in code)
rg -n -e 'findUnique\(\s*\{\s*where:\s*\{\s*id' -e 'findById\(' -e 'get_object_or_404\(' -e 'SELECT .* FROM .* WHERE id\s*=' \
  --glob '*.{ts,tsx,js,jsx,py,rb,php,go}'
# Request data influencing scope/role
rg -n -e '(userId|tenantId|organizationId|orgId|role|isAdmin|plan)\s*[:=]\s*(req|request|ctx|c\.query|c\.req|body|params|query|searchParams)' \
  --glob '*.{ts,tsx,js,jsx,py,rb,php}'
# Mass assignment / spread of request body
rg -n -e '\.\.\.\s*(req\.body|body|formData|input|data)\b' -e 'Object\.assign\([^,]+,\s*(req\.body|body)' \
  --glob '*.{ts,tsx,js,jsx}'
# Next.js middleware and auth guards
rg -n -e 'export (async )?function middleware' -e 'export const config' -e 'matcher' -m 5
rg -n -e 'getServerSession|auth\(\)|requireUser|requireAuth|currentUser|getUser\(' --glob '*.{ts,tsx,js,jsx}'
# Python web frameworks
rg -n -e 'permission_classes\s*=.*AllowAny' -e '@csrf_exempt' -e 'login_required|permission_required' -e 'authorize\(' --glob '*.py'
# Rails / Laravel
rg -n -e 'skip_before_action\s+:authenticate' -e 'skip_before_action\s+:verify_authenticity_token' -e 'protect_from_forgery' --glob '*.rb'
rg -n -e 'withoutMiddleware' -e '\$middleware->except' -e 'auth\(\)->id\(\)' --glob '*.php'
```

Questions to answer for each match: Is the route reachable without auth? Is the scope checked from the session or from the request? Is there a guard in a parent router/middleware that actually matches this path? Does the query filter by tenant/owner?

## SQL / NoSQL / command injection

```bash
# Raw SQL escape hatches
rg -n -e '\$queryRawUnsafe' -e '\$executeRawUnsafe' -e 'sql\.raw\(' -e 'sequelize\.query\(' -e '\.raw\(' -e '\.extra\(' \
  -e 'createQuery\(|createNativeQuery\(' -e 'db\.Query\(' -e 'db\.Raw\(' -e 'fmt\.Sprintf\([^)]*(SELECT|INSERT|UPDATE|DELETE)' \
  --glob '*.{ts,tsx,js,jsx,py,rb,php,go,java,kt}'
# Template/string built SQL
rg -n -i -e '(SELECT|INSERT INTO|UPDATE|DELETE FROM)[^"\n]*(f"|f'"'"'|\$\{|%s|\+ ?["'"'"']|\.format\()' \
  --glob '*.{ts,tsx,js,jsx,py,rb,php,go,java}'
# Mongo operator injection / raw filters
rg -n -e '\$where' -e '\$ne\s*:' -e '\$regex' -e 'find\(\s*(req\.|body|query|params)' --glob '*.{ts,tsx,js,jsx,py}'
# JS/TS code execution and templates
rg -n -e '\beval\(' -e 'new Function\(' -e 'child_process' -e 'execSync\(|exec\(|spawn\([^)]*shell:\s*true' --glob '*.{ts,tsx,js,jsx,mjs,cjs}'
# Python
rg -n -e 'pickle\.loads?\(' -e 'yaml\.load\(' -e 'subprocess\.(run|call|Popen)\([^)]*shell\s*=\s*True' -e 'os\.system\(' -e 'render_template_string\(' -e 'eval\(|exec\(' --glob '*.py'
# PHP / Ruby
rg -n -e 'unserialize\(' -e 'eval\(|system\(|shell_exec\(|proc_open\(|preg_replace\(.*/e' --glob '*.php'
rg -n -e 'Marshal\.load' -e 'YAML\.load\(' -e '`[^`]*#\{' -e 'send_file|File\.read|File\.open' --glob '*.rb'
```

Record the data flow (source → sink) and whether validation/parameterization breaks the path.

## XSS, HTML, and client-side exposure

```bash
rg -n -e 'dangerouslySetInnerHTML' -e 'innerHTML\s*=' -e 'outerHTML\s*=' -e 'insertAdjacentHTML' -e 'document\.write\(' -e 'v-html' -e 'bypassSecurityTrust' \
  --glob '*.{ts,tsx,js,jsx,vue,svelte,html}'
rg -n -e '\|\|\s*raw\b' -e 'mark_safe\(' -e 'autoescape\s*=\s*False' -e '\{!!' -e '@php' --glob '*.{py,html,blade.php,php,erb}'
# Client-visible env prefixes — anything secret here leaks to the bundle
rg -n -e 'NEXT_PUBLIC_[A-Z0-9_]*(SECRET|KEY|TOKEN|PASSWORD|SERVICE|PRIVATE|DATABASE|DSN)' \
  -e 'VITE_[A-Z0-9_]*(SECRET|KEY|TOKEN|PASSWORD|SERVICE|PRIVATE|DATABASE)' \
  -e 'EXPO_PUBLIC_[A-Z0-9_]*(SECRET|KEY|TOKEN|PASSWORD|SERVICE|PRIVATE|DATABASE)' \
  -e 'REACT_APP_[A-Z0-9_]*(SECRET|KEY|TOKEN|PASSWORD|SERVICE|PRIVATE)' --glob '*.{ts,tsx,js,jsx,py,env,example,yml,yaml,json,toml}'
rg -n -e 'SUPABASE_SERVICE_ROLE|service_role' -e 'sk_live_|sk_test_|pk_live_' -e 'SENTRY_AUTH_TOKEN' --glob '!node_modules' --glob '!*.lock' .
```

Review whether client components import server modules (`"use client"` + import of `lib/db`, `lib/env-server`, secret-reading module) — check the import graph, not just env names.

## SSRF, redirects, and external requests

```bash
rg -n -e 'fetch\(\s*(url|req\.|request\.|body\.|query\.|params\.|input|target)' -e 'axios\.(get|post|put)\(\s*(url|req\.|body\.|query\.)' \
  -e 'requests\.(get|post)\(\s*(url|request\.|data\[)' -e 'http\.(Get|Post|NewRequest)\([^)]*(req\.|r\.URL|input|url)' \
  -e 'new URL\(\s*(req\.|request\.|body\.|query\.)' --glob '*.{ts,tsx,js,jsx,py,go,rb,php}'
rg -n -e 'redirect\(\s*(req\.|request\.|body\.|query\.|params\.|searchParams)' -e 'res\.redirect\(\s*(req\.|request\.)' -e 'redirect_to\s+params\[' \
  -e 'return_to|returnUrl|next=|callbackUrl' --glob '*.{ts,tsx,js,jsx,py,rb,php}'
rg -n -e '169\.254\.169\.254' -e 'metadata\.google' -e 'localhost|127\.0\.0\.1|::1' -e 'allowlist|allowedHosts|blockedHosts' --glob '*.{ts,tsx,js,jsx,py,go,rb,php}'
```

Check for an SSRF guard (URL parser + DNS resolve + IP range check + redirect handling) before any user-supplied URL fetch.

## File uploads and paths

```bash
rg -n -e 'multer\(' -e 'formidable' -e 'busboy' -e 'multipart/form-data' -e 'FileInterceptor' -e 'req\.file' -e 'UploadFile' \
  --glob '*.{ts,tsx,js,jsx,py,php,rb}'
rg -n -e 'originalname|original_filename|file\.name|file\.filename' -e 'mimetype|file\.type' -e 'path\.join\([^)]*(file|name|filename)' \
  -e 'sendFile\(|res\.download\(|readFileSync\(' --glob '*.{ts,tsx,js,jsx,py,php,rb}'
```

Look for size limits, magic-byte checks, storage key generation, private bucket, and EXIF handling.

## Caching, config, and headers

```bash
rg -n -e 'Cache-Control' -e 's-maxage' -e 'stale-while-revalidate' -e 'x-vercel-cache' -e 'CDN-Cache-Control' --glob '*.{ts,tsx,js,jsx,py,rb,php,go,conf,yml,yaml,json}'
rg -n -e "KEYS \*|flushall|flushdb" -e 'redis\.set\([^)]*\)\s*$' -e 'TTL|EXPIRE' --glob '*.{ts,tsx,js,jsx,py,rb,php,go}'
rg -n -e 'cors\(' -e "origin:\s*['\"]\*['\"]" -e 'Access-Control-Allow-Origin' --glob '*.{ts,tsx,js,jsx,py,rb,php,go}'
rg -n -e 'dangerouslyAllowBrowser' -e 'allow_origins=\["\*"\]' -e "ALLOWED_HOSTS\s*=\s*\[.*\*" -e 'CSRF_TRUSTED_ORIGINS' --glob '*.{ts,tsx,js,jsx,py}'
rg -n -e 'images:\s*\{' -e 'remotePatterns' -e 'domains:\s*\[' --glob 'next.config.*'
```

For Next.js `images.remotePatterns`/`domains` wildcards (`**`, `*` hostname) with user-controlled URLs, treat as an image-optimizer SSRF/abuse lead.

## Next.js / React specific

```bash
rg -n 'use server' --glob '*.{ts,tsx,js,jsx}'                    # inspect every server action for auth + validation
rg -n -e 'export (async )?function (GET|POST|PUT|PATCH|DELETE)' --glob 'app/**/route.{ts,js}'   # check each handler's auth + method
rg -n -e "export const dynamic\s*=\s*['\"]force-static" -e "revalidate\s*=" -e "'use cache'" -e 'unstable_cache' --glob '*.{ts,tsx,js,jsx}'
rg -n -e 'cookies\(\)|headers\(\)' --glob '*.{ts,tsx}'   # make sure cached functions don't capture per-request data
rg -n -e 'dangerouslySetInnerHTML' -e 'srcDoc=' -e 'window\.open\(' --glob '*.{tsx,jsx}'
```

Check middleware matcher coverage: routes excluded from `matcher` (e.g. `/api`, static files, nested paths) must enforce auth in the handler. `"use cache"` functions must take scope (user/tenant) as arguments, not read cookies inside.

## Python / Django / Flask / FastAPI

```bash
rg -n -e 'DEBUG\s*=\s*True' -e 'SECRET_KEY\s*=\s*["'"'"'][^"'"'"']' -e 'ALLOWED_HOSTS\s*=\s*\[.*["'"'"']\*' -e 'CORS_ALLOW_ALL_ORIGINS\s*=\s*True' --glob '*.py'
rg -n -e '@app\.(route|get|post|put|delete|patch)' -e '@router\.(get|post|put|delete|patch)' -e 'def test_' --glob '*.py' -m 3
rg -n -e 'Depends\(' -e 'current_user' -e 'get_current_user' -e 'permission_classes|authentication_classes' --glob '*.py'
rg -n -e '\.objects\.(all|get|filter)\((\*\*|request\.|data|kwargs|dict)' -e 'serializer\.save\(' -e 'fields\s*=\s*["'"'"']__all__' --glob '*.py'
rg -n -e 'subprocess\.' -e 'os\.system' -e 'shell\s*=\s*True' -e 'requests\.(get|post)\(' -e 'httpx\.(get|post|AsyncClient)' --glob '*.py'
```

Check DRF viewsets for `permission_classes`/`get_queryset` filtering, Django views for `@login_required`/`permission_required` and object ownership, Flask routes for auth decorators, FastAPI dependencies for authz.

## Rails / Laravel / Go / mobile

```bash
# Rails
rg -n -e 'before_action\s+:authenticate' -e 'skip_before_action' -e 'current_user' -e 'params\.permit\(' -e 'params\[:' --glob '*.rb'
rg -n -e 'find\(params\[:id\]\)' -e 'update\(params' -e 'raw |html_safe' -e 'constantize|send\(params' --glob '*.rb'
# Laravel
rg -n -e 'Route::(get|post|put|delete|patch|any|resource)' -e "->middleware\(" -e 'withoutMiddleware' -e '\$request->all\(\)' -e '->validate\(' --glob '*.php'
rg -n -e 'DB::raw\(|whereRaw\(|selectRaw\(' -e '\{!!' -e 'unserialize\(' --glob '*.php'
# Go
rg -n -e 'http\.HandleFunc|HandleFunc\(' -e 'r\.(GET|POST|PUT|DELETE|Handle)' -e 'fmt\.Sprintf\([^)]*(WHERE|SELECT|INSERT|UPDATE|DELETE)' \
  -e 'exec\.Command\(' -e 'template\.HTML\(|template\.Must\(' -e 'InsecureSkipVerify:\s*true' --glob '*.go'
# Mobile / Expo
rg -n -e 'EXPO_PUBLIC_' -e 'AsyncStorage\.setItem' -e 'SecureStore' -e 'WebView' -e 'service_role|serviceRole' -e 'http://' --glob '*.{ts,tsx,js,jsx,json}' --glob '!node_modules'
```

Check protected routes/hooks in mobile against API authorization; never rely on hiding screens.

## Infra / CI / config

```bash
rg -n -e 'pull_request_target' -e 'permissions:\s*write-all' -e 'secrets\.' -e 'echo .*\$\{\{' --glob '.github/workflows/*.{yml,yaml}'
rg -n -e 'FROM ' -e 'USER root' -e 'chmod 777' -e 'curl .*\| *(ba)?sh' --glob '*Dockerfile*' --glob '*.sh'
rg -n -e '0\.0\.0\.0/0' -e 'public-read' -e 'ACL.*public' -e 'Principal.*\*' -e 'AllowAll' --glob '*.{tf,yml,yaml,json,sh,toml}' --glob '!package-lock.json'
rg -n -e '\.env' .gitignore
git ls-files | rg -i '(^|/)(\.env|\.pem|\.key|id_rsa|credentials|secrets)(\.|$|/)' || true
```

Check CI secrets exposure on PR-from-fork workflows, Docker running as root, public buckets, open security groups.

## Error handling and async

```bash
rg -n -e 'catch\s*\(\s*\)\s*\{\s*\}' -e 'catch\s*\{\s*\}' -e '\.catch\(\s*\(\s*\)\s*=>\s*\{\s*\}\s*\)' -e 'except:\s*$' -e 'except Exception:\s*pass' --glob '*.{ts,tsx,js,jsx,py,rb,php}'
rg -n -e 'res\.status\(500\).*err(\.stack|\.message)' -e 'send\(err\)' -e 'console\.error\([^)]*(req\.body|password|token)' --glob '*.{ts,tsx,js,jsx,py,rb,php}'
rg -n -e 'process\.on\(["'"'"']unhandledRejection' -e 'unhandledrejection' --glob '*.{ts,tsx,js,jsx}'
```

## Triage questions (avoid false positives)

- Is the code reachable from a real route/job/UI, or dead/test-only code?
- Does the framework already escape/parameterize this (React JSX, ORM bindings, CSRF middleware, Django templates autoescape)?
- Is there a guard at another layer (API gateway, parent middleware, RLS, DB constraint) that actually covers this path?
- Is the "secret" a public key, example placeholder, or local-dev-only value?
- Does the input come from an untrusted user or only from trusted server-side code?
- Is mutual-TLS/signature verification performed by the platform before the handler runs (e.g., verified webhook proxy)?
- Is a missing rate limit exploitable for cost/abuse or only a theoretical nuisance?
