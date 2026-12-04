# Pure Bullion — AI Integration Spec (Backend + Admin Dashboard)

Handoff for a coding agent wiring the **purebullion-ai** service into the NestJS backend
(`purebullion_backend`) and the admin dashboard. Everything under §3 and §6 is verified
against the code; everything under §4 is **to be built**.

---

## 1. Topology and current status

```
Admin dashboard / Member app (Next.js)
        │  user JWT
        ▼
NestJS backend  /api/v1/...                ◄── purebullion-ai calls back for data
        │  Bearer PB_AI_SERVICE_TOKEN          (GET /api/v1/internal/ai/*, Bearer AI_SERVICE_TOKEN)
        │  + X-User-Id / X-User-Tier
        ▼
purebullion-ai (FastAPI, internal only, :8000)
```

| Piece | Status |
|---|---|
| Backend → AI **data** API `GET /api/v1/internal/ai/*` (§6) | ✅ Implemented (`src/modules/ai-data`). Contract matches the AI service. **Do not change response shapes.** |
| AI service endpoints `/v1/*` (§3) | ✅ Implemented in purebullion-ai |
| Backend endpoints that **proxy AI features** to the dashboard/app (§4) | ❌ **Not built.** No backend module calls the AI service yet. |
| Admin dashboard screens (§5) | ❌ Not built |

**Rule:** the browser never calls purebullion-ai directly. Dashboard → backend (JWT + role check) → AI service.

---

## 2. Config and credentials

There are **two different secrets**. Never reuse one value for both.

| Direction | Backend env var | AI service env var | Purpose |
|---|---|---|---|
| AI → Backend | `AI_SERVICE_TOKEN` (exists) | `BACKEND_API_TOKEN` | AI service reads market/news/signals data |
| Backend → AI | `PB_AI_SERVICE_TOKEN` (**new**) | `SERVICE_TOKEN` | Backend calls AI features |

New backend env vars (add to `.env.example` + README):

```
# purebullion-ai service (backend → AI). Internal URL, never public.
PB_AI_BASE_URL=http://localhost:8000
PB_AI_SERVICE_TOKEN=            # = AI service SERVICE_TOKEN. openssl rand -hex 32
PB_AI_TIMEOUT_MS=120000         # briefing/rationale generation runs LLM calls; 60s+ is normal
```

Create a `registerAs('pbAi', ...)` config like `ai-data.config.ts`, and fail closed if the token is empty.

---

## 3. AI service API (purebullion-ai) — what the backend calls

Base: `PB_AI_BASE_URL`. **All `/v1/*` routes** require `Authorization: Bearer <PB_AI_SERVICE_TOKEN>`.
Bodies are JSON with **snake_case** fields.

**Error format (all routes):**
```json
{ "error": { "code": "DATA_UNAVAILABLE", "message": "..." } }
```

| HTTP | `code` | Meaning |
|---|---|---|
| 400 | `VALIDATION_ERROR` | Bad header, e.g. missing `X-User-Id` |
| 401 | `UNAUTHORIZED` | Bad/missing service token (misconfiguration: log loudly) |
| 403 | `FORBIDDEN` | Tier has no assistant access |
| 404 | `NOT_FOUND` / `SYMBOL_NOT_FOUND` | Conversation or signal not found |
| 422 | `VALIDATION_ERROR` | Body validation failed (`error.details[]`) |
| 422 | `GUARDRAIL_FAILED` | Output failed compliance checks (`error.flags[]`) |
| 429 | `RATE_LIMITED` | Tier message cap hit. `Retry-After` header (seconds) |
| 503 | `DATA_UNAVAILABLE` / `LLM_UNAVAILABLE` | Upstream data or LLM down |
| 500 | `INTERNAL_ERROR` | Unexpected |

### 3.1 `POST /v1/briefings/generate` — briefing draft (admin)

