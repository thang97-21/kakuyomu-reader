# Frontend overhaul plan

Scope: `frontend/` only. The backend is feature-complete for a single-reader app;
this plan adds **no new API routes** and changes no Python except where explicitly
noted (there is one such note, and it is a deployment step, not a code change).

Baseline commit: `332cc6f` (worktree clean at time of writing). Deployed stack:
`kakuyomu-reader` / `ap-southeast-1`, SPA at the CloudFront `SiteUrl`.

---

## 0. Prerequisite: split `app.js` into modules

`frontend/app.js` is 102 lines because every function was compressed onto one line.
That was defensible for five views. It will not survive six new subsystems — four of
the features below need state that currently lives inside a single function closure.

`frontend/index.html:3` already loads the entry point as `<script type="module">`, so
native ES modules work today with **no bundler and no build step**. Files stay static
uploads to the site bucket exactly as they are now.

```
frontend/
  app.js            entry: boot auth, mount router
  api.js            fetch wrapper + one function per endpoint
  router.js         route table, scroll restoration
  prefs.js          reader preferences <-> localStorage
  views/
    library.js  series.js  reader.js  settings.js
  ui/
    chrome.js   search.js   queue.js
```

Do this first. Everything else assumes it.

---

## 1. Translation: on demand, and in batches

### 1.1 The latent bug in on-demand translation

`frontend/app.js:78` fires `POST /api/episodes/{s}/{e}/translate` and awaits the
response as if it were the source of truth.

- Lambda timeout is **120s** (`template.yaml:13`, `Globals.Function.Timeout`).
- API Gateway HTTP API caps an integration at **30s**, and that cap is not
  configurable.

So an episode that takes 45 seconds to translate shows the reader an error **while
the Lambda completes successfully and writes the result to S3**. The failure is
cosmetic and the retry is wasted spend.

**Fix (no backend change):** treat the POST as a *trigger*, not a result.

1. Fire the POST, render a translating state with an elapsed-time counter.
2. Poll `GET /api/episodes/{s}/{e}` on an interval until `translatedText` is non-null.
3. If the POST rejects with a 504/timeout, **do not surface an error** — keep polling.
   Only a genuine 4xx (404, 401) or a poll that exceeds the Lambda's own 120s ceiling
   is a real failure.

Verify the 30s figure once against CloudWatch logs for `ReaderFunction` before
relying on the exact number; the behaviour (browser gives up, Lambda does not) holds
regardless of the precise value.

### 1.2 Background batches — already built, badly surfaced

The scheduled sweep (`backend/sweep_handler.py`, `auto_translate` in `config.yaml:80`)
works and is off by default. Its controls are buried in Settings and its scope is
**global across all tracked series**, not per-series.

Surface it on the series page as a backlog strip:

- `112 of 118 untranslated` progress bar, computed from the `translated` flag already
  returned by `GET /api/series/{id}/episodes`.
- Enable toggle + batch size, both reading and writing the same `/api/config` fields
  the Settings screen uses.
- **Label it honestly as global.** Placing a global control on a series page implies
  per-series scope; the copy must say otherwise.

### 1.3 Foreground batches — a client-side queue

A "Translate next N" button on the series page running a **strictly sequential**
loop over untranslated episodes, oldest-first, each iteration using the on-demand
path from 1.1. Visible queue, cancel button.

Sequential is a correctness requirement, not a preference: `ReaderConversation`
maintains one ordered transcript per series with checkpointing. Concurrent calls for
the same series corrupt that context.

Honest caveat to display in the UI: this runs only while the tab is open. That is the
trade against the background sweep, which does not.

### 1.4 Explicitly rejected: a batch endpoint

Do **not** add `POST /api/series/{id}/translate-batch`. It sits behind the same 30s
integration ceiling, cannot outrun it, and buys nothing the client loop does not
already provide — at the cost of a new authenticated route to maintain.

### 1.5 Deployment prerequisite

`SweepFunction` still has **no `DEEPSEEK_API_KEY`** environment variable
(`AWS_LAMBDA_SETUP.md:28-33` — `Globals` only propagates variables it lists).
Shipping the batch UI before setting it delivers a switch that throws.

---

## 2. Dark mode

Current: a three-way cycle (`'' | sepia | dark`) on a button labelled `Theme`
(`frontend/app.js:11`) that gives no indication of the current state.

- Replace the mystery cycle with a control that **shows the active theme** — glyph
  plus an accessible label.
- Honour `prefers-color-scheme` when `localStorage.theme` is unset. Dark-preferring
  users currently get cream paper on first load.
- Add `color-scheme: dark` to the dark token block so scrollbars and native form
  controls follow the theme. Without it, inputs render light-mode on a dark page.

### Two real bugs in `frontend/style.css`

