"""Compare stored texts. Normalization is for the diff only; files on disk stay verbatim."""

from __future__ import annotations

import json
import re
from pathlib import Path

from diff_match_patch import diff_match_patch

from common import CORPUS, DATA, load_songs, utc_now
from sources.lyrics_flag import credits_contradict, usable_reading

_CONVERTER = None


def converter():
    global _CONVERTER
    if _CONVERTER is None:
        from opencc import OpenCC

        _CONVERTER = OpenCC("s2hk")
    return _CONVERTER


PUNCT = str.maketrans(
    {
        "，": ",",
        "。": ".",
        "？": "?",
        "！": "!",
        "：": ":",
        "；": ";",
        "（": "(",
        "）": ")",
        "「": '"',
        "」": '"',
        "『": '"',
        "』": '"',
        "　": " ",
        "．": ".",
        "～": "~",
        "—": "-",
        "–": "-",
        "‧": ".",
    }
)


def normalize_for_compare(text: str) -> str:
    text = converter().convert(text or "")
    text = text.translate(PUNCT)
    text = re.sub(r"\(重唱\*?\)", "", text)
    text = re.sub(r"(?m)^\*\s*", "", text)
    text = re.sub(r"\s+", "", text)
    return text


def load_json_records(song_id: str) -> list[dict]:
    folder = CORPUS / song_id
    if not folder.is_dir():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        record["_file"] = str(path.relative_to(CORPUS.parent))
        records.append(record)
    records.extend(load_primary(folder))
    return records


