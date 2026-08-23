from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from tests import dry_run_deepseek


class DeveloperModeTests(unittest.TestCase):
    def test_thinking_log_switches_require_hidden_developer_mode(self) -> None:
        base = [
            "dry_run_deepseek.py", "https://kakuyomu.jp/works/12345678901234567890/episodes/98765432109876543210",
            "--episode-title", "Episode", "--raw-text", "本文。", "--extract-thinking-log",
        ]
        with patch.object(sys, "argv", base), self.assertRaises(SystemExit) as blocked:
            dry_run_deepseek.parse_args()
        self.assertEqual(blocked.exception.code, 2)
        with patch.object(sys, "argv", [*base, "--developer-mode"]):
            args = dry_run_deepseek.parse_args()
        self.assertTrue(args.developer_mode)
        self.assertTrue(args.extract_thinking_log)