Request:
```json
{ "briefing_type": "morning_snapshot" | "daily_briefing" | "weekly_wrap" | "week_ahead" }
```
Response `201`:
```json
{
  "id": "uuid",
  "briefing_type": "daily_briefing",
  "date": "2026-11-23",
  "status": "draft",               // "draft" | "needs_review" (guardrails flagged it) — NEVER "published"
  "title": "string",
  "summary": "string",
  "sections": [{ "heading": "string", "body": "string" }],
  "tickers_mentioned": ["AAPL"],
  "data_gaps": ["movers: unavailable"],
  "markdown": "string",            // full rendered briefing; ALREADY ends with the disclaimer
  "disclaimer": "string",
  "guardrail_flags": ["string"],
  "model": "gpt-4o-mini",
  "prompt_version": "1.0.0"
}
```
Takes tens of seconds (several data calls plus the LLM call). Show progress in the UI. The AI service
does **not** store publish state. Approval/publishing is the backend's job (§4.1).

### 3.2 `POST /v1/signals/rationale` — rationale for a published signal (admin)

Request:
```json
{ "signal_id": "PB-2481" }   // the signal's signalId (NOT the Mongo _id). ^[A-Za-z0-9\-_]+$, max 32
```
Response `200`:
```json
{
  "id": "uuid",
  "signal_id": "PB-2481",
  "rationale": "string",       // plain-English explanation; does NOT include the disclaimer
  "sms_line": "string",        // ≤ 100 chars, for SMS alerts
  "disclaimer": "string",
  "model": "string",
  "prompt_version": "string"
}
```
The AI looks up the signal via `GET /internal/ai/signals/:signalId`, which only returns signals with
`adminStatus: "active"`. Suspended or archived signals → `404`.

### 3.3 `POST /v1/knowledge/ingest` — add content to the RAG knowledge base (admin)

Request:
```json
{
  "source_id": "news:665f...",          // stable id you own, 1–128 chars. Same id = update
  "title": "string",                    // 1–300
  "content_type": "commentary" | "methodology" | "education",
  "content": "string",                  // full text, 1–500000 chars
  "url": "https://...",                 // optional, ≤1000
  "published_at": "2026-11-23T14:00:00Z", // optional
  "force": false                        // true = re-embed even if content unchanged
}
```
Response `200`:
```json
{ "source_id": "news:665f...", "document_id": "uuid | null", "chunks": 7, "unchanged": false }
```
Ingest **only Pure Bullion's own content** (desk publications, methodology, education). Never ingest
third-party news text. There is **no delete endpoint** (see §8).

### 3.4 `POST /v1/chat` — Research Assistant (member and admin), Server-Sent Events

Extra required headers:
- `X-User-Id`: the user's Mongo `_id` (`^[A-Za-z0-9_\-:.@]{1,128}$`)
- `X-User-Tier`: e.g. `user.subscriptionTier` (`Essential` / `Professional` / `Elite`). The AI
  lowercases it and looks it up in its `TIER_LIMITS_JSON`. A tier missing from that map gets `403`.
  For admins, send a dedicated tier such as `admin` and configure it on the AI side.

Request:
```json
{ "message": "What's MSFT trading at?", "conversation_id": "uuid | omit for new" }
```
Response `200 text/event-stream`. Events in order:

| Event | Data | Client handling |
|---|---|---|
| `meta` | `{conversation_id}` | First event. Store the id for follow-ups |
| `tool_call` | `{name, status}` | `started` / `completed` / `failed`. Show "Fetching quote…" |
| `token` | `{text, html}` | Append the text or HTML fragment |
| `replace` | `{text, html}` | Replace the entire preview with the final formatted answer or fallback |
| `done` | `{conversation_id, message_id, replaced, usage:{input_tokens, output_tokens}}` | Last event on success |
| `error` | `{code, message}` | Last event on failure. Show `message` |

Tool status and answer fragments arrive during generation. A `replace` event finalizes the display
when a preview streamed or the guardrails repaired the answer. If the answer fits in a single event
and needs no repair, it can arrive as one `token`. The final `html` uses standard elements for tables,
lists, and bold text. Clients can display `text` as plain text and receive complete table rows during
streaming. User input and raw model output should always be treated as text. The `403`/`429`/`404`
errors arrive before the stream starts as JSON responses.

### 3.5 `GET /v1/chat/conversations/{conversation_id}`

