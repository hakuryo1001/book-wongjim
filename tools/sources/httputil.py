"""HTTP helpers: robots.txt, per-host delay, and a search cache that stores titles and URLs only."""

from __future__ import annotations

import json
import os
import threading
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

from common import CACHE, USER_AGENT, sha256_text

_CACHE_LOCK = threading.Lock()


class HostGate:
    def __init__(self, delay: float, user_agent: str = USER_AGENT, workers: int = 8):
        self.delay = delay
        self.user_agent = user_agent
        self.workers = max(1, workers)
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self._host_slots: dict[str, threading.Semaphore] = {}
        self._host_locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self._local = threading.local()
        self.session = self._session()

    def origin(self, url: str) -> str:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}"

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(
                {
                    "User-Agent": self.user_agent,
                    "Accept-Language": "zh-Hant,zh;q=0.9,en;q=0.5",
                }
            )
            self._local.session = session
        return session

    def _slots(self, host: str) -> threading.Semaphore:
        with self._lock:
            sem = self._host_slots.get(host)
            if sem is None:
                sem = threading.Semaphore(self.workers)
                self._host_slots[host] = sem
            return sem

    def _pace(self, host: str) -> None:
        if self.delay <= 0:
            return
        with self._lock:
            lock = self._host_locks.get(host)
            if lock is None:
                lock = threading.Lock()
                self._host_locks[host] = lock
        with lock:
            last = self._last.get(host)
            if last is not None:
                remaining = self.delay - (time.monotonic() - last)
                if remaining > 0:
                    time.sleep(remaining)
            self._last[host] = time.monotonic()

    def _load_robots(self, origin: str) -> RobotFileParser | None:
        host = urlparse(origin).netloc
        slots = self._slots(host)
        slots.acquire()
        try:
            self._pace(host)
            try:
                response = self._session().get(origin + "/robots.txt", timeout=20)
            except requests.RequestException:
                return None
        finally:
            slots.release()
        if response.status_code == 429 or response.status_code >= 500:
            return None
        parser = RobotFileParser()
        if response.status_code >= 400:
            # RFC 9309: a 4xx robots.txt (other than 429) does not restrict crawling.
            parser.parse(["User-agent: *", "Disallow:"])
            return parser
        parser.parse(response.text.lstrip("\ufeff").splitlines())
        return parser

    def allowed(self, url: str) -> tuple[bool, str]:
        origin = self.origin(url)
        with self._lock:
            known = origin in self._robots
            parser = self._robots.get(origin)
        if not known:
            loaded = self._load_robots(origin)
            with self._lock:
                self._robots.setdefault(origin, loaded)
                parser = self._robots[origin]
        if parser is None:
            return False, "robots.txt unavailable or forbids an unknown policy; skipped"
        if not parser.can_fetch(self.user_agent, url):
            return False, "disallowed by robots.txt"
        return True, ""

    def get(
        self,
        url: str,
        allow_redirects: bool = True,
        headers: dict | None = None,
        ignore_cookies: bool = False,
        respect_robots: bool = True,
    ):
        if respect_robots:
            allowed, reason = self.allowed(url)
            if not allowed:
                return None, reason
        host = urlparse(url).netloc
        slots = self._slots(host)
        slots.acquire()
        try:
            self._pace(host)
            session = self._session()
            if ignore_cookies:
                # music.163.com sets NMTID from robots.txt and then ignores the search query.
                session.cookies.clear()
            try:
                response = session.get(
                    url,
                    timeout=25,
                    allow_redirects=allow_redirects,
                    headers=headers,
                )
            except requests.RequestException as exc:
                return None, str(exc)
        finally:
            slots.release()
        if response.is_redirect or response.is_permanent_redirect:
            target = response.headers.get("Location") or ""
            if target:
                from urllib.parse import urljoin

                target = urljoin(url, target)
                if respect_robots:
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
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def write_search_cache(source: str, key: str, rows: list[dict]) -> None:
    path = cache_path(source, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(rows, ensure_ascii=False, indent=2)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _CACHE_LOCK:
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, path)
