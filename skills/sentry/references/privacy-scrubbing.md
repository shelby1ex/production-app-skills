# Sentry Privacy: Data Collection and Scrubbing

Current Sentry SDKs collect rich context by default and only scrub a built-in denylist of obvious secret keys (`auth`, `token`, `password`, `api_key`, `secret`, `cookie`, …). Treat defaults as a starting point that requires explicit opt-outs. Sources: `https://docs.sentry.io/platforms/javascript/data-management/data-collected.md`, `https://docs.sentry.io/platforms/python/data-management/data-collected.md`, `https://docs.sentry.io/security-legal-pii/scrubbing/server-side-scrubbing.md`.

## What "built-in scrubbing" does and does not do

Server-side scrubbing (enabled by default, keep it on):

- Replaces values matching credit-card-like patterns and values whose keys contain `password`, `secret`, `passwd`, `api_key`, `apikey`, `auth`, `credentials`, `mysql_pwd`, `privatekey`, `private_key`, `token`, `bearer`.
- When an object has a sensitive key, the object may become `null` unless the key is explicitly added to Safe Fields.
- Sentry derives geo data from IP before storage. To remove geo: add an Advanced Data Scrubbing rule such as `[Remove] [Anything] from [$user.geo.**]`. The "Prevent Storing of IP Addresses" org setting stops IP storage but geo derived from IP may still be stored.
- Org-level Security & Privacy settings override project-level settings — check the organization, not just the project.
- Tag values persist on issues even after an issue is deleted. Never put PII in tags.

What it does **not** do: remove names, emails, postal addresses, free-text message bodies, internal IDs, health data, or business secrets that aren't keyed by a recognizable name. That requires SDK-level collection controls + `beforeSend*` hooks + project-level sensitive fields.

## JavaScript SDK: `dataCollection`

Available since `10.57.0`. In v10 the table defaults apply only when `dataCollection` is set (otherwise deprecated `sendDefaultPii` controls it); starting with **v11 the defaults always apply**. `sendDefaultPii` is deprecated in v11+.

| Key | Default | Notes |
|---|---|---|
| `userInfo` | `true` | Populates `user.*` (`id`, `email`, `username`, `ip_address`) from instrumentation (e.g. IP from request). `Sentry.setUser()` data is always sent. |
| `cookies` | `true` | Cookie names kept; sensitive values replaced with `[Filtered]`. |
| `httpHeaders` | both `true` | Pass one behavior for both or `{ request, response }`. Header names always included. |
| `httpBodies` | all 4 types | `"incomingRequest"`, `"outgoingRequest"`, `"incomingResponse"`, `"outgoingResponse"`. `[]` disables. |
| `urlQueryParams` | `true` | Names kept; sensitive parameter values filtered. |
| `graphQL` | `{ document: true, variables: true }` | Disable unless you need GraphQL payloads. |
| `genAI` | `{ inputs: true, outputs: true }` | Prompt/completion content. Usually the highest-risk category — disable unless required. |
| `mcp` | `{ inputs: true, outputs: true }` | MCP tool arguments/results (newer SDKs, 11.9+). |
| `databaseQueryData` | `true` | Query data; parameter values not sent, but disable if query text is sensitive. |
| `queues` | `true` | Queue message bodies. |
| `stackFrameVariables` | `true` | Local variable values in stack frames. |

Collection behavior syntax (`CollectBehavior`):

- `false` — collect nothing in this category.
- `{ allow: ["content-type", "user-agent"] }` — only listed keys send real values.
- `{ deny: ["x-internal-id"] }` — everything except listed keys (in addition to built-in denylist).

Example hardened client/server init:

```ts
Sentry.init({
  dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
  dataCollection: {
    userInfo: false,                                   // no automatic IP/user identity
    cookies: false,
    httpHeaders: { request: { allow: ["content-type", "user-agent"] }, response: true },
    httpBodies: [],
    urlQueryParams: { deny: ["email", "code", "state"] },
    graphQL: { document: false, variables: false },
    genAI: { inputs: false, outputs: false },
    mcp: { inputs: false, outputs: false },
    databaseQueryData: false,
    queues: false,
    stackFrameVariables: false,
  },
});
```

If you need user correlation, call `Sentry.setUser({ id: user.id })` explicitly with an opaque internal ID (never email unless policy allows). Remember `setUser()` data is always sent regardless of `userInfo`.

### JS hooks

| Hook | Applies to | Returns |
|---|---|---|
| `beforeSend(event, hint)` | Error and message events | Modified event or `null` to drop |
| `beforeBreadcrumb(breadcrumb, hint)` | Breadcrumbs (navigation, fetch/XHR, console, UI clicks) | Modified breadcrumb or `null` |
| `beforeSendSpan(span)` | Spans | Modified span (drop with `ignoreSpans` / return null per SDK) |
| `beforeSendLog(log)` | Logs | Modified log or `null` |
| `beforeSendMetric(metric)` | Metrics | Modified metric or `null` |

