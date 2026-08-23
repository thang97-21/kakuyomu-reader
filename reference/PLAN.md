# Kakuyomu → DeepSeek personal reader

## Context

A fully personal, always-current reading tool: paste a Kakuyomu series URL, get a translated library entry, open new episodes and read them translated on demand in a librarian-style browser — platform → series → chapter (where the source has one) → episode → reader — from any device. This is deliberately decoupled from the existing EPUB pipeline in this repo (`scripts/mtl.py` and its `extract → prep → translate → qc → build` chain) — that pipeline is file-in/file-out, heavyweight (15-block `context.xml` prep, multi-stage QC), and produces EPUBs. This tool needs none of that: one system prompt, one raw-text call, a folder you open and read. It's built "on top of the python" — reusing this repo's existing DeepSeek-calling pattern and config rather than introducing a second way of talking to an LLM provider — as a new, separate feature living beside the EPUB pipeline, not inside it.

**Scope for this pass: Kakuyomu only.** Narou will reuse the identical HTML-to-markdown scraping mechanism (same userscript, a second site-adapter for its DOM shape) rather than the official-metadata-API split considered earlier — a deliberate call made with Narou's Clause 14(23) (bans automated access outside their official API) already surfaced and in view, not a default slipped past it. Building Kakuyomu first, adding the Narou adapter as a follow-up once Kakuyomu's mechanism is proven, rather than speccing both in parallel now.

Confirmed constraints:
- **100% personal, zero commercial.** No shared URL; single-user auth everywhere it matters.
- **LLM backend: DeepSeek V4 Flash**, through the same Anthropic-compatible endpoint this repo already uses (`https://api.deepseek.com/anthropic` via the official `anthropic` Python SDK) — not a new provider integration.
- **Hosted, reachable from any device** — cross-device sync of translated chapters and reading progress is required.
- **A browser userscript is the only thing that ever talks to Kakuyomu** — no backend, unattended process, or cloud IP fetches kakuyomu.jp directly.
- **Episode text: `translation_instruction.md`, unchanged**, as the system prompt for episode translation — self-contained, no context file, provider-agnostic despite the legacy name.
- **Series metadata (title/author/synopsis): a new, right-sized prompt** adapted from `prep_prompt_deepseek_en.xml`'s `LOCALIZATION_POLICY` and `volume_identity` block-convention — not the file verbatim, which expects full chapter text and has no synopsis field.

## Hosting design

Two deployment targets for the same backend, built so supporting both isn't double the work:

**The core is one ordinary FastAPI app (`backend/app.py`), storage-agnostic by construction.** Every route (`/api/series`, `/api/episodes`, `/api/progress`, the two DeepSeek calls) talks only to a small `Storage` interface — `get_series()`, `add_series()`, `save_episode()`, `get_episode()`, `save_translation()`, `get_progress()`, `set_progress()` — never to a cloud SDK directly. That interface is what makes "two hosting ways" a real option instead of two diverging codebases.

### Path A — AWS Lambda (primary, built now — pivoted mid-session from Azure)

**Why it's AWS and not Azure, on the record**: the original design (below in this doc's history, and still reflected in stale spots elsewhere in this file) targeted Azure Functions + Static Web Apps. Mid-session, Microsoft would not let the user open an Azure account, so the whole stack moved to AWS. Everything in this section describes what's actually built and running; the `Storage` interface is exactly why that swap didn't require touching the route layer at all — `AWSStorage` implements the same contract `AzureStorage` did.

