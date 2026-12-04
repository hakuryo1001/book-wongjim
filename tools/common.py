"""Shared paths and small helpers for the Wong Jim corpus tools."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CORPUS = ROOT / "corpus"
CACHE = ROOT / "cache"
OUT = ROOT / "out"
TABLE = ROOT / "collection-of-tables" / "table.tex"
CHAPTERS = ROOT / "chapters" / "songlists"
COLLECTION_LISTS = ROOT / "collection-of-tables" / "songlists"
MANUSCRIPT = CORPUS / "_manuscript"

BOOK_FILES = {
    "tv": CHAPTERS / "tv-songs.tex",
    "film": CHAPTERS / "movie-songs.tex",
    "other": CHAPTERS / "other-songs.tex",
}

CATEGORY_TITLES = {
    "tv": "電視相關",
    "film": "電影相關",
    "other": "其他",
}

USER_AGENT = (
    "WongJimCatalogueBot/0.1 "
    "(private Cantonese heritage index; locates sources, does not republish lyric bodies)"
)


def ensure_dirs() -> None:
    for path in (DATA, CORPUS, CACHE, OUT, MANUSCRIPT):
        path.mkdir(parents=True, exist_ok=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def dump_yaml(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8",
    )


def load_songs() -> list[dict]:
    doc = load_yaml(DATA / "songs.yaml")
    if isinstance(doc, dict):
        return doc.get("songs") or []
    return doc or []


def load_scores() -> list[dict]:
    doc = load_yaml(DATA / "scores.yaml")
    if isinstance(doc, dict):
        return doc.get("scores") or []
    return doc or []


def normalize_space(text: str) -> str:
    text = text.replace("\u3000", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text
