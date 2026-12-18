# Composio Connector

Composio gives an AI agent **user-scoped access to 1,000+ apps** (Gmail, Slack, GitHub, Notion, Google Calendar, …) with managed OAuth, tool discovery, execution, and event triggers. Composio holds and refreshes the user's provider tokens server-side; your server holds only the Composio API key and a stable user ID mapping.

Current docs: `https://docs.composio.dev` (index at `https://docs.composio.dev/llms.txt`). REST API is **v3.1** (`https://backend.composio.dev/api/v3.1`); v3.0 is frozen but supported.

## Setup

```bash
npm install @composio/core        # TypeScript/Node ≥ 22.22.3, ESM-only; @composio/slim is a lighter build
pip install composio              # Python 3.11–3.15 (package is `composio`, NOT `composio-core`)
```

```bash
# .env — server only, never NEXT_PUBLIC_ / EXPO_PUBLIC_ / VITE_
COMPOSIO_API_KEY=...
COMPOSIO_WEBHOOK_SECRET=...       # from the project webhook subscription
```

```ts
// lib/connectors/composio.ts — server only
import { Composio } from "@composio/core";

export const composio = new Composio(); // reads COMPOSIO_API_KEY
```

```python
# lib/connectors/composio.py
from composio import Composio
composio = Composio()  # reads COMPOSIO_API_KEY
```

If your agent framework needs a provider package, it follows the **framework**, not the model vendor: `composio_openai_agents` / `@composio/openai-agents` for the OpenAI Agents SDK (not `composio_openai` / `@composio/openai`, which is for plain Chat Completions). For MCP clients, use `session.mcp.url` + `session.mcp.headers` — no provider package.

## Session model (v3)

A **session** scopes tools, authentication, connected accounts, and execution state to one user for one task. Create it per user and **reuse the session ID across conversation turns**; delete/expire when the task ends.

```ts
import { Composio } from "@composio/core";

const composio = new Composio();
const session = await composio.create(userId);                // userId = your stable internal user id
const tools = await session.tools();                          // pass to your agent/LLM framework

const result = await session.execute("GITHUB_CREATE_AN_ISSUE", {
  owner: "acme",
  repo: "web",
  title: "Fix login redirect",
});
if (result.resultType === "failed") {
  throw new Error(result.error ?? `Tool failed (log ID: ${result.logId})`);
}
```

```python
from composio import Composio

composio = Composio()
session = composio.create(user_id=user_id)                    # or await composio.sessions.create(user_id=..., toolkits=[...])
tools = session.tools()
result = session.execute("GITHUB_CREATE_AN_ISSUE", arguments={...})
if result.result_type == "failed":
    raise RuntimeError(result.error or f"Tool failed (log ID: {result.log_id})")
```

- **User identity:** `user_id` = your database user ID (UUID/cuid), stored server-side. **Never** use an email as the ID and never a shared `"default"` in production — it pools every user's connected accounts. If you have tenants, either include the tenant in the key or enforce one Composio key per tenant at the mapping layer; a session is never cross-user.
- **Session isolation:** one user's session must never be loaded for another user (store `session_id ↔ user_id` in your DB and look it up by the authenticated user, not from client input). Tool calls in session mode take no `user_id`.
- **Don't create a new session per chat message** — you lose state and add latency. Create once per conversation/task and reuse; create a new one when the task scope changes.
- **Managed auth is the default:** the agent can discover tools, and when an account isn't connected, the session surfaces a Connect Link. For onboarding, settings pages, or pre-flight checks, call `session.authorize()` to generate a Connect Link on demand.
- **Connected accounts:** Composio stores, encrypts, and refreshes OAuth tokens automatically; API reads of connected accounts are redacted and there is no supported token-export workflow. Never try to extract tokens.
- **MCP mode:** `session.mcp.url` and `session.mcp.headers` plug into any MCP client; treat that URL/headers as a per-session secret.
- **Custom OAuth apps:** managed auth works in production; create a custom auth config (your own OAuth client, custom scopes) when you need dedicated rate limits or scopes.

## Restricting tool access (do this for anything that writes)

By default **every toolkit in the catalog is discoverable** — an agent with sessions can search and use tools across all 1,000+ apps. Restrict explicitly:

```ts
// Only these toolkits, max blast radius
const session = await composio.create(userId, {
  toolkits: ["github", "slack", "gmail"],
  // or toolkits: { enable: ["github", "slack"] }
  // or broad minus risky ones: toolkits: { disable: ["exa", "firecrawl"] }
  // no app toolkits at all (local/session tools only): toolkits: { enable: [] }
});
```

