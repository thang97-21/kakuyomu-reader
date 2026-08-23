from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.thinking_log import write_thinking_log


class ThinkingLogTests(unittest.TestCase):
    def test_writes_mtls_shaped_markdown_only_when_reasoning_exists(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = write_thinking_log(
                output_dir=Path(directory) / "THINKING", episode_id="episode-1",
                model="deepseek-v4-flash", api_thinking="Checked continuity.",
            )
            self.assertIsNotNone(path)
            content = path.read_text(encoding="utf-8")
            self.assertIn("# Thinking Process — episode-1", content)
            self.assertIn("## API reasoning (reasoning_content)", content)
            self.assertTrue(content.endswith("Checked continuity.\n"))
            self.assertIsNone(write_thinking_log(
                output_dir=Path(directory) / "THINKING", episode_id="episode-2",
                model="deepseek-v4-flash", api_thinking=None,
            ))
