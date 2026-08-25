"""Fetches and parses kakuyomu.jp pages directly — replaces the Tampermonkey
userscript's live-DOM scraping with plain HTTP GET + BeautifulSoup, for the
scheduled sync Lambda (backend/sync_handler.py).

Unlike the userscript's live-DOM walk, this never needs to expand the landing
page's "show more" TOC pagination — that pagination is client-side JS against
Kakuyomu's own app shell, which a plain GET never runs, but discover_series
below reads the same data straight out of the page's embedded __NEXT_DATA__
Apollo cache instead, which already contains every chapter and episode
regardless of what the paginated UI would ever choose to render. There is no
manual URL registry; a tracked series is discovered from its own landing
page, in full, every scheduled sync.

Selectors below are the same ones the userscript already confirmed against
real Kakuyomu markup (see dev/*.xml) — kept in sync deliberately, not
independently re-derived, so a markup change only needs fixing in one place
in spirit even though it currently lives in two languages.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

try:  # Lambda deploys backend/ as the package root.
    from publisher_format import format_label
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.publisher_format import format_label

NEXT_DATA_PATTERN = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)

WORK_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<series_id>\d+)/?$")
EPISODE_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<series_id>\d+)/episodes/(?P<episode_id>\d+)/?$")
PUBLICATION_URL = re.compile(r"^https://kakuyomu\.jp/publication/entry/(?P<isbn>\d+)/?$")

# kakuyomu.jp/robots.txt carries an explicit Crawl-delay (confirmed live,
# 2026-08-24) for at least one named crawler; this holds double that,
# regardless of which UA is asking. A personal reader syncing a handful of
# episodes has no reason to push that boundary. One request in flight at a
# time, always — see sync_handler.py, which never parallelizes calls here.
CRAWL_DELAY_SECONDS = 2.0

# Honest, not a browser impersonation: this app already tells the user in
# AWS_LAMBDA_SETUP.md that it's a personal-use, ToS-respecting reader.
# Pretending to be Chrome to dodge rate limiting the site clearly applies to
# automated clients would contradict that stance.
USER_AGENT = "kakuyomu-reader-personal-sync/1.0 (personal single-user reading tool; respects robots.txt Crawl-delay)"


def series_id_from_url(url: str) -> str | None:
    match = WORK_URL.match(url.split("?")[0])
    return match.group("series_id") if match else None


def episode_ids_from_url(url: str) -> tuple[str, str] | None:
    match = EPISODE_URL.match(url.split("?")[0])
    return (match.group("series_id"), match.group("episode_id")) if match else None


def fetch(url: str) -> str:
    if not EPISODE_URL.match(url) and not WORK_URL.match(url) and not PUBLICATION_URL.match(url):
        raise ValueError(f"refusing to fetch a non-kakuyomu.jp work/episode/publication URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def sleep_between_requests() -> None:
    time.sleep(CRAWL_DELAY_SECONDS)


def ruby_to_bracket(ruby: Tag) -> str:
    """Base《Reading》— ported from reference/xhtml_to_markdown_ruby_reference.py's
    base/reading child-walk, emitting the bracket convention
    translation_instruction.md's ruby rule expects. That reference file emits
    Base{Reading} for a different, EPUB-pipeline consumer; only the walk
    algorithm is shared, not the delimiter — same porting rule the userscript
    already followed for its JS version.

    CONFIRMED against dev/body_second.xml, e.g.
    <ruby><rb>久賀</rb><rp>（</rp><rt>くが</rt><rp>）</rp></ruby> -> 久賀《くが》
    """
    base_parts: list[str] = []
    reading_parts: list[str] = []
    for child in ruby.children:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text:
                base_parts.append(text)
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name == "rt":
            reading = child.get_text().strip()
            if reading:
                reading_parts.append(reading)
        elif name == "rp":
            continue  # fallback parens — ignored, same as the userscript
        else:  # rb, or any other inline formatting inside <ruby> — base text
            text = child.get_text().strip()
            if text:
                base_parts.append(text)
    base = "".join(base_parts)
    reading = "".join(reading_parts)
    return f"{base}《{reading}》" if base and reading else base


def extract_episode_body(html: str) -> str:
    """CONFIRMED against dev/live_16818093093152263860_16818622172665869922.xml:
    .widget-episodeBody.js-episode-body container, direct <p id="pN"> children;
    class="blank" paragraphs hold only <br> and are dropped. A lone-glyph
    paragraph like <p>◇</p> has no "blank" class and is real content (an
    authorial scene break per translation_instruction.md) — must not be
    filtered on visual shortness, and isn't, since the filter keys on class."""
    soup = BeautifulSoup(html, "lxml")
    container = soup.select_one(".widget-episodeBody.js-episode-body")
    if container is None:
        return ""
    lines: list[str] = []
    for p in container.find_all("p", recursive=False):
        if "blank" in (p.get("class") or []):
            continue
        text = ""
        for child in p.children:
            if isinstance(child, NavigableString):
                text += str(child)
            elif isinstance(child, Tag) and child.name == "ruby":
                text += ruby_to_bracket(child)
            elif isinstance(child, Tag):
                text += child.get_text()
        lines.append(text)
    return "\n\n".join(lines)


