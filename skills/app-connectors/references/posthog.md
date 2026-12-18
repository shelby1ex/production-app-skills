# PostHog Connector

PostHog is the product analytics and experimentation connector: events, funnels, session replay, feature flags, experiments, surveys, and error tracking. Current docs are `.md` pages under `https://posthog.com/docs/...` (index at `https://posthog.com/llms.txt`).

The PostHog **project token** (`phc_...`) is a public write-only ingestion key designed for the browser/mobile SDK; it is the one exception to "no vendor keys in client code." Personal/secret API keys (`phx_...`) used for local flag evaluation and server reads are **server-only**.

## Regions and hosts

| Region | Ingestion host (`api_host`) | App host (links, dashboards) |
|---|---|---|
| US | `https://us.i.posthog.com` | `https://us.posthog.com` |
| EU | `https://eu.i.posthog.com` | `https://eu.posthog.com` |

Pick the region that matches your data residency obligations and store it in env; never mix hosts between SDKs.

```bash
# .env.local (browser-visible values are fine — the token is ingest-only)
NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN=phc_...
NEXT_PUBLIC_POSTHOG_HOST=https://us.i.posthog.com   # or https://eu.i.posthog.com
# Server-only (local flag evaluation / admin API; never NEXT_PUBLIC_)
POSTHOG_SECRET_KEY=phx_...
```

## Setup

### Preferred: use the `hog` CLI wizard

PostHog's current docs route agents and developers through `hog`:

```bash
curl -fsSL https://posthog.com/install.sh | sh   # installs the PostHog CLI (hog)
hog setup                                        # run in the project folder; follow the steps
```

`hog` detects the framework, installs the right SDK, writes the env vars, and can wire the reverse proxy. Review the generated diff. Manual setup for the common stacks follows.

### Next.js (App Router, Next 15.3+)

```bash
npm install posthog-js @posthog/react posthog-node@~6.0
```

`instrumentation-client.ts` (project root) initializes the browser SDK before the app renders:

```ts
import posthog from "posthog-js";

posthog.init(process.env.NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN!, {
  api_host: process.env.NEXT_PUBLIC_POSTHOG_HOST,
  defaults: "2026-08-30",     // keep current: bundles new defaults incl. pageview + exceptions behavior
  capture_exceptions: true,   // autocapture unhandled client errors (see Error tracking)
});
```

React context is provided by `@posthog/react`. Wrap the app in `app/providers.tsx`:

```tsx
"use client";

import posthog from "posthog-js";
import { PostHogProvider } from "@posthog/react";

export function Providers({ children }: { children: React.ReactNode }) {
  return <PostHogProvider client={posthog}>{children}</PostHogProvider>;
}
```

Then render `<Providers>` in `app/layout.tsx`. Inside components, use `usePostHog()` instead of importing `posthog` directly so the hook is testable and respects the provider.

> With `instrumentation-client`, values passed to `posthog.init` are fixed for the whole session. If you only need flags after render, evaluate them on the server or in an earlier page/state and pass values in.

Pages Router: call `posthog.init(...)` once at module scope in `pages/_app.tsx` (or inside an effect) and wrap with `<PostHogProvider client={posthog}>`.

### Vite / plain React

```tsx
// src/main.tsx
import posthog from "posthog-js";
import { PostHogProvider } from "@posthog/react";

posthog.init(import.meta.env.VITE_POSTHOG_PROJECT_TOKEN, {
  api_host: import.meta.env.VITE_POSTHOG_HOST,
  defaults: "2026-08-30",
});
// wrap <App /> in <PostHogProvider client={posthog}>
```

Events captured before `posthog.init()` runs are dropped — keep init at the entry point.

### React Native

```bash
npx expo install posthog-react-native   # Expo-managed
```

```tsx
import { PostHogProvider } from "posthog-react-native";

export default function RootLayout() {
  return (
    <PostHogProvider
      projectToken={process.env.EXPO_PUBLIC_POSTHOG_PROJECT_TOKEN!}
      options={{ host: "https://us.i.posthog.com", disabled: __DEV__ }}
    >
      <App />
    </PostHogProvider>
  );
}
```

- Offline behaviour is built in: with default `persistence: "file"`, events queue in device storage and flush when online. Set `maxQueueSize` to bound storage; oldest events are evicted first.
- `disabled: __DEV__` turns tracking off in development; `usePostHog()` calls become safe no-ops.
- Identify and reset are called on the hook: `posthog.identify(user.id)` / `posthog.reset()`. Opt-out methods are `optOut()` / `optIn()` on React Native (web uses `opt_out_capturing()` / `opt_in_capturing()`).

