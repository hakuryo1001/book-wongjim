"""Chinese Wikipedia article lookup.

robots.txt allows /wiki/ article URLs and disallows the Action API and Special:Search.
This adapter requests the article URL for each title and does not follow a redirect
onto a disallowed path. Only the page title and a short fingerprint are kept.
"""

from __future__ import annotations

import re
from urllib.parse import quote

from common import sha256_bytes, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import HostGate, read_search_cache, write_search_cache

TITLE_RE = re.compile(r"<title>(.*?)</title>", re.I | re.S)
WIKI_SUFFIX = re.compile(r"\s*[-–—]\s*[维維]基百科.*$")


class WikipediaAdapter(Adapter):
    name = "wikipedia"
    stores_text = False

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
                error, cached = self._lookup(query)
                if error:
                    self.errors.append(f"{query}: {error}")
                if cached is not None:
                    write_search_cache(self.name, query, cached)
            for row in cached or []:
                if row["url"] in seen:
                    continue
                seen.add(row["url"])
                found.append(
                    Candidate(
                        title=row.get("title") or query,
                        url=row["url"],
                        source=self.name,
                        query=query,
                        fingerprint=row.get("fingerprint") or "",
                        status_code=row.get("status") or 200,
                    )
                )
        return found

    def _lookup(self, query: str) -> tuple[str | None, list[dict] | None]:
        slug = quote(query.replace(" ", "_"), safe="")
        url = "https://zh.wikipedia.org/wiki/" + slug
        response, error = self.gate.get(url, allow_redirects=False)
        if response is None:
            return error, None
        try:
            if response.status_code != 200:
                return None, []
            chunk = next(response.iter_content(16384), b"")
        finally:
            response.close()
        head = chunk.decode("utf-8", errors="replace")
        match = TITLE_RE.search(head)
        title = re.sub(r"\s+", " ", match.group(1)).strip() if match else query
        title = WIKI_SUFFIX.sub("", title).strip() or query
        return None, [
            {
                "title": title,
                "url": url,
                "fingerprint": sha256_bytes(chunk),
                "status": 200,
            }
        ]

    def fetch(self, candidate: Candidate) -> FetchResult:
        if candidate.fingerprint:
            return FetchResult(
                url=candidate.url,
                retrieved_at=utc_now(),
                sha256=candidate.fingerprint,
                page_title=candidate.title,
                text=None,
                stores_text=False,
                status_code=candidate.status_code or 200,
                note="Locator only. The article body was not stored. Wikipedia's Action API is disallowed by robots.txt, so this is an article-title lookup.",
            )
        return FetchResult(
            url=candidate.url,
            retrieved_at=utc_now(),
            page_title=candidate.title,
            text=None,
            stores_text=False,
            error="no fingerprint",
            note="Locator only. The article body was not stored.",
        )
