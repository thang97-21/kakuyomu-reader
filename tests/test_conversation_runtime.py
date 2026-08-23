from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.conversation import ReaderConversation
from backend.deepseek import DeepSeekResult
from backend.storage import MemoryStorage


SYSTEM = "fixed system prompt"
CONVERSATION = {
    "enabled": True,
    "context_window": 1_000_000,
    "recent_verbatim_episodes": 2,
    "checkpoint_trigger_ratio": 0.85,
    "checkpoint_max_output_tokens": 4096,
    "checkpoint_stuck_guard_turns": 2,
    "soft_notice_ratio": 0.60,
    "checkpoint_force_ratio": 0.95,
    "fail_closed_on_checkpoint_error": True,
    "include_exact_jp_task": True,
}


def episode(number: int, translated: str | None = None) -> dict[str, object]:
    data: dict[str, object] = {
        "seriesId": "series", "episodeId": f"ep-{number}", "order": number,
        "title": f"Episode {number}", "rawText": f"JP SOURCE {number}",
    }
    if translated:
        data["translatedText"] = translated
    return data


class ReaderConversationTests(unittest.TestCase):
    def build(self, persisted: dict[str, object] | None = None, **config: object) -> ReaderConversation:
        return ReaderConversation(
            series_id="series", model="deepseek-v4-flash", endpoint="https://api.deepseek.com/anthropic",
            system=SYSTEM, config={**CONVERSATION, **config}, persisted=persisted,
        )

    def test_history_uses_prior_stub_not_prior_source(self) -> None:
        first = episode(1)
        convo = self.build()
        first_prompt = "<episode_input>JP SOURCE 1</episode_input>"
        convo.commit(episode=first, prompt=first_prompt, text="## One\nAccepted English", usage={}, caching={})
        restored = self.build({"version": 1, "state": convo.state})
        restored.synchronize([episode(1, "## One\nAccepted English")], make_prompt=lambda _: first_prompt)

        request = restored.prepare("<episode_input>JP SOURCE 2</episode_input>", max_output_tokens=32000)
        self.assertEqual(request["system"], SYSTEM)
        self.assertEqual(request["messages"][0]["role"], "user")
        self.assertIn("already translated", request["messages"][0]["content"])
        self.assertNotIn("JP SOURCE 1", request["messages"][0]["content"])
        self.assertEqual(request["messages"][1]["content"], "## One\nAccepted English")
        self.assertEqual(request["messages"][-1]["content"], "<episode_input>JP SOURCE 2</episode_input>")

    def test_checkpoint_retains_recent_turns_and_rewrites_system_once(self) -> None:
        convo = self.build(context_window=1000, recent_verbatim_episodes=2, checkpoint_trigger_ratio=0.10)
        for number in range(1, 4):
            text = "x" * 300
            convo.commit(episode=episode(number), prompt=f"<episode_input>{text}</episode_input>", text=text, usage={}, caching={})
        self.assertTrue(convo.prepare("<episode_input>next</episode_input>", max_output_tokens=100)["checkpointRequired"])
        convo.apply_checkpoint("<reader_continuity_checkpoint><plot_state/></reader_continuity_checkpoint>")
        self.assertEqual([turn["episodeId"] for turn in convo.turns], ["ep-2", "ep-3"])
        self.assertEqual(convo.represented_episode_ids, ["ep-1", "ep-2", "ep-3"])
        self.assertIn("READER CONTINUITY CHECKPOINT", convo.prepare("<episode_input>next</episode_input>", max_output_tokens=100)["system"])

    def test_translation_route_sends_cache_stable_multiturn_messages(self) -> None:
        from backend import app as reader_app

        store = MemoryStorage()
        store.add_series({"id": "series", "titleEn": "Series", "titleRaw": "シリーズ"})
        store.save_episode(episode(1, "## One\nAccepted English"))
        store.save_episode(episode(2))
        calls: list[dict[str, object]] = []

        class FakeTranslator:
            def __init__(self, **_: object) -> None:
                pass
            def complete(self, system: str, messages: list[dict[str, str]], **_: object) -> DeepSeekResult:
                calls.append({"system": system, "messages": messages})
                return DeepSeekResult(
                    "## Two\nFresh English",
                    {"input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 8, "cache_miss_tokens": 2},
                    thinking_content="Checked episode continuity.",
                )

        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"READER_THINKING_LOG_DIR": directory}), patch.object(reader_app, "DeepSeekTranslator", FakeTranslator):
            result = reader_app.translate_episode("series", "ep-2", _="test", store=store)
            log_path = Path(directory) / "series_ep-2_THINKING.md"
            self.assertTrue(log_path.exists())
            self.assertIn("Checked episode continuity.", log_path.read_text(encoding="utf-8"))

        self.assertEqual(result["translatedText"], "## Two\nFresh English")
        self.assertEqual(calls[0]["system"], reader_app.EPISODE_PROMPT)
        messages = calls[0]["messages"]
        self.assertIn("already translated", messages[0]["content"])
        self.assertEqual(messages[1]["content"], "## One\nAccepted English")
        self.assertIn("JP SOURCE 2", messages[-1]["content"])
        state = store.get_conversation("series")
        self.assertEqual(state["state"]["cacheTelemetry"]["cacheHitRatio"], 0.8)


if __name__ == "__main__":
    unittest.main()
