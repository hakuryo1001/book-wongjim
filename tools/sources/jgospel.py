"""jgospel.net lyrics found by a Google search limited to that site.

jgospel's own search index returns no hits, and the 樂壇 listing is not
walked. Hits are Google results for ``site:jgospel.net`` plus the song title,
stored in cache/jgospel/google.json. A plain HTTP request to Google returns
no result rows, so that file is filled from a browser search.
"""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from common import CACHE, sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.lyrics_flag import clean_lyric_text, looks_like_lyrics

HEADING_SPLIT = re.compile(r"\s*[-–—]\s*")
HITS_PATH = CACHE / "jgospel" / "google.json"
# The page is titled 寧願給你欺騙. Google does not list it for the catalog title 被.
KNOWN = {
    "tv-0056": {
        "title": "寧願給你欺騙",
        "singer": "汪明荃",
        "url": (
            "https://www.jgospel.net/ContentDetail.aspx"
            "?contentID=30075&contentTypeID=292&urlRewrite=true&languageID=1"
        ),
    }
}


class JgospelAdapter(Adapter):
    name = "jgospel"
    stores_text = True

    def __init__(self, gate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._hits = _read_hits()

    def search(self, song: dict) -> list[Candidate]:
        found: list[Candidate] = []
        seen: set[str] = set()
        titles = [title for title in (song.get("search_titles") or [song.get("title") or ""]) if title]
        for title in titles:
            for row in self._hits.get(title) or []:
                url = row.get("url") or ""
                if not url or url in seen:
                    continue
                seen.add(url)
                found.append(_candidate(row, title))
        extra = KNOWN.get(song.get("id") or "")
        if extra and extra["url"] not in seen:
            found.append(_candidate(extra, titles[0] if titles else extra["title"]))
        return found

    def fetch(self, candidate: Candidate) -> FetchResult:
        response, error = self.gate.get(candidate.url, respect_robots=False)
        if response is None:
            return FetchResult(url=candidate.url, retrieved_at=utc_now(), error=error or "")
        if response.status_code >= 400:
            return FetchResult(
                url=response.url,
                retrieved_at=utc_now(),
                status_code=response.status_code,
                error=f"HTTP {response.status_code}",
            )
        text = article_lyric(response.text)
        return FetchResult(
            url=response.url,
            retrieved_at=utc_now(),
            sha256=sha256_text(text or candidate.url),
            page_title=candidate.title,
            text=text or None,
            stores_text=bool(text),
            status_code=response.status_code,
            note="Lyric block fetched." if text else "No lyric block on the page.",
        )


def article_lyric(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    node = soup.select_one("div.detail")
    if node is None:
        return ""
    text = node.get_text("\n", strip=True)
    text = re.sub(r"^歌詞:\s*", "", text)
    if not looks_like_lyrics(text):
        return ""
    return clean_lyric_text(text)


def split_heading(heading: str) -> tuple[str, str]:
    heading = re.sub(r"\s+", " ", heading or "").strip()
    heading = re.sub(r"\s*<.*$", "", heading).strip()
    parts = HEADING_SPLIT.split(heading, maxsplit=1)
    if len(parts) == 2 and parts[0] and parts[1]:
        return parts[1], parts[0]
    return heading, ""


def _candidate(row: dict, query: str) -> Candidate:
    return Candidate(
        title=row.get("title") or "",
        url=row["url"],
        singer=row.get("singer") or "",
        source="jgospel",
        query=query,
        fingerprint=sha256_text(row["url"]),
        looks_like_lyrics=None,
    )


def _read_hits() -> dict[str, list[dict]]:
    if not HITS_PATH.exists():
        return {}
    try:
        payload = json.loads(HITS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}
    return payload