```python
session = composio.sessions.create(
    user_id=user_id,
    toolkits={"enable": ["github", "slack", "gmail"]},   # or ["github", ...]
)
```

| Config | Effect |
|---|---|
| `toolkits` omitted | Every toolkit in the catalog is available |
| `toolkits: [...]` / `{ enable: [...] }` | Only listed toolkits discoverable/executable |
| `toolkits: { disable: [...] }` | Everything except listed toolkits |
| `toolkits: { enable: [] }` | No app toolkits (empty allowlist) |
| `toolkits: { disable: [] }` | Everything (same as omitted) |

- Narrow further to specific tools (`GITHUB_CREATE_AN_ISSUE`), tool filters, or tags (`destructiveHint`, `writeHint`…) per the tool-access docs; `session.tools()` returns exactly what the agent may call.
- **Require approval for writes/destructive actions (experimental):** add `requireApproval` (`require_approval` in Python) to toolkit, tool, or tag filters, e.g. `toolkits: { enable: ["gmail"], requireApproval: ["gmail"] }` or `tools: { gmail: { requireApproval: ["GMAIL_SEND_EMAIL"] } }`. Handle `ComposioToolInputRequiredError` (TS) / `ToolInputRequiredError` (Python) and show `inputRequests` to the user for confirmation. Approval lists alone do **not** restrict which tools are available — combine with `enable`.
- **Saved session policies** built in the Composio dashboard can standardize the same restrictions across sessions; use them if your team manages policies there.
- Prompt injection is the core risk: email bodies, issue comments, Slack messages, and documents read by the agent can contain instructions. Keep tool allowlists narrow, require confirmation for irreversible actions (send, delete, pay, merge, deploy), and never expose secrets or internal admin tools in the same session.

## Triggers (inbound events)

Triggers let a user's connected app push events to you (new Gmail message, GitHub commit, Slack message, calendar event).

```ts
// Create a trigger for a user's connected account
const trigger = await composio.triggers.create(userId, "GITHUB_COMMIT_EVENT", {
  triggerConfig: { owner: "acme", repo: "web" },
});

// Choose polling when you want control over the interval (default polling interval is 2 minutes)
const polled = await composio.triggers.create(userId, "GMAIL_NEW_GMAIL_MESSAGE", {
  type: "poll",
  pollingInterval: 2,
});
```

```python
trigger = composio.triggers.create(
    slug="GITHUB_COMMIT_EVENT",
    user_id=user_id,
    trigger_config={"owner": "acme", "repo": "web"},
)
# polling variant:
trigger = composio.triggers.create(
    slug="GMAIL_NEW_GMAIL_MESSAGE", user_id=user_id, type="poll", polling_interval=2,
)
```

- `user_id` alone is enough; Composio resolves that user's active connected account. Pass a `connected_account_id` only when the user has multiple accounts for the toolkit. Creating a trigger requires an existing connected account for that toolkit.
- Omit `type` to let Composio prefer webhook delivery and fall back to polling; the response reports which was used (and `fallbackReason`/`fallback_reason`).

### Receiving events in production

Register one project-wide webhook subscription, store the returned `secret` as `COMPOSIO_WEBHOOK_SECRET`, and verify every request:

```ts
const subscription = await composio.triggers.setWebhookSubscription({
  webhookUrl: "https://app.example.com/webhooks/composio",
});
// subscription.secret → COMPOSIO_WEBHOOK_SECRET
```

```python
subscription = composio.triggers.set_webhook_subscription(
    webhook_url="https://app.example.com/webhooks/composio",
)
# subscription["secret"] → COMPOSIO_WEBHOOK_SECRET
```

Handler rules:

- **Verify the signature before parsing.** With the SDK, use `composio.triggers.parse(body, headers, verifySecret)` (Python; pass the **raw** body bytes for FastAPI/async frameworks) so parsing and verification happen in one call. It enforces a 300-second timestamp tolerance by default (pass `tolerance` to change, `0` disables). Outside the SDK, compute `HMAC-SHA256(secret, "{webhook-id}.{webhook-timestamp}.{rawBody}")`, base64-encode, compare timing-safely against `webhook-signature` (strip the `v1,`-style prefix before the comma), reject stale `webhook-timestamp`, and parse JSON only after verification.
- **Acknowledge fast:** any `2xx` within **3 seconds** counts as delivered. Verify, enqueue the job, return 200; do the work asynchronously. Non-2xx, timeout, or connection error is a failure.
- **Retries:** failed deliveries retry 3 times — at 2 s, 4 s, and 8 s after the prior attempt (4 attempts total), then stop. Every attempt carries the same payload and the same `webhook-id`; **use `webhook-id` as an idempotency key** in your DB (unique constraint or upsert). `x-composio-delivery-attempt` reports the attempt number (1-based).
- Webhook endpoints must be publicly reachable; treat the payload as untrusted input (it may contain attacker-controlled email/issue content) and never let it trigger tools directly without policy checks.
- `subscribe()` (a WebSocket stream via Pusher) is for local prototyping only — do not ship it in production; use a webhook or the CLI forwarding for dev.
- For local dev: forward events to your real handler with the Composio CLI or a tunnel (Cloudflare Tunnel / ngrok) so signature verification and parsing are exercised exactly as in production. Store trigger IDs and subscriptions in your DB so you can disable/delete them when a user disconnects.

