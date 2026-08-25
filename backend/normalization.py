"""Deterministic, idempotent normalization for reader index data."""
from __future__ import annotations

import re
from typing import Any, Iterable

try:  # Lambda deploys backend/ as the package root.
    from title_format import format_chapter_title
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.title_format import format_chapter_title


def numeric_order_key(value: Any) -> tuple[int, str]:
    """Sort numeric values and numeric strings identically, with a stable fallback."""
    text = str(value if value is not None else "")
    try:
        return int(text), text
    except ValueError:
        match = re.search(r"\d+", text)
        return (int(match.group()) if match else 2**31 - 1), text


# Episode titles carry their own semantic number (第N話) that stays correct
# even when raw ingestion order goes stale — Kakuyomu insertions between
# syncs shift `order` for everything ingested afterward, but a printed
# episode number never moves. An episode's title can also merely *reference*
# a chapter/part number without being that chapter (an afterword titled
# "第一部　あとがき" — Chapter 1 Afterword — mentions chapter 1 but isn't
# episode 1); matching 部/章 there used to tie it with the real episode 1 on
# semantic number and lose the id-string tiebreak, sorting the afterword
# before the chapter it actually closes out. So only 話 counts here.
_EPISODE_MARKERS = (r"話", r"episode")


def _source_number(item: dict[str, Any]) -> int | None:
    """Prefer an episode's own semantic number in its title over stale
    ingestion order — see the module-level note on why staleness happens."""
    native, english = _EPISODE_MARKERS
    text = " ".join(str(item.get(key) or "") for key in ("titleRaw", "title", "chapterId"))
    match = re.search(rf"第\s*([0-9〇一二三四五六七八九十百千]+)\s*[{native}]", text)
    if match:
        digits = match.group(1)
        if digits.isdigit():
            return int(digits)
        units = {"十": 10, "百": 100, "千": 1000}
        values = {"〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
        section = digit = 0
        for char in digits:
            if char in values:
                digit = values[char]
            else:
                section += (digit or 1) * units[char]
                digit = 0
        return section + digit
    match = re.search(rf"\b(?:{english})\s*([0-9]+)\b", text, re.IGNORECASE)
    return int(match.group(1)) if match else None


def sort_numbered(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return episodes sorted by semantic episode number, then stale-order
    fallback, then the stable source identifier. Episodes only — chapters
    are ordered separately in normalize_series_index, straight off
    Kakuyomu's own scrape order rather than a reconstructed guess."""
    rows = [dict(item) for item in items]
    return sorted(rows, key=lambda item: (
        (0, _source_number(item)) if _source_number(item) is not None else (1, numeric_order_key(item.get("order"))),
        str(item.get("episodeId") or item.get("chapterId") or item.get("titleRaw") or ""),
    ))


def normalize_series_index(series: dict[str, Any], episodes: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Rebuild chapters and ordering every time a series index is read.

    This is deliberately pure and idempotent: old stored rows are repaired on
    the next read without a migration job, and repeated sync ticks cannot
    accumulate duplicate chapter entries.
    """
    result = dict(series)
    episode_rows = [dict(episode) for episode in episodes]
    ordered = sort_numbered(episode_rows)
    result["knownEpisodeIds"] = [episode["episodeId"] for episode in ordered]

    # Chapter grouping and chapter order both come straight off Kakuyomu's
    # own raw scrape order (kakuyomu_scraper.py's discover_series assigns
    # "order" by walking tableOfContentsV2 chapter by chapter, episode by
    # episode — that walk *is* Kakuyomu's true TOC sequence). This used to
    # group off the semantically-resorted episode list above instead, then
    # re-derive chapter order by regex-parsing "第N部/章" back out of the
    # formatted title — two layers of reconstruction on data whose real
    # order was sitting right there, and a chapter with no clean 部/章
    # marker (a named arc, a prologue) had no way to recover its true
    # position at all. Grouping off raw order needs no such reconstruction:
    # dict insertion order already *is* Kakuyomu's chapter sequence.
    chapters: dict[str, dict[str, Any]] = {}
    for episode in sorted(episode_rows, key=lambda item: numeric_order_key(item.get("order"))):
        raw = episode.get("chapterRaw")
        if not raw:
            continue
        # Group on the *formatted* title, not the raw scraped one: Kakuyomu's
        # own TOC isn't always internally consistent about kanji-numeral vs
        # digit chapter markers (第4章 on one episode, 第四章 on another), and
        # those are the same chapter to a reader even though they're
        # different strings. Keying on raw text split them into two "Chapter
        # 4" cards with the episodes divided between them.
        key = format_chapter_title(raw)
        chapter = chapters.setdefault(key, {
            "chapterId": key,
            "titleRaw": raw,
            "title": key,
            "order": len(chapters) + 1,
            "episodeIds": [],
        })
        chapter["episodeIds"].append(episode["episodeId"])
    result["chapters"] = list(chapters.values()) or None
    return result