Same `X-User-Id` / `X-User-Tier` headers. Returns only the caller's own conversations (otherwise `404`).
Assistant messages include plain `content` and rendered `html`, including saved replies from earlier
versions. User messages have `html: null`.
```json
{
  "conversation_id": "uuid",
  "messages": [
    { "id": 1, "role": "assistant", "content": "string", "html": "<p>string</p>", "tools_used": ["get_quote"], "created_at": "ISO" }
  ]
}
```

### 3.6 Health (no auth)
- `GET /health` → `{"status":"ok"}`
- `GET /health/ready` → `{"status":"ok"|"degraded","checks":{"database":true,"redis":true}}` (`503` if degraded)

---

## 4. Backend endpoints to build

Create a new NestJS module `src/modules/ai/` (keep it separate from `ai-data`, which is the inbound
data API). Follow the existing conventions:
- Controllers return `{ message, data }`. The global `ResponseInterceptor` wraps them into
  `{ statusCode, success, message, data, responseTime }`.
- Admin routes: `@UseGuards(JwtAuthGuard, RolesGuard)` + `@Roles(RoleType.ADMIN)`.
- One `PbAiClient` service (native `fetch` + `AbortController` timeout, like `twelve-data.client.ts`).
  It maps AI `{error:{code,message}}` to `HttpException` with the same status and passes through the
  `message` and `code`. Never log request or response bodies, and never log the token.
- Validate DTOs with class-validator (camelCase in backend DTOs, convert to snake_case for the AI).

### 4.1 Admin — briefings (`/api/v1/admin/ai/briefings`)

The backend owns the draft → approval → publish lifecycle. Store drafts in a new Mongo collection
`ai_briefings`:

```ts
{
  aiDraftId: string,            // AI response `id`
  briefingType: 'morning_snapshot' | 'daily_briefing' | 'weekly_wrap' | 'week_ahead',
  date: string,                 // YYYY-MM-DD
  status: 'draft' | 'needs_review' | 'approved' | 'published' | 'rejected',
  title, summary, sections: [{heading, body}], tickersMentioned: string[],
  dataGaps: string[], guardrailFlags: string[],
  markdown: string,             // as generated (includes disclaimer)
  editedMarkdown?: string,      // admin edits, if any
  disclaimer: string,
  model: string, promptVersion: string,
  generatedBy: ObjectId, approvedBy?: ObjectId, approvedAt?: Date, publishedAt?: Date,
  rejectReason?: string,
}
```

| Method | Path | Body / Query | Does |
|---|---|---|---|
| POST | `/admin/ai/briefings/generate` | `{ briefingType }` | Calls §3.1, saves the doc, returns it |
| GET | `/admin/ai/briefings` | `?status=&briefingType=&page=&limit=` | Paginated list (`meta` for pagination) |
| GET | `/admin/ai/briefings/:id` | | One draft |
| PATCH | `/admin/ai/briefings/:id` | `{ title?, summary?, editedMarkdown? }` | Edit. Only allowed while `draft`/`needs_review` |
| POST | `/admin/ai/briefings/:id/approve` | | → `approved` (set `approvedBy/At`) |
| POST | `/admin/ai/briefings/:id/publish` | | → `published`. Only from `approved` |
| POST | `/admin/ai/briefings/:id/reject` | `{ reason }` | → `rejected` |

Rules:
- **Never auto-publish.** Publishing always needs an explicit admin action.
- `needs_review` drafts must show `guardrailFlags` prominently. Approving one requires an explicit
  "I reviewed the flags" confirmation in the UI.
- On save of an edit, make sure the disclaimer is still at the end. If the admin removed it, re-append
  `disclaimer`. Admins cannot edit the disclaimer text.
- Where published briefings are shown to members is a product decision (see §8). Expose a member
  `GET /api/v1/briefings?type=&limit=` returning only `published` docs once that is decided.

### 4.2 Admin — signal rationale (`/api/v1/admin/ai/signals`)

| Method | Path | Body | Does |
|---|---|---|---|
| POST | `/admin/ai/signals/:signalId/rationale` | | Calls §3.2 and returns `{rationale, smsLine, disclaimer, model, promptVersion}`. Does not save |
| POST | `/admin/ai/signals/:signalId/rationale/apply` | `{ rationale, smsLine? }` | Admin-approved text → writes `signal.signalRationale` via `SignalsService.updateSignal` |

