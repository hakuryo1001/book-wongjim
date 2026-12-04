"""Parse collection-of-tables/table.tex into data/songs.yaml and data/scores.yaml."""

from __future__ import annotations

import re
from pathlib import Path

from common import DATA, TABLE, dump_yaml, normalize_space

SECTIONS = {
    "電視相關": "tv",
    "電影相關": "film",
    "其他": "other",
    "參與的配樂": "score",
}

HEADER_KEYS = {
    "年份": "year",
    "作品名稱": "title",
    "歌名": "title",
    "電影": "film",
    "填詞人": "lyricist",
    "填詞": "lyricist",
    "作曲": "composer",
    "原唱者": "singer",
    "原唱": "singer",
    "內容概要": "notes",
    "備註": "notes",
    "擔當": "role",
    "合作者": "collaborators",
}

# A notes-only cell is its own song when it is a bare title, not a sentence.
NOTE_MARKERS = re.compile(
    r"收錄|入選|提名|主題曲|插曲|改編|電影|電視|專輯|頒|獎|主唱|翻唱|版本|"
    r"黃霑|原曲|年度|金曲|用作|節目|重新|同名|活動|填詞|作曲|發行|頁面|存檔|"
    r"一段|合唱|歌手|專集|唱片|黑膠|同樣|訪港|宣傳|「|」|《|》|。|，|、|"
    r"第\d|^\d|年[：:）)]|http|www\."
)

LANG_MAP = {
    "國、粵": ["cmn", "yue"],
    "國語": ["cmn"],
    "粵語": ["yue"],
    "國": ["cmn"],
    "粵": ["yue"],
    "英": ["eng"],
}

PAREN_STOP = {"組曲", "暫名", "未發行"}


def unescape_cell(text: str) -> str:
    text = text.strip()
    for src, dst in (
        (r"\&", "&"),
        (r"\%", "%"),
        (r"\_", "_"),
        (r"\#", "#"),
        (r"\{", "{"),
        (r"\}", "}"),
    ):
        text = text.replace(src, dst)
    return normalize_space(text)


def split_cells(row: str) -> list[str]:
    row = row.replace(r"\\", " ")
    row = row.replace(r"\hline", " ")
    parts = re.split(r"(?<!\\)&", row)
    return [unescape_cell(part) for part in parts]


def header_key(cell: str) -> str:
    short = re.sub(r"（.*?）", "", cell)
    short = re.sub(r"\(.*?\)", "", short)
    return short.strip()


def strip_citations(text: str) -> str:
    text = re.sub(r"\[[0-9A-Za-z]+\](?::\d+)?", "", text)
    return normalize_space(text)


def outer_parens(text: str) -> list[tuple[int, int]]:
    pairs = []
    stack = []
    closers = {"）": "（", ")": "("}
    for index, char in enumerate(text):
        if char in "（(":
            stack.append(index)
        elif char in closers and stack:
            start = stack.pop()
            opener = text[start]
            if opener == closers[char] and not stack:
                pairs.append((start, index))
    return pairs


def parse_title(raw: str) -> dict:
    """Split a catalogue title into search fields. The raw string is kept."""
    working = strip_citations(raw)
    aliases: list[str] = []
    annotations: list[str] = []
    languages: list[str] = []
    original_tune = None
    provisional = False

    # Strip outermost parentheticals from the right so indexes stay valid.
    changed = True
    while changed:
        changed = False
        pairs = outer_parens(working)
        if not pairs:
            break
        start, end = pairs[-1]
        inner = working[start + 1 : end].strip()
        label = inner
        for prefix in ("又名", "原曲", "日譯"):
            if inner.startswith(prefix):
                label = prefix
                break
        if inner in PAREN_STOP or inner.startswith("暫名"):
            if "暫名" in inner:
                provisional = True
            else:
                annotations.append(inner)
        elif label == "又名" or label == "日譯":
            name = re.sub(r"^(又名|日譯)\s*[:：]\s*", "", inner).strip()
            if name:
                aliases.append(name)
        elif label == "原曲":
            tune = re.sub(r"^原曲\s*[:：]\s*", "", inner).strip()
            if tune:
                original_tune = tune
        elif inner in LANG_MAP:
            for code in LANG_MAP[inner]:
                if code not in languages:
                    languages.append(code)
        elif "《" in inner or "》" in inner or len(inner) > 30:
            annotations.append(inner)
            if "粵" in inner and "yue" not in languages:
                languages.append("yue")
            if "國" in inner and "cmn" not in languages:
                languages.append("cmn")
        else:
            aliases.append(inner)
        working = normalize_space(working[:start] + " " + working[end + 1 :])
        changed = True

    title = normalize_space(working)
    if not title:
        title = strip_citations(raw)
    if "暫名" in raw:
        provisional = True

    search_titles: list[str] = []
    for item in [title, *aliases]:
        item = normalize_space(item)
        if item and item not in search_titles:
            search_titles.append(item)

    return {
        "title": title,
        "title_raw": normalize_space(raw),
        "aliases": aliases,
        "annotations": annotations,
        "original_tune": original_tune,
        "languages": languages,
        "provisional": provisional,
        "search_titles": search_titles or [title],
    }


def is_bare_title(text: str) -> bool:
    text = normalize_space(text)
    if not text or len(text) > 24:
        return False
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", text):
        return False
    if NOTE_MARKERS.search(text):
        return False
    return True