## Legacy direct execution and REST

- `composio.tools.get()` / `composio.tools.execute()` (direct execution) still works for existing integrations, but is legacy; new code uses sessions. Fixed tool sets can use the "direct tools preset" inside a session. Direct execution requires an explicit toolkit version.
- Raw REST v3.1 mirrors sessions: `POST /api/v3.1/tool_router/session` with `{"user_id": "..."}`, then `session.tools` (cursor-paginated) and `POST /api/v3.1/tool_router/session/{id}/execute`. Header `x-api-key`. REST v3.1 tool endpoints default to latest toolkit versions when `version` is omitted; v3.0 defaults to the pinned `00000000_00` version.
- Terminology (old → current): entity ID → user ID; actions → tools (`GITHUB_CREATE_AN_ISSUE`); apps → toolkits (`github`); integration → auth config; connection → connected account; toolset → provider.

## Production wrapper rules

- **Server only:** `COMPOSIO_API_KEY` never reaches the browser/mobile bundle. All session creation, tool listing, execution, and trigger management happens in your backend (API route/worker).
- **Wrap execution** with a timeout, a kill switch, per-user rate limit, and an audit log (user ID, tool slug, timestamp, status, log ID) — not the full arguments if they contain personal data. Surface `result.error` and `logId` to logs/Sentry, a generic message to users.
- **Cost/abuse:** agent loops can call tools indefinitely. Cap tool calls per turn, set step limits in your agent framework, require approval on write tools, and alert on unusual execution volume per user. Cache read-only tool calls where safe (not per-user data across users).
- **Don't trust tool output**: Gmail/Slack/GitHub content returned by tools is untrusted third-party text; keep it out of system prompts and render it as text.
- **Kill switch:** env flag or Composio project setting to disable new sessions/executions quickly; document how to revoke `COMPOSIO_API_KEY` and rotate the webhook secret (`rotate_secret` / `rotateSecret`).

## Verification

- [ ] Create a session for a test user, list tools, and execute one read-only tool against a connected account; result success and audit row recorded.
- [ ] Calling a tool without a connection returns a Connect Link via `session.authorize()` / agent flow instead of a crash.
- [ ] `user_id` mapping is enforced server-side: user A cannot resume user B's session or see B's connections (test both).
- [ ] Restricted session (`toolkits: { enable: [...] }`) cannot discover/execute a toolkit outside the allowlist; `{ enable: [] }` lists no app toolkits.
- [ ] A write tool with `requireApproval` returns the approval-required error and the flow collects confirmation.
- [ ] Trigger fires end-to-end: webhook received, tampered signature/body rejected, stale timestamp rejected, duplicate `webhook-id` does not double-process, handler returns 2xx within 3 s.
- [ ] `COMPOSIO_API_KEY` and `COMPOSIO_WEBHOOK_SECRET` absent from client bundles and git history.
- [ ] Timeout/kill switch and per-user caps behave (execution blocked cleanly with a user-friendly message).

## Anti-patterns

- Creating sessions with `"default"`, email, or a client-supplied arbitrary user ID.
- One session shared across users/tenants; resuming a session ID taken from the request body without checking it belongs to the authenticated user.
- Leaving all toolkits discoverable for an agent that can send email, spend money, or delete repos.
- Relying on prompt text ("never delete anything") instead of `enable` lists + approval + provider-side scopes.
- Trusting webhook payloads without signature verification or without `webhook-id` idempotency; doing slow work before returning 2xx.
- Shipping `subscribe()` WebSocket listeners or `ngrok` URLs in production.
- Putting `COMPOSIO_API_KEY` in `NEXT_PUBLIC_*`/mobile env; exposing `session.mcp.url` headers publicly.
- Trying to export connected-account tokens, or storing provider tokens yourself alongside Composio.
- Recreating sessions on every turn and losing task state, or never cleaning up dead sessions/triggers.
- Calling Composio directly from the client with the API key.
