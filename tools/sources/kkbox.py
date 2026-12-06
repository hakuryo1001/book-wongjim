"""KKBOX search pages. The site is largely client-rendered; failures are recorded, not guessed."""

from __future__ import annotations

import threading
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import HostGate, read_search_cache, write_search_cache
from sources.page_text import html_lyric


class KkboxAdapter(Adapter):
    name = "kkbox"
    stores_text = True

    def __init__(self, gate: HostGate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._empty_pages = 0
        self.stopped = False
        self._lock = threading.Lock()

    def search(self, song: dict) -> list[Candidate]:
        if self.stopped:
            return []
        found: list[Candidate] = []
        seen: set[str] = set()
        for query in song.get("search_titles") or []:
            cached = None if self.refresh else read_search_cache(self.name, query)
            if cached is None:
                cached = self._search_query(query)
                if cached is not None:
                    write_search_cache(self.name, query, cached)
            elif not cached:
                self._note_failure(f"{query}: cached empty result")
                if self.stopped:
                    return found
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
                    )
                )
        return found

    def _search_query(self, query: str) -> list[dict] | None:
        url = "https://www.kkbox.com/hk/tc/search?q=" + quote(query)
        response, error = self.gate.get(url)
        if response is None:
            self._note_failure(f"{query}: {error}")
            return None
        if response.status_code >= 400:
            self._note_failure(f"{query}: HTTP {response.status_code}")
            return []
        html = response.content[:1_500_000].decode(response.encoding or "utf-8", errors="replace")
        soup = BeautifulSoup(html, "html.parser")
        rows = []
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            if "/song/" not in href and "song" not in href:
                continue
            title = anchor.get_text(" ", strip=True)
            if not title or len(title) > 80:
                continue
            rows.append({"title": title, "url": urljoin(response.url, href), "singer": ""})
        if not rows:
            self._note_failure(f"{query}: no song links in the HTML (page is likely client-rendered)")
        else:
            with self._lock:
                self._empty_pages = 0
        return rows

    def _note_failure(self, message: str) -> None:
        with self._lock:
            self.errors.append(message)
            self._empty_pages += 1
            if self._empty_pages >= 3 and not self.stopped:
                self.stopped = True
                self.errors.append("stopped: three lookups in a row found nothing")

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
        html = response.content[:1_500_000].decode(response.encoding or "utf-8", errors="replace")
        text = html_lyric(html)
        return FetchResult(
            url=response.url,
            retrieved_at=utc_now(),
            sha256=sha256_text(text or candidate.url),
            page_title=candidate.title,
            text=text or None,
            stores_text=bool(text),
            status_code=response.status_code,
            note="Song page fetched.",
        )
