from __future__ import annotations

import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fetchxmac import cli


class BuildParserTests(TestCase):
    def test_parser_defaults(self) -> None:
        args = cli.build_parser().parse_args([])

        self.assertEqual(args.posts, 54)
        self.assertFalse(args.show_browser)
        self.assertFalse(args.relogin)
        self.assertEqual(args.delay_ms, 1200)
        self.assertEqual(args.timeout_ms, 15000)


class KillCommandTests(TestCase):
    @patch("builtins.print")
    @patch("fetchxmac.cli._kill_uc_chrome")
    @patch("fetchxmac.cli._layout", return_value=(80, "", "-" * 40))
    def test_kill_command_calls_cleanup_helper(
        self,
        _layout: object,
        kill_uc_chrome: object,
        _print: object,
    ) -> None:
        exit_code = cli.kill_cmd([])

        self.assertEqual(exit_code, 0)
        kill_uc_chrome.assert_called_once()
