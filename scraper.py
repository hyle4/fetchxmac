from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

X_BASE_URL = "https://x.com"
LOGIN_URL = f"{X_BASE_URL}/i/flow/login"
HOME_URL = f"{X_BASE_URL}/home"

VALID_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
RESERVED_PATHS = {
    "compose",
    "explore",
    "home",
    "i",
    "intent",
    "jobs",
    "login",
    "messages",
    "notifications",
    "privacy",
    "search",
    "settings",
    "share",
    "signup",
    "tos",
}


def _chrome_candidates() -> list[Path]:
    return [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path.home() / "Applications" / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome",
    ]


@dataclass(frozen=True, slots=True)
class Post:
    account_handle: str
    posted_at: datetime
    text: str
    url: str
    has_media: bool = False
    media_urls: tuple[str, ...] = ()


class XScrapeError(RuntimeError):
    pass


def extract_handle_from_status_href(href: str) -> str | None:
    if not href:
        return None
    parsed = urlparse(href)
    path = parsed.path if parsed.scheme else href
    parts = [part for part in path.split("/") if part]
    if len(parts) < 3 or parts[1] != "status":
        return None
    handle = parts[0].lstrip("@")
    if handle.lower() in RESERVED_PATHS or not VALID_HANDLE_RE.fullmatch(handle):
        return None
    return handle.lower()


