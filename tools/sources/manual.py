"""URLs supplied by hand in data/manual_urls.yaml. The page body is not stored."""

from __future__ import annotations

from common import DATA, load_yaml, sha256_text, utc_now
from sources.base import Adapter, Candidate, FetchResult
from sources.httputil import HostGate


class ManualAdapter(Adapter):
    name = "manual"
    stores_text = False

    def __init__(self, gate: HostGate, refresh: bool = False):
        self.gate = gate
        self.refresh = refresh
        self.errors: list[str] = []
        self._map = self._load()

    def _load(self) -> dict:
        path = DATA / "manual_urls.yaml"
        if not path.exists():
            return {}
        doc = load_yaml(path) or {}
        return doc if isinstance(doc, dict) else {}

    def search(self, song: dict) -> list[Candidate]:
        entries = self._map.get(song["id"]) or []
        found = []
        for entry in entries:
            if isinstance(entry, str):
                entry = {"url": entry}
            url = (entry or {}).get("url") or ""
            if not url:
                continue
            found.append(
                Candidate(
                    title=entry.get("title") or song.get("title") or url,
                    url=url,
                    singer=entry.get("singer") or "",
                    year=str(entry.get("year") or ""),
                    source=self.name,
                    query=song.get("title") or "",
                )
            )
        return found

    def fetch(self, candidate: Candidate) -> FetchResult:
        response, error = self.gate.get(candidate.url)
        if response is None:
            # Still keep the URL the researcher wrote down, even if this machine cannot fetch it.
            return FetchResult(
                url=candidate.url,
                retrieved_at=utc_now(),
                sha256=sha256_text(candidate.url),
                page_title=candidate.title,
                text=None,
                stores_text=False,
                error=error,
                note="Hand-supplied locator. Page body was not stored.",
            )
        return FetchResult(
            url=response.url,
            retrieved_at=utc_now(),
            sha256=sha256_text(candidate.url + str(response.status_code)),
            page_title=candidate.title,
            text=None,
            stores_text=False,
            status_code=response.status_code,
            note="Hand-supplied locator. Page body was not stored.",
        )
