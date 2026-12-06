"""Decide whether fetched text is this song's lyric."""

from __future__ import annotations

import re
import statistics

from matching import fold

CJK = re.compile(r"[\u4e00-\u9fff]")
TIMESTAMP = re.compile(r"\[(?:\d+:)?\d{1,2}:\d{2}(?:\.\d+)?\]")


def clean_lyric_text(text: str) -> str:
    lines = []
    for raw in (text or "").splitlines():
        line = TIMESTAMP.sub("", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def looks_like_lyrics(text: str) -> bool:
    """True when several lines are running Chinese, not a one-line credit or a prose paragraph."""
    lengths = []
    for raw in (text or "").splitlines():
        line = re.sub(r"^(?:\[[^\]]*\])+", "", raw).strip()
        if not line:
            continue
        cjk = len(CJK.findall(line))
        compact = re.sub(r"\s+", "", line)
        if cjk >= 4 and compact and cjk / len(compact) >= 0.45:
            lengths.append(len(compact))
    if len(lengths) < 4:
        return False
    return statistics.median(lengths) <= 80


def lyric_verdict(song: dict, text: str, songs: list[dict]) -> str:
    """'keep', 'chrome', or 'wrong'.

    keep: the text reads as a lyric and is not some other catalog song.
    chrome: the page has no lyric body. The locator can still be stored.
    wrong: the body is a different song's lyric. That hit is not stored.
    """
    cleaned = clean_lyric_text(text)
    if not looks_like_lyrics(cleaned):
        return "chrome"
    if _mentions(song, cleaned):
        return "keep"
    if _mentions_other(song, cleaned, songs):
        return "wrong"
    return "keep"


def _titles(song: dict) -> list[str]:
    titles = [song.get("title") or "", *(song.get("search_titles") or [])]
    unique = []
    for title in titles:
        title = title.strip()
        if title and title not in unique:
            unique.append(title)
    return unique


def _pieces(line: str) -> list[str]:
    parts = re.split(r"[#|｜/／]", line)
    return [fold(part) for part in parts if fold(part)]


def _exact_line(line: str, title: str) -> bool:
    right = fold(title)
    if len(right) < 2:
        return False
    left = fold(line).lstrip("#")
    return bool(left) and (left == right or right in _pieces(line))


def _mentions(song: dict, text: str) -> bool:
    folded = fold(text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for title in _titles(song):
        right = fold(title)
        if len(right) >= 4 and right in folded:
            return True
        if any(_exact_line(line, title) for line in lines):
            return True
    return False


def _mentions_other(song: dict, text: str, songs: list[dict]) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    song_id = song.get("id")
    for other in songs:
        if other.get("id") == song_id:
            continue
        for title in _titles(other):
            right = fold(title)
            if len(right) < 2:
                continue
            for line in lines:
                if _exact_line(line, title):
                    return True
                if len(right) >= 4 and right in fold(line) and len(right) / max(len(fold(line)), 1) >= 0.6:
                    return True
    return False
