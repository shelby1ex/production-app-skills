# Sentry Stack Setups

Verified against Sentry docs (Dec 2026). SDK APIs change — check the installed version and current docs at `https://docs.sentry.io/platforms/<platform>.md` before editing.

## Choose the setup path

| Situation | Path |
|---|---|
| Interactive terminal, stack supported by CLI | `npx sentry@latest init` (Sentry CLI wizard; AI flow experimental) and review the diff |
| Next.js, prefer framework wizard | `npx @sentry/wizard@latest -i nextjs` |
| Agent / CI / wizard unavailable | Manual setup below |
| Project already has Sentry | **Do not re-initialize.** Extend existing config; see agent feature guide `https://docs.sentry.io/ai/agent-setup/instrument.md` |

Install the CLI if needed: `curl https://cli.sentry.dev/install -fsS | bash` (macOS/Linux) or `irm https://cli.sentry.dev/install.ps1 | iex` (Windows); `npx sentry@latest` works without install.

CLI commands for setup and verification:

```bash
sentry auth status
sentry project list
sentry project create <org>/<name>:javascript-nextjs     # ask before creating
sentry dsn list
sentry issue list --query "is:unresolved" --period 1h
sentry issue view <SHORT-ID>
sentry trace list
sentry span list
sentry log list
```

Sentry MCP (`https://mcp.sentry.dev`) exposes equivalent tools: `find_organizations`, `find_projects`, `find_dsns`, `create_project`, `search_issues`. Ask before any create/update tool call.

## Next.js (App Router, Next.js ≥ 14, Node ≥ 20.19)

Package: `npm install @sentry/nextjs`. Manual setup file set (source: `https://docs.sentry.io/platforms/javascript/guides/nextjs/manual-setup.md`).

### 1. `next.config.ts`

```ts
import type { NextConfig } from "next";
import { withSentryConfig } from "@sentry/nextjs/config";

const nextConfig: NextConfig = {
  // your existing config
};

export default withSentryConfig(nextConfig, {
  org: process.env.SENTRY_ORG,
  project: process.env.SENTRY_PROJECT,          // server project (e.g. myapp-web)
  authToken: process.env.SENTRY_AUTH_TOKEN,     // CI secret only; never NEXT_PUBLIC_
  silent: !process.env.CI,
  widenClientFileUpload: true,                  // upload larger set of client bundles for better frames
  // tunnelRoute: "/monitoring",                // optional ad-blocker workaround (see Tunneling)
  // sourcemaps: { deleteAfterUpload: true },   // default behavior: client maps are removed from build output
});
```

### 2. `instrumentation-client.ts` (browser runtime, project root)

```ts
import * as Sentry from "@sentry/nextjs";

Sentry.init({
  dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
  environment: process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT ?? process.env.NODE_ENV,
  release: process.env.NEXT_PUBLIC_SENTRY_RELEASE,     // or let Sentry auto-detect from VERCEL_GIT_COMMIT_SHA
  tracesSampleRate: process.env.NODE_ENV === "development" ? 1.0 : 0.1,
  replaysSessionSampleRate: 0,                         // enable deliberately: e.g. 0.01–0.1
  replaysOnErrorSampleRate: 0.1,                       // 0 disables replay entirely
  integrations: [Sentry.replayIntegration(), Sentry.feedbackIntegration({ colorScheme: "system" })],
  dataCollection: {
    userInfo: true,
    cookies: false,
    httpHeaders: { request: true, response: true },
    httpBodies: [],
    urlQueryParams: true,
    graphQL: { document: false, variables: false },
    genAI: { inputs: false, outputs: false },
    stackFrameVariables: false,
  },
  beforeSend(event) {
    // See privacy-scrubbing.md for the shared scrubber
    return event;
  },
});

export const onRouterTransitionStart = Sentry.captureRouterTransitionStart;
```

### 3. `sentry.server.config.ts`

