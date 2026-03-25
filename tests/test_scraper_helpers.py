from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fetchxmac.scraper import (
    X_BASE_URL,
    _discover_chrome_binary,
    _profile_dir,
    build_feed_post,
    extract_handle_from_status_href,
    has_saved_session,
    save_session_marker,
)


class StatusHrefParsingTests(unittest.TestCase):
    def test_extracts_handle_from_status_path(self) -> None:
        self.assertEqual(
            extract_handle_from_status_href("/Example_User/status/1234567890"),
            "example_user",
        )

    def test_extracts_handle_from_full_status_url(self) -> None:
        self.assertEqual(
            extract_handle_from_status_href("https://x.com/Example123/status/1234567890"),
            "example123",
        )

    def test_ignores_reserved_route(self) -> None:
        self.assertIsNone(extract_handle_from_status_href("/home/status/1234567890"))

    def test_ignores_non_status_path(self) -> None:
        self.assertIsNone(extract_handle_from_status_href("/Example_User"))


class BuildFeedPostTests(unittest.TestCase):
    def test_builds_text_post(self) -> None:
        post = build_feed_post(
            {
                "status_href": "/Example/status/1234567890",
                "posted_at": "2026-03-15T12:34:56.000Z",
                "text": "hello world",
                "has_media": False,
                "img_urls": [],
            }
        )

        self.assertIsNotNone(post)
        assert post is not None
        self.assertEqual(post.account_handle, "example")
        self.assertEqual(post.url, f"{X_BASE_URL}/Example/status/1234567890")
        self.assertEqual(post.text, "hello world")
        self.assertFalse(post.has_media)

    def test_builds_media_only_post(self) -> None:
        post = build_feed_post(
            {
                "status_href": "/Example/status/1234567890",
                "posted_at": "2026-03-15T12:34:56.000Z",
                "text": "",
                "has_media": True,
                "img_urls": ["https://pbs.twimg.com/media/example.jpg"],
            }
        )

        self.assertIsNotNone(post)
        assert post is not None
        self.assertTrue(post.has_media)
        self.assertEqual(post.media_urls, ("https://pbs.twimg.com/media/example.jpg",))

    def test_rejects_invalid_timestamp(self) -> None:
        post = build_feed_post(
            {
                "status_href": "/Example/status/1234567890",
                "posted_at": "not-a-timestamp",
                "text": "hello world",
                "has_media": False,
            }
        )

        self.assertIsNone(post)

    def test_rejects_missing_content(self) -> None:
        post = build_feed_post(
            {
                "status_href": "/Example/status/1234567890",
                "posted_at": "2026-03-15T12:34:56.000Z",
                "text": "",
                "has_media": False,
            }
        )

        self.assertIsNone(post)


class SessionMarkerTests(unittest.TestCase):
    def test_save_session_marker_creates_marker_file(self) -> None:
        profile_dir = MagicMock()
        marker_path = MagicMock()
        marker_path.exists.side_effect = [False, True]

        with patch("fetchxmac.scraper._profile_dir", return_value=profile_dir):
            with patch("fetchxmac.scraper._marker_path", return_value=marker_path):
                self.assertFalse(has_saved_session())

                save_session_marker()

                self.assertTrue(has_saved_session())

        profile_dir.mkdir.assert_called_once_with(parents=True, exist_ok=True)
        marker_path.touch.assert_called_once_with()
        self.assertEqual(marker_path.exists.call_count, 2)


class MacSpecificHelpersTests(unittest.TestCase):
    def test_profile_dir_uses_mac_application_support(self) -> None:
        with patch("fetchxmac.scraper.Path.home", return_value=Path("/Users/tester")):
            self.assertEqual(
                _profile_dir(),
                Path("/Users/tester/Library/Application Support/fetchxmac/uc_profile"),
            )

    @patch.dict(
        "fetchxmac.scraper.os.environ",
        {"FETCHXMAC_CHROME_BIN": "~/Chrome.app/Contents/MacOS/Google Chrome"},
        clear=False,
    )
    def test_chrome_binary_honors_env_override(self) -> None:
        self.assertEqual(
            _discover_chrome_binary(),
            Path("~/Chrome.app/Contents/MacOS/Google Chrome").expanduser(),
        )


if __name__ == "__main__":
    unittest.main()
