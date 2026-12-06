"""JOOX search. The single page is opened and its lyric is stored when it is this song."""

from __future__ import annotations

import threading
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import read_search_cache, write_search_cache
from sources.page_text import html_lyric

SEARCH = "https://www.joox.com/hk/search/{query}"


class JooxAdapter(Adapter):
    name = "joox"
    stores_text = True

    def __init__(self, gate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._fails = 0
        self.stopped = False
        self._lock = threading.Lock()

    def search(self, song: dict) -> list[Candidate]:
        if self.stopped:
            return []
        found: list[Candidate] = []
        seen: set[str] = set()
        for title in song.get("search_titles") or []:
            query = f"{title} 黃霑"
            cached = None if self.refresh else read_search_cache(self.name, query)
            if cached is None:
                cached = self._search_query(query)
                if cached is not None:
                    write_search_cache(self.name, query, cached)
            if self.stopped:
                break
            for row in cached or []:
                if row["url"] in seen:
                    continue
                seen.add(row["url"])
                found.append(
                    Candidate(
                        title=row.get("title") or "",
                        url=row["url"],
                        singer=row.get("singer") or "",
                        source=self.name,
                        query=query,
                        fingerprint=sha256_text(row["url"]),
                        looks_like_lyrics=None,
                    )
                )
        return found

    def _fail(self, message: str) -> None:
        with self._lock:
            self.errors.append(message)
            self._fails += 1
            if self._fails >= 3 and not self.stopped:
                self.stopped = True
                self.errors.append("stopped: three JOOX lookups in a row failed")

    def _ok(self) -> None:
        with self._lock:
            self._fails = 0

    def _search_query(self, query: str) -> list[dict] | None:
        response, error = self.gate.get(SEARCH.format(query=quote(query)))
        if response is None:
            self._fail(f"{query}: {error}")
            return None
        if response.status_code >= 400:
            self._fail(f"{query}: HTTP {response.status_code}")
            return None
        self._ok()
        soup = BeautifulSoup(response.text, "html.parser")
        rows = []
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            if "/single/" not in href:
                continue
            page = urljoin("https://www.joox.com", href.split("?")[0])
            if page in seen:
                continue
            seen.add(page)
            parent = anchor.find_parent(lambda tag: "songDetail" in (tag.get("class") or []))
            blob = parent.get_text("\n", strip=True) if parent else anchor.get_text("\n", strip=True)
            lines = [line.strip() for line in blob.splitlines() if line.strip() and line.strip() != "VIP"]
            title = lines[0] if lines else ""
            singer = lines[1] if len(lines) > 1 else ""
            if title and page:
                rows.append({"title": title, "url": page, "singer": singer})
        return rows

    def fetch(self, candidate: Candidate) -> FetchResult:
        response, error = self.gate.get(candidate.url)
        if response is None:
            return FetchResult(url=candidate.url, retrieved_at=utc_now(), error=error or "")
        if response.status_code >= 400:
            return FetchResult(
                url=response.url,
                retrieved_at=utc_now(),
                status_code=response.status_code,
                error=f"HTTP {response.status_code}",
            )
        text = html_lyric(response.text)
        return FetchResult(
            url=response.url,
            retrieved_at=utc_now(),
            sha256=sha256_text(text or candidate.url),
            page_title=candidate.title,
            text=text or None,
            stores_text=bool(text),
            status_code=response.status_code,
            note="Single page fetched.",
        )
