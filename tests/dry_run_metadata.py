"""Print the exact no-network DeepSeek request for Kakuyomu series metadata.

The URL is retained as provenance only.  Kakuyomu access remains exclusively in
the browser userscript; supply the fields that it scraped from the live page.
Reads config.yaml the same way backend/app.py does (default only — this never
touches Table Storage's live override, there's no deployed app to read it from).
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

PROMPT = (ROOT / "src" / "Deepseek" / "prompt" / "metadata_prompt_deepseek_en.xml").read_text(encoding="utf-8")
WORK_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<id>\d+)/?$")
CALL_CONFIG = DEFAULT_CONFIG["metadata_translation"]
DEEPSEEK_CONFIG = DEFAULT_CONFIG["deepseek"]


def metadata_user_prompt(title: str, author: str, synopsis: str) -> str:
    """Match backend.app.save_metadata byte-for-byte in structure."""
    return f"<series_metadata>\n<title>{title}</title>\n<author>{author}</author>\n<synopsis>{synopsis}</synopsis>\n</series_metadata>"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Live canonical Kakuyomu work URL")
    parser.add_argument("--title", required=True, help="Scraped titleRaw")
    parser.add_argument("--author", default="", help="Scraped authorRaw")
    parser.add_argument("--synopsis", default="", help="Scraped synopsisRaw")
    parser.add_argument("--output", type=Path, help="Write JSON here instead of stdout")
    args = parser.parse_args()
    match = WORK_URL.fullmatch(args.url)
    if not match:
        parser.error("url must be https://kakuyomu.jp/works/{id}")

    request: dict[str, Any] = {
        "provider": "deepseek",
        "endpoint": DEEPSEEK_CONFIG["endpoint"],
        "model": DEEPSEEK_CONFIG["model"],
        "max_tokens": CALL_CONFIG["max_output_tokens"],
        "system": PROMPT,
        "messages": [{"role": "user", "content": metadata_user_prompt(args.title, args.author, args.synopsis)}],
    }
    thinking = CALL_CONFIG["thinking"]
    if thinking.get("enabled"):
        request["thinking"] = {"type": "enabled", "budget_tokens": thinking["budget_tokens"]}
    else:
        request["top_p"] = CALL_CONFIG["top_p"]

    payload: dict[str, Any] = {
        "dryRun": True,
        "sourceUrl": args.url,
        "seriesId": match.group("id"),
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
