"""Deterministic (non-LLM) chapter/episode title formatting.

DeepSeek only ever localizes the *descriptive* part of an episode title (see
reference/translation_instruction.md's <episode_title_raw> H2 instruction) —
it is free to phrase or drop the numbering however it likes, which reads
inconsistently across a run: "Chapter 1: The Beginning" one episode, "The
Beginning" the next. Kakuyomu's own raw titles already carry a fixed,
machine-readable numbering convention (第N話 for episodes, 第N部/第N章 for
chapters); this module extracts that number with plain regex/lookup and
rebuilds the display string so numbering is always exactly "Episode N" /
"Chapter N", independent of whatever the raw text or the translator did
around it. No network calls, no model — pure string handling.
"""
from __future__ import annotations

import re

_KANJI_DIGITS = {"〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KANJI_UNITS = {"十": 10, "百": 100, "千": 1000}

_CHAPTER_PATTERN = re.compile(r"第([0-9〇一二三四五六七八九十百千]+)[部章]")
_ENGLISH_CHAPTER_PATTERN = re.compile(r"\b(?:chapter|part)\s*([0-9]+)\b", re.IGNORECASE)
_EPISODE_PATTERN = re.compile(r"第([0-9〇一二三四五六七八九十百千]+)話")
# DeepSeek sometimes prepends its own "Episode 3:" / "Chapter 3 -" boilerplate
# onto the localized H2 despite never being told the number; strip it so the
# deterministic prefix below is never doubled.
_LEADING_EPISODE_MARKER = re.compile(r"^\s*(?:episode|chapter)\s*\d+\s*[:\-–—]?\s*", re.IGNORECASE)


def _kanji_to_int(text: str) -> int | None:
    """Plain digit runs, or classical Sino-Japanese numerals in the range
    Kakuyomu chapter/episode numbering actually uses (bare-unit forms like
    十三 = 13, not the literal 一十三)."""
    if text.isdigit():
        return int(text)
    if not text or any(ch not in _KANJI_DIGITS and ch not in _KANJI_UNITS for ch in text):
        return None
    section = 0
    digit = 0
    for ch in text:
        if ch in _KANJI_DIGITS:
            digit = _KANJI_DIGITS[ch]
        elif ch in _KANJI_UNITS:
            section += (digit or 1) * _KANJI_UNITS[ch]
            digit = 0
    total = section + digit
    return total or None


def format_chapter_title(raw: str | None) -> str:
    """第一部 / 第3部 / 第二章 -> "Chapter N". Falls back to the raw string
    unchanged when it doesn't carry this convention at all — a chapter title
    outside Kakuyomu's own 部/章 numbering is left alone rather than guessed at."""
    if not raw:
        return raw or ""
    match = _CHAPTER_PATTERN.search(raw)
    number = _kanji_to_int(match.group(1)) if match else None
    if number is None:
        english = _ENGLISH_CHAPTER_PATTERN.search(raw)
        number = int(english.group(1)) if english else None
    if number is None:
        return raw
    return f"Chapter {number}" if number else raw


def format_episode_title(raw: str | None, translated: str | None) -> str:
    """Combine the episode number parsed from `raw` (第N話) with `translated`
    (DeepSeek's localized H2 text, already stripped of any "## " marker) into
    "Episode N - {translated}". `translated` is None for an episode that has
    not been translated yet — in that case the scraped title is returned
    exactly as-is, since there is no English text to build a display title
    from."""
    if translated is None:
        return raw or ""
    title = _LEADING_EPISODE_MARKER.sub("", translated).strip()
    number = _kanji_to_int(_EPISODE_PATTERN.search(raw).group(1)) if raw and _EPISODE_PATTERN.search(raw) else None
    if number is None:
        return title
    return f"Episode {number} - {title}" if title else f"Episode {number}"