`beforeSendTransaction` is deprecated and only applies when `traceLifecycle: "static"`; use `beforeSendSpan` (and `ignoreSpans`) instead.

```ts
const EMAIL = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi;

function scrubValue(value: unknown, depth = 0): unknown {
  if (depth > 6) return "[Truncated]";
  if (typeof value === "string") return value.replace(EMAIL, "[email]").slice(0, 2000);
  if (Array.isArray(value)) return value.slice(0, 50).map((v) => scrubValue(v, depth + 1));
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([k, v]) => [
        k,
        /pass(word)?|secret|token|auth|cookie|api[-_]?key|session|ssn|card/i.test(k) ? "[Filtered]" : scrubValue(v, depth + 1),
      ]),
    );
  }
  return value;
}

Sentry.init({
  dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
  beforeSend(event) {
    if (event.request?.url) event.request.url = event.request.url.split("?")[0];   // drop query string
    if (event.request?.cookies) delete event.request.cookies;
    if (event.request?.data) event.request.data = scrubValue(event.request.data);
    if (event.extra) event.extra = scrubValue(event.extra) as typeof event.extra;
    if (event.contexts) event.contexts = scrubValue(event.contexts) as typeof event.contexts;
    if (event.user) event.user = { id: event.user.id };                           // keep ID only
    // Drop noisy/irrelevant internal events entirely
    if (event.message?.includes("ResizeObserver loop")) return null;
    return event;
  },
  beforeBreadcrumb(breadcrumb) {
    if (breadcrumb.category === "console") return null;                           // console logs can contain anything
    if (breadcrumb.data) breadcrumb.data = scrubValue(breadcrumb.data) as typeof breadcrumb.data;
    if (breadcrumb.message) breadcrumb.message = scrubValue(breadcrumb.message) as string;
    return breadcrumb;
  },
  beforeSendSpan(span) {
    if (span.description) span.description = scrubValue(span.description) as string;
    return span;
  },
});
```

Framework-specific tips:

- Next.js: default server SDK sends user identity, HTTP bodies, and URL query parameters — opt out via `dataCollection`. Server Components/Actions may log form data into breadcrumbs; don't pass sensitive `formData` into `withServerActionInstrumentation`.
- Client fetch breadcrumbs include URLs — strip query strings, or disable `console` breadcrumbs and set `maxBreadcrumbs`.
- React Native: mask sensitive text/inputs if mobile replay is enabled; verify masking on a release build.
- Session Replay: inputs are masked by default, **text is not**. Configure `replayIntegration({ maskAllInputs: true, maskTextSelector: "*" })` or targeted selectors; mark elements `class="ph-no-capture"`/`sentry-no-capture` per docs. Network capture can record bodies — configure redaction or disable for sensitive endpoints.
- Edge/Cloudflare Workers: instrumentation may not populate as much request context; still set `dataCollection` to be explicit.

## Python SDK: `data_collection` (v3+)

Prior to 3.0, use `send_default_pii`, `max_request_body_size`, `include_local_variables`, `include_source_context`. If both `data_collection` and `send_default_pii` are passed in 3.x, `send_default_pii` is ignored and emits a DeprecationWarning.

| Key | Default | Disable with |
|---|---|---|
| `user_info` | `True` | `False` (stops `user.*` and IP) |
| `cookies` | `{"mode": "denylist"}` | `{"mode": "off"}` |
| `http_headers` | `{"request": {"mode": "denylist"}}` | `{"request": {"mode": "off"}}` (no response headers captured) |
| `http_bodies` | `["incoming_request", "outgoing_request", "outgoing_response"]` | `[]` |
| `url_query_params` | `{"mode": "denylist"}` | `{"mode": "off"}` |
| `graphql` | `{"document": True, "variables": True}` | both `False` |
| `gen_ai` | `{"inputs": True, "outputs": True}` | both `False` |
| `mcp` | `{"inputs": True, "outputs": True}` | both `False` |
| `database_query_data` | `True` | `False` (parameter values never sent; queries parameterized first) |
| `queues` | `True` | `False` |
| `stack_frame_variables` | `True` | `False` or `{"mode": "denylist", "terms": [...]}` |
| `frame_context_lines` | `5` | `0` or `False` |

Key-value behavior: `{"mode": "off" | "allowlist" | "denylist", "terms": [...]}`. Denylist collects everything and replaces matching keys in addition to the built-in denylist; allowlist sends real values only for `terms`; off collects nothing.

