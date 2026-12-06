"""YouTube search via yt-dlp. A description that is this song's lyric is stored."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import quote

from common import sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import read_search_cache, write_search_cache
from sources.lyrics_flag import clean_lyric_text

VIDEO_ID = re.compile(r"(?:v=|youtu\.be/|shorts/)([\w-]{6,})")


def video_id(url: str) -> str:
    match = VIDEO_ID.search(url or "")
    return match.group(1) if match else ""


def info_entries(stdout: str) -> list[dict]:
    text = (stdout or "").strip()
    if not text:
        return []
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
        return rows
    if isinstance(payload, dict) and isinstance(payload.get("entries"), list):
        return [item for item in payload["entries"] if isinstance(item, dict)]
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


class YoutubeAdapter(Adapter):
    name = "youtube"
    stores_text = True

    def __init__(self, gate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._lock = threading.Lock()
        self._binary = self._find_binary()
        self.slots: threading.Semaphore | None = None

    def _find_binary(self) -> str | None:
        candidates = [
            Path(sys.executable).parent / "yt-dlp",
            Path(__file__).resolve().parents[2] / ".venv" / "bin" / "yt-dlp",
        ]
        for path in candidates:
            if path.exists():
                return str(path)
        return shutil.which("yt-dlp")

    def _note(self, message: str) -> None:
        if not message:
            return
        with self._lock:
            self.errors.append(message)

    def search(self, song: dict) -> list[Candidate]:
        if not self._binary:
            self._note("yt-dlp is not installed")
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
            for row in cached or []:
                url = row["url"]
                if url in seen:
                    continue
                seen.add(url)
                found.append(
                    Candidate(
                        title=row.get("title") or "",
                        url=url,
                        singer="",
                        channel=row.get("channel") or "",
                        source=self.name,
                        query=query,
                    )
                )
        return found

    def _run(self, args: list[str], timeout: int = 45) -> subprocess.CompletedProcess | None:
        if not self._binary:
            self._note("yt-dlp is not installed")
            return None
        if self.slots is not None:
            self.slots.acquire()
        try:
            return subprocess.run(
                [self._binary, "--no-warnings", "--no-playlist", *args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            self._note(str(exc))
            return None
        finally:
            if self.slots is not None:
                self.slots.release()

    def _search_query(self, query: str) -> list[dict] | None:
        completed = self._run(["-J", "--flat-playlist", f"ytsearch15:{query}"], timeout=90)
        if completed is None:
            return None
        if completed.returncode != 0:
            self._note(f"{query}: {completed.stderr.strip()[:200]}")
            return None
        try:
            payload = json.loads(completed.stdout or "{}")
        except json.JSONDecodeError as exc:
            self._note(f"{query}: {exc}")
            return None
        rows = []
        seen: set[str] = set()
        for entry in payload.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            title = entry.get("title") or ""
            found_id = entry.get("id") or ""
            if not title or not found_id:
                continue
            url = entry.get("url") or entry.get("webpage_url") or ""
            if url and not url.startswith("http"):
                url = "https://www.youtube.com/watch?v=" + found_id
            if not url.startswith("http"):
                url = "https://www.youtube.com/watch?v=" + quote(found_id)
            if url in seen:
                continue
            seen.add(url)
            rows.append(
                {
                    "title": title,
                    "url": url,
                    "channel": entry.get("channel") or entry.get("uploader") or "",
                }
            )
        return rows

    def fetch_descriptions(self, urls: list[str]) -> dict[str, str]:
        """One yt-dlp process for every URL. Keys are video ids and watch URLs."""
        unique: list[str] = []
        seen: set[str] = set()
        for url in urls:
            if url and url not in seen:
                seen.add(url)
                unique.append(url)
        if not unique:
            return {}
        completed = self._run(
            ["--skip-download", "-J", *unique],
            timeout=max(90, 20 * len(unique)),
        )
        if completed is None or completed.returncode != 0:
            if completed is not None:
                self._note(completed.stderr.strip()[:200])
            return {}
        found: dict[str, str] = {}
        for entry in info_entries(completed.stdout or ""):
            description = clean_lyric_text(entry.get("description") or "")
            found_id = entry.get("id") or video_id(entry.get("webpage_url") or "")
            page = entry.get("webpage_url") or entry.get("original_url") or ""
            if found_id:
                found[found_id] = description
                found["https://www.youtube.com/watch?v=" + found_id] = description
            if page:
                found[page] = description
        return found

    def fetch(self, candidate: Candidate) -> FetchResult:
        if not self._binary:
            return FetchResult(
                url=candidate.url,
                retrieved_at=utc_now(),
                error="yt-dlp is not installed",
            )
        descriptions = self.fetch_descriptions([candidate.url])
        description = descriptions.get(candidate.url) or descriptions.get(video_id(candidate.url)) or ""
        channel = f" Channel: {candidate.channel}." if candidate.channel else ""
        return FetchResult(
            url=candidate.url,
            retrieved_at=utc_now(),
            sha256=sha256_text(description or candidate.url),
            page_title=candidate.title,
            text=description or None,
            stores_text=bool(description),
            note=f"Description fetched.{channel}",
        )