### Node server / workers

`posthog-node` v6 requires Node 22.22+. Use one shared client at module level for long-lived servers (events batch in the background), or a per-request client with `flushAt: 1, flushInterval: 0` in serverless/edge functions and shut it down before the runtime freezes.

```ts
// lib/connectors/posthog-server.ts — server only
import { PostHog } from "posthog-node";

export const posthog = new PostHog(process.env.NEXT_PUBLIC_POSTHOG_PROJECT_TOKEN!, {
  host: process.env.NEXT_PUBLIC_POSTHOG_HOST,
  // secretKey: process.env.POSTHOG_SECRET_KEY,   // enables local flag evaluation
});
```

- **Do not `await`** `capture`, `captureException`, `identify`, `groupIdentify`, `setPersonProperties`, etc. — they only enqueue. `await` `shutdown()`, `flush()`, `getFeatureFlag*`, `getAllFlags*`, `evaluateFlags`.
- **Short-lived / serverless handlers:** use `captureImmediate` / `captureExceptionImmediate` when you must wait for the upload, or keep the queued call and call `await posthog.shutdown()` before exit. In Next.js 15.1+ wrap shutdown in `after(() => posthog.shutdown())` so it runs after the response is sent.
- Next.js per-request pattern: `flushAt: 1, flushInterval: 0` sends each event immediately; a long-running Node server (own container) should keep default batching and only shut down on process exit.

### Reverse proxy and CSP

- Tracking blockers frequently drop `*.i.posthog.com`. Configure a first-party reverse proxy (Next.js rewrites/proxy file, Vercel rewrites, Cloudflare, nginx) and point `api_host`/`ui_host` at it. For Next.js rewrites/proxy add `skipTrailingSlashRedirect: true` to `next.config` because PostHog API paths end with `/`. Docs: `https://posthog.com/docs/advanced/proxy`.
- If you use a strict CSP without a proxy, allow PostHog's script/connect/worker hosts; with a proxy, allow `'self'` (and blob/data workers if session replay is enabled):

```
script-src 'self' https://*.posthog.com;
connect-src 'self' https://*.posthog.com;
worker-src 'self' blob: data:;
```

## Identity lifecycle

1. **Anonymous → identified on login/signup:** call `posthog.identify(stableUserId)` immediately after auth succeeds (and on session restore). The distinct ID must be your stable database ID, never the email and never a shared literal like `"anonymous"` or `"user"` (that pools users together and corrupts funnels, flags, and replays). Put email/name as person properties only if needed and allowed by policy.
2. **Server events link to the user:** Node SDK `capture({ distinctId: userId, event, properties })` with the same stable ID. For B2B, call `groupIdentify` / `groupIdentify({ groupType: "company", groupKey: tenantId })` and `posthog.group("company", tenantId)` on the client so seats roll up correctly.
3. **Logout:** call `posthog.reset()` on the web/React client. Without it, the next person on the device inherits the prior identity and replay. Then clear server-side session state.
4. **Signup from anonymous session:** `posthog.alias` is handled by `identify` if the anonymous ID was captured; verify the funnel links as expected.
5. **No user ID yet:** skip `identify` and keep the anonymous distinct ID the SDK generated. Never invent `"default"`.

> If your product requires consent before analytics, gate `posthog.init`/`identify` behind consent or use `opt_out_capturing()` + explicit opt-in. Don't identify before consent.

## Event taxonomy

Treat analytics as a contract, not ad-hoc `posthog.capture()` calls:

- **Naming:** `object_verb` in `snake_case` — `project_created`, `checkout_completed`, `invite_sent`. Keep a small, documented catalog (`docs/analytics-events.md` or code constants) so product/engineering agree on names and properties.
- **Properties:** stable typed fields (`plan`, `source`, `item_count`, `duration_ms`), low cardinality where filtered; never free-text user input, emails, tokens, full URLs with query strings, or payment data. Send IDs and enums, not content.
- **Server-authoritative revenue/lifecycle events:** capture them in the backend (where the transaction happened) and use `$insert_id`/idempotency so retries don't double count.
- **Pageviews:** `defaults: "2026-08-30"` configures current default pageview capture; for SPAs confirm route transitions are captured or call `posthog.capture("$pageview")` on route change per docs.
- **Autocapture:** web autocapture records clicks, form/input interactions, and element text. It is useful and privacy-sensitive; exclude sensitive elements with the `ph-no-capture` class (and the mobile masking APIs) and narrow it via config where needed.
- **PII & data minimization:** do not send passwords, auth tokens, payment details, health data, or private message bodies. Use opaque IDs and let analytics join by ID.