def parse_longtable(body: str) -> tuple[list[str], list[dict]]:
    match = re.search(r"\\begin\{longtable\}.*?\\end\{longtable\}", body, re.S)
    if not match:
        return [], []
    block = match.group(0)
    head, separator, rest = block.partition(r"\endhead")
    if not separator:
        head, rest = "", block
    header_line = ""
    for line in head.splitlines():
        if "&" in line and r"\hline" not in line:
            header_line = line
            break
    headers = [header_key(cell) for cell in split_cells(header_line)] if header_line else []

    rows = []
    buffer = ""
    for line in rest.splitlines():
        stripped = line.strip()
        if stripped.startswith("%") or r"\end{longtable}" in stripped:
            if r"\end{longtable}" in stripped:
                break
            continue
        if r"\hline" in stripped and "&" not in stripped:
            continue
        buffer += line + "\n"
        if r"\\" in line:
            cells = split_cells(buffer)
            buffer = ""
            if not any(cells):
                continue
            mapped = {}
            for index, key in enumerate(headers):
                mapped[HEADER_KEYS.get(key, key or f"col{index}")] = cells[index] if index < len(cells) else ""
            if len(cells) > len(headers) and headers:
                extra = " ".join(cells[len(headers) :])
                notes_key = "notes" if "notes" in mapped else headers[-1]
                mapped[notes_key] = normalize_space((mapped.get(notes_key) or "") + " " + extra)
            rows.append(mapped)
    return headers, rows


def blank_song(category: str, seq: int, year: str) -> dict:
    return {
        "id": f"{category}-{seq:04d}",
        "category": category,
        "year": year,
        "title": "",
        "title_raw": "",
        "aliases": [],
        "annotations": [],
        "original_tune": None,
        "languages": [],
        "provisional": False,
        "search_titles": [],
        "lyricist": "",
        "composer": "",
        "singer": "",
        "notes": "",
        "parent": None,
        "from_note": False,
    }


def songs_from_rows(category: str, rows: list[dict]) -> list[dict]:
    songs = []
    year = ""
    last_main_id = None
    seq = 0

    def add_song(raw_title: str, row: dict, from_note: bool) -> None:
        nonlocal seq, last_main_id
        seq += 1
        parsed = parse_title(raw_title)
        song = blank_song(category, seq, year)
        song.update(parsed)
        song["lyricist"] = "" if from_note else row.get("lyricist", "")
        song["composer"] = "" if from_note else row.get("composer", "")
        song["singer"] = "" if from_note else row.get("singer", "")
        song["notes"] = "" if from_note else row.get("notes", "")
        song["from_note"] = from_note
        song["parent"] = last_main_id if from_note else None
        songs.append(song)
        if not from_note:
            last_main_id = song["id"]

    for row in rows:
        if row.get("year"):
            year = row["year"]
        title = row.get("title", "")
        notes = row.get("notes", "")
        credits = any(row.get(key) for key in ("lyricist", "composer", "singer"))
        if title:
            add_song(title, row, from_note=False)
            continue
        if not notes:
            continue
        if not credits and is_bare_title(notes) and songs:
            add_song(notes, row, from_note=True)
            continue
        if songs:
            previous = songs[-1]["notes"]
            songs[-1]["notes"] = normalize_space(f"{previous}\n{notes}")

    return songs


def scores_from_rows(rows: list[dict]) -> list[dict]:
    scores = []
    year = ""
    seq = 0
    for row in rows:
        if row.get("year"):
            year = row["year"]
        film = row.get("film", "")
        if film:
            seq += 1
            parsed = parse_title(film)
            scores.append(
                {
                    "id": f"score-{seq:04d}",
                    "year": year,
                    "film": parsed["title"],
                    "film_raw": parsed["title_raw"],
                    "role": row.get("role", ""),
                    "collaborators": row.get("collaborators", ""),
                    "notes": row.get("notes", ""),
                }
            )
            continue
        if not scores:
            continue
        extra = normalize_space(
            " ".join(
                part
                for part in (row.get("role", ""), row.get("collaborators", ""), row.get("notes", ""))
                if part
            )
        )
        if extra:
            previous = scores[-1]["notes"]
            scores[-1]["notes"] = normalize_space(f"{previous}\n{extra}")
    return scores


def parse_catalog(text: str) -> tuple[list[dict], list[dict]]:
    parts = re.split(r"\\section\*\{([^}]+)\}", text)
    songs: list[dict] = []
    scores: list[dict] = []
    for index in range(1, len(parts), 2):
        name = parts[index].strip()
        body = parts[index + 1]
        category = SECTIONS.get(name)
        if not category:
            continue
        _headers, rows = parse_longtable(body)
        if category == "score":
            scores.extend(scores_from_rows(rows))
        else:
            songs.extend(songs_from_rows(category, rows))
    return songs, scores


def extract(table_path: Path = TABLE) -> tuple[list[dict], list[dict]]:
    text = table_path.read_text(encoding="utf-8")
    return parse_catalog(text)


def main() -> None:
    songs, scores = extract()
    dump_yaml(
        DATA / "songs.yaml",
        {
            "source": "collection-of-tables/table.tex",
            "note": (
                "Columns follow the printed table headers. "
                "Some source rows put the singer in the lyricist column; they are kept as printed. "
                "from_note entries are bare titles that the table stored in the notes cell."
            ),
            "songs": songs,
        },
    )
    dump_yaml(
        DATA / "scores.yaml",
        {
            "source": "collection-of-tables/table.tex",
            "note": "Film credits. These are not lyric entries and are not searched as songs.",
            "scores": scores,
        },
    )
    from collections import Counter

    counts = Counter(song["category"] for song in songs)
    derived = [song for song in songs if song["from_note"]]
    print(f"songs: {len(songs)} {dict(counts)}")
    print(f"from_note: {len(derived)}")
    for song in derived:
        print(f"  {song['id']} parent={song['parent']} {song['year']} {song['title']}")
    print(f"scores: {len(scores)}")


if __name__ == "__main__":
    main()
