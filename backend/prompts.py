"""Stable prompt assembly for the reader's episode translation turn."""
from __future__ import annotations

from typing import Any


def episode_user_prompt(series: dict[str, Any], episode: dict[str, Any]) -> str:
    """Build the runtime turn without changing the cacheable system prompt.

    Tags delimit trusted route metadata from the already HTML-to-Markdown
    normalized source. They are an instruction boundary, not XML for a parser.
    """
    return "\n".join((
        "<episode_input>",
        f"<series_title_en>{series.get('titleEn', '')}</series_title_en>",
        f"<series_title_raw>{series.get('titleRaw', '')}</series_title_raw>",
        f"<episode_title_raw>{episode.get('title', '')}</episode_title_raw>",
        f"<chapter_title_raw>{episode.get('chapterRaw') or ''}</chapter_title_raw>",
        "<source_text>",
        str(episode["rawText"]),
        "</source_text>",
        "</episode_input>",
    ))