## Privacy and data collection controls

PostHog's current data-collection defaults are broad; configure them deliberately.

- **Opt-out / consent:** `posthog.opt_out_capturing()` stops capture; `opt_in_capturing()` resumes. For cookie-banner flows use `cookieless_mode: "on_reject"` (or `"always"` when analytics must run without cookies) and keep `capture_pageview` semantics consistent with your privacy notice. Persist consent app-side too so the next load respects it.
- **`before_send` hook (JS Web SDK):** last chance to drop or redact an event before it leaves the browser. Return `null` to discard, or a modified event. Use it to strip URLs with sensitive query params, scrub emails from `$current_url`/properties, and drop internal/test events.
- **Server-side scrub** is still required for `posthog-node` payloads; the JS Web `before_send` hook does not protect server calls.
- **IP capture:** controlled at project/org level (EU orgs have IP capture disabled by default). Decide whether you need geo-IP; if not, keep it off and avoid passing IPs in properties.
- **Session replay:** inputs are masked by default, but text is not. For regulated or consumer apps configure masking explicitly at init:

```ts
session_recording: {
  maskAllInputs: true,
  maskTextSelector: "*",               // maximum privacy; or a targeted selector like ".email, #sensitive"
  // maskAllText: true,                 // if your SDK version exposes it; same effect as "*"
  // maskInputOptions: { password: true }  // minimal: still masks passwords only
}
```

  Add `ph-no-capture` (class or attribute per docs) to elements that must never be recorded — payment forms, private messages, tokens — and verify in the replay player. Network captures can record request/response bodies: use network recording redaction or disable it for sensitive endpoints.

- **React Native / mobile:** sensitive views must be masked (e.g. `postHogMask()` wrapper / `ph-no-capture`), and screenshots are only captured if you enabled them. Confirm replay masking on a real device build.
- **Logs and vendor support:** don't paste event payloads or replay URLs with PII into tickets/chat.

## Feature flags

### Client (React)

```tsx
import { useFeatureFlagEnabled, useFeatureFlagVariantKey, useFeatureFlagPayload } from "@posthog/react";

function Checkout() {
  // Pass a default so the UI is deterministic while flags load or PostHog is unreachable.
  const newCheckout = useFeatureFlagEnabled("checkout-redesign", false);
  const variant = useFeatureFlagVariantKey("pricing-test");          // string | undefined while loading
  if (newCheckout === undefined) return <LegacyCheckout />;          // explicit loading state is fine too

  return newCheckout ? <NewCheckout /> : <LegacyCheckout />;
}
```

- `useFeatureFlagEnabled` / `useFeatureFlagVariantKey` send `$feature_flag_called` and return `undefined` while loading unless you pass a default. `useFeatureFlagPayload` does not send the event; pair it with the enabled/variant hook.
- `useActiveFeatureFlags()` lists active flags without sending exposure events.
- Outside components use `posthog.getFeatureFlagResult("flag")` (`{ enabled, variant, payload }`) — `posthog.getFeatureFlag()` may be `undefined` before flags load on first visit. Gate experiments on explicit values, not truthiness of `undefined`.

### Server (Node) with defaults and local evaluation

```ts
const flag = await posthog.getFeatureFlag("new-pricing", userId, {
  // personProperties / groups / groupProperties if the flag depends on them
});
// false is a conclusive "off"; undefined means no evaluation was available.
const enabled = typeof flag === "boolean" ? flag : false;   // safe default

// Or evaluate several flags from one snapshot:
const flags = await posthog.getAllFlags(userId, { personProperties: { plan } });
const enabledFromSnapshot = flags["new-pricing"] === true;
```

