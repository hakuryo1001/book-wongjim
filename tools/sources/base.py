"""Source adapters. Web adapters record where a text was found. They do not store lyric bodies."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Candidate:
    title: str
    url: str
    singer: str = ""
    channel: str = ""
    year: str = ""
    source: str = ""
    query: str = ""
    fingerprint: str = ""
    status_code: int | None = None
    looks_like_lyrics: bool | None = None


@dataclass
class FetchResult:
    url: str
    retrieved_at: str
    sha256: str = ""
    page_title: str = ""
    text: str | None = None
    stores_text: bool = False
    status_code: int | None = None
    note: str = ""
    error: str = ""
    extra: dict = field(default_factory=dict)


class Adapter:
    name = "base"
    stores_text = False

    def search(self, song: dict) -> list[Candidate]:
        raise NotImplementedError

    def fetch(self, candidate: Candidate) -> FetchResult:
        raise NotImplementedError