- `.error{color:#a3261a}` is a fixed dark red on a `#1b1a18` dark background —
  effectively illegible, and every error path in the app uses this class.
- `button{color:#fff}` hardcodes white against a themed `--accent`.

Both must become theme tokens, not literals.

---

## 3. EPUB-grade typography

What an EPUB reader offers, against what exists today:

| Control | Today |
| --- | --- |
| Font family | none |
| Font size | present, **broken** |
| Line height | fixed at 1.75 |
| Margin / measure | `--measure:72ch`, not adjustable |
| Justification + hyphenation | none |
| Paragraph indent vs. spacing | none |
| Theme | present |

**The broken one:** `frontend/app.js:12-13` writes `documentElement.style.fontSize`,
and `wireChrome` persists only `theme`. Font size therefore resets on every page load
and always has.

**Fix:** one `prefs` object in `localStorage` — `{theme, fontFamily, fontScale,
lineHeight, measure, justify, paraStyle}` — applied as CSS custom properties on
`:root`. `style.css` is already token-driven, so this is mostly wiring, not a rewrite.

If justification is enabled it must ship with `hyphens: auto` and `lang="en"` on the
article element. Justified text without hyphenation produces rivers of whitespace,
which is worse than ragged-right.

---

## 4. Hash routing

`render()` (`frontend/app.js:100`) is a chain of `if`s that re-fetches `/api/series`
on every navigation and replaces `innerHTML` wholesale.

Observable consequences:

- Back-navigation from an episode lands at the **top** of a 118-row list.
- `parts[1]` / `parts[2]` are unguarded, so a malformed hash throws into the generic
  error view.
- No not-found route.

Replace with:

- A route table of `[pattern, handler]` pairs with guarded parameter extraction.
- Per-hash scroll positions in `sessionStorage`, restored on return.
- A session-cached series list so back-navigation does not re-hit the API.
- An explicit not-found view.

---

## 5. Chapter search

The cheapest item on this list. `GET /api/series/{id}/episodes`
(`backend/app.py:246-258`) already returns `episodeId`, `order`, `chapterRaw`,
`publishedAt`, `translated`, and `title` — and `title` is **already the English
title** once translated, via `_translated_title` (`backend/app.py:339`).

Search is therefore a client-side filter over data the page has already fetched.
No endpoint, no index, no backend work.

- Filter across episode title and `chapterRaw`.
- Filter chips for translated / untranslated.
- `/` focuses the field.

---

## 6. Reading controls

### 6.1 The gap not on the original list

**There is no next-episode navigation.** `reader()` (`frontend/app.js:80`) offers
"← Episodes", Retranslate, and Download — nothing more. Reading chapter 12 after
chapter 11 requires navigating back to a 118-row list and re-finding your place.

For a serialised web novel this is the single most damaging omission in the
application, and it costs roughly fifteen lines: the episode list is already ordered,
so prev/next is an index lookup.

### 6.2 Menu behaviour

- Chrome auto-hides while reading; click the centre of the page or press `m` to
  toggle it back.
- Thin progress bar showing position within the episode.
- Keyboard: `←`/`→` episode navigation, `t` theme, `/` search, `Esc` back to the list.
- Save scroll position per episode so reopening resumes where reading stopped.
  This is distinct from `PATCH /api/progress/{id}`, which records only the last
  episode *opened*, not the position within it — keep the within-episode offset local.

---

## Sequencing

| Phase | Contents | Rationale |
| --- | --- | --- |
| 1 | Module split + `prefs.js` (§0, §3 storage layer) | Nothing else is clean without it |
| 2 | Reader: next/prev, menu, typography, dark-mode fixes (§2, §3, §6) | The surface touched every session |
| 3 | Routing + search (§4, §5) | Pure client-side, no spend risk |
| 4 | Batch UI (§1.2, §1.3) | Last — the only phase that can spend money when it misbehaves |

Set `DEEPSEEK_API_KEY` on `SweepFunction` and confirm one live sweep run before
starting phase 4.

Two of the six requested features — search (§5) and on-demand polling (§1.1) — require
no backend change at all. The remainder is CSS and state management. This is a scoped
overhaul, not a rewrite.

---

## Out of scope

Deliberately excluded, and the reason:

- **A batch translation endpoint** — §1.4.
- **A build step / framework / bundler** — the app is five views and ships as static
  files behind CloudFront. A toolchain here is cost without benefit.
- **Multi-user features** — one Cognito account by design
  (`AWS_LAMBDA_SETUP.md:56-62`). Sharing, comments, and per-user preference sync all
  assume a second reader who does not exist.
- **Offline / service worker** — real work, and the reader already caches translated
  Markdown in S3. Revisit only if offline reading becomes an actual requirement.