```ts
import * as Sentry from "@sentry/nextjs";

Sentry.init({
  dsn: process.env.SENTRY_DSN,                 // or NEXT_PUBLIC_SENTRY_DSN
  environment: process.env.SENTRY_ENVIRONMENT ?? process.env.NODE_ENV,
  release: process.env.SENTRY_RELEASE,
  tracesSampleRate: process.env.NODE_ENV === "development" ? 1.0 : 0.1,
  dataCollection: {
    userInfo: true,
    cookies: false,
    httpHeaders: { request: true, response: true },
    httpBodies: [],
    urlQueryParams: true,
    graphQL: { document: false, variables: false },
    genAI: { inputs: false, outputs: false },
    databaseQueryData: false,
    stackFrameVariables: false,
  },
});
```

### 4. `sentry.edge.config.ts`

```ts
import * as Sentry from "@sentry/nextjs";

Sentry.init({
  dsn: process.env.SENTRY_DSN,
  environment: process.env.SENTRY_ENVIRONMENT ?? process.env.NODE_ENV,
  release: process.env.SENTRY_RELEASE,
  tracesSampleRate: process.env.NODE_ENV === "development" ? 1.0 : 0.1,
  dataCollection: { userInfo: false, cookies: false, httpBodies: [], genAI: { inputs: false, outputs: false }, stackFrameVariables: false },
});
```

### 5. `instrumentation.ts` (register the right config per runtime + request errors)

```ts
import * as Sentry from "@sentry/nextjs";

export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    await import("./sentry.server.config");
  }
  if (process.env.NEXT_RUNTIME === "edge") {
    await import("./sentry.edge.config");
  }
}

export const onRequestError = Sentry.captureRequestError;
```

### 6. `app/global-error.tsx` (React render errors are swallowed by error boundaries unless captured)

```tsx
"use client";

import * as Sentry from "@sentry/nextjs";
import { useEffect } from "react";

export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    Sentry.captureException(error);
  }, [error]);

  return (
    <html>
      <body>
        <h2>Something went wrong.</h2>
        <button onClick={() => reset()}>Try again</button>
      </body>
    </html>
  );
}
```

Add `Sentry.captureException(error)` in nested `app/**/error.tsx` boundaries too — `global-error.tsx` only catches errors not caught below it.

### 7. Server Actions

Wrap mutating Server Actions so failures carry action name, headers, and optionally form data (only if non-sensitive):

```ts
"use server";
import * as Sentry from "@sentry/nextjs";
import { headers } from "next/headers";

export async function updateProfile(formData: FormData) {
  return Sentry.withServerActionInstrumentation(
    "updateProfile",
    { headers: await headers(), formData, recordResponse: true },
    async () => {
      // action body; throw on failure
    },
  );
}
```

Pass `formData` only when the form has no sensitive fields; otherwise omit it.

### Source maps (Next.js)

- `withSentryConfig` reads `SENTRY_AUTH_TOKEN`, `SENTRY_ORG`, `SENTRY_PROJECT` during `next build` and uploads maps, then removes client maps from build output (default).
- **Turbopack builds** upload source maps after build; requires `@sentry/nextjs@10.13.0+` with `next@15.4.1+`. Verify after upgrading.
- `sourcemaps.deleteAfterUpload` defaults to true; you can also use `sourcemaps: { disable: true }` for builds without a token (then expect minified frames).
- **Never** expose `.map` files publicly in `public/`; never put `SENTRY_AUTH_TOKEN` in Vercel "public" env or `.env` in git.
- Vercel: rely on Sentry's Vercel integration to set `SENTRY_AUTH_TOKEN`/org/project, or set them as build env vars.

### Tunneling (ad-blocker workaround)

- Client init: `tunnel: true` (or `tunnel: "/monitoring"`).
- Server/edge init: `integrations: [Sentry.serveTunnelIntegration()]`.
- Trade-off: all client events route through your server — extra bandwidth/load. Use only if ad-blockers measurably drop events.

