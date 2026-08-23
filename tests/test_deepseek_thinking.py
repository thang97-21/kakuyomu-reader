from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import Any

from backend.config import DEFAULT_CONFIG
from backend.deepseek import DeepSeekTranslator


class _RecordingMessages:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] | None = None

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return SimpleNamespace(
            content=[
                SimpleNamespace(type="thinking", thinking="Continuity checked."),
                SimpleNamespace(type="text", text="Translated text."),
            ],
            usage=SimpleNamespace(input_tokens=12, output_tokens=3, cache_read_input_tokens=0, cache_creation_input_tokens=0),
        )


class DeepSeekThinkingTests(unittest.TestCase):
    def test_episode_thinking_is_enabled_by_default_and_omits_top_p(self) -> None:
        self.assertTrue(DEFAULT_CONFIG["episode_translation"]["thinking"]["enabled"])
        recorder = _RecordingMessages()
        client = object.__new__(DeepSeekTranslator)
        client.model = "deepseek-v4-flash"
        client.client = SimpleNamespace(messages=recorder)

        result = client.complete(
            "system", [{"role": "user", "content": "episode"}],
            max_output_tokens=1024,
            top_p=0.95,
            thinking=DEFAULT_CONFIG["episode_translation"]["thinking"],
        )

        self.assertEqual(recorder.kwargs["thinking"]["type"], "enabled")
        self.assertNotIn("top_p", recorder.kwargs)
        self.assertEqual(result.thinking_content, "Continuity checked.")


if __name__ == "__main__":
    unittest.main()