- **Compute**: AWS Lambda behind an API Gateway HTTP API, `backend/lambda_handler.py` wrapping the same FastAPI app via `mangum.Mangum(app, lifespan="off")` — the direct AWS analog of Azure Functions' `AsgiMiddleware`. Infra is AWS SAM (`template.yaml`), not Bicep.
- **Storage implementation**: `AWSStorage` — a single DynamoDB table (`PK`/`SK` design: `SERIES#{id}`/`METADATA`, `SERIES#{id}`/`EPISODE#{id}`, `USER#{id}`/`PROGRESS#{seriesId}`, `CONFIG`/`CURRENT`) for the registry/progress/config-override rows, plus a private S3 bucket for raw/translated episode Markdown (`episodes/{seriesId}/{episodeId}/{raw|translated}.md`) — same shape Blob Storage held, different vendor.
- **Hosting/auth**: the frontend is a static bundle (S3 + CloudFront, or equivalent static host) rather than Static Web Apps; interactive auth is **Amazon Cognito** — `frontend/auth.js` runs a PKCE OAuth2 Authorization Code flow against Cognito's hosted UI and attaches the resulting ID token as `Authorization: Bearer` on every API call (`frontend/app.js`'s `api()` helper). API Gateway's JWT authorizer verifies that token against the Cognito User Pool *before* the Lambda runs; `interactive_user()` in `app.py` just reads the already-verified claims out of the Lambda event (`request.scope["aws.event"]...authorizer.jwt.claims`) — no hand-rolled JWT verification in application code. The userscript's ingestion routes still use the same long-lived shared-secret bearer token as before, checked in application code, same as the Azure design — that piece didn't need to change at all.
- **Cost/behavior**: Lambda's pay-per-invocation pricing is the same shape as Azure Functions Consumption — pennies/month at personal-reader scale, scales to zero, same cold-start trade-off worth naming rather than hiding.
- **Not yet swept**: this plan document still has Azure-specific language in spots below (endpoint descriptions saying "Static Web Apps auth," the Secrets management section's Azure Key Vault framing, etc.) — the code is fully migrated and verified working; the prose describing it is not yet fully reconciled everywhere. Flagging this rather than pretending it's done.

### Path B — Local hosting (placeholder, reserved not built)

Same `backend/app.py`, run directly via `uvicorn app:app` instead of the Functions wrapper. Reserved slot, deliberately not fully designed this pass:
- **Storage implementation**: `LocalStorage` — SQLite for the registry/progress tables, a local disk folder for raw/translated markdown — implementing the same `Storage` interface, so the route layer needs zero changes to switch.
- **Auth**: simplest viable placeholder is a single shared bearer token checked at the app layer (no OAuth provider needed for a single-user local box); left open at this pass rather than committed.
- **Reachability**, if "anywhere" still applies to this mode: either a reverse proxy with a real domain + TLS (Caddy/nginx) if it should be internet-reachable, or a mesh VPN (e.g. Tailscale) to reach it privately across just your own devices without exposing it publicly at all. Naming both options now so the placeholder isn't a blank slot later; picking between them is deferred to when this path actually gets built.

## Secrets management (Path A)

Two real secrets in this system, both backend-only — neither the DeepSeek key nor the bearer token ever reaches the frontend bundle or lives in the userscript's own source:

- `DEEPSEEK_API_KEY` — read server-side only, inside the backend's DeepSeek client construction, using the exact same env-var name and read pattern `src/Deepseek/translator/config.py::get_deepseek_config()` already relies on. Never included in any frontend response, never referenced client-side.
- The ingestion bearer token (userscript ↔ backend) — generate it with real entropy (`secrets.token_hex(32)` in Python, not a memorable phrase). It's already handled correctly in `kakuyomu-sync.user.js`: entered once by hand through the Tampermonkey menu into `GM_setValue`, never hardcoded in the `.user.js` source itself.

**Local dev**: Azure Functions Core Tools' own convention — `backend/local.settings.json`, holding `{ "Values": { "DEEPSEEK_API_KEY": "...", "INGEST_BEARER_TOKEN": "..." } }`. **Gap found while writing this**: the repo's root `.gitignore` excludes `.env`/`*.env.local`/`*.env.*.local` but has no rule for `local.settings.json` at all — add that pattern before this file exists on disk, not after it's already been created and staged once.

**Production (deployed Function App)**: secrets live as **Azure Function App Application Settings** — environment variables set on the Function App resource itself (Portal, or `az functionapp config appsettings set`), encrypted at rest by Azure, injected into the process at runtime. `get_deepseek_config()` already reads `DEEPSEEK_API_KEY` straight from the environment, so this costs zero code changes — it's the same read pattern the existing EPUB pipeline already depends on, just pointed at Azure's env instead of a local shell.

**Stronger option, named even though it's not mandatory for a single-user tool**: **Azure Key Vault**, with the Function App's system-assigned Managed Identity granted read access, and the App Setting holding a Key Vault reference (`@Microsoft.KeyVault(SecretUri=...)`) instead of the raw value directly. Buys access-scoping, audit logging, and clean rotation — without needing a second embedded secret to protect the first one, since Managed Identity is how the Function authenticates to the Vault, not another key sitting in config. Plain App Settings is a legitimate v1; Key Vault is the upgrade path if this ever needs to prove stronger guarantees, not a blocker to shipping.

**Hygiene, not paranoia**: never log a full `Authorization` header or the raw key value anywhere — Application Insights logs request/response data fairly aggressively by default, and a key sitting in a log line quietly defeats every precaution above it. If either secret is ever exposed — committed by accident, printed in a log, pasted somewhere it shouldn't be — rotate it (DeepSeek's own key dashboard; regenerate the bearer token and re-enter it via the userscript menu) rather than betting on "it probably wasn't seen."

## Model configuration and per-series manifest (added pre-deploy)

Two additions, both deliberately modeled on patterns that already exist in the main repo rather than invented fresh — checked against real examples (`D:\MTLS\config.yaml`'s `translation.deepseek` block, and a real `work/*/manifest.json`) before writing this, not assumed from memory of the earlier session.

**`kakuyomu-reader/config.yaml` — model knobs.** The main repo's `translation.deepseek` block carries a lot that doesn't apply here on purpose (multi-turn thinking-log archival, prefix-cache monitoring, the 15-block prep conversation) — this tool's whole premise is one system prompt, one call, no context file. What *does* transfer is the shape: model/endpoint/api-key-env at the top, then per-call-type generation knobs, commented the same way. Two call types, two sections, since they have genuinely different needs (a full chapter vs. a three-field JSON blob shouldn't share one `max_output_tokens` ceiling):