## React / Vite / SPA

```ts
// src/main.tsx — initialize BEFORE rendering
import * as Sentry from "@sentry/react";

Sentry.init({
  dsn: import.meta.env.VITE_SENTRY_DSN,
  environment: import.meta.env.VITE_SENTRY_ENVIRONMENT ?? import.meta.env.MODE,
  release: import.meta.env.VITE_SENTRY_RELEASE,
  integrations: [Sentry.browserTracingIntegration(), Sentry.replayIntegration()],
  tracesSampleRate: import.meta.env.DEV ? 1.0 : 0.1,
  replaysSessionSampleRate: 0,
  replaysOnErrorSampleRate: 0.1,
  dataCollection: { cookies: false, httpBodies: [], graphQL: { document: false, variables: false }, genAI: { inputs: false, outputs: false }, stackFrameVariables: false },
});
```

- Source maps: `@sentry/vite-plugin` (`sentryVitePlugin({ org, project, authToken: process.env.SENTRY_AUTH_TOKEN, sourcemaps: { deleteAfterUpload: true } })`). Build with `SENTRY_AUTH_TOKEN` in CI only.
- Wrap the app root with `<Sentry.ErrorBoundary fallback={...} showDialog>`; React 19 still requires an error boundary for render errors.

## Node server (Express / Fastify / NestJS)

```bash
npm install @sentry/node
```

```ts
// instrument.mjs — loaded BEFORE the app
import * as Sentry from "@sentry/node";

Sentry.init({
  dsn: process.env.SENTRY_DSN,
  environment: process.env.SENTRY_ENVIRONMENT ?? process.env.NODE_ENV,
  release: process.env.SENTRY_RELEASE,
  tracesSampleRate: process.env.NODE_ENV === "production" ? 0.1 : 1.0,
  dataCollection: {
    userInfo: true,
    cookies: false,
    httpHeaders: { request: true, response: true },
    httpBodies: [],
    urlQueryParams: true,
    graphQL: { document: false, variables: false },
    genAI: { inputs: false, outputs: false },
    databaseQueryData: false,
    stackFrameVariables: false,
  },
});
```

```json
// package.json
{ "scripts": { "start": "node --import ./instrument.mjs ./src/server.mjs" } }
```

- Load it with `node --import ./instrument.mjs` (ESM) or `node --require ./instrument.cjs` (CJS) **before** the app module — importing Sentry after Express is loaded instruments nothing.
- Express: errors thrown in async handlers on Express 4 are not auto-propagated; forward them to the error middleware and let Sentry's Express integration capture them (or call `Sentry.captureException(err)` in the error handler and return a generic 500).
- Fastify: `Sentry.setupFastifyErrorHandler(app)` is registered by the SDK when the `@sentry/node` Fastify integration is enabled; errors in async routes propagate correctly.
- NestJS: `NestFactory.create(AppModule, { bufferLogs: true })` then `app.use(Sentry.Handlers.requestHandler())` / `app.useGlobalFilters(new SentryGlobalFilter(...))` per current `@sentry/nestjs` docs — or just `import "@sentry/nestjs/setup"` style instructions for the installed version. Verify a thrown controller error produces an event.
- Stack-frame local variables (`stackFrameVariables`) capture function arguments/locals — disable or denylist keys because locals often hold request bodies or tokens.
- Serverless: init at module top level (`instrumentation.ts` on Vercel), keep client module-scoped so invocations reuse it; call `await Sentry.flush(2000)` before returning from functions that may freeze.

## React Native / Expo

```bash
npx expo install @sentry/react-native
npx sentry-wizard -i reactNative -p ios android      # config plugin + native wiring; review changes
```

