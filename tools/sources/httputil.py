"""HTTP helpers: robots.txt, per-host delay, and a search cache that stores titles and URLs only."""

from __future__ import annotations

import json
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

from common import CACHE, USER_AGENT, sha256_text


class HostGate:
    def __init__(self, delay: float, user_agent: str = USER_AGENT):
        self.delay = delay
        self.user_agent = user_agent
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept-Language": "zh-Hant,zh;q=0.9,en;q=0.5",
            }
        )

    def origin(self, url: str) -> str:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}"

    def allowed(self, url: str) -> tuple[bool, str]:
        origin = self.origin(url)
        if origin not in self._robots:
            parser = RobotFileParser()
            robots_url = origin + "/robots.txt"
            try:
                self._wait(urlparse(url).netloc)
                response = self.session.get(robots_url, timeout=20)
                self._last[urlparse(url).netloc] = time.monotonic()
                if response.status_code == 429 or response.status_code >= 500:
                    self._robots[origin] = None
                elif response.status_code >= 400:
                    # RFC 9309: a 4xx robots.txt (other than 429) does not restrict crawling.
                    parser = RobotFileParser()
                    parser.parse(["User-agent: *", "Disallow:"])
                    self._robots[origin] = parser
                else:
                    parser.parse(response.text.lstrip("\ufeff").splitlines())
                    self._robots[origin] = parser
            except requests.RequestException as exc:
                self._robots[origin] = None
                return False, f"robots.txt unavailable: {exc}"
        parser = self._robots[origin]
        if parser is None:
            return False, "robots.txt unavailable or forbids an unknown policy; skipped"
        if not parser.can_fetch(self.user_agent, url):
            return False, "disallowed by robots.txt"
        return True, ""

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is None:
            return
        remaining = self.delay - (time.monotonic() - last)
        if remaining > 0:
            time.sleep(remaining)

    def get(
        self,
        url: str,
        allow_redirects: bool = True,
        headers: dict | None = None,
        ignore_cookies: bool = False,
    ):
        allowed, reason = self.allowed(url)
        if not allowed:
            return None, reason
        host = urlparse(url).netloc
        self._wait(host)
        if ignore_cookies:
            # music.163.com sets NMTID from robots.txt and then ignores the search query.
            self.session.cookies.clear()
        try:
            response = self.session.get(
                url,
                timeout=25,
                allow_redirects=allow_redirects,
                headers=headers,
            )
        except requests.RequestException as exc:
            self._last[host] = time.monotonic()
            return None, str(exc)
        self._last[host] = time.monotonic()
        if response.is_redirect or response.is_permanent_redirect:
            target = response.headers.get("Location") or ""
            if target:
                from urllib.parse import urljoin

                target = urljoin(url, target)
                allowed, reason = self.allowed(target)
                if not allowed:
                    response.close()
                    return None, f"redirect blocked: {reason}"
        return response, ""


def cache_path(source: str, key: str):
    digest = sha256_text(key)[:20]
    return CACHE / "search" / source / f"{digest}.json"


def read_search_cache(source: str, key: str) -> list[dict] | None:
    path = cache_path(source, key)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_search_cache(source: str, key: str, rows: list[dict]) -> None:
    path = cache_path(source, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