def extract_episode_title(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    el = soup.select_one(".widget-episodeTitle")
    return el.get_text().strip() if el else ""


def extract_series_metadata(html: str) -> dict[str, str]:
    """Same two-selector title fallback and descendant-combinator caveat the
    userscript documents: the landing page's title <a> sits inside a <span>
    inside the <h1>, not a direct child — `h1 > a` would silently match
    nothing. CONFIRMED against dev/title.xml and dev/synopsis.xml."""
    soup = BeautifulSoup(html, "lxml")
    title = soup.select_one('h1 a[href^="/works/"]') or soup.select_one("#contentMain-header-workTitle")
    author = soup.select_one(".partialGiftWidgetActivityName a, #contentMain-header-author")
    synopsis = soup.select_one('[class*="CollapseTextWithKakuyomuLinks_collapseText"]')
    return {
        "titleRaw": title.get_text().strip() if title else "",
        "authorRaw": author.get_text().strip() if author else "",
        "synopsisRaw": synopsis.get_text().strip() if synopsis else "",
    }


def discover_series(series_id: str, html: str) -> dict[str, Any] | None:
    """Full series discovery from ONE landing-page fetch: metadata plus every
    episode's id/title/publishedAt/chapter, in reading order — no TOC click,
    no "show more" pagination, no headless browser.

    The landing page embeds a Next.js `__NEXT_DATA__` script tag containing
    the page's full Apollo Client SSR cache — the same normalized GraphQL
    data the client-side React app hydrates from, present as plain JSON text
    in the raw HTTP response before any JS executes. CONFIRMED live
    (2026-08-24) against this same series' landing page: 184 Episode
    entities across 5 TableOfContentsChapter groups, matching the site's own
    displayed "全184話" and five chapter headings exactly.

    This is undocumented internal data, not a committed public API — unlike
    the DOM selectors elsewhere in this module, which at least track visible
    page structure, Kakuyomu's frontend could restructure this cache shape
    without any visible change to the page at all. Every lookup here is
    defensive: a missing key returns None rather than raising, so a shape
    change degrades this series to "nothing discovered this run" instead of
    crashing the sync Lambda. There is no other discovery path — callers
    that get None for a series should log it and move on, not retry harder.

    No field here distinguishes Kakuyomu Plus (subscription) content from
    free content — checked directly: no plus/premium/paywall/subscription
    field exists on Work, Episode, Chapter, or TableOfContentsChapter in a
    live capture. `Work.publicEpisodeCount` matched this series' full
    Episode-entity count exactly, consistent with gated episodes being
    excluded from an anonymous fetch's data before it ever reaches this
    cache — but that series had no Plus content to observe directly, so this
    is reasoned confidence, not a verified guarantee. The unauthenticated
    fetch in this module carries no paid session regardless, so even a gap
    here means a paywalled response with no real body text — extract_episode
    always ships that through the same empty-body check every other episode
    does; sync_handler.py already skips and logs rather than ingests it.
    """
    match = NEXT_DATA_PATTERN.search(html)
    if not match:
        return None
    try:
        next_data = json.loads(match.group(1))
        apollo = next_data["props"]["pageProps"]["__APOLLO_STATE__"]
        work = apollo[f"Work:{series_id}"]
        author = apollo[work["author"]["__ref"]]

        episodes: list[dict[str, Any]] = []
        for chapter_ref in work.get("tableOfContentsV2") or []:
            toc_chapter = apollo[chapter_ref["__ref"]]
            chapter = apollo[toc_chapter["chapter"]["__ref"]]
            for episode_ref in toc_chapter.get("episodeUnions") or []:
                episode = apollo[episode_ref["__ref"]]
                episodes.append({
                    "episodeId": episode["id"],
                    "order": len(episodes) + 1,
                    "title": episode["title"],
                    "chapterRaw": chapter.get("title"),
                    "publishedAt": episode.get("publishedAt"),
                })
    except (json.JSONDecodeError, KeyError, TypeError):
        return None

    return {
        "titleRaw": work.get("title") or "",
        "authorRaw": author.get("activityName") or "",
        "synopsisRaw": work.get("introduction") or "",
        "lastEpisodePublishedAt": work.get("lastEpisodePublishedAt"),
        "hasPublication": bool(work.get("hasPublication")),
        "bookInformationUrl": work.get("bookInformationUrl"),
        "episodes": episodes,
    }


def discover_publication(html: str) -> dict[str, Any] | None:
    """Discover one Kakuyomu publication from its embedded Apollo cache.

    Kakuyomu does not expose this as a documented API. The page does, however,
    ship the normalized GraphQL result the page itself uses, including the
    linked collection for multi-volume books. Every lookup is deliberately
    inside one defensive boundary: a cache-shape change returns ``None`` for
    this run instead of taking down the sync Lambda.
    """
    match = NEXT_DATA_PATTERN.search(html)
    if not match:
        return None
    try:
        next_data = json.loads(match.group(1))
        apollo = next_data["props"]["pageProps"]["__APOLLO_STATE__"]
        root_query = apollo["ROOT_QUERY"]
        query_key = next(key for key in root_query if key.startswith("mediaFranchisedWorkV2("))
        work = apollo[root_query[query_key]["__ref"]]

        isbn = work.get("isbn") or work["slug"]
        thumbnail = work["thumbnail"]
        current_volume = {
            "isbn": isbn,
            "titleRaw": work["title"],
            "coverImageUrl": thumbnail["src"],
            "releasedAt": work.get("releasedAt"),
            "priceTag": work.get("priceTag"),
        }

        label = apollo[work["label"]["__ref"]]

        def ref_list(value: Any) -> list[dict[str, Any]]:
            if value is None:
                return []
            if isinstance(value, dict):
                return [value]
            if isinstance(value, list):
                return value
            raise TypeError("Apollo retailer field is neither a ref nor a list")

        authors = [
            {"name": author.get("name"), "role": author.get("role"), "url": author.get("url")}
            for author in work.get("authors") or []
        ]
        retailers = []
        for retailer_ref in ref_list(work.get("primaryRetailers")) + ref_list(work.get("secondaryRetailers")):
            retailer = apollo[retailer_ref["__ref"]]
            retailers.append({"label": retailer["label"], "url": retailer["url"]})

        volumes = [current_volume]
        collection_ref = work.get("collection")
        if collection_ref:
            collection = apollo[collection_ref["__ref"]]
            collection_key = next(key for key in collection if key.startswith("mediaFranchisedWorksV2("))
            volumes = []
            for node_ref in collection[collection_key]["nodes"]:
                node = apollo[node_ref["__ref"]]
                volumes.append({
                    "isbn": node["slug"],
                    "titleRaw": node["title"],
                    "coverImageUrl": node["thumbnail"]["src"],
                    "releasedAt": node.get("releasedAt"),
                    "priceTag": node.get("priceTag"),
                })

        return {
            "isbn": isbn,
            "titleRaw": work["title"],
            "releasedAt": work.get("releasedAt"),
            "publisher": work.get("publisher"),
            "label": label["name"],
            "labelEn": format_label(label["name"]),
            "priceTag": work.get("priceTag"),
            "bookFormat": work.get("bookFormat"),
            "coverImageUrl": thumbnail["src"],
            "coverBackgroundColor": work.get("coverBackgroundColor"),
            "catchphraseRaw": work.get("catchphrase"),
            "introductionRaw": work.get("introduction"),
            "titleEn": None,
            "catchphraseEn": None,
            "introductionEn": None,
            "authors": authors,
            "retailers": retailers,
            "volumes": volumes,
        }
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError, StopIteration):
        return None


def find_earliest_volume(publication: dict[str, Any]) -> dict[str, Any] | None:
    """Return the oldest collection entry when its details are still a stub."""
    volumes = publication.get("volumes") or []
    if not volumes:
        return None
    earliest = volumes[-1]
    return earliest if not earliest.get("releasedAt") else None


def extract_episode(url: str, html: str, *, order: int) -> dict[str, Any]:
    ids = episode_ids_from_url(url)
    if not ids:
        raise ValueError(f"not a kakuyomu.jp episode URL: {url}")
    series_id, episode_id = ids
    return {
        "seriesId": series_id,
        "episodeId": episode_id,
        "order": order,
        "title": extract_episode_title(html),
        "chapterRaw": None,  # only the TOC carries chapter grouping; a plain
        # episode-page GET has no chapter context, unlike the userscript's
        # live-TOC walk. Episodes ingested this way are unchaptered in the
        # reader's folder view until (if ever) something re-derives it.
        "publishedAt": None,  # same reason: publish date lives in the TOC listing, not the episode page itself.
        "rawText": extract_episode_body(html),
    }