```tsx
// app/_layout.tsx (Expo Router root)
import * as Sentry from "@sentry/react-native";

Sentry.init({
  dsn: process.env.EXPO_PUBLIC_SENTRY_DSN,
  environment: __DEV__ ? "development" : "production",
  release: process.env.EXPO_PUBLIC_SENTRY_RELEASE,
  tracesSampleRate: __DEV__ ? 1.0 : 0.1,
  profilesSampleRate: __DEV__ ? 1.0 : 0.1,
  enableLogs: true,
  replaysSessionSampleRate: 0,          // mobile replay is opt-in and privacy-sensitive
  replaysOnErrorSampleRate: 0.1,
  integrations: [Sentry.mobileReplayIntegration(), Sentry.feedbackIntegration()],
  dataCollection: { userInfo: true, cookies: false, httpBodies: [], genAI: { inputs: false, outputs: false }, stackFrameVariables: false },
  beforeSend(event) { return event; },
});

export default Sentry.wrap(RootLayout);
```

- Upload source maps and debug symbols during EAS builds: set `SENTRY_AUTH_TOKEN`, `SENTRY_ORG`, `SENTRY_PROJECT` as EAS environment variables/secrets and add the Sentry Expo plugin (`"plugins": [["@sentry/react-native/expo", { url, project, organization }]]` in `app.json`).
- Native crashes (Java/Kotlin, Swift/ObjC) only report from a **release build** (EAS Build / Xcode Release / Gradle release). Expo Go and debug builds only show JS errors.
- `sendDefaultPii: true` appears in older docs snippets — decide deliberately; default to `false`/explicit `dataCollection`.
- Session Replay on mobile requires the integration and a rebuild; masking for text/inputs must be verified on a real device build.

## Python (Django / Flask / FastAPI)

Install `pip install "sentry-sdk"` (FastAPI guide tested with ≥ 2.70.0; `data_collection` requires v3+). Framework extras: `sentry-sdk[django]`, `sentry-sdk[flask]`, `sentry-sdk[fastapi]`.

Shared scrubber (`sentry_init.py` or settings module):

```python
import os
import sentry_sdk

SENSITIVE_KEYS = {"password", "token", "secret", "authorization", "cookie", "api_key", "apikey", "session"}

def _scrub(obj, depth=0):
    if depth > 6:
        return "[Truncated]"
    if isinstance(obj, dict):
        return {k: ("[Filtered]" if any(s in str(k).lower() for s in SENSITIVE_KEYS) else _scrub(v, depth + 1)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, depth + 1) for v in obj[:50]]
    if isinstance(obj, str) and len(obj) > 2000:
        return obj[:2000] + "…[Truncated]"
    return obj

def scrub_event(event, hint):
    event.pop("user", None) if not ALLOW_USER_CONTEXT else None
    return _scrub(event)

ALLOW_USER_CONTEXT = os.environ.get("SENTRY_USER_CONTEXT", "false") == "true"
```

```python
sentry_sdk.init(
    dsn=os.environ.get("SENTRY_DSN"),
    environment=os.environ.get("SENTRY_ENVIRONMENT", "development"),
    release=os.environ.get("SENTRY_RELEASE"),
    traces_sample_rate=1.0 if os.environ.get("SENTRY_ENVIRONMENT") == "development" else 0.1,
    send_default_pii=False,          # pre-3.0 option; harmless on 3.x and explicit
    data_collection={
        "user_info": False,
        "cookies": {"mode": "off"},
        "http_headers": {"request": {"mode": "off"}},
        "http_bodies": [],
        "url_query_params": {"mode": "off"},
        "graphql": {"document": False, "variables": False},
        "gen_ai": {"inputs": False, "outputs": False},
        "mcp": {"inputs": False, "outputs": False},
        "database_query_data": False,
        "queues": False,
        "stack_frame_variables": False,
    },
    before_send=scrub_event,
)
```