```python
sentry_sdk.init(
    dsn=os.environ["SENTRY_DSN"],
    send_default_pii=False,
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
        "frame_context_lines": 3,
    },
    before_send=scrub_event,
    before_send_span=scrub_span,   # before_send_transaction prior to 3.0
)
```

**IP addresses are sneaky.** `user_info: False` stops automatic IP population, but IPs still appear in headers (`X-Forwarded-For`, `Forwarded`, `Via`, `X-Real-IP`, remote addr) and URL query params. Also set denylist terms on the key-value categories:

```python
"http_headers": {"request": {"mode": "denylist", "terms": ["forwarded", "-ip", "remote-", "via", "-user"]}},
"cookies": {"mode": "denylist", "terms": ["forwarded", "-ip", "remote-", "via", "-user"]},
"url_query_params": {"mode": "denylist", "terms": ["forwarded", "-ip", "remote-", "via", "-user"]},
```

`before_send(event, hint)` returns a modified event or `None` to drop it. Request URLs are always sent (may contain tokens/IDs — strip in `before_send`). Local variable values are captured and **not scrubbed by default** unless `stack_frame_variables` is denylisted/off.

## Server-side scrubbing configuration (Sentry UI/API)

1. **Organization → Security & Privacy:** confirm IP storage policy, relay settings, and org-level "Additional Sensitive Fields" (overrides project).
2. **Project → Settings → Security & Privacy → Advanced Data Scrubbing:** add domain rules, e.g.:
   - `[Remove] [Anything] from [$user.geo.**]`
   - `[Mask] [Anything] from [$user.email]` (or remove)
   - `[Remove] [Anything] from [extra.notes]`
   - `[Replace] [Anything] from [request.data.password] with [Filtered]`
   Built-in defaults scrub credit-card-like values and denylisted keys.
3. **Inbound data filters (project settings):** browser extensions, legacy browsers, localhost, web crawlers — reduce noise.
4. **Sensitive fields review:** any field you want scrubbed by name should be added to Additional Sensitive Fields; objects keyed by a sensitive field may be dropped to `null` unless safe-listed. Verify after configuring by sending a test event containing a sentinel value and confirming it does not appear in the stored event.
5. **Safe fields** for keys that legitimately contain words like `token` (for example `token_count`) — safe-list only exact, non-sensitive keys.
6. **Scrubbing precedence:** SDK hooks run in your process first, adding context that matches rules; server-side scrubbing runs at ingest and applies last. Both layers are expected.

## What never to send

- Passwords, one-time codes, reset tokens, session IDs, JWTs, API keys, cookies, Authorization headers.
- Full card numbers / CVV / bank details; SSN/government IDs; precise home addresses.
- Health or biometric data, private message content, uploaded document content.
- AI prompts/completions containing user data (disable `genAI` and `mcp` inputs/outputs unless reviewed).
- User emails/names in tags, issue titles, or `Sentry.captureMessage` strings.
- Full URLs with query strings containing tokens or emails.

## Audit procedure (for an existing Sentry setup)

1. Read every `Sentry.init(...)` / `sentry_sdk.init(...)` / `sentry.Init(...)`. Record: version, `dataCollection`/`data_collection`/`sendDefaultPii`, `tracesSampleRate`, `replays*`, integration list, hooks, `environment`, `release`.
2. Trigger a representative error (ideally one that includes headers, cookies, a POST body, a query string, and a logged-in user) in staging.
3. Open the event JSON in Sentry and search for: the user's email, session cookie value, `authorization`, `password`, `x-forwarded-for`, query string values, body fields, local variables, GenAI text. Anything found is a finding.
4. Check replay settings: start a replay, ensure inputs and sensitive text are masked; confirm `ph-no-capture` elements are absent from the replay.
5. Check org + project Security & Privacy settings (org overrides project). Confirm sensitive fields and rules exist for domain PII.
6. Fix at the earliest layer possible (don't collect it) and add hooks + server rules as defense in depth; re-run the sentinel test and confirm the value is absent.

## Anti-patterns

- Leaving defaults and assuming "Sentry scrubs PII."
- `sendDefaultPii: true` / legacy `send_default_pii=True` without a documented need.
- Only adding a `beforeSend` hook while leaving `httpBodies`/`genAI`/`cookies` collection on — hooks miss some fields and are easy to bypass with a new integration.
- Scrubbing `event.request.headers.authorization` but ignoring `cookies`, breadcrumbs, spans, or local variables.
- Putting user emails in `setUser`, tags, or issue titles.
- Relying on a single `[Mask]` rule for one field when the whole event contains free-text bodies.
- Enabling GenAI/MCP data collection by default in agent apps.
- Storing DSN/auth tokens in client bundles (auth token) or committing them.
- Trying to "delete" PII after the fact: tag values persist on issues after deletion, and events cannot be deleted individually.
