"""Print the exact no-network DeepSeek request for one Kakuyomu episode.

The raw text must be the userscript's already-normalized `Base《Reading》`
payload. This script never fetches Kakuyomu and never constructs a client.
Reads config.yaml the same way backend/app.py does, so max_output_tokens/
top_p/thinking always match what a real translate call would actually send
— but only the on-disk default, since this never touches Table Storage's
live override (there's no deployed app to read it from).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from config import DEFAULT_CONFIG  # noqa: E402
from prompts import episode_user_prompt  # noqa: E402

PROMPT = (ROOT / "reference" / "translation_instruction.md").read_text(encoding="utf-8")
EPISODE_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<series_id>\d+)/episodes/(?P<episode_id>\d+)/?$")
CALL_CONFIG = DEFAULT_CONFIG["episode_translation"]
DEEPSEEK_CONFIG = DEFAULT_CONFIG["deepseek"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Live canonical Kakuyomu episode URL")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--raw-file", type=Path, help="UTF-8 raw text captured by the userscript")
    source.add_argument("--raw-text", help="Raw normalized text (small debugging samples)")
    parser.add_argument("--series-title-en", default="", help="Canonical English title from series metadata")
    parser.add_argument("--series-title-raw", default="", help="Japanese series-title fallback")
    parser.add_argument("--episode-title", required=True, help="Scraped Japanese episode title")
    parser.add_argument("--chapter-title", default="", help="Optional scraped chapter/arc title")
    parser.add_argument("--output", type=Path, help="Write JSON here instead of stdout")
    args = parser.parse_args()
    match = EPISODE_URL.fullmatch(args.url)
    if not match:
        parser.error("url must be https://kakuyomu.jp/works/{seriesId}/episodes/{episodeId}")
    raw_text = args.raw_file.read_text(encoding="utf-8") if args.raw_file else args.raw_text
    if not raw_text.strip():
        parser.error("raw episode text cannot be empty")
    user_prompt = episode_user_prompt(
        {"titleEn": args.series_title_en, "titleRaw": args.series_title_raw},
        {"title": args.episode_title, "chapterRaw": args.chapter_title or None, "rawText": raw_text},
    )

    request: dict[str, Any] = {
        "provider": "deepseek",
        "endpoint": DEEPSEEK_CONFIG["endpoint"],
        "model": DEEPSEEK_CONFIG["model"],
        "max_tokens": CALL_CONFIG["max_output_tokens"],
        "system": PROMPT,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    thinking = CALL_CONFIG["thinking"]
    if thinking.get("enabled"):
        request["thinking"] = {"type": "enabled", "budget_tokens": thinking["budget_tokens"]}
    else:
        request["top_p"] = CALL_CONFIG["top_p"]

    payload: dict[str, Any] = {
        "dryRun": True,
        "sourceUrl": args.url,
        "seriesId": match.group("series_id"),
        "episodeId": match.group("episode_id"),
        "request": request,
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        # Windows' console defaults to cp1252, which can't hold most of what's
        # in a JP prompt or translated text — force real UTF-8 out, don't let
        # the default codec silently crash on the first non-ASCII character.
        sys.stdout.reconfigure(encoding="utf-8")
        print(rendered, end="")


if __name__ == "__main__":
    main()