The AI never writes signals. Only this explicit admin "apply" action changes the stored signal. Look up
by `signalId` (e.g. `PB-2481`), not `_id`.

### 4.3 Admin — knowledge base (`/api/v1/admin/ai/knowledge`)

| Method | Path | Body | Does |
|---|---|---|---|
| POST | `/admin/ai/knowledge/ingest` | `{ sourceId, title, contentType, content, url?, publishedAt?, force? }` | Calls §3.3 |
| POST | `/admin/ai/knowledge/ingest/news/:newsId` | `{ force? }` | Loads a `news_articles` doc, which **must** be `isDeskPublication: true`, and ingests it as `commentary` with `sourceId: "news:<_id>"`, `content: article.content \|\| article.summary` |

Optional: after a desk-publication news article is created or updated, enqueue the same ingest call.
Do it fire-and-forget, so a failure never blocks the news save.

### 4.4 Admin — AI status

| Method | Path | Does |
|---|---|---|
| GET | `/admin/ai/health` | Proxies `GET /health/ready`. Returns `{ reachable, status, checks }`. Never throws to the UI |

### 4.5 Member + admin — Research Assistant chat (`/api/v1/ai/chat`)

| Method | Path | Does |
|---|---|---|
| POST | `/ai/chat` | JWT required. Body `{ message, conversationId? }`. Streams §3.4 SSE through unchanged |
| GET | `/ai/chat/conversations/:id` | Proxies §3.5 |

Implementation notes:
- Set `X-User-Id = String(user._id)`, `X-User-Tier = user.role === ADMIN ? 'admin' : user.subscriptionTier`.
  Never take either value from the request body.
- The SSE route must use `@Res()` and stream the upstream body straight to `res`. Set
  `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`, and call
  `res.flushHeaders()`. The `ResponseInterceptor` must not wrap it, which happens automatically when the
  handler uses `@Res()` and returns nothing.
- If the upstream answers non-200 before streaming (403/429/404), return a normal JSON error with the
  same status and keep `Retry-After`.
- On client disconnect (`req.on('close')`), abort the upstream fetch.
- Consider `@SkipThrottle()` on this route. The AI service enforces per-tier message limits.

---

## 5. Admin dashboard UI

| Screen | Uses | Must show |
|---|---|---|
| AI Briefings list | `GET /admin/ai/briefings` | Status badge (draft / needs_review / approved / published / rejected), type, date |
| Briefing editor | `GET/PATCH /:id`, approve / publish / reject | Rendered markdown, `dataGaps`, `guardrailFlags` (warning banner), model + promptVersion. Disclaimer is read-only |
| Generate briefing | `POST /generate` | Type picker, loading state (can take 30–90 s), error message on `503` |
| Signal detail → "Generate rationale" | §4.2 | Preview rationale + SMS line (char count /100), "Apply to signal" button |
| Knowledge base | §4.3 | Manual ingest form. "Ingest" button on desk-publication news. Shows `chunks` / `unchanged` |
| AI status widget | §4.4 | Reachable / degraded |
| (Optional) Assistant test console | §4.5 | Streaming answer, tool-call chips, handles `replace` and `error` events |

Error UX: `DATA_UNAVAILABLE` / `LLM_UNAVAILABLE` → "AI service temporarily unavailable, try again".
`RATE_LIMITED` → show the retry time.

---

## 6. Existing internal data API (already implemented — reference only)

`GET /api/v1/internal/ai/*`, auth `Authorization: Bearer <AI_SERVICE_TOKEN>`, global throttler skipped.
The purebullion-ai service depends on these exact shapes (`providers/backend_models.py`).
**Do not rename or remove fields.**

Success: `{ statusCode, success: true, message, data, responseTime }`.
Error: `{ statusCode, success: false, code, message, errorSources }`, where `code` is one of
`DATA_UNAVAILABLE` (503), `SYMBOL_NOT_FOUND` (404), `SIGNAL_NOT_FOUND` (404), `INVALID_SYMBOL` (400),
`VALIDATION_ERROR` (400), `UNAUTHORIZED` (401), `NOT_FOUND`, `INTERNAL_ERROR`.