- **Django** (`settings.py`, production only): `import sentry_sdk; from .sentry_init import init_sentry; init_sentry()`. Django integration auto-enables; `DjangoIntegration()` optional. Do not init in tests. Verify templates and ORM errors show the view/function.
- **Flask** (`app factory`): call `init_sentry()` right after `app = Flask(__name__)`; init before first request. `FlaskIntegration()` is auto-enabled.
- **FastAPI**:

```python
from fastapi import FastAPI
from sentry_init import init_sentry   # calls sentry_sdk.init(...) at import time, before app creation

init_sentry()
app = FastAPI()
```

  `FastAPI`/`Starlette` integration auto-enables. Verify a raised exception in a route handler reaches Sentry with request info scrubbed.

- `profiling`: `profile_session_sample_rate=0.1` plus `profile_lifecycle="trace"` (current fastapi guide) — enable only if plan supports it.
- Logs/metrics: use `sentry_sdk.logger` / `sentry_sdk.metrics` for structured logs correlation; don't enable unless the user asked.
- Older SDKs (< 3.0) use `send_default_pii`, `include_local_variables=False`, `include_source_context=False`, `max_request_body_size="never"`, and `event_scrubber`; upgrade rather than mix options.

## Other runtimes (brief)

- **Go (`sentry-go`):** `sentry.Init(sentry.ClientOptions{Dsn: os.Getenv("SENTRY_DSN"), Environment: env, Release: release, TracesSampleRate: 0.1, SendDefaultPII: false, BeforeSend: scrub, BeforeBreadcrumb: scrubBreadcrumb})` in `main`, `defer sentry.Flush(2 * time.Second)`; wrap HTTP handlers with `sentryhttp.New(...)`; `sentry.CaptureException(err)` in workers.
- **Ruby / Rails (`sentry-ruby`, `sentry-rails`):** initializer `Sentry.init { |config| config.dsn = ENV["SENTRY_DSN"]; config.environment = ...; config.release = ...; config.send_default_pii = false; config.traces_sample_rate = 0.1; config.before_send = ->(event, hint) { scrub(event) } }`. Set `config.enabled = false` in test. Sidekiq: `sentry-sidekiq`.
- **PHP / Laravel (`sentry/sentry-laravel`):** publish `config/sentry.php`, set `SENTRY_LARAVEL_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_RELEASE`; set `'send_default_pii' => false`, `'traces_sample_rate' => 0.1`, `'before_send' => fn ($event) => scrub($event)`; verify a 500 and a queued job failure.
- **Serverless / edge:** Cloudflare Workers (`@sentry/cloudflare` with `withSentry` per request), AWS Lambda (`@sentry/aws-serverless`), Vercel Functions (`@sentry/node`/`@sentry/nextjs`): init per cold start, keep DSN in env, flush before freeze, and enable only `dataCollection` keys you need. Edge runtimes lack full Node APIs; stack frames are often limited — verify with a real throw.
- **Cron jobs:** wrap scheduled handlers with `Sentry.withMonitor("job-name", { schedule: { type: "crontab", value: "0 * * * *" } }, async () => { ... })` so missed/failed runs alert; only if crons product is appropriate for the user.

## Release and environment values

- **Vercel:** `VERCEL_GIT_COMMIT_SHA`, `VERCEL_ENV` (`production`/`preview`/`development`); set `NEXT_PUBLIC_SENTRY_RELEASE`/`SENTRY_RELEASE` at build time if auto-detection is unavailable.
- **Docker/CI:** pass `--build-arg GIT_SHA=$(git rev-parse --short HEAD)` and set `SENTRY_RELEASE` in runtime env; include environment in the deploy config.
- **Expo/EAS:** `EXPO_PUBLIC_SENTRY_RELEASE` or `SENTRY_RELEASE` from the build profile; `appVersion` + `buildNumber`/`versionCode` in release.
- Keep `environment` to a small fixed set (`production`, `staging`, `preview`, `development`) — don't create per-PR environments that fragment alert rules.