- Local evaluation avoids a remote HTTP round trip per flag: construct the client with `secretKey` (posthog-node 5.40+; older versions used the deprecated alias `personalApiKey`). Definitions are polled (default every 30 s; SDK sends ETag so unchanged polls are cheap 304s). **Never expose `secretKey` to the frontend.**
- Use `onlyEvaluateLocally: true` when you never want fallback remote calls (returns `undefined` if definitions aren't loaded/eligible).
- **Cold-start fallback:** during the first polling window local evaluation returns `undefined`; always apply a per-flag default (`false`, last-known config from your DB, or a conservative design). In stateless/edge/serverless functions a per-invocation client loses the definition cache — use a shared module-level client where the runtime allows or accept remote evaluation.
- Use `waitForLocalEvaluationReady()` when a server render needs definitions before evaluating; budget for its timeout.
- Flags must not be your only access control. Authorization checks stay in your DB/API; use flags for rollout and UI, not for granting data access.

## Error tracking

- **Client:** enable `capture_exceptions: true` in `posthog.init` for unhandled errors and unhandled promise rejections. Error boundaries swallow errors — add manual capture in every `app/error.tsx` and `app/global-error.tsx`:

```tsx
"use client";
import posthog from "posthog-js";
import { useEffect } from "react";

export default function Error({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    posthog.captureException(error);
  }, [error]);
  return <button onClick={reset}>Try again</button>;
}
```

- **Server (Node):** `posthog.captureException(error, { distinctId: userId, properties: { route, statusCode } })` inside caught error paths; `captureExceptionImmediate` in short-lived handlers when you need the upload before exit. Avoid putting request bodies, headers, or tokens in properties.
- **Source maps:** upload them in CI so stack traces show original files — use the `hog` CLI wiring generated by `hog setup` (or follow `https://posthog.com/docs/error-tracking` for the current upload step) with tokens stored as CI secrets. Verify a staged error shows a readable stack frame.
- Don't double-ship Sentry and PostHog error tracking for the same runtime without a reason; pick one primary error tracker and keep analytics flags/events consistent across it.

## Production wrapper rules

- Wrap server flag reads and server events in a module (`lib/connectors/posthog-server.ts`): catch SDK failures, apply defaults, and never let analytics latency block the response (don't await queued captures in the request path). Use `callConnector`-style timeout only where you await a read; queued writes should fail open.
- Rate/volume control: sending every scroll/hover event burns quota and bloats bills; use a taxonomy, debounce high-frequency events, and sample trace/performance events.
- Reverse-proxy availability, CSP, and ad-blockers mean some events never arrive — do not use PostHog as a source of truth for billing, authorization, or transactions.
- Kill switch: gate `posthog.init` on a feature/env flag (or `disabled: true`) so tracking can be turned off quickly without a deploy if a privacy issue appears.

## Verification

- [ ] Events appear in PostHog **Live events** from client and server with the expected names/properties; no email/token/password values in any payload.
- [ ] `posthog.identify(userId)` runs on login; `posthog.reset()` runs on logout; a second login in the same browser is a different person with no leftover replay.
- [ ] A feature flag toggles in the dashboard and the UI updates; with PostHog blocked/unreachable in DevTools the app falls back to the safe default (not blank/broken).
- [ ] Server flag evaluation with `secretKey` works; `POSTHOG_SECRET_KEY` never appears in build output/client bundle. `getFeatureFlag` returning `undefined` is handled.
- [ ] Session replay: a test visit shows masked inputs and masked text per policy; `ph-no-capture` element content is absent.
- [ ] Error tracking: a deliberate staging exception appears with a readable stack trace (source maps uploaded) and no PII.
- [ ] `shutdown()`/`after()` flushes events in a serverless environment (check Live events after the response).
- [ ] Reverse proxy/CSP verified from the browser network tab (no blocked requests).

## Anti-patterns

- Calling `posthog.init` inside a render loop or after login only (drops anonymous events and breaks pageviews).
- `identify` with email or `"anonymous"`; no `reset()` on logout; different user IDs on client vs server for the same user.
- Putting `POSTHOG_SECRET_KEY` (personal API key) in `NEXT_PUBLIC_*`, mobile env, or client code.
- Feature flags with no default → feature flickers or disappears when PostHog is slow/blocked.
- Using flags as authorization (client-side flag = paywall bypass).
- Relying on autocapture and session replay defaults without masking review.
- Sending user input, message bodies, URLs with tokens, or payment data in event properties.
- Awaiting queued `capture()` on every request; losing events in serverless because `shutdown()` is never called; blocking responses on analytics.
- Using PostHog as your source of truth for revenue, entitlements, or audit logs.
- Forgetting CSP/reverse proxy, then wondering why ad-blocked users are invisible in analytics.
