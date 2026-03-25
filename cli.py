from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import textwrap
import threading
from datetime import datetime

from .scraper import Post, XFeedScraper, XScrapeError, _kill_uc_chrome, has_saved_session


def _a(code: str) -> str:
    return f"\033[{code}m" if sys.stdout.isatty() else ""


RESET = _a("0")
BOLD = _a("1")
ITALIC = _a("3")
DIM = _a("2")
CYAN = _a("36")
GHOST = _a("38;2;38;38;38")
PASTEL_RED = _a("38;2;255;140;140")
PASTEL_PNK = _a("2") + _a("38;2;195;130;145")
PASTEL_GRN = _a("38;2;140;220;160")
PASTEL_BLU = _a("38;2;140;190;255")
PASTEL_YLW = _a("38;2;255;210;130")
PASTEL_VLT = _a("38;2;205;160;255")

AUTHOR = BOLD + CYAN
TS = _a("38;2;38;38;38")
CONTENT = ITALIC
IMG_TAG = f"{PASTEL_RED}[img]{RESET}"

_ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def _strip(s: str) -> str:
    return _ANSI_RE.sub("", s)


def _hotkey(label: str, color: str) -> str:
    return f"{BOLD}{color}{label}{RESET}"


def _layout() -> tuple[int, str, str]:
    cols = shutil.get_terminal_size((100, 40)).columns
    padding = max(4, cols // 10)
    content_w = min(92, max(56, cols - padding * 2))
    margin = " " * ((cols - content_w) // 2)
    rule = GHOST + ("- " * (content_w // 2)).rstrip() + RESET
    return content_w, margin, rule


def _status(msg: str) -> None:
    _, margin, _ = _layout()
    print(f"{margin}{DIM}{msg}{RESET}", flush=True)


_SPIN_FRAMES = [".", "..", "...", ":.", ":", ":.", "...", ".."]


class _Spinner:
    def __init__(self, msg: str) -> None:
        self._msg = msg
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        _, margin, _ = _layout()
        i = 0
        while not self._stop.is_set():
            frame = _SPIN_FRAMES[i % len(_SPIN_FRAMES)]
            print(f"\r{margin}{DIM}{self._msg}  {frame}{RESET}   ", end="", flush=True)
            i += 1
            self._stop.wait(0.18)
        _, margin, _ = _layout()
        clearlen = len(margin) + len(self._msg) + 12
        print(f"\r{' ' * clearlen}\r", end="", flush=True)

    def __enter__(self) -> "_Spinner":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=1)


def _fmt_ts(value: datetime) -> str:
    try:
        local_value = value.astimezone()
    except ValueError:
        local_value = value
    return local_value.strftime("%Y-%m-%d %H:%M")


def _render_post(post: Post, content_width: int, margin: str) -> list[str]:
    handle = f"@{post.account_handle}"
    ts_str = _fmt_ts(post.posted_at)
    gap = content_width - len(handle) - len(ts_str)
    header = f"{AUTHOR}{handle}{RESET}{' ' * max(1, gap)}{TS}{ts_str}{RESET}"

    wrapped = textwrap.wrap(post.text, width=content_width) if post.text else []

    if post.has_media:
        tag_plain_len = len("[img]")
        if wrapped:
            last = wrapped[-1]
            if len(last) + 2 + tag_plain_len <= content_width:
                body = [f"{CONTENT}{line}{RESET}" for line in wrapped[:-1]]
                body.append(f"{CONTENT}{last}{RESET}  {IMG_TAG}")
            else:
                body = [f"{CONTENT}{line}{RESET}" for line in wrapped]
                body.append(IMG_TAG)
        else:
            body = [IMG_TAG]
    else:
        body = [f"{CONTENT}{line}{RESET}" for line in wrapped]

    lines = [margin + header, ""]
    lines += [margin + line for line in body]
    return lines


def _section_header(title: str, content_width: int, margin: str, rule: str) -> list[str]:
    label = f"  {PASTEL_PNK}{title}{RESET}  "
    label_plain = f"  {title}  "
    pad = max(0, (content_width - len(label_plain)) // 2)
    return [
        margin + rule,
        margin + " " * pad + label,
        margin + rule,
    ]


def print_feeds(for_you: list[Post], following: list[Post]) -> None:
    if sys.platform == "win32":
        os.system("")

    content_width, margin, rule = _layout()

    def _block(posts: list[Post]) -> None:
        for post in posts:
            for line in _render_post(post, content_width, margin):
                print(line)
            print(margin + rule)

    print()
    for line in _section_header("FOR YOU", content_width, margin, rule):
        print(line)
    print()
    _block(for_you)

    print()
    for line in _section_header("FOLLOWING", content_width, margin, rule):
        print(line)
    print()
    _block(following)


def _prompt_compose(scraper: XFeedScraper) -> None:
    _, margin, rule = _layout()
    content_width, _, _ = _layout()

    print()
    print(f"{margin}{GHOST}{rule}{RESET}")
    print(f"{margin}  {BOLD}{PASTEL_PNK}New Post{RESET}  {DIM}(blank line to finish, Ctrl+C to cancel){RESET}")
    print(f"{margin}{GHOST}{rule}{RESET}")
    print()

    lines: list[str] = []
    try:
        while True:
            line = input(f"{margin}  ")
            if line == "" and lines:
                break
            lines.append(line)
    except (EOFError, KeyboardInterrupt):
        print(f"\n{margin}{DIM}Cancelled.{RESET}")
        return

    text = "\n".join(lines).strip()
    if not text:
        print(f"{margin}{DIM}Nothing to post.{RESET}")
        return

    char_count = len(text)
    colour = PASTEL_RED if char_count > 280 else DIM
    print()
    print(f"{margin}{colour}{char_count}/280 characters{RESET}")

    if char_count > 280:
        print(f"{margin}{PASTEL_RED}Too long - X limit is 280 characters. Post cancelled.{RESET}")
        return

    print()
    for line in textwrap.wrap(text, width=content_width):
        print(f"{margin}  {CONTENT}{line}{RESET}")
    print()

    try:
        confirm = input(f"{margin}  Post this? [{BOLD}y{RESET}/{BOLD}n{RESET}] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print(f"\n{margin}{DIM}Cancelled.{RESET}")
        return

    if confirm not in ("y", "yes"):
        print(f"{margin}{DIM}Post cancelled.{RESET}")
        return

    try:
        with _Spinner("Posting"):
            scraper.post_tweet(text, _debug=False)
        print(f"{margin}{PASTEL_GRN}Posted!{RESET}")
    except XScrapeError as exc:
        print(f"{margin}{PASTEL_RED}Failed to post: {exc}{RESET}")


def _prompt_after_feed(scraper: XFeedScraper) -> str:
    _, margin, _ = _layout()
    print()

    while True:
        try:
            choice = input(
                f"{margin}  [{_hotkey('r', PASTEL_BLU)}] Refresh"
                f"   [{_hotkey('p', PASTEL_YLW)}] Post"
                f"   [{_hotkey('m', PASTEL_VLT)}] Menu"
                f"   [{_hotkey('q', PASTEL_RED)}] Quit   "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "quit"
        if choice in ("r", "refresh", ""):
            return "refresh"
        if choice in ("p", "post", "compose"):
            _prompt_compose(scraper)
            continue
        if choice in ("m", "menu", "back"):
            return "menu"
        if choice in ("q", "quit", "exit"):
            return "quit"
        print(f"{margin}  Press r, p, m, or q.")


def _prompt_session() -> bool:
    if sys.platform == "win32":
        os.system("")

    saved = has_saved_session()
    _, margin, rule = _layout()

    print(margin + rule)
    print(f"{margin}{BOLD}fetchxmac{RESET}  {DIM}X feed reader{RESET}")
    print(margin + rule)
    print(f"{margin}  {_hotkey('1.', PASTEL_BLU)}  Login   {DIM}opens a browser - sign into X{RESET}")
    if saved:
        print(f"{margin}  {_hotkey('2.', PASTEL_GRN)}  Already logged in   {DIM}silent, no browser{RESET}")
    else:
        print(f"{margin}  {DIM}2.   Already logged in - no saved session found{RESET}")
    print()

    while True:
        choice = input(f"{margin}  [{_hotkey('1', PASTEL_BLU)}/{_hotkey('2', PASTEL_GRN)}] ").strip()
        if choice == "1":
            return True
        if choice == "2":
            if not saved:
                print(f"{margin}  No saved session - log in first (choose 1).")
                continue
            return False
        print(f"{margin}  Enter 1 or 2.")


def _main_menu() -> str:
    _, margin, rule = _layout()
    print()
    print(margin + rule)
    print(f"{margin}  {_hotkey('1.', PASTEL_BLU)}  Read feed   {DIM}For You + Following{RESET}")
    print(f"{margin}  {_hotkey('2.', PASTEL_GRN)}  Post        {DIM}compose and publish{RESET}")
    print(f"{margin}  {_hotkey('q.', PASTEL_RED)}  Quit")
    print()
    while True:
        try:
            choice = input(
                f"{margin}  [{_hotkey('1', PASTEL_BLU)}/{_hotkey('2', PASTEL_GRN)}/{_hotkey('q', PASTEL_RED)}] "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "quit"
        if choice == "1":
            return "feed"
        if choice == "2":
            return "post"
        if choice in ("q", "quit", "exit"):
            return "quit"
        print(f"{margin}  Enter 1, 2, or q.")


def _fetch(scraper: XFeedScraper, count: int) -> tuple[list[Post], list[Post]]:
    with _Spinner(f"For You  ({count} posts)"):
        for_you = scraper.collect_tab_posts(tab="for_you", limit=count)
    _status(f"  For You  - {len(for_you)} posts")

    with _Spinner(f"Following  ({count} posts)"):
        following = scraper.collect_tab_posts(tab="following", limit=count)
    _status(f"  Following - {len(following)} posts")

    return for_you, following


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fetchxmac",
        description="Fetch your X home feed - For You + Following.",
    )
    parser.add_argument("--posts", type=int, default=54, metavar="N", help="Posts per tab (default: 54).")
    parser.add_argument("--show-browser", action="store_true")
    parser.add_argument("--relogin", action="store_true")
    parser.add_argument("--delay-ms", type=int, default=1200)
    parser.add_argument("--timeout-ms", type=int, default=15000)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    do_login = args.relogin or _prompt_session()
    headless = not do_login and not args.show_browser

    _, margin, _ = _layout()
    if do_login:
        print(f"\n{margin}Browser opening - log into X, it will close automatically.\n")

    try:
        with XFeedScraper(
            headless=headless,
            delay_ms=args.delay_ms,
            timeout_ms=args.timeout_ms,
        ) as scraper:
            if headless:
                with _Spinner("Starting"):
                    scraper.ensure_authenticated(force_login=do_login)
            else:
                _status("Browser opening - complete the login...")
                scraper.ensure_authenticated(force_login=do_login)
            _status("Ready.")

            while True:
                action = _main_menu()

                if action == "quit":
                    break
                if action == "post":
                    _prompt_compose(scraper)
                    continue
                if action == "feed":
                    while True:
                        for_you, following = _fetch(scraper, args.posts)
                        print_feeds(for_you, following)

                        sub = _prompt_after_feed(scraper)
                        if sub == "refresh":
                            continue
                        if sub == "menu":
                            break
                        return 0

    except XScrapeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()

    return 0


def kill_cmd(argv: list[str] | None = None) -> int:
    del argv
    _, margin, _ = _layout()
    print(f"{margin}Killing fetchxmac Chrome processes...")
    _kill_uc_chrome()
    print(f"{margin}Done. Your regular Chrome should open normally now.")
    return 0
