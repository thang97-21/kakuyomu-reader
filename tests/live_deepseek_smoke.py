"""Bounded live DeepSeek smoke test for the reader's production call path.

This is intentionally separate from dry_run_deepseek.py: it reads only the
DEEPSEEK_API_KEY already present in the process environment, performs one real
translation through translate_episode(), and leaves any provider thinking only
in the configured local debugging directory. It never prints or stores a key.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:  # Local dev convenience only; the deployed Lambda never reads a .env file.
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from backend.app import translate_episode  # noqa: E402
from backend.config import DEFAULT_CONFIG  # noqa: E402
from backend.storage import MemoryStorage  # noqa: E402


EPISODE_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<series_id>\d+)/episodes/(?P<episode_id>\d+)/?$")


def bounded_output_tokens(value: str) -> int:
    tokens = int(value)
    if not 256 <= tokens <= 2048:
        raise argparse.ArgumentTypeError("must be between 256 and 2048")
    return tokens


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one bounded DeepSeek translation through the reader runtime.")
    parser.add_argument("url", help="Canonical current Kakuyomu episode URL")
    parser.add_argument("--episode-title", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--raw-file", type=Path)
    source.add_argument("--raw-text")
    parser.add_argument("--series-title-en", default="")
    parser.add_argument("--max-output-tokens", type=bounded_output_tokens, default=1024, metavar="TOKENS")
    parser.add_argument("--output", type=Path, default=Path("deepseek-live-smoke.json"))
    parser.add_argument("--developer-mode", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--thinking-output-dir", type=Path, default=Path("THINKING"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.developer_mode:
        parser.error("live DeepSeek calls require hidden developer mode")
    return args


def main() -> None:
    args = parse_args()
    match = EPISODE_URL.fullmatch(args.url)
    if not match:
        raise SystemExit("url must be https://kakuyomu.jp/works/{seriesId}/episodes/{episodeId}")
    raw_text = args.raw_file.read_text(encoding="utf-8") if args.raw_file else args.raw_text
    series_id, episode_id = match.group("series_id", "episode_id")

    # MemoryStorage makes this a single local runtime probe. The only external
    # side effect is the one DeepSeek request; no AWS resource is contacted.
    store = MemoryStorage()
    store.add_series({"id": series_id, "titleEn": args.series_title_en, "titleRaw": ""})
    store.save_episode({
        "seriesId": series_id,
        "episodeId": episode_id,
        "order": 1,
        "title": args.episode_title,
        "rawText": raw_text,
    })
    store.set_config({"episode_translation": {"max_output_tokens": args.max_output_tokens}})

    # The runtime resolves this to disk but does not return, read, or serialize
    # thinking. The setting lasts for this child process only.
    import os
    os.environ["READER_THINKING_LOG_DIR"] = str(args.thinking_output_dir)
    response = translate_episode(series_id, episode_id, _="developer-smoke", store=store)
    thinking_path = args.thinking_output_dir / f"{series_id}_{episode_id}_THINKING.md"
    receipt = {
        "live": True,
        "provider": "DeepSeek",
        "endpoint": DEFAULT_CONFIG["deepseek"]["endpoint"],
        "model": DEFAULT_CONFIG["deepseek"]["model"],
        "sourceUrl": args.url,
        "maxOutputTokens": args.max_output_tokens,
        "translatedText": response["translatedText"],
        "thinkingLog": {"configured": True, "path": str(thinking_path) if thinking_path.exists() else None},
    }
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Live DeepSeek smoke passed; receipt: {args.output}")


if __name__ == "__main__":
    main()
