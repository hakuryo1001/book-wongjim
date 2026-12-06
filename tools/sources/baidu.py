"""Baidu Baike search. A lyric block on the item page is stored when it is this song."""

from __future__ import annotations

import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import HostGate, read_search_cache, write_search_cache
from sources.page_text import html_lyric


class BaiduAdapter(Adapter):
    name = "baidu"
    stores_text = True

    def __init__(self, gate: HostGate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []

    def search(self, song: dict) -> list[Candidate]:
        found: list[Candidate] = []
        seen: set[str] = set()
        for query in song.get("search_titles") or []:
            cached = None if self.refresh else read_search_cache(self.name, query)
            if cached is None:
                cached = self._search_query(query)
                if cached is not None:
                    write_search_cache(self.name, query, cached)
            for row in cached or []:
                if row["url"] in seen:
                    continue
                seen.add(row["url"])
                found.append(
                    Candidate(title=row["title"], url=row["url"], source=self.name, query=query)
                )
        return found

    def _search_query(self, query: str) -> list[dict] | None:
        url = "https://baike.baidu.com/search?word=" + quote(query)
        response, error = self.gate.get(url)
        if response is None:
            self.errors.append(f"{query}: {error}")
            return None
        if response.status_code >= 400:
            self.errors.append(f"{query}: HTTP {response.status_code}")
            return []
        html = response.content[:1_500_000].decode(response.encoding or "utf-8", errors="replace")
        if "安全验证" in html or "验证" in html[:1500] and "百度" in html[:1500]:
            self.errors.append(f"{query}: Baidu served a verification page")
            return []
        soup = BeautifulSoup(html, "html.parser")
        rows = []
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            if "/item/" not in href:
                continue
            title = anchor.get_text(" ", strip=True)
            if not title or len(title) > 80:
                continue
            absolute = urljoin(response.url, href.split("?")[0])
            rows.append({"title": title, "url": absolute})
        # A direct item page has no result list. Keep the final URL as one candidate.
        if not rows and re.search(r"/item/", response.url):
            heading = soup.find("h1")
            title = heading.get_text(" ", strip=True) if heading else query
            rows.append({"title": title, "url": response.url.split("?")[0]})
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
            note="Item page fetched.",
        )