def build_feed_post(candidate: dict[str, Any]) -> Post | None:
    status_href = candidate.get("status_href") or ""
    author_handle = extract_handle_from_status_href(status_href)
    if not author_handle:
        return None
    text = (candidate.get("text") or "").strip()
    posted_at_raw = candidate.get("posted_at") or ""
    has_media = bool(candidate.get("has_media"))
    media_urls = tuple(candidate.get("img_urls") or [])
    if not posted_at_raw or (not text and not has_media):
        return None
    try:
        posted_at = datetime.fromisoformat(posted_at_raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    url = status_href if status_href.startswith("http") else f"{X_BASE_URL}{status_href}"
    return Post(
        account_handle=author_handle,
        posted_at=posted_at,
        text=text,
        url=url,
        has_media=has_media,
        media_urls=media_urls,
    )


_EXTRACT_JS = """
return Array.from(document.querySelectorAll('article[data-testid="tweet"]')).map(node => {
    const timeLink  = node.querySelector("time")?.closest("a[href*='/status/']");
    const statusHref = timeLink?.getAttribute("href")
        ?? Array.from(node.querySelectorAll("a[href*='/status/']"))
            .map(a => a.getAttribute("href") ?? "")
            .find(h => /\\/status\\/\\d+/.test(h))
        ?? "";
    const socialCtx = node.querySelector("[data-testid='socialContext']")?.innerText ?? "";
    return {
        status_href: statusHref,
        posted_at:   node.querySelector("time")?.getAttribute("datetime") ?? "",
        text:        node.querySelector("div[data-testid='tweetText']")?.innerText ?? "",
        has_media:   Boolean(node.querySelector(
            "div[data-testid='tweetPhoto'],"  +
            "div[data-testid='videoPlayer']," +
            "video,audio,"                    +
            "img[src*='pbs.twimg.com/media'],"  +
            "img[src*='ext_tw_video_thumb'],"    +
            "div[data-testid='previewInterstitial']"
        )),
        img_urls: Array.from(node.querySelectorAll(
            "img[src*='pbs.twimg.com/media'], img[src*='ext_tw_video_thumb']"
        )).slice(0, 4).map(img => {
            var s = img.getAttribute("src") || "";
            return s.replace(/name=\\w+/, "name=medium");
        }).filter(s => s.length > 0),
        is_pinned: socialCtx.includes("Pinned"),
    };
});
"""


def _profile_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "fetchxmac" / "uc_profile"


def _marker_path() -> Path:
    return _profile_dir() / ".session_ok"


def has_saved_session() -> bool:
    return _marker_path().exists()


def save_session_marker() -> None:
    _profile_dir().mkdir(parents=True, exist_ok=True)
    _marker_path().touch()


def _discover_chrome_binary() -> Path:
    override = os.environ.get("FETCHXMAC_CHROME_BIN")
    if override:
        return Path(override).expanduser()
    candidates = _chrome_candidates()
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def _chrome_version_main(chrome_bin: Path) -> int | None:
    override = os.environ.get("FETCHXMAC_CHROME_VERSION")
    if override:
        try:
            return int(override)
        except ValueError as exc:
            raise XScrapeError("FETCHXMAC_CHROME_VERSION must be an integer.") from exc

    try:
        result = subprocess.run(
            [str(chrome_bin), "--version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except OSError:
        return None

    match = re.search(r"(\d+)\.", result.stdout)
    if not match:
        return None
    return int(match.group(1))


def _kill_uc_chrome() -> None:
    profile_fragment = str(_profile_dir())
    try:
        result = subprocess.run(
            ["pgrep", "-f", profile_fragment],
            capture_output=True,
            text=True,
            timeout=5,
        )
        for line in result.stdout.splitlines():
            pid = line.strip()
            if not pid.isdigit():
                continue
            try:
                os.kill(int(pid), signal.SIGKILL)
            except (PermissionError, ProcessLookupError):
                pass
    except Exception:
        pass

    time.sleep(0.5)
    for name in ("lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie"):
        lock = _profile_dir() / name
        try:
            if lock.exists():
                lock.unlink()
        except Exception:
            pass


class XFeedScraper:
    def __init__(
        self,
        *,
        headless: bool = True,
        delay_ms: int = 1200,
        timeout_ms: int = 15000,
    ) -> None:
        self.headless = headless
        self.delay_ms = delay_ms
        self.timeout_ms = timeout_ms
        self._driver = None
        self._chrome_pid: int | None = None

    def __enter__(self) -> XFeedScraper:
        try:
            import undetected_chromedriver as uc
        except ImportError as exc:
            raise XScrapeError("Run: pip install undetected-chromedriver selenium") from exc

        _kill_uc_chrome()
        _profile_dir().mkdir(parents=True, exist_ok=True)

        chrome_bin = _discover_chrome_binary()
        if not chrome_bin.exists():
            raise XScrapeError(
                "Google Chrome was not found. Install it in /Applications or set FETCHXMAC_CHROME_BIN."
            )

        options = uc.ChromeOptions()
        options.binary_location = str(chrome_bin)

        chrome_kwargs: dict[str, Any] = {
            "options": options,
            "user_data_dir": str(_profile_dir()),
            "headless": self.headless,
            "use_subprocess": True,
        }
        version_main = _chrome_version_main(chrome_bin)
        if version_main is not None:
            chrome_kwargs["version_main"] = version_main

        self._driver = uc.Chrome(**chrome_kwargs)
        self._driver.set_page_load_timeout(self.timeout_ms / 1000)

        try:
            self._chrome_pid = self._driver.browser_pid
        except Exception:
            self._chrome_pid = None

        return self

    def __exit__(self, *_: object) -> None:
        if self._driver is not None:
            try:
                self._driver.quit()
            except Exception:
                pass
        if self._chrome_pid:
            try:
                os.kill(self._chrome_pid, signal.SIGKILL)
            except (PermissionError, ProcessLookupError):
                pass
        _kill_uc_chrome()

    def ensure_authenticated(self, *, force_login: bool = False) -> None:
        self._driver.get(HOME_URL)
        self._sleep(2.5)
        if self._looks_authenticated():
            save_session_marker()
            return
        if not force_login:
            raise XScrapeError("Not logged in. Run fetchxmac and choose Login.")
        self._driver.get(LOGIN_URL)
        self._wait_for_login()

    def _wait_for_login(self) -> None:
        print("Complete the X login in the browser window.", flush=True)
        deadline = time.time() + 300
        while time.time() < deadline:
            time.sleep(2)
            url = self._driver.current_url.lower()
            if "/i/flow/login" not in url and "/login" not in url:
                self._sleep(1.5)
                if self._looks_authenticated():
                    save_session_marker()
                    print("Login detected - session saved.")
                    return
        raise XScrapeError("Login timed out after 5 minutes.")

    def _looks_authenticated(self) -> bool:
        url = self._driver.current_url.lower()
        if "/login" in url or "/i/flow/" in url:
            return False
        for path in ("/home", "/notifications", "/messages", "/explore"):
            if path in url:
                return True
        for sel in (
            "[data-testid='AppTabBar_Home_Link']",
            "[data-testid='SideNav_NewTweet_Button']",
            "[data-testid='primaryColumn']",
            "article[data-testid='tweet']",
        ):
            try:
                if self._driver.find_elements("css selector", sel):
                    return True
            except Exception:
                pass
        return False

    def collect_tab_posts(self, *, tab: str = "for_you", limit: int = 54) -> list[Post]:
        self._driver.get(HOME_URL)
        self._sleep(2)

        if tab == "following":
            self._click_tab("Following")
            self._sleep(1.5)

        posts: dict[str, Post] = {}
        stagnant = 0

        while len(posts) < limit and stagnant < 10:
            before = len(posts)
            for candidate in self._extract_candidates():
                post = build_feed_post(candidate)
                if post and post.url not in posts:
                    posts[post.url] = post
                if len(posts) >= limit:
                    break
            if len(posts) >= limit:
                break
            prev_h = self._driver.execute_script("return document.body.scrollHeight")
            self._driver.execute_script("window.scrollBy(0, 3000)")
            self._sleep(1)
            curr_h = self._driver.execute_script("return document.body.scrollHeight")
            stagnant = stagnant + 1 if (len(posts) == before and curr_h == prev_h) else 0

        return list(posts.values())[:limit]

    def post_tweet(self, text: str, _debug: bool = False) -> None:
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys

        def _dbg(msg: str) -> None:
            if _debug:
                print(f"  [dbg] {msg}", flush=True)

        self._driver.get(f"{X_BASE_URL}/compose/post")
        self._sleep(2.5)
        _dbg(f"URL after navigate: {self._driver.current_url}")

        dialog = None
        for dsel in (
            "[aria-modal='true']",
            "[role='dialog']",
            "[data-testid='mask']",
        ):
            els = self._driver.find_elements("css selector", dsel)
            _dbg(f"dialog selector '{dsel}' -> {len(els)} element(s)")
            if els:
                dialog = els[0]
                break
        _dbg(f"dialog found: {dialog is not None}")

        scope = dialog if dialog else self._driver

        textarea = None
        for sel in (
            "[data-testid='tweetTextarea_0']",
            "div.public-DraftEditor-content",
            "div[contenteditable='true']",
        ):
            els = scope.find_elements("css selector", sel)
            _dbg(f"  scoped '{sel}' -> {len(els)} element(s)")
            if els and textarea is None:
                textarea = els[0]

        if textarea is None:
            raise XScrapeError("Could not open compose box.")
        _dbg(f"textarea tag={textarea.tag_name} testid={textarea.get_attribute('data-testid')}")

        try:
            ActionChains(self._driver).click(textarea).perform()
            self._sleep(0.3)
            ActionChains(self._driver).send_keys(text).perform()
            self._sleep(0.8)
        except Exception as exc:
            raise XScrapeError("Could not type into compose box.") from exc

        editor_text = self._driver.execute_script("return arguments[0].innerText;", textarea)
        _dbg(f"editor innerText after typing: {repr(editor_text)}")

        post_btn = None
        for sel in ("[data-testid='tweetButton']", "[data-testid='tweetButtonInline']"):
            els = scope.find_elements("css selector", sel)
            _dbg(f"button selector '{sel}' -> {len(els)} element(s)")
            if els and post_btn is None:
                post_btn = els[0]

        if post_btn is None:
            raise XScrapeError("Could not find the Post button.")

        disabled = post_btn.get_attribute("disabled")
        aria_dis = post_btn.get_attribute("aria-disabled")
        btn_text = post_btn.text
        _dbg(f"button disabled={disabled!r} aria-disabled={aria_dis!r} text={btn_text!r}")

        if disabled is not None or aria_dis == "true":
            raise XScrapeError("Post button is disabled - text did not register in the editor.")

        self._driver.set_window_size(1280, 900)
        self._sleep(0.3)

        url_before = self._driver.current_url

        self._driver.execute_script("arguments[0].scrollIntoView({block:'center'});", post_btn)
        self._sleep(0.3)

        rect = self._driver.execute_script(
            "var r=arguments[0].getBoundingClientRect(); return {top:r.top,left:r.left,w:r.width,h:r.height,visible:(r.width>0&&r.height>0)};",
            post_btn,
        )
        _dbg(f"button rect: {rect}")

        self._driver.execute_script(
            """
            var el = arguments[0];
            ['mouseover','mouseenter','mousemove','mousedown','mouseup','click'].forEach(function(t){
                el.dispatchEvent(new MouseEvent(t, {bubbles:true, cancelable:true, view:window}));
            });
            """,
            post_btn,
        )
        _dbg("attempted: JS full MouseEvent sequence on tweetButton")
        self._sleep(2.5)
        _dbg(f"URL after JS events: {self._driver.current_url}")

        if self._driver.current_url != url_before:
            return

        modifier = getattr(Keys, "COMMAND", Keys.META)
        ActionChains(self._driver).move_to_element(textarea).click().perform()
        self._sleep(0.3)
        ActionChains(self._driver).key_down(modifier).send_keys(Keys.RETURN).key_up(modifier).perform()
        _dbg("attempted: Command+Enter on textarea")
        self._sleep(2.5)
        _dbg(f"URL after Command+Enter: {self._driver.current_url}")

        if self._driver.current_url == url_before:
            _dbg("WARNING: URL unchanged after all attempts")

    def _click_tab(self, label: str) -> None:
        try:
            tabs = self._driver.find_elements("css selector", '[role="tab"]')
            for tab in tabs:
                if label.lower() in tab.text.lower():
                    tab.click()
                    return
            following_link = self._driver.find_elements(
                "css selector",
                'a[href="/home"][role="tab"], a[href*="following"]',
            )
            if following_link:
                following_link[0].click()
        except Exception:
            pass

    def _extract_candidates(self) -> list[dict[str, Any]]:
        try:
            result = self._driver.execute_script(_EXTRACT_JS)
            return result if isinstance(result, list) else []
        except Exception:
            return []

    def _sleep(self, factor: float = 1.0) -> None:
        time.sleep((self.delay_ms / 1000) * factor)
