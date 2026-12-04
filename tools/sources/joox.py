"""JOOX search. Song pages are located. Lyric text is not stored."""

from __future__ import annotations

from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import read_search_cache, write_search_cache

SEARCH = "https://www.joox.com/hk/search/{query}"


class JooxAdapter(Adapter):
    name = "joox"
    stores_text = False

    def __init__(self, gate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._fails = 0
        self.stopped = False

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
        self.errors.append(message)
        self._fails += 1
        if self._fails >= 3 and not self.stopped:
            self.stopped = True
            self.errors.append("stopped: three JOOX lookups in a row failed")

    def _search_query(self, query: str) -> list[dict] | None:
        response, error = self.gate.get(SEARCH.format(query=quote(query)))
        if response is None:
            self._fail(f"{query}: {error}")
            return None
        if response.status_code >= 400:
            self._fail(f"{query}: HTTP {response.status_code}")
            return None
        self._fails = 0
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
        return FetchResult(
            url=candidate.url,
            retrieved_at=utc_now(),
            sha256=candidate.fingerprint or sha256_text(candidate.url),
            page_title=candidate.title,
            text=None,
            stores_text=False,
            note="JOOX search hit. Lyric text was not stored.",
        )
