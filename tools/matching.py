"""Score a catalogue song against a candidate title, singer, and year."""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from common import normalize_space

ACCEPT = 75
REVIEW = 55


def fold(text: str) -> str:
    text = normalize_space(text or "")
    text = text.replace(" ", "").lower()
    return text


def title_forms(title: str) -> list[str]:
    title = normalize_space(title or "")
    if not title:
        return []
    forms = [title]
    forms.append(re.split(r"\s*[-–—|/]\s*", title)[0])
    forms.append(re.split(r"[（(]", title)[0])
    unique = []
    for form in forms:
        form = normalize_space(form)
        if form and form not in unique:
            unique.append(form)
    return unique


def title_similarity(query: str, candidate: str) -> float:
    left = fold(query)
    right = fold(candidate)
    if not left or not right:
        return 0.0
    if left == right:
        return 100.0
    # Video and shop titles wrap the song name in credits. The whole catalogue
    # title has to appear; a one-character title never matches this way.
    if len(right) >= 2 and right in left:
        return 99.0
    if len(left) <= 2 or len(right) <= 2:
        return 0.0
    # 寧願給你欺騙 and 寧願被你欺騙 are the same title. A one-character
    # change on a longer title stays in the same band as an exact title.
    # A two-character title never takes this path.
    if _one_character_apart(left, right):
        return 99.0
    ratio = float(fuzz.ratio(left, right))
    if min(len(left), len(right)) <= 4:
        return ratio
    if min(len(left), len(right)) / max(len(left), len(right)) >= 0.6:
        partial = float(fuzz.partial_ratio(left, right))
        ratio = max(ratio, partial * 0.95)
    return ratio


def _one_character_apart(left: str, right: str) -> bool:
    if min(len(left), len(right)) < 4 or abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    longer, shorter = (left, right) if len(left) > len(right) else (right, left)
    return any(longer[:index] + longer[index + 1 :] == shorter for index in range(len(longer)))


def best_title_similarity(queries: list[str], targets: list[str]) -> tuple[float, str, str]:
    best = 0.0
    pair = ("", "")
    for query in queries:
        for query_form in title_forms(query):
            for target in targets:
                for target_form in title_forms(target):
                    score = title_similarity(query_form, target_form)
                    if score > best:
                        best = score
                        pair = (query_form, target_form)
    return best, pair[0], pair[1]


def singer_names(text: str) -> list[str]:
    text = normalize_space(text or "")
    if not text:
        return []
    text = re.sub(r"（.*?）", " ", text)
    text = re.sub(r"\(.*?\)", " ", text)
    parts = re.split(r"[、,/]|及|和", text)
    names = []
    for part in parts:
        part = normalize_space(part)
        if len(fold(part)) >= 2:
            names.append(part)
    return names


def singers_agree(left: str, right: str) -> bool | None:
    """True, False, or None when either side is empty."""
    left_names = singer_names(left)
    right_names = singer_names(right)
    if not left_names or not right_names:
        return None
    for name in left_names:
        for other in right_names:
            if title_similarity(name, other) >= 88 or fold(name) in fold(other) or fold(other) in fold(name):
                return True
    return False


def score_match(
    song: dict,
    *,
    title: str,
    aliases: list[str] | None = None,
    singer: str = "",
    year: str = "",
) -> tuple[float, list[str]]:
    """Return (score, reasons). 75+ may be stored. 55–74 wait for a person."""
    queries = [title, *(aliases or [])]
    queries = [item for item in queries if item]
    targets = list(song.get("search_titles") or [song.get("title") or ""])
    similarity, query_hit, target_hit = best_title_similarity(queries, targets)
    reasons = [f"title {similarity:.0f} ({query_hit} ~ {target_hit})"]

    if similarity >= 99:
        score = 78.0
    elif similarity >= 92:
        score = 62.0
    elif similarity >= 80:
        score = 48.0
    else:
        score = similarity * 0.4
        reasons.append("weak title")

    agreement = singers_agree(song.get("singer") or "", singer)
    if agreement is True:
        score += 15
        reasons.append("singer match")
    elif agreement is False:
        if similarity >= 99:
            reasons.append("singer differs")
        else:
            score -= 15
            reasons.append("singer mismatch")

    song_year = str(song.get("year") or "")
    year_digits = re.search(r"\d{4}", song_year)
    other_digits = re.search(r"\d{4}", year or "")
    if year_digits and other_digits:
        if year_digits.group(0) == other_digits.group(0):
            score += 5
            reasons.append("year match")
        else:
            score -= 5
            reasons.append("year mismatch")

    return round(score, 1), reasons


def band(score: float) -> str:
    if score >= ACCEPT:
        return "accept"
    if score >= REVIEW:
        return "review"
    return "reject"


def rank_songs(songs: list[dict], *, title: str, aliases: list[str] | None = None, singer: str = "") -> list[dict]:
    ranked = []
    for song in songs:
        score, reasons = score_match(song, title=title, aliases=aliases, singer=singer)
        ranked.append({"song": song, "score": score, "band": band(score), "reasons": reasons})
    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked


def unique_text_match(songs: list[dict], *, title: str, aliases: list[str] | None = None) -> dict | None:
    """Assign manuscript text only when one song is clearly ahead of the rest."""
    ranked = rank_songs(songs, title=title, aliases=aliases)
    if not ranked or ranked[0]["band"] != "accept":
        return None
    if len(ranked) > 1 and ranked[0]["score"] - ranked[1]["score"] < 8:
        return None
    return ranked[0]