def load_primary(folder: Path) -> list[dict]:
    primary = folder / "primary"
    if not primary.is_dir():
        return []
    records = []
    for path in sorted(primary.iterdir()):
        if path.suffix == ".txt":
            meta_path = path.with_name(path.stem + ".meta.json")
            meta = {}
            if meta_path.exists():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            text = path.read_text(encoding="utf-8").strip()
            if not text:
                continue
            records.append(
                {
                    "source": f"primary:{path.stem}",
                    "source_type": meta.get("source_type") or "primary",
                    "transcriber": meta.get("transcriber") or "",
                    "citation": meta.get("citation") or path.name,
                    "text": text,
                    "kind": "text",
                    "url": str(path),
                    "retrieved_at": meta.get("retrieved_at") or "",
                    "_file": str(path.relative_to(CORPUS.parent)),
                }
            )
        elif path.suffix == ".json" and not path.name.endswith(".meta.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            if not record.get("text"):
                continue
            record["kind"] = "text"
            record["source"] = record.get("source") or f"primary:{path.stem}"
            record["source_type"] = record.get("source_type") or "primary"
            record["_file"] = str(path.relative_to(CORPUS.parent))
            records.append(record)
    return records


def is_primary(record: dict) -> bool:
    if record.get("source_type"):
        return True
    return str(record.get("source") or "").startswith("primary")


def diff_windows(left: str, right: str, window: int = 8, limit: int = 8) -> list[dict]:
    tool = diff_match_patch()
    diffs = tool.diff_main(left, right)
    tool.diff_cleanupSemantic(diffs)
    hunks = []
    index = 0
    pos_left = 0
    pos_right = 0
    while index < len(diffs) and len(hunks) < limit:
        op, data = diffs[index]
        if op == 0:
            pos_left += len(data)
            pos_right += len(data)
            index += 1
            continue
        start = pos_left
        removed = []
        added = []
        while index < len(diffs) and diffs[index][0] != 0:
            op, data = diffs[index]
            if op == -1:
                removed.append(data)
                pos_left += len(data)
            elif op == 1:
                added.append(data)
                pos_right += len(data)
            index += 1
        hunks.append(
            {
                "context": left[max(0, start - window) : start],
                "removed": "".join(removed)[:24],
                "added": "".join(added)[:24],
                "after": left[pos_left : pos_left + window],
            }
        )
    return hunks


def _longest_cluster(text_records: list[dict]) -> dict | None:
    if not text_records:
        return None
    primaries = [record for record in text_records if is_primary(record)]
    pool = primaries or text_records
    clusters: dict[str, list[dict]] = {}
    for record in pool:
        key = normalize_for_compare(record.get("text") or "")
        clusters.setdefault(key, []).append(record)
    best = max(
        clusters.values(),
        key=lambda group: (
            len(group),
            int(any(is_primary(item) for item in group)),
            len(item_text(group)),
        ),
    )
    best.sort(key=lambda record: (not is_primary(record), record.get("source") != "book-manual"))
    return best[0]


def choose_text(text_records: list[dict], song: dict | None = None) -> dict | None:
    """A text that still reads as a lyric outranks a longer description."""
    if not text_records:
        return None
    title = (song or {}).get("title") or ""
    ranked = []
    for record in text_records:
        raw = record.get("text") or ""
        if song and credits_contradict(song, raw):
            continue
        cleaned = usable_reading(raw, title)
        if not cleaned:
            continue
        lines = [line for line in cleaned.splitlines() if line.strip()]
        source = str(record.get("source") or "")
        manual = source == "book-manual" or source.startswith("primary")
        ranked.append((int(manual), len(lines), record))
    if ranked:
        ranked.sort(key=lambda item: item[:2], reverse=True)
        return ranked[0][2]
    return _longest_cluster(text_records)


def item_text(group: list[dict]) -> str:
    return group[0].get("text") or ""


def status_for(text_records: list[dict], chosen: dict | None) -> tuple[str, bool]:
    if not text_records or chosen is None:
        return "missing", False
    norms = {normalize_for_compare(record.get("text") or "") for record in text_records}
    primaries = [record for record in text_records if is_primary(record)]
    conflicts = len(norms) > 1
    if primaries:
        return "primary-verified", conflicts
    if len(text_records) == 1:
        return "single-source", False
    if conflicts:
        return "conflicting", True
    return "agreeing", False


def compare_song(song: dict) -> dict:
    records = load_json_records(song["id"])
    text_records = [record for record in records if record.get("text")]
    locators = [
        {
            "source": record.get("source"),
            "url": record.get("url"),
            "page_title": record.get("page_title") or record.get("candidate_title") or "",
            "score": record.get("score"),
            "retrieved_at": record.get("retrieved_at"),
            "note": record.get("note") or "",
            "error": record.get("error") or "",
            "description_looks_like_lyrics": record.get("description_looks_like_lyrics"),
        }
        for record in records
        if not record.get("text")
    ]
    chosen = choose_text(text_records, song)
    status, conflicts_with_others = status_for(text_records, chosen)
    conflicts = []
    if chosen and conflicts_with_others:
        base = normalize_for_compare(chosen.get("text") or "")
        seen = set()
        for record in text_records:
            if record is chosen:
                continue
            other = normalize_for_compare(record.get("text") or "")
            if other == base or other in seen:
                continue
            seen.add(other)
            conflicts.append(
                {
                    "source": record.get("source"),
                    "file": record.get("_file"),
                    "hunks": diff_windows(base, other),
                }
            )
    return {
        "id": song["id"],
        "status": status,
        "text_sources": [record.get("source") for record in text_records],
        "chosen_source": None if chosen is None else chosen.get("source"),
        "chosen_file": None if chosen is None else chosen.get("_file"),
        "conflicts": conflicts,
        "locators": locators,
    }


def compare_all(songs: list[dict] | None = None) -> dict:
    songs = songs if songs is not None else load_songs()
    report = {
        "generated_at": utc_now(),
        "normalization": "opencc s2hk, unified punctuation, whitespace removed, chorus-repeat marks dropped",
        "songs": {},
    }
    for song in songs:
        report["songs"][song["id"]] = compare_song(song)
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    counts: dict[str, int] = {}
    for row in report["songs"].values():
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    print("status", counts)
    return report


def main() -> None:
    compare_all()


if __name__ == "__main__":
    main()
