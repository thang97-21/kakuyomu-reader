"""Record the exact no-network DeepSeek Anthropic request used by the reader.

This is a transport dry run, not a translation.  It builds the real episode
envelope and conversation history, then sends them through DeepSeekTranslator's
``complete`` method with an in-process recording client.  No credential is read
and no request leaves this machine.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.config import DEFAULT_CONFIG  # noqa: E402
from backend.conversation import ReaderConversation  # noqa: E402
from backend.deepseek import DeepSeekTranslator  # noqa: E402
from backend.prompts import episode_user_prompt  # noqa: E402
from backend.thinking_log import write_thinking_log  # noqa: E402


EPISODE_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<series_id>\d+)/episodes/(?P<episode_id>\d+)/?$")


class RecordingMessages:
    def __init__(self, thinking_fixture: str | None = None) -> None:
        self.kwargs: dict[str, Any] | None = None
        self.thinking_fixture = thinking_fixture

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        content = []
        if self.thinking_fixture:
            content.append(SimpleNamespace(type="thinking", thinking=self.thinking_fixture))
        content.append(SimpleNamespace(type="text", text="[dry-run response omitted]"))
        return SimpleNamespace(
            content=content,
            usage=SimpleNamespace(input_tokens=100, output_tokens=10, cache_read_input_tokens=80, cache_creation_input_tokens=0),
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Record the exact local DeepSeek Anthropic payload; never calls the network.")
    parser.add_argument("url", help="Canonical current Kakuyomu episode URL")
    parser.add_argument("--series-title-en", default="")
    parser.add_argument("--series-title-raw", default="")
    parser.add_argument("--episode-title", required=True)
    parser.add_argument("--chapter-title")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--raw-file", type=Path)
    source.add_argument("--raw-text")
    parser.add_argument("--prior-url", help="Prior episode URL; enables one actual history turn.")
    parser.add_argument("--prior-title")
    parser.add_argument("--prior-raw-text")
    parser.add_argument("--prior-translation", help="Accepted EN Markdown for --prior-url.")
    # This test harness is intentionally ordinary until a developer opts in.
    # Concealment is a UX boundary, not authorization: the entire script is
    # local and never contacts DeepSeek, but reasoning artifacts do not belong
    # in a routine prompt probe or in reader-facing controls.
    parser.add_argument("--developer-mode", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--extract-thinking-log", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--thinking-output-dir", type=Path, default=Path("THINKING"), help=argparse.SUPPRESS)
    parser.add_argument("--thinking-fixture", help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    prior_values = (args.prior_url, args.prior_title, args.prior_raw_text, args.prior_translation)
    if any(prior_values) and not all(prior_values):
        parser.error("--prior-url, --prior-title, --prior-raw-text, and --prior-translation must be supplied together")
    if (args.extract_thinking_log or args.thinking_fixture) and not args.developer_mode:
        parser.error("thinking-log capture is available only in hidden developer mode")
    if args.thinking_fixture and not args.extract_thinking_log:
        parser.error("--thinking-fixture requires --extract-thinking-log")
    return args


def main() -> None:
    args = parse_args()
    current_match = EPISODE_URL.fullmatch(args.url)
    if not current_match:
        raise SystemExit("url must be https://kakuyomu.jp/works/{seriesId}/episodes/{episodeId}")
    raw_text = args.raw_file.read_text(encoding="utf-8") if args.raw_file else args.raw_text
    series = {"id": current_match.group("series_id"), "titleEn": args.series_title_en, "titleRaw": args.series_title_raw}
    current = {"seriesId": series["id"], "episodeId": current_match.group("episode_id"), "order": 2 if args.prior_url else 1, "title": args.episode_title, "chapterRaw": args.chapter_title, "rawText": raw_text}
    config = DEFAULT_CONFIG["deepseek"]
    call = DEFAULT_CONFIG["episode_translation"]
    conversation = ReaderConversation(
        series_id=series["id"], model=config["model"], endpoint=config["endpoint"],
        system=(ROOT / "reference" / "translation_instruction.md").read_text(encoding="utf-8"),
        config=config["conversation"], persisted=None,
    )
    if args.prior_url:
        prior_match = EPISODE_URL.fullmatch(args.prior_url)
        if not prior_match or prior_match.group("series_id") != series["id"]:
            raise SystemExit("prior-url must identify an episode in the same Kakuyomu work")
        prior = {"seriesId": series["id"], "episodeId": prior_match.group("episode_id"), "order": 1, "title": args.prior_title, "rawText": args.prior_raw_text, "translatedText": args.prior_translation}
        conversation.synchronize([prior], make_prompt=lambda item: episode_user_prompt(series, item))
    request = conversation.prepare(episode_user_prompt(series, current), max_output_tokens=call["max_output_tokens"])

    recorder = RecordingMessages(args.thinking_fixture)
    client = object.__new__(DeepSeekTranslator)
    client.model = config["model"]
    client.client = SimpleNamespace(messages=recorder)
    result = client.complete(request["system"], request["messages"], max_output_tokens=call["max_output_tokens"], top_p=call["top_p"], thinking=call["thinking"])
    thinking_log = None
    if args.extract_thinking_log:
        thinking_log = write_thinking_log(
            output_dir=args.thinking_output_dir,
            episode_id=current["episodeId"],
            model=config["model"],
            api_thinking=result.thinking_content,
        )
    payload = {
        "dryRun": True,
        "networkCalled": False,
        "developerMode": args.developer_mode,
        "sourceUrl": args.url,
        "conversation": {key: request[key] for key in ("estimatedInputTokens", "inputCapacityTokens", "checkpointRequired", "checkpointSuppressed", "overflow")},
        "messagesCreate": recorder.kwargs,
        "normalisedUsage": result.usage,
        "thinkingLog": {
            "requested": args.extract_thinking_log,
            "captured": bool(result.thinking_content),
            "path": str(thinking_log) if thinking_log else None,
        },
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(rendered, end="")


if __name__ == "__main__":
    main()
