"""魔鏡歌詞網 search. The lyric block is stored when it is this song's lyric."""

from __future__ import annotations

import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import HostGate, read_search_cache, write_search_cache
from sources.page_text import html_lyric

SEARCH_URL = "https://mojim.com/search?q={query}"


class MojimAdapter(Adapter):
    name = "mojim"
    stores_text = True

    def __init__(self, gate: HostGate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []

    def search(self, song: dict) -> list[Candidate]:
        found: list[Candidate] = []
        seen: set[str] = set()
        for query in song.get("search_titles") or []:
            cache_key = query
            cached = None if self.refresh else read_search_cache(self.name, cache_key)
            if cached is None:
                cached = self._search_query(query)
                if cached is not None:
                    write_search_cache(self.name, cache_key, cached)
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
        url = SEARCH_URL.format(query=quote(query))
        response, error = self.gate.get(url)
        if response is None:
            self.errors.append(f"{query}: {error}")
            return None
        if response.status_code >= 400:
            self.errors.append(f"{query}: HTTP {response.status_code}")
            return []
        html = response.content[:1_500_000].decode(response.encoding or "utf-8", errors="replace")
        soup = BeautifulSoup(html, "html.parser")
        rows = []
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            title = anchor.get_text(" ", strip=True)
            if not title or len(title) > 80:
                continue
            if not re.search(r"\.htm(l)?($|\?)", href, re.I):
                continue
            absolute = urljoin(response.url, href)
            singer = ""
            parent_text = anchor.parent.get_text(" ", strip=True) if anchor.parent else ""
            if parent_text and title in parent_text:
                singer = parent_text.replace(title, " ", 1).strip(" -|/")[:80]
            rows.append({"title": title, "url": absolute, "singer": singer})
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
            note="Lyric page fetched.",
        )
