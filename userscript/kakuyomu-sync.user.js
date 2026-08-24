// ==UserScript==
// @name         Kakuyomu Sync (personal reader)
// @namespace    kakuyomu-reader
// @version      0.1.0
// @description  The only thing in this project that ever talks to kakuyomu.jp. Scrapes tracked series metadata + new episodes from the user's own browser session, normalizes furigana to Base《Reading》, pushes raw text to the personal reader backend. No unattended polling — runs only when a matching tab is open.
// @match        https://kakuyomu.jp/works/*
// @grant        GM_xmlhttpRequest
// @grant        GM_setValue
// @grant        GM_getValue
// @grant        GM_registerMenuCommand
// @connect      *
// ==/UserScript==

(function () {
  "use strict";

  // ---- Config: backend URL + ingestion bearer token, set once via the
  // Tampermonkey menu (Tampermonkey icon -> this script -> the two commands
  // below). Never hardcoded, since the backend URL differs between local dev
  // (Azurite/localhost) and the deployed Static Web App.
  const CFG_BACKEND_URL = "kr_backendUrl";
  const CFG_BEARER_TOKEN = "kr_bearerToken";
  const CRAWL_DELAY_MS = 1200; // kakuyomu.jp robots.txt: Crawl-delay 1 (seconds); small buffer on top, never fired in parallel.

  function getBackendUrl() {
    return GM_getValue(CFG_BACKEND_URL, "");
  }
  function getBearerToken() {
    return GM_getValue(CFG_BEARER_TOKEN, "");
  }

  GM_registerMenuCommand("Configure backend URL", () => {
    const current = getBackendUrl();
    const next = prompt("Reader backend base URL (e.g. https://your-cloudfront-domain):", current);
    if (next !== null) GM_setValue(CFG_BACKEND_URL, next.trim().replace(/\/+$/, ""));
  });
  GM_registerMenuCommand("Configure bearer token", () => {
    const current = getBearerToken();
    const next = prompt("Ingestion bearer token (shared secret — must match the backend's config):", current);
    if (next !== null) GM_setValue(CFG_BEARER_TOKEN, next.trim());
  });

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  // ---- Backend API client -------------------------------------------------
  // Contract (mirrored in PLAN.md's "Backend API contract" section — keep both
  // in sync if either changes):
  //   GET  /api/ingest/series/{id}              -> { tracked: bool, knownEpisodeIds: [] }  (bearer auth — GET /api/series is Cognito-only, the SPA's route, not this script's)
  //   POST /api/ingest/series   { url }         -> { id, platform, status }              (bearer auth — distinct from the SPA's own /api/series, which needs its Cognito session instead)
  //   POST /api/series/{id}/metadata { titleRaw, authorRaw, synopsisRaw } -> { ok: true } (bearer auth)
  //   POST /api/episodes        { seriesId, episodeId, order, title, chapterRaw, publishedAt, rawText } -> { ok: true } (bearer auth)
  function apiRequest(method, path, body, useAuth) {
    const backendUrl = getBackendUrl();
    if (!backendUrl) {
      console.warn("[kakuyomu-sync] Backend URL not configured — Tampermonkey menu -> Configure backend URL.");
      return Promise.reject(new Error("backend url not configured"));
    }
    const headers = { "Content-Type": "application/json" };
    if (useAuth) {
      const token = getBearerToken();
      if (!token) {
        console.warn("[kakuyomu-sync] Bearer token not configured — Tampermonkey menu -> Configure bearer token.");
        return Promise.reject(new Error("bearer token not configured"));
      }
      headers["Authorization"] = `Bearer ${token}`;
    }
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method,
        url: backendUrl + path,
        headers,
        data: body ? JSON.stringify(body) : undefined,
        onload: (res) => {
          if (res.status >= 200 && res.status < 300) {
            try {
              resolve(res.responseText ? JSON.parse(res.responseText) : {});
            } catch (e) {
              resolve({});
            }
          } else {
            reject(new Error(`${method} ${path} -> HTTP ${res.status}: ${res.responseText}`));
          }
        },
        onerror: (err) => reject(err),
      });
    });
  }

  function fetchPage(url) {
    return new Promise((resolve, reject) => {
      GM_xmlhttpRequest({
        method: "GET",
        url,
        onload: (res) => {
          if (res.status >= 200 && res.status < 300) resolve(res.responseText);
          else reject(new Error(`GET ${url} -> HTTP ${res.status}`));
        },
        onerror: (err) => reject(err),
      });
    });
  }

  // ---- Ruby normalization ---------------------------------------------
  // Ported from src/utility/librarian/xhtml_to_markdown.py (~lines 394-446);
  // see reference/xhtml_to_markdown_ruby_reference.py for the original.
  // Same base/reading separation algorithm; emits Base《Reading》 instead of
  // that file's Base{Reading}. CONFIRMED against real Kakuyomu markup
  // (kakuyomu-reader/body_second.xml): explicit <rb> base, <rp> fallback
  // parens (ignored), <rt> reading — this is the branch actually exercised.
  function rubyToBracket(rubyEl) {
    const baseParts = [];
    const readingParts = [];
    rubyEl.childNodes.forEach((child) => {
      if (child.nodeType === Node.TEXT_NODE) {
        const text = child.textContent.trim();
        if (text) baseParts.push(text);
        return;
      }
      if (child.nodeType !== Node.ELEMENT_NODE) return;
      const tag = child.tagName.toLowerCase();
      if (tag === "rt") {
        const reading = child.textContent.trim();
        if (reading) readingParts.push(reading);
      } else if (tag === "rp") {
        // fallback parens — ignored, same as the ported Python original
      } else if (tag === "rb") {
        const text = child.textContent.trim();
        if (text) baseParts.push(text);
      } else {
        // other inline formatting inside <ruby> — treat as base text
        const text = child.textContent.trim();
        if (text) baseParts.push(text);
      }
    });
    const base = baseParts.join("");
    const reading = readingParts.join("");
    return base && reading ? `${base}《${reading}》` : base;
  }

  // ---- Extraction --------------------------------------------------------
  // CONFIRMED against real fetched episode HTML (body_first.xml / body_second.xml):
  //   - body container: .widget-episodeBody.js-episode-body
  //   - paragraphs: <p id="pN">; spacer paragraphs carry class="blank" and
  //     hold only <br> — dropped. A lone-glyph paragraph like <p>◇</p> has no
  //     "blank" class and is real content (an authorial scene break per
  //     translation_instruction.md) — must NOT be filtered, and isn't, since the
  //     filter keys on the class, not on visual shortness.
  function extractEpisodeBody(doc) {
    const container = doc.querySelector(".widget-episodeBody.js-episode-body");
    if (!container) {
      console.warn("[kakuyomu-sync] Episode body container not found (.widget-episodeBody.js-episode-body) — Kakuyomu markup may have changed since this was written.");
      return "";
    }
    const lines = [];
    container.querySelectorAll(":scope > p").forEach((p) => {
      if (p.classList.contains("blank")) return;
      let text = "";
      p.childNodes.forEach((node) => {
        if (node.nodeType === Node.TEXT_NODE) {
          text += node.textContent;
        } else if (node.nodeType === Node.ELEMENT_NODE && node.tagName.toLowerCase() === "ruby") {
          text += rubyToBracket(node);
        } else if (node.nodeType === Node.ELEMENT_NODE) {
          text += node.textContent;
        }
      });
      lines.push(text);
    });
    return lines.join("\n\n");
  }

  function extractEpisodeTitle(doc) {
    // CONFIRMED: .widget-episodeTitle, present on every episode.
    const el = doc.querySelector(".widget-episodeTitle");
    return el ? el.textContent.trim() : "";
  }

  function extractSeriesMetadata(doc) {
    // Landing-page selectors are structural because CSS-module suffixes are not stable APIs.
    // CONFIRMED against the real landing page (2026-08-24): the <a> sits inside
    // a <span> inside the <h1>, not a direct child — a descendant combinator is
    // required here. `h1 > a` silently matched nothing, which silently skipped
    // the whole metadata push (guarded on titleRaw being non-empty), with zero
    // console output — this is why "series never gets a translated title" had
    // no error to go looking for.
    const title = doc.querySelector('h1 a[href^="/works/"]') || doc.querySelector("#contentMain-header-workTitle");
    const author = doc.querySelector(".partialGiftWidgetActivityName a, #contentMain-header-author");
    // Confirmed in synopsis.xml under the visible "概要" section.
    const synopsis = doc.querySelector('[class*="CollapseTextWithKakuyomuLinks_collapseText"]');
    return {
      titleRaw: title ? title.textContent.trim() : "",
      authorRaw: author ? author.textContent.trim() : "",
      synopsisRaw: synopsis ? synopsis.textContent.trim() : "",
    };
  }

  function extractEpisodeListFromTOC(doc) {
    const links = Array.from(doc.querySelectorAll('a[class*="WorkTocSection_link"][href*="/episodes/"]'));
    const seen = new Set();
    const episodes = [];
    links.forEach((a) => {
      const match = a.getAttribute("href").match(/\/works\/(\d+)\/episodes\/(\d+)/);
      if (!match || seen.has(match[2])) return;
      seen.add(match[2]);
      const contents = a.closest('[class*="WorkTocAccordion_contents"]');
      const trigger = contents?.previousElementSibling?.querySelector('[class*="WorkTocAccordion_trigger"]');
      episodes.push({
        episodeId: match[2],
        title: a.querySelector('[class*="WorkTocSection_title"]')?.textContent.trim() || a.textContent.trim(),
        chapterRaw: trigger?.querySelector("h3")?.textContent.trim() || null,
        publishedAt: a.querySelector("time")?.dateTime || null,
        order: episodes.length + 1,
      });
    });
    return episodes;
  }

  function waitForChange(node, predicate, timeoutMs = 5000) {
    return new Promise((resolve) => {
      if (predicate()) return resolve(true);
      const observer = new MutationObserver(() => { if (predicate()) { observer.disconnect(); resolve(true); } });
      observer.observe(node, { childList: true, subtree: true });
      setTimeout(() => { observer.disconnect(); resolve(predicate()); }, timeoutMs);
    });
  }

  async function expandTOC() {
    // Background-fetched landing HTML is deliberately incomplete. Expand the live accordion,
    // then exhaust each localized "show more" control serially before collecting links.
    for (const trigger of document.querySelectorAll('[class*="WorkTocAccordion_trigger"]')) {
      const button = trigger.closest("button");
      const contents = button?.nextElementSibling;
      if (!button || !contents) continue;
      if (!contents.querySelector('a[href*="/episodes/"]')) {
        button.click();
        await waitForChange(contents, () => !!contents.querySelector('a[href*="/episodes/"]'));
      }
      let more = Array.from(contents.querySelectorAll("button")).find((el) => el.textContent.trim() === "つづきを表示");
      while (more) {
        const count = contents.querySelectorAll('a[href*="/episodes/"]').length;
        more.click();
        await waitForChange(contents, () => contents.querySelectorAll('a[href*="/episodes/"]').length > count || !Array.from(contents.querySelectorAll("button")).some((el) => el.textContent.trim() === "つづきを表示"));
        more = Array.from(contents.querySelectorAll("button")).find((el) => el.textContent.trim() === "つづきを表示");
      }
    }
  }

  // ---- Sync flow -----------------------------------------------------------
  async function syncSeries(workId, knownEpisodeIds) {
    const knownSet = new Set(knownEpisodeIds || []);
    const meta = extractSeriesMetadata(document);
    if (meta.titleRaw) {
      try {
        await apiRequest("POST", `/api/series/${workId}/metadata`, meta, true);
        console.log("[kakuyomu-sync] Pushed series metadata for", workId);
      } catch (e) {
        console.error("[kakuyomu-sync] metadata push failed", e);
      }
    }

    await expandTOC();
    const episodes = extractEpisodeListFromTOC(document);
    const missing = episodes.filter((ep) => !knownSet.has(ep.episodeId));
    console.log(`[kakuyomu-sync] ${episodes.length} episode(s) listed, ${missing.length} new.`);

    for (const ep of missing) {
      const url = `https://kakuyomu.jp/works/${workId}/episodes/${ep.episodeId}`;
      try {
        const html = await fetchPage(url);
        const epDoc = new DOMParser().parseFromString(html, "text/html");
        const rawText = extractEpisodeBody(epDoc);
        const title = extractEpisodeTitle(epDoc) || ep.title;
        if (!rawText) {
          console.warn("[kakuyomu-sync] Empty body extracted for episode", ep.episodeId, "— skipping push.");
        } else {
          await apiRequest(
            "POST",
            "/api/episodes",
            { seriesId: workId, episodeId: ep.episodeId, order: ep.order, title, chapterRaw: ep.chapterRaw, publishedAt: ep.publishedAt, rawText },
            true
          );
          console.log("[kakuyomu-sync] Pushed episode", ep.episodeId, title);
        }
      } catch (e) {
        console.error("[kakuyomu-sync] Failed on episode", ep.episodeId, e);
      }
      await sleep(CRAWL_DELAY_MS); // every kakuyomu.jp request, one at a time, never in parallel.
    }
  }

  // ---- Page-type detection, "track this series" button, entry point -------
  function parseWorkPageInfo(pathname) {
    const m = pathname.match(/^\/works\/(\d+)(?:\/episodes\/(\d+))?\/?$/);
    if (!m) return null;
    return { workId: m[1], episodeId: m[2] || null };
  }

  function injectTrackButton() {
    if (document.getElementById("kr-track-btn")) return;
    const btn = document.createElement("button");
    btn.id = "kr-track-btn";
    btn.textContent = "+ Track in reader";
    btn.style.cssText =
      "position:fixed;bottom:16px;right:16px;z-index:99999;padding:8px 14px;" +
      "background:#222;color:#fff;border:none;border-radius:6px;cursor:pointer;" +
      "font-size:13px;box-shadow:0 2px 8px rgba(0,0,0,.3);";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "Adding…";
      try {
        await apiRequest("POST", "/api/ingest/series", { url: location.href.split("?")[0] }, true);
        btn.textContent = "Tracked — reload to sync";
      } catch (e) {
        console.error("[kakuyomu-sync] add-series failed", e);
        btn.textContent = "Failed — see console";
        btn.disabled = false;
      }
    });
    document.body.appendChild(btn);
  }

  async function main() {
    const info = parseWorkPageInfo(location.pathname);
    if (!info || info.episodeId) {
      // Episode-page visits don't independently trigger a sync — the landing
      // page pass below already walks every new episode via background
      // fetch. Intentional: avoids re-syncing on every incidental episode
      // click, keeps "visit the series landing page to sync" as the one
      // clear mental model.
      return;
    }

    injectTrackButton();

    let status;
    try {
      status = await apiRequest("GET", `/api/ingest/series/${info.workId}`, null, true);
    } catch (e) {
      console.warn("[kakuyomu-sync] Could not reach backend to check tracked series.", e);
      return;
    }
    if (!status.tracked) {
      console.log("[kakuyomu-sync] This series isn't tracked yet — click 'Track in reader' or add it via the reader UI, then reload.");
      return;
    }
    await syncSeries(info.workId, status.knownEpisodeIds);
  }

  main();
})();

