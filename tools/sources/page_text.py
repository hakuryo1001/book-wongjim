"""Pull a lyric block out of an HTML page. Navigation and prose stay out."""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from sources.lyrics_flag import clean_lyric_text, looks_like_lyrics

LYRIC_SELECTORS = (
    "dl.fsZx3",
    "#fsZx1",
    ".fsZx3",
    "#lyrics",
    ".lyrics",
    "[class*='lyric']",
    "[id*='lyric']",
    "[class*='Lyric']",
)

JSON_LYRIC = re.compile(
    r'"(?:lyric|lyrics|lyricContent|lrc)"\s*:\s*"((?:\\.|[^"\\])*)"',
    re.I,
)


def html_lyric(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for script in soup.find_all("script"):
        found = _json_lyric(script.string or script.get_text() or "")
        if looks_like_lyrics(found):
            return clean_lyric_text(found)
    for selector in LYRIC_SELECTORS:
        for node in soup.select(selector):
            text = node.get_text("\n", strip=True)
            if looks_like_lyrics(text):
                return clean_lyric_text(text)
    return ""


def _json_lyric(raw: str) -> str:
    match = JSON_LYRIC.search(raw or "")
    if not match:
        return ""
    encoded = match.group(1)
    try:
        return json.loads('"' + encoded + '"')
    except json.JSONDecodeError:
        return encoded.replace("\\n", "\n").replace("\\r", "")
