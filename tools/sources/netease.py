"""NetEase search. A lyric endpoint is read only to set a yes/no flag."""

from __future__ import annotations

from urllib.parse import quote

from common import sha256_text, utc_now
from matching import REVIEW, score_match
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import read_search_cache, write_search_cache
from sources.lyrics_flag import looks_like_lyrics

SEARCH = "https://music.163.com/api/search/get?s={query}&type=1&offset=0&limit=5"
LYRIC = "https://music.163.com/api/song/lyric?id={song_id}&lv=1"


class NeteaseAdapter(Adapter):
    name = "netease"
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
                cached = self._search_query(song, query)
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
                        looks_like_lyrics=row.get("description_looks_like_lyrics"),
                    )
                )
        return found

    def _fail(self, message: str) -> None:
        self.errors.append(message)
        self._fails += 1
        if self._fails >= 3 and not self.stopped:
            self.stopped = True
            self.errors.append("stopped: three NetEase lookups in a row failed")

    def _search_query(self, song: dict, query: str) -> list[dict] | None:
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
        self._fails = 0
        songs = result.get("songs") if isinstance(result.get("songs"), list) else []
        ranked = []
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
            score, _reasons = score_match(song, title=title, singer=singer)
            if score < REVIEW:
                continue
            ranked.append((score, title, singer, song_id))
        ranked.sort(key=lambda item: item[0], reverse=True)
        rows = []
        for _score, title, singer, song_id in ranked[:2]:
            flag = self._lyric_flag(song_id)
            url = f"https://music.163.com/song?id={song_id}"
            rows.append(
                {
                    "title": title,
                    "url": url,
                    "singer": singer,
                    "description_looks_like_lyrics": flag,
                    "fingerprint": sha256_text(url + str(flag)),
                }
            )
        return rows

    def _lyric_flag(self, song_id: int) -> bool:
        response, error = self.gate.get(
            LYRIC.format(song_id=song_id),
            headers={"Referer": "https://music.163.com/"},
            ignore_cookies=True,
        )
        if response is None or response.status_code >= 400:
            return False
        try:
            payload = response.json()
        except ValueError:
            return False
        lrc = payload.get("lrc") if isinstance(payload, dict) else None
        lyric = lrc.get("lyric") if isinstance(lrc, dict) else ""
        return looks_like_lyrics(lyric if isinstance(lyric, str) else "")

    def fetch(self, candidate: Candidate) -> FetchResult:
        flag = candidate.looks_like_lyrics
        word = "yes" if flag else "no" if flag is False else "unknown"
        return FetchResult(
            url=candidate.url,
            retrieved_at=utc_now(),
            sha256=candidate.fingerprint or sha256_text(candidate.url),
            page_title=candidate.title,
            text=None,
            stores_text=False,
            note=f"description_looks_like_lyrics: {word}. Lyric text was not stored.",
            extra={"description_looks_like_lyrics": flag},
        )