| Path | Params | `data` (key fields) |
|---|---|---|
| `market-overview` | — | `indices[]{symbol,label,price,change,percentChange,volume,asOf}`, `sectors[]{symbol,sectorName,...}`, `marketStatus{isOpen,exchange,timeToOpen,timeToClose}`, `missing[]`, `source`, `isDelayed`, `asOf` |
| `quote/:symbol` | — | `symbol,name,exchange,price,open,high,low,previousClose,change,percentChange,volume,avgVolume,fiftyTwoWeekHigh,fiftyTwoWeekLow,isMarketOpen,asOf,source,isDelayed` |
| `quotes` | `symbols=AAPL,MSFT` (≤20) | `items[]` (quote), `missing[]`, `source`, `isDelayed`, `asOf` |
| `history/:symbol` | `interval` (1min…1month, default 1day), `outputsize` 1–500 (default 90) | `symbol,interval,currency,exchangeTimezone,bars[]{datetime,open,high,low,close,volume}` (newest first), `source,isDelayed,asOf` |
| `profile/:symbol` | — | `symbol,name,sector,industry,description,exchange,country,website,marketCap,retrievedAt,source` |
| `movers` | `direction=gainers\|losers\|active`, `limit` 1–50 | `direction,universe[],universeSize,items[],missing[],source,isDelayed,asOf`. Requires `AI_MOVERS_UNIVERSE` |
| `earnings` | `symbol` **or** `from`+`to` (YYYY-MM-DD, ≤31 days) | `mode,symbol?/from?/to?,items[]{symbol,companyName,date,time:BMO\|AMC\|UNKNOWN,epsEstimate,epsActual,revenueEstimate},source,retrievedAt` |
| `news` | `symbol?`, `category?`, `since?` (ISO), `limit` 1–50 | `items[]{id,title,source,url,publishedAt,summary,category,relatedSymbols,isDeskPublication}`, `count` |
| `signals` | `status?` NEW/OPEN/CLOSED, `symbol?`, `openedSince?`, `closedSince?`, `limit` 1–200 | `items[]` (signal), `counts{new,open,closed}`. Only `adminStatus: active` |
| `signals/:signalId` | — | `signalId,symbol,companyName,assetType,type,direction,status,entry,target,stopLoss,lastExit,returnPct,riskReward,typicalHold,openedAt,closedAt,updatedAt,rationaleTitle,signalRationale,ruleHits{conditionDetails,marketCondition,priceBehavior,momentum,liquidity,risk,setup}` |

Required backend env: `AI_SERVICE_TOKEN`, `MARKET_DATA_IS_DELAYED`, `AI_MOVERS_UNIVERSE`, Twelve Data key.

---

## 7. Compliance rules (non-negotiable)

1. No publishing without an explicit admin action. AI output is always a draft.
2. The service supplies the disclaimer for briefings and signal rationales. Display it as read-only.
3. Signals are read-only to the AI. Only an admin "apply" action may write `signalRationale`.
4. `X-User-Id` / `X-User-Tier` come from the authenticated user, never from client input.
5. Don't log chat messages, generated content, or tool payloads at info level. Never log tokens.
6. purebullion-ai stays on the internal network. Never expose `PB_AI_BASE_URL` to the browser.
7. Every user-facing market number must come from the AI or data APIs. Don't add fallback or sample
   values in the UI.

---

## 8. Open questions — ask the product owner, don't guess

- Where published briefings appear for members (dashboard widget, email, SMS?) and who can see them by tier.
- Tier → assistant access matrix and message caps (configured in AI `TIER_LIMITS_JSON`), including the `admin` tier.
- Scheduled briefings: the AI's Celery beat can create drafts, but they are stored only in the AI's
  Postgres with no list API. Either keep `BRIEFING_SCHEDULE_ENABLED=false` and have the backend schedule
  `POST /generate`, or add a drafts-list endpoint to the AI service. Decide before enabling the schedule.
- Removing content from the knowledge base (no delete endpoint yet) when a desk article is unpublished.
- Final disclaimer wording (currently a placeholder pending legal sign-off).
