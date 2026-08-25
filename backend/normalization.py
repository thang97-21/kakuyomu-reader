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


# Which marker denotes an item's *own* position, keyed by what's being
# sorted. An episode titled "第一部　あとがき" (Chapter 1 Afterword) mentions
# chapter 1 but isn't episode 1 — matching 部/章 against an *episode's* title
# used to tie it with the real episode 1 on semantic number (both parsed to
# 1) and lose the id-string tiebreak, sorting the afterword before the whole
# chapter it actually closes out instead of after it. Episodes only take a
# semantic override from their own 話 marker; chapters (which are never
# episode-numbered) keep matching 部/章.
_MARKERS = {"episode": (r"話", r"episode"), "chapter": (r"部章", r"chapter|part")}


def _source_number(item: dict[str, Any], kind: str = "episode") -> int | None:
    """Prefer the semantic number in source titles over stale ingestion
    order — but only the marker that actually denotes this item's own kind."""
    native, english = _MARKERS[kind]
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


def sort_numbered(items: Iterable[dict[str, Any]], kind: str = "episode") -> list[dict[str, Any]]:
    """Return a copy sorted by order, then the stable source identifier."""
    rows = [dict(item) for item in items]
    return sorted(rows, key=lambda item: (
        (0, _source_number(item, kind)) if _source_number(item, kind) is not None else (1, numeric_order_key(item.get("order"))),
        str(item.get("episodeId") or item.get("chapterId") or item.get("titleRaw") or ""),
    ))


def normalize_series_index(series: dict[str, Any], episodes: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Rebuild chapters and ordering every time a series index is read.

    This is deliberately pure and idempotent: old stored rows are repaired on
    the next read without a migration job, and repeated sync ticks cannot
    accumulate duplicate chapter entries.
    """
    result = dict(series)
    ordered = sort_numbered(episodes)
    result["knownEpisodeIds"] = [episode["episodeId"] for episode in ordered]
    chapters: dict[str, dict[str, Any]] = {}
    for episode in ordered:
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
    result["chapters"] = sort_numbered(chapters.values(), kind="chapter") or None
    return result
