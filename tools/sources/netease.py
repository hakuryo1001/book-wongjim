"""NetEase search. The lyric endpoint's text is stored when it is this song's lyric."""

from __future__ import annotations

import re
import threading
from urllib.parse import quote

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import read_search_cache, write_search_cache
from sources.lyrics_flag import clean_lyric_text

SEARCH = "https://music.163.com/api/search/get?s={query}&type=1&offset=0&limit=30"
LYRIC = "https://music.163.com/api/song/lyric?id={song_id}&lv=1"
SONG_ID = re.compile(r"[?&]id=(\d+)")


class NeteaseAdapter(Adapter):
    name = "netease"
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
                        fingerprint=row.get("fingerprint") or sha256_text(row["url"]),
                    )
                )
        return found

    def _fail(self, message: str) -> None:
        with self._lock:
            self.errors.append(message)
            self._fails += 1
            if self._fails >= 3 and not self.stopped:
                self.stopped = True
                self.errors.append("stopped: three NetEase lookups in a row failed")

    def _ok(self) -> None:
        with self._lock:
            self._fails = 0

    def _search_query(self, query: str) -> list[dict] | None:
        response, error = self.gate.get(
            SEARCH.format(query=quote(query)),
            headers={"Referer": "https://music.163.com/"},
            ignore_cookies=True,
        )
        if response is None:
            self._fail(f"{query}: {error}")
            return None
        if response.status_code >= 400:
            self._fail(f"{query}: HTTP {response.status_code}")
            return None
        try:
            payload = response.json()
        except ValueError as exc:
            self._fail(f"{query}: {exc}")
            return None
        if not isinstance(payload, dict):
            self._fail(f"{query}: unexpected search payload")
            return None
        result = payload.get("result")
        if not isinstance(result, dict):
            self._fail(f"{query}: search result was not a song list")
            return None
        self._ok()
        songs = result.get("songs") if isinstance(result.get("songs"), list) else []
        rows = []
        for item in songs:
            if not isinstance(item, dict):
                continue
            title = item.get("name") or ""
            artists = item.get("artists") or []
            singer = "、".join(
                artist.get("name") or "" for artist in artists if isinstance(artist, dict)
            )
            song_id = item.get("id")
            if not title or not song_id:
                continue
            url = f"https://music.163.com/song?id={song_id}"
            rows.append(
                {
                    "title": title,
                    "url": url,
                    "singer": singer,
                    "fingerprint": sha256_text(url),
                }
            )
        return rows

    def _lyric_text(self, song_id: str) -> str:
        response, error = self.gate.get(
            LYRIC.format(song_id=song_id),
            headers={"Referer": "https://music.163.com/"},
            ignore_cookies=True,
        )
        if response is None or response.status_code >= 400:
            return ""
        try:
            payload = response.json()
        except ValueError:
            return ""
        lrc = payload.get("lrc") if isinstance(payload, dict) else None
        lyric = lrc.get("lyric") if isinstance(lrc, dict) else ""
        if not isinstance(lyric, str):
            return ""
        self._ok()
        return clean_lyric_text(lyric)

    def fetch(self, candidate: Candidate) -> FetchResult:
        match = SONG_ID.search(candidate.url or "")
        lyric = self._lyric_text(match.group(1)) if match else ""
        return FetchResult(
            url=candidate.url,
            retrieved_at=utc_now(),
            sha256=sha256_text(lyric or candidate.url),
            page_title=candidate.title,
            text=lyric or None,
            stores_text=bool(lyric),
            note="Lyric endpoint fetched.",
        )
