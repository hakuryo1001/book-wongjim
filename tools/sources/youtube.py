"""YouTube search via yt-dlp. Descriptions are read only to set a yes/no flag."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from common import sha256_text, utc_now
from matching import REVIEW, score_match
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import read_search_cache, write_search_cache
from sources.lyrics_flag import looks_like_lyrics


class YoutubeAdapter(Adapter):
    name = "youtube"
    stores_text = False
    max_stored = 2

    def __init__(self, gate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._fails = 0
        self.stopped = False
        self._binary = self._find_binary()
        self._last = 0.0

    def _find_binary(self) -> str | None:
        candidates = [
            Path(sys.executable).parent / "yt-dlp",
            Path(__file__).resolve().parents[2] / ".venv" / "bin" / "yt-dlp",
        ]
        for path in candidates:
            if path.exists():
                return str(path)
        return shutil.which("yt-dlp")

    def search(self, song: dict) -> list[Candidate]:
        if self.stopped:
            return []
        if not self._binary:
            self._fail("yt-dlp is not installed")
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
            for row in cached or []:
                if row["url"] in seen:
                    continue
                seen.add(row["url"])
                found.append(
                    Candidate(
                        title=row.get("title") or "",
                        url=row["url"],
                        singer="",
                        channel=row.get("channel") or "",
                        source=self.name,
                        query=query,
                        fingerprint=row.get("fingerprint") or "",
                        looks_like_lyrics=row.get("description_looks_like_lyrics"),
                    )
                )
        return found

    def _pause(self) -> None:
        delay = getattr(self.gate, "delay", 1.0) or 1.0
        delay = min(max(delay, 0.5), 2.0)
        wait = delay - (time.monotonic() - self._last)
        if self._last and wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def _run(self, args: list[str], timeout: int = 45) -> subprocess.CompletedProcess | None:
        self._pause()
        try:
            return subprocess.run(
                [self._binary, "--no-warnings", "--no-playlist", *args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            self._fail(str(exc))
            return None

    def _search_query(self, song: dict, query: str) -> list[dict] | None:
        completed = self._run(["-J", "--flat-playlist", f"ytsearch5:{query}"], timeout=60)
        if completed is None:
            return None
        if completed.returncode != 0:
            self._fail(f"{query}: {completed.stderr.strip()[:200]}")
            return None
        try:
            payload = json.loads(completed.stdout or "{}")
        except json.JSONDecodeError as exc:
            self._fail(f"{query}: {exc}")
            return None
        self._fails = 0
        ranked = []
        for entry in payload.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            title = entry.get("title") or ""
            video_id = entry.get("id") or ""
            if not title or not video_id:
                continue
            url = entry.get("url") or entry.get("webpage_url") or ""
            if url and not url.startswith("http"):
                url = "https://www.youtube.com/watch?v=" + video_id
            if not url.startswith("http"):
                url = "https://www.youtube.com/watch?v=" + quote(video_id)
            channel = entry.get("channel") or entry.get("uploader") or ""
            score, _reasons = score_match(song, title=title)
            if score < REVIEW:
                continue
            ranked.append((score, title, url, channel))
        ranked.sort(key=lambda item: item[0], reverse=True)
        rows = []
        for _score, title, url, channel in ranked[: self.max_stored]:
            flag = self._description_flag(url)
            rows.append(
                {
                    "title": title,
                    "url": url,
                    "channel": channel,
                    "description_looks_like_lyrics": flag,
                    "fingerprint": sha256_text(url + str(flag)),
                }
            )
        return rows

    def _description_flag(self, url: str) -> bool:
        completed = self._run(["--skip-download", "--print", "%(description)s", url], timeout=45)
        if completed is None or completed.returncode != 0:
            return False
        flag = looks_like_lyrics(completed.stdout or "")
        return flag

    def _fail(self, message: str) -> None:
        self.errors.append(message)
        self._fails += 1
        if self._fails >= 3 and not self.stopped:
            self.stopped = True
            self.errors.append("stopped: three YouTube lookups in a row failed")

    def fetch(self, candidate: Candidate) -> FetchResult:
        flag = candidate.looks_like_lyrics
        word = "yes" if flag else "no"
        channel = f" Channel: {candidate.channel}." if candidate.channel else ""
        return FetchResult(
            url=candidate.url,
            retrieved_at=utc_now(),
            sha256=candidate.fingerprint or sha256_text(candidate.url),
            page_title=candidate.title,
            text=None,
            stores_text=False,
            note=f"description_looks_like_lyrics: {word}.{channel} Description text was not stored.",
            extra={"description_looks_like_lyrics": flag},
        )