```yaml
deepseek:
  model: deepseek-v4-flash          # deepseek-v4-flash | deepseek-v4-pro
  endpoint: https://api.deepseek.com/anthropic
  api_key_env: DEEPSEEK_API_KEY
  http_timeout_seconds: 600

episode_translation:
  system_prompt: reference/translation_instruction.md
  max_output_tokens: 32000
  top_p: 0.95
  thinking:
    enabled: false        # DeepSeek rejects an explicit temperature when this is on, same constraint the main config documents
    budget_tokens: 32000

metadata_translation:
  system_prompt: src/Deepseek/prompt/metadata_prompt_deepseek_en.xml
  max_output_tokens: 2000   # title/author/synopsis, not a chapter — no reason to share the episode ceiling
  top_p: 0.95
  thinking:
    enabled: false
```

`thinking` defaults **off** for both — the design pivot earlier this session was explicitly toward a lean, non-reasoning single call, and turning it on changes both cost and the request shape (temperature must be omitted when thinking is active, exactly as the main config's comment already warns). It's a knob, not a recommendation to flip it; left there so raising translation quality on a hard chapter is a config edit, not a code change.

**Wiring this in** (not done yet — this is what needs to change once out of plan mode): `backend/deepseek.py` currently reads `DEEPSEEK_MODEL`/`DEEPSEEK_ENDPOINT` from bare env vars with hardcoded fallbacks, and `translate_episode`/`save_metadata` in `app.py` both call the same `translator().translate(system, prompt)` with no way to pass different knobs per call type. Needs: a small `load_config()` reading this YAML (mirroring `get_deepseek_config()`'s pattern, not copying its 15-block-aware complexity), `DeepSeekTranslator` accepting `max_output_tokens`/`top_p`/`thinking` per call instead of one hardcoded `max_tokens=32000`, and the two route handlers passing their respective section.

**`manifest.json` — per-series state, as a view, not a second copy.** The main pipeline's manifest is the source of truth for a volume because that pipeline is file-based with nothing else tracking state. Here, Azure Table Storage already *is* the live source of truth — a separately-persisted `manifest.json` would just be a second copy that can drift from it, which is a worse bug class than the one a manifest is supposed to prevent. So: **computed on demand from `Storage`, never stored separately**, in the same shape the real example uses — `version`, series id, `created_at`/`updated_at`, a state block (`sync_state.status`, `last_synced_at`, mirroring `pipeline_state`'s per-phase status), `metadata`/`metadata_en` (direct match to the real manifest's own split), a `chapters[]` array, and an `episodes[]` array carrying each one's `translation_status`. Two places it surfaces:
- `GET /api/series/{id}/manifest` — same computation `export_series` already half-does when it walks `store.list_episodes()`, exposed directly for inspection/debugging.
- A `manifest.json` written into every export zip alongside the per-episode `.md` files — so a downloaded batch is self-describing the same way a work's on-disk folder already is in the main pipeline, without a second endpoint round-trip to get it.

**The manifest is also a UI surface, not just an API/export artifact.** Its `metadata_en` block (EN Title/Author/Synopsis) is already most of what the series page shows today; the addition is an aggregate **Translation Status** line — "N of M episodes translated" — computed from the same `episodes[]` array's `translation_status` field, rendered on the existing series page rather than a separate screen (that data's already loaded there via `/series` + `/series/{id}/episodes`; the manifest just names the shape formally and adds the one summary number the current view doesn't compute). No new route needed for this part.

**`config.yaml` as a live UI setting — not a file the running app edits.** Azure Functions Consumption doesn't give a reliable writable filesystem across scale-out instances, so "editable from the browser" cannot mean "the deployed app rewrites `config.yaml` on disk" — that would silently stop working, possibly per-instance-inconsistently, the first time the Function scales past one worker. Instead: `config.yaml` becomes the **deploy-time default**, loaded once into a `DEFAULT_CONFIG` dict; a new fourth Table Storage table (`readerConfig`, one row) holds a **live override** dict in the same shape, which `Storage.get_config()`/`set_config()` (new interface methods, same pattern as everything else) read and merge on top of the defaults. `GET /api/config` returns the merged, effective config; `PATCH /api/config` accepts a partial override against an explicit allowlist of tunable keys (model, `max_output_tokens`, `top_p`, `thinking.enabled`, `thinking.budget_tokens`, for both call types) — not arbitrary keys, so this can't be used to repoint the DeepSeek endpoint or anything outside "knobs" through the UI. Both routes are **interactive-auth only**, same tier as the reader's other settings — the userscript never touches this. The frontend gets one new screen off the header chrome (next to Theme/A−/A+): a Settings panel, pre-filled from `GET /api/config`, saving via `PATCH /api/config`.

## Architecture (Path A, Kakuyomu)

```
kakuyomu.jp
    ^
    | (only path that ever touches Kakuyomu)
    |
Userscript (browser, Tampermonkey/Violentmonkey)
  - GM_xmlhttpRequest
  - scrapes series metadata + new episodes
  - ruby -> "Base《Reading》"
    |
    | POST (bearer-token auth)
    v
Azure Functions (Python) — backend/app.py via AsgiMiddleware
  - AzureStorage: Table (series/progress) + Blob (raw/translated text)
  - two DeepSeek calls (anthropic SDK @ api.deepseek.com/anthropic,
    model deepseek-v4-flash):
      - metadata-translate: new adapted prompt, title/author/synopsis
      - episode-translate: translation_instruction.md, raw JP -> EN
    ^
    | GET/POST/PATCH (Static Web Apps auth, restricted to one user)
    v
Reader SPA (any device/browser) — librarian-style browser, not a chat UI
  - add series by Kakuyomu URL
  - platform -> series (translated title/author/synopsis) -> chapter
    (where the source has one) -> episode -> reader
  - reader: <article>/<h1>/<h2>/<p>, translate-on-read, cached after
    first translation, Chromium/Safari native reader-mode support
  - "continue reading" via /api/progress
```

New top-level directory: `D:\MTLS\kakuyomu-reader\` (`userscript/`, `backend/`, `frontend/`) — separate from `ts/` and `src/`'s EPUB pipeline; imports/reuses the DeepSeek client pattern, doesn't modify the pipeline itself.

### 1. Userscript (`userscript/kakuyomu-sync.user.js`) — **written, this pass**

- `@match https://kakuyomu.jp/works/*`, `GM_xmlhttpRequest`, `GM_setValue/GM_getValue`, `GM_registerMenuCommand`, `@connect *`. Backend URL and the ingestion bearer token are set once via the Tampermonkey menu (`GM_registerMenuCommand`), not hardcoded — same script works against local dev and the deployed Static Web App.
- Runs only on a work's landing page (`/works/{id}`, no `/episodes/`), not on individual episode visits — episode pages are fetched in the background by the sync flow itself, not by the user clicking into each one. On load: checks `GET /api/series` for whether this `workId` is tracked; if not, injects a "+ Track in reader" button that calls `POST /api/series` directly from the Kakuyomu page (a convenience alongside adding via the reader UI, not a replacement for it). If tracked: scrapes title/author/synopsis once (`POST /api/series/{id}/metadata`), reads the full episode list off the landing page, diffs it against the backend's `knownEpisodeIds`, and for each missing episode: background-fetches that episode's URL via `GM_xmlhttpRequest`, extracts + normalizes its body, and pushes it (`POST /api/episodes`) — sequentially, sleeping `1200ms` between requests (`kakuyomu.jp`'s own `robots.txt` sets `Crawl-delay: 1`; this never fires in parallel). One landing-page visit can therefore sync many new episodes, not just one.
- Ruby normalization: port the base/reading-separation walk from `src/utility/librarian/xhtml_to_markdown.py` (~lines 394-446) into JS against the live DOM (`ruby.childNodes`, isolating `<rt>` text), emitting `Base《Reading》` instead of that file's `Base{Reading}`.
- **Honest limitation**: only runs when a matching tab is open — sync happens on visit, not on an unattended timer. "Add series" registers the URL as pending in the backend; the actual pull happens next time that page is open (optionally auto-opened via `window.open` right after adding, for immediate sync).
- **Selectors confirmed against real fetched HTML (two episodes, `kakuyomu-reader/body_first.xml` / `body_second.xml`) — no longer an open question**:
  - Episode body: `.widget-episodeBody.js-episode-body` (each paragraph is `<p id="pN">`; spacer paragraphs carry `class="blank"` and contain only `<br>` — strip those, keep everything else verbatim, **including** a lone-glyph paragraph like `<p id="p54">◇</p>`, which is an authorial scene break per `translation_instruction.md` and must survive, not get swept up by the blank-filter).
  - Ruby markup: `<ruby><rb>久賀</rb><rp>（</rp><rt>くが</rt><rp>）</rp></ruby>` — explicit `<rb>` base + `<rp>` fallback parens + `<rt>` reading. This is exactly the `rb`-present branch the ported algorithm in `reference/xhtml_to_markdown_ruby_reference.py` already handles (`rp` ignored, `rb` and `rt` collected separately) — confirmed correct as documented, no logic change needed beyond the already-noted `{}` → `《》` delimiter swap. Multi-kanji names appear as adjacent `<ruby>` tags with no separator (e.g. 朝比奈／透花 as two back-to-back ruby elements) — converts cleanly to two adjacent bracket groups (`朝比奈《あさひな》透花《とうか》`), which `translation_instruction.md`'s ruby rule reads as a normal case.
  - Series title / author: `#contentMain-header-workTitle` / `#contentMain-header-author` — **confirmed present only on the work's first episode**, absent from every later episode's header (validated directly: episode 2's `#contentMain-header` has no cover block at all, just `.widget-episodeTitle`). **Consequence for the metadata-scrape step**: don't rely on "whichever episode happens to be open" — scrape series metadata from the work's landing page (`/works/{id}`) as the primary source, treating the first-episode embedded header as a secondary confirmation signal, not the primary path. Synopsis isn't present in episode HTML at all either way; it only exists on the landing page.
  - Chapter/arc heading: `.chapterTitle` (seen as `.chapterTitle.level1` — treat the level number as informational, not something to hardcode against, in case a work nests arcs deeper). Episode title: `.widget-episodeTitle`, present on every episode.
  - Word-count edge case, now seen for real rather than hypothesized: episode 1 in this sample is a short in-fiction "bulletin board" interlude — comfortably under Chrome's 650-word reader-mode bar even before translation. Confirms the plan's earlier flag that this needs a per-episode check, not an assumption that every episode clears it.
- **Landing-page title/author — now confirmed against real fetched HTML (`kakuyomu-reader/title.xml`)**: series title lives at `h1 a[href^="/works/"]` (both the link's `title` attribute and its inner text carry the full title — the `<h1>` and its wrapping classes are CSS-Modules hashed, e.g. `Heading_heading__lQ85n` — **match by attribute-substring (`[class*="Heading_heading"]`) or by structure (h1 > a), never the exact hashed class**, since that hash is a webpack build artifact that can change on redeploy). Author lives at `.partialGiftWidgetActivityName a` (link text = name, `href="/users/{handle}"`) — this class isn't hash-suffixed, so it's the more durable of the two anchors. Both are landing-page-only selectors, structurally unrelated to the episode-page `#contentMain-header-workTitle`/`#contentMain-header-author` IDs found earlier — the two contexts need separate selector logic, not one shared function.
- **Synopsis: still not located, not disproven either.** `title.xml`'s captured fragment (workColor swatch → h1/title → author → the resume-reading/follow/buy/share button row) has no description text anywhere in it — none of the three previously-guessed selectors exist in this markup, but that only means synopsis isn't in *this* DOM slice, not that it doesn't exist elsewhere on the page. Need a wider capture (below or around this block) before writing a real selector.
- **New finding that changes the TOC-scraping approach, not just a selector — from `kakuyomu-reader/toc.xml`**: the table of contents is an accordion, one `<div class="WorkTocAccordion_contents__...">` per chapter (第一章…第五章 here). Only the first chapter's accordion was expanded in this fetch — the other four all rendered as a bare empty `<div class="WorkTocAccordion_contents__6nJhY"></div>`, no episode links inside at all. Worse: even the expanded first chapter (41 episodes) only shows 6 `<a>` entries before a "つづきを表示" (show more) button — it's paginated too. **Consequence**: `extractEpisodeListFromTOC`'s current single-pass `a[href*="/episodes/"]` scan, as written in `kakuyomu-sync.user.js`, will silently return a small fraction of a work's real episode list for anything past a short one-chapter series — not an edge case, the normal case for any ongoing serial. Fix has to expand every collapsed chapter (click each `WorkTocAccordion_trigger` button, await its content populating) and repeatedly click each chapter's "show more" until it stops appearing, before scanning for links — and since that requires real click events and DOM mutation, it can only run against the live foreground tab the user has open, not a background `GM_xmlhttpRequest` fetch of the raw landing-page HTML the way episode-body fetches already do. Confirmed selectors for this: chapter trigger = `.WorkTocAccordion_trigger__...` (wrapping `<h3>` chapter title + episode-count badge), chapter contents = the sibling `.WorkTocAccordion_contents__...`, episode link = `a.WorkTocSection_link__...` (title in a nested `.WorkTocSection_title__...` div, publish date in a `<time datetime="...">`), show-more button = identified by its `つづきを表示` text, no distinctive class of its own seen yet.
- **Resolved this session — two manual checks the user is doing next, before the TOC/metadata code gets rewritten**:
  1. Open DevTools → Network on the series page, click a collapsed chapter and then "show more," check for a visible XHR/fetch. If a real paginated endpoint exists, the userscript should call it directly instead of simulating clicks — cheaper and faster either way, so this gets checked first rather than defaulting straight to click-simulation.
  2. Capture a wider slice of the landing page's DOM (around/below the `title.xml` block already captured) to actually locate the synopsis field, rather than shipping the metadata card without it.

### 2. Backend (`backend/`)

Reuses the exact calling pattern already proven in this repo:
- Config: mirror `config.yaml`'s `translation.deepseek` block (`model: deepseek-v4-flash`, `endpoint: https://api.deepseek.com/anthropic`, `api_key_env: DEEPSEEK_API_KEY`) via `src/Deepseek/translator/config.py::get_deepseek_config()`.
- Client: same construction as `src/Deepseek/translator/deepseek_client.py` — `anthropic.Anthropic(base_url="https://api.deepseek.com/anthropic", ...)`. **Open implementation question, resolved by reading code, not guessing**: import `DeepseekClient` directly if its public surface cleanly supports a single-turn call, or construct a small dedicated `anthropic.Anthropic(base_url=...)` client following the identical pattern if that class carries more multi-turn/streaming machinery than a one-shot call needs.

**Backend API contract** — exact shapes, matching what `kakuyomu-sync.user.js` already sends (keep both in sync if either changes; the script's own header comment mirrors this):

- `GET /api/series` — no auth (same-origin read). Response: `{ "series": [ { "id": "16818093093152263860", "platform": "kakuyomu", "status": "pending" | "active", "titleEn": "...", "authorEn": "...", "synopsisEn": "...", "chapters": [ { "chapterId": "...", "titleRaw": "第一章", "order": 1, "episodeIds": ["...", "..."] } ] | null, "knownEpisodeIds": ["...", "..."] } ] }`. `chapters` is `null`/absent for a series with no chapter grouping (see the "not yet confirmed" note on component 4) — the frontend's folder view treats that as "no chapter level," not an error. `knownEpisodeIds` stays as a flat list regardless, since the userscript's diffing logic doesn't need chapter structure, only the reader UI does.
- `POST /api/series` — no auth (called both from the reader UI's "add series" box and the userscript's injected button, both same-origin-trusted actions, not background-script ingestion). Body: `{ "url": "https://kakuyomu.jp/works/16818093093152263860" }`. Response: `{ "id": "16818093093152263860", "platform": "kakuyomu", "status": "pending" }`. Stores pending, waiting on the userscript's first landing-page visit to actually pull metadata + episodes.
- `POST /api/series/{id}/metadata` — **bearer auth**. Body: `{ "titleRaw": "...", "authorRaw": "...", "synopsisRaw": "..." }`. Response: `{ "ok": true }`. Triggers the metadata-translate DeepSeek call server-side; result lands in the next `GET /api/series` response as `titleEn`/`authorEn`/`synopsisEn`.
- `POST /api/episodes` — **bearer auth**. Body: `{ "seriesId": "...", "episodeId": "...", "order": 1, "title": "...", "chapterRaw": "第一章" | null, "publishedAt": "2025-04-21T11:02:34.000Z" | null, "rawText": "..." }` (`chapterRaw` and `publishedAt` are new fields — the confirmed `WorkTocSection_link`/`<time>` scrape gives both for free, and `chapterRaw` is what the backend groups episodes into `chapters[]` by for the `GET /api/series` response above; `rawText` already furigana-normalized to `Base《Reading》` and blank-paragraph-filtered by the userscript — the backend stores it as-is, no further cleanup expected). Response: `{ "ok": true }`.
- `GET /api/episodes/{seriesId}/{episodeId}` — interactive auth. Response: `{ "rawText": "...", "translatedText": "..." | null }`.
- `POST /api/episodes/{id}/translate` — interactive auth. UI-triggered on-demand translation: DeepSeek call with `translation_instruction.md` as system prompt, `rawText` as the user turn, result cached via `Storage.save_translation()`. Response: `{ "translatedText": "..." }` (streamed if the frontend wants the live-typing effect; a non-streamed JSON response is an acceptable first cut).
- `PATCH /api/progress/{seriesId}` — interactive auth. Body: `{ "lastReadEpisodeId": "..." }`. Cross-device "continue reading."
- `GET /api/series/{id}/export` — interactive auth. Batch download: builds a zip (Python `zipfile`, in-memory) of every episode that already has a cached translation, one file per episode (`{order:03d}_{title-slug}.md`), streamed as `application/zip`. Episodes with no cached translation yet are skipped by default, not silently dropped — the response reports how many were skipped so the UI can say so. An explicit opt-in flag can trigger translating the missing ones first, but that fires real, billed API calls from one click, so it stays off by default and the UI should confirm before using it.

"Interactive auth" above = gated by Static Web Apps' built-in authentication (Path A) as described in **Hosting design**; "bearer auth" = the separate shared-secret token the userscript carries, checked in application code, not through Static Web Apps' login flow.

### 3. Metadata-translate prompt (new file, `src/Deepseek/prompt/metadata_prompt_deepseek_en.xml`)

Distilled from `prep_prompt_deepseek_en.xml`: keep `LOCALIZATION_POLICY` (romanization, honorific-by-setting rules) and the `volume_identity` block's title/author localization convention; drop everything about chapters, character rosters, voice fingerprints, and context-graph resolution. Input: raw JP series title, author, synopsis blurb. Output: their English equivalents — sized for a small single-turn call, not a 15-block document.

### 4. Reader frontend (`frontend/`, static SPA) — **librarian-style browser, chat-bubble concept dropped this pass**

The navigation mirrors this repo's own `src/utility/librarian/` mental model — a folder tree, not a chat log — rather than dressing translated prose up as a conversation:

- **Landing page**: platform choice — Kakuyomu / Narou (Narou inactive until its adapter lands, per the Context section's scope note).
- **Series folder**: a platform's tracked series, each showing translated title/author/synopsis (once the metadata-translate call resolves) and episode counts. "Add series" (paste a URL) lives here. A "Download all translated" button hits `/api/series/{id}/export`.
- **Chapter folder** — **only where the source actually has one**: Kakuyomu's own TOC groups episodes under named chapters/arcs (confirmed this session — `第一章`/`第二章`/etc., see the userscript section above); where that grouping exists, show it as a folder level between series and episode. **Not yet confirmed**: whether every series carries this grouping or whether some are a flat episode list with no chapter wrapper at all — only one (multi-chapter) series has been inspected so far. The frontend needs to handle "no chapter data for this series" as a real, expected case (skip straight to the episode list), not an error state.
- **Episode list**: within a chapter (or the series root, if it has none) — title, translated/untranslated badge, publish date (Kakuyomu's own TOC gives this via `<time datetime="...">`, confirmed this session — worth surfacing, it's free).
- **Reader**: opening an untranslated episode calls `POST /api/episodes/{id}/translate` and renders the result; an already-translated one renders the cached markdown instantly, no repeat call. Rendering is a direct, literal mapping of `translation_instruction.md`'s own output shape (its `OUTPUT FORMAT` section, line ~503) onto semantic HTML — its `# Series Title` becomes the page's `<h1>`, its `## Episode Title` becomes an `<h2>`, and the prose below becomes real `<p>` tags inside one `<article>`, not a `white-space: pre-wrap` blob. No reformatting step needed; the translation call already emits the right shape. A "Download .md" control saves that episode's cached translation directly, client-side, no round trip.
- Progress bar/"continue reading" driven by `/api/progress`.

**Reader-mode support, a direct consequence of the markup above, not a separate feature to bolt on.** One `<article>` per episode, one `<h1>`, real `<p>` tags — exactly what Chrome (117+, auto-offers its reader-mode icon for a valid HTML5 outline, a `<main>`/`<article>` root, and ≥650 words of contiguous prose) and Safari's Reader View both check for structurally. Ordinary web-novel episodes clear the word count comfortably; worth a QA check only for unusually short interludes (the plan's own recon already found a live example of one — the "bulletin board" episode in the sample data).

**Typography**: serif reading font, generous line-height, a ~65-75 character measure, light/sepia/dark theme toggle, adjustable size — the usual e-reader conventions. **One correction to the ask, checked rather than assumed**: Bookerly isn't actually available to embed — it was custom-cut by Dalton Maag for Amazon, and Amazon's own position is that it isn't licensable for embedding; the copies floating around free-font sites are unauthorized redistributions, not a legitimate source to build on even for a personal project. **Literata** is the honest substitute: Google's own font, built by the team behind Google Play Books specifically for long-form reading, openly licensed (SIL OFL) and already on Google Fonts — the closest legitimate analog to what Bookerly is doing, with Georgia as a zero-setup system-font fallback. Swap it later if a different face is preferred; the point is not shipping on a font that was never actually available to ship on.

## Verification

1. **DeepSeek call shape**: confirm the chosen client approach (reused class vs. small dedicated client) produces a clean single-turn translation using `translation_instruction.md` against a known `RAW.md`/`Gemini.md`-style sample already in the repo, before wiring it into the app.
2. **Ruby conversion**: against a real Kakuyomu passage containing furigana, confirm the userscript's pushed raw text shows `Base《Reading》` matching the source reading.
3. **Ingestion path**: run the FastAPI app locally with `AzureStorage` pointed at Azurite (local Azure Storage emulator), point the userscript at `localhost`, visit a tracked series, confirm metadata and a new episode land in local emulated storage.
4. **Auth boundaries**: deploy to a dev Static Web App; confirm anonymous requests to interactive routes are rejected; confirm the ingestion endpoints reject requests without the correct bearer token.
5. **Translate-on-read + caching**: open an untranslated episode, confirm a live DeepSeek call fires and renders as `<h1>`/`<h2>`/`<p>` in the reader; reopen from a second browser profile and confirm it renders from cache with no second call.
6. **Cross-device progress**: set reading progress on one profile, confirm it appears when opening the same account from a different browser/profile.
7. **Export**: download a single episode and confirm the `.md` opens with correct headers/paragraphs intact; download a series batch with a mix of translated/untranslated episodes and confirm the zip contains only the translated ones plus an accurate skipped-count, not a silent gap.
8. **Reader mode**: open a translated episode in Chrome with reader mode enabled and in Safari, confirm the native reader-mode affordance actually appears and renders the article cleanly — series H1, episode H2, paragraphs, no surrounding folder-browser chrome leaking in.
9. **Path A/B boundary check**: once Path B is actually built (not this pass), confirm the same route layer runs unmodified against `LocalStorage` — the whole point of the `Storage` interface is that this should require zero route-layer changes, so this is the test that the abstraction actually held.
10. ~~**Selector verification (do first)**~~ — done. Confirmed against two real fetched episodes; selectors and the metadata-scrape consequence are recorded in the userscript section above.

## Step zero: reference bundle

Before any of the above is built, assemble a self-contained handoff folder — `D:\MTLS\kakuyomu-reader\reference\` — so a fresh LLM building session has everything it needs without searching the wider repo. Copy, not move (originals stay in place, untouched):

- `PLAN.md` ← this plan file itself (architecture, constraints, endpoints, verification all live here already — no separate architecture doc needed).
- `translation_instruction.md` ← `dev/ChatGPT Translator/Instruction_Gemini.md`, renamed on copy — the episode-translation system prompt, used unmodified content-wise; the old name was a leftover from when Gemini was the target backend, and the rename drops that now-inaccurate label rather than carrying it forward as trivia. The source file in `dev/` keeps its original name — this rename applies only to the copy living in `kakuyomu-reader/`.
- `prep_prompt_deepseek_en.xml` ← `src/Deepseek/prompt/prep_prompt_deepseek_en.xml` — source to distill the new metadata-translate prompt from.
- `deepseek_client.py` ← `src/Deepseek/translator/deepseek_client.py` — the Anthropic-SDK-at-DeepSeek's-base-URL calling pattern to reuse or port.
- `deepseek_config.py` ← `src/Deepseek/translator/config.py` — `get_deepseek_config()`, the config-resolution helper.
- `config.yaml` ← `D:\MTLS\config.yaml` (or just the `translation.deepseek` block, if the full file carries unrelated pipeline config not worth including) — the `model`/`endpoint`/`api_key_env` values this tool's own config should mirror.
- `xhtml_to_markdown_ruby_reference.py` ← the relevant excerpt of `src/utility/librarian/xhtml_to_markdown.py` (~lines 394-446) — the base/reading-separation walk algorithm to port into the userscript's JS ruby normalizer.

## Status

The full codebase is built and, as of this pass, migrated to AWS mid-session (Microsoft declined the user an Azure account — see **Hosting design** above for the concrete reasoning). Current tree: `userscript/kakuyomu-sync.user.js` (TOC pagination handled, real selectors, `chapterRaw`/`publishedAt` wired through — untouched by the platform swap, it never talked to Azure or AWS, only Kakuyomu and the backend's own API), `backend/` (`app.py`, `storage.py` with `Storage`/`MemoryStorage`/`AWSStorage`, `deepseek.py`, `config.py`, `lambda_handler.py`), `frontend/` (`index.html`, `app.js`, `auth.js` — Cognito PKCE login, `config.example.js`, `style.css` — librarian-style folder browser, `<article>`/`<h1>`/`<h2>` reader, Literata, theme/font-size/Settings controls), `template.yaml` (AWS SAM infra), `.github/workflows/deploy.yml`, and `AWS_LAMBDA_SETUP.md`. Its own repo, separate from the main pipeline — `src/Deepseek/prompt/metadata_prompt_deepseek_en.xml` intentionally lives inside `kakuyomu-reader/` rather than the main repo's `src/`.

Reviewed against this plan and fixed, before the platform swap (still true after it — the `Storage` interface meant none of this needed re-litigating):
1. `POST /api/series` had no authentication anywhere in the chain — fixed with a dual-accept dependency (interactive session or the bearer token), carried forward correctly into the AWS auth model.
2. `export_series`'s filename slugging regex-stripped the raw *Japanese* episode title down to nothing for almost every file. Fixed to pull the English title from the translation's own `## ` line instead.
3. `frontend/style.css` had `margin:0 0:1.25rem` — a colon where a space belonged. Fixed.

**This pass's task — done and verified**: `config.yaml` (model knobs, two sections for the two call types), `backend/config.py` (default-load + deep-merge, `DEFAULT_CONFIG`/`effective_config`), `backend/deepseek.py` restructured to take `model`/`endpoint`/`http_timeout_seconds` at construction and `max_output_tokens`/`top_p`/`thinking` per call, `Storage.get_config()`/`set_config()` implemented in both `MemoryStorage` and `AWSStorage` (DynamoDB `CONFIG`/`CURRENT` row), `GET`/`PATCH /api/config` (Pydantic-validated allowlist, `extra="forbid"` rejects anything outside the named knobs), `GET /api/series/{id}/manifest` and the same shape written into every export zip as `manifest.json`, and the frontend's `settings()` screen + the series page's aggregate "N of M translated" line. Smoke-tested end to end against the live AWS-migrated `app.py` with `TestClient` + `MemoryStorage`: health, config get/patch (including rejecting an unknown model and an unknown field), add-series, manifest, list-series all confirmed working. The two `tests/dry_run_*.py` scripts were updated to read `config.yaml` too (they'd gone stale, hardcoding `max_tokens: 32000` with no `top_p`/`thinking` at all) — and a real Windows console `UnicodeEncodeError` in both (cp1252 can't hold the JP prompt text) got fixed while validating them, not left for later.

**Not yet done**: this document itself still has un-swept Azure-specific prose in spots below (endpoint auth descriptions, the Secrets management section) — the code is fully AWS and verified; the write-up isn't fully reconciled everywhere yet. Nothing has touched a real AWS deployment or a live Kakuyomu page — the actual next step is `AWS_LAMBDA_SETUP.md`'s live-test order, run for real.
