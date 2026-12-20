"""Generate song chapters and the film-credit table from the catalogue and corpus."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from functools import lru_cache
from pathlib import Path

from common import (
    CATEGORY_TITLES,
    CHAPTERS,
    COLLECTION_LISTS,
    DATA,
    MANUSCRIPT,
    load_scores,
    load_songs,
)
from compare import load_json_records
from sources.book_manual import GENERATED_MARK, parse_items
from sources.lyrics_flag import credits_contradict, prepare_reading, usable_reading

CHAPTER_FILES = {
    "tv": CHAPTERS / "tv-songs.tex",
    "film": CHAPTERS / "movie-songs.tex",
    "other": CHAPTERS / "other-songs.tex",
}


_ENGINE = Path("/Users/bon/Documents/jcz/jyutcitzi-transliterate")


def _load_engine():
    """Import the old transliterator in place. Do not copy or edit that repo."""
    loaded = getattr(_load_engine, "ready", None)
    if loaded is not None:
        return loaded
    import pylangacq.chat as chat

    original = chat.Reader.from_dir.__func__

    def from_dir(cls, path, *args, **kwargs):
        # pycantonese's corpus load uses a process pool. On this Python that pool
        # dies while spawning, so the same loader runs in this process instead.
        kwargs["parallel"] = False
        return original(cls, path, *args, **kwargs)

    chat.Reader.from_dir = classmethod(from_dir)
    sys.path.insert(0, str(_ENGINE))
    cwd = os.getcwd()
    os.chdir(_ENGINE)
    try:
        import sqlite3
        import wordsegment
        from transliterate import transliterate
        import generate_ruby_latex as ruby_mod

        real_load = wordsegment.load

        def load_once(*args, **kwargs):
            if getattr(load_once, "done", False):
                return None
            real_load(*args, **kwargs)
            load_once.done = True
            return None

        wordsegment.load = load_once
        real_connect = sqlite3.connect
        shared: dict[str, object] = {}

        class _KeepOpen:
            def __init__(self, connection):
                self._connection = connection

            def cursor(self, *args, **kwargs):
                return self._connection.cursor(*args, **kwargs)

            def close(self):
                return None

        def connect(database, *args, **kwargs):
            if database == "cmudict.db":
                wrapper = shared.get("db")
                if wrapper is None:
                    wrapper = _KeepOpen(real_connect(database, *args, **kwargs))
                    shared["db"] = wrapper
                return wrapper
            return real_connect(database, *args, **kwargs)

        sqlite3.connect = connect
    finally:
        os.chdir(cwd)
    loaded = (transliterate, ruby_mod)
    _load_engine.ready = loaded
    return loaded


@lru_cache(maxsize=None)
def ruby_latex(text: str) -> str:
    """Wrap characters in \\ruby{char}{\\jcz{reading}} using the old engine."""
    if not text:
        return ""
    transliterate, ruby_mod = _load_engine()
    cwd = os.getcwd()
    os.chdir(_ENGINE)
    try:
        phonetic = transliterate(
            ruby_mod.add_sentinels(text),
            mode="font",
            orthography="jcz_only",
            initial_r_block="wl",
            tone_config="vertical",
            sep_eng_words=False,
        )
    finally:
        os.chdir(cwd)
    tokens = ruby_mod.split_by_sentinel(phonetic)
    if len(tokens) != len(text):
        print(
            f"Warning: length mismatch (text={len(text)} tokens={len(tokens)}).",
            file=sys.stderr,
        )
    parts: list[str] = []
    limit = min(len(text), len(tokens))
    for index in range(limit):
        char = text[index]
        reading = tokens[index]
        if ruby_mod.should_ruby(char) and reading and reading != char:
            parts.append(
                f"\\ruby{{{escape_latex(char)}}}{{\\jcz{{{escape_latex(reading)}}}}}"
            )
        else:
            parts.append(escape_latex(char))
    if len(text) > limit:
        parts.append(escape_latex(text[limit:]))
    return "".join(parts)


def chapter_heading(title: str) -> str:
    """Plain text for the contents and the running head; ruby on the chapter page."""
    return f"\\chapter[{escape_latex(title)}]{{{ruby_latex(title)}}}"


def escape_latex(text: str) -> str:
    replacements = (
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
        ("{", r"\{"),
        ("}", r"\}"),
        ("~", r"\textasciitilde{}"),
        ("^", r"\textasciicircum{}"),
    )
    for src, dst in replacements:
        text = text.replace(src, dst)
    return text


def archive_once(source) -> None:
    if not source.exists():
        return
    text = source.read_text(encoding="utf-8")
    if GENERATED_MARK in text:
        return
    try:
        relative = source.relative_to(source.parents[2])
    except ValueError:
        relative = source.name
    # parents[2] of chapters/songlists/file.tex is the book root's parent, so use a fixed tail.
    if "songlists" in source.parts:
        relative = "/".join(source.parts[source.parts.index("songlists") - 1 :])
    dest = MANUSCRIPT / relative
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)


_YEAR_DIGITS = "〇一二三四五六七八九"
_STOPS = "。！？…"
_CREDIT_RE = re.compile(
    r"^(?:作詞|作词|作曲|填詞|填词|演唱者|原唱|主唱|歌手|編曲|编曲|監製|监制|原曲|歌名|畫作|演唱|詞|词|曲)\s*[:：]"
)
_OCCASION_RE = re.compile(
    r"^(?:電視劇|電影|舞台劇|廣播劇|無線|麗的|佳藝|亞視).{0,40}(?:主題曲|插曲|片尾曲|片頭曲|歌曲)\s*$"
)
_SECTION_RE = re.compile(
    r"^\[(?:chorus|verse|bridge|intro|outro|hook|pre-chorus|refrain|interlude)(?:\s*\d+)?\]$",
    re.IGNORECASE,
)
_DISCLAIMER_MARKERS = ("請各位關注", "本頻道", "請自行買", "音質是", "從未有欺騙")
_TITLE_SUFFIXES = ("歌詞", "主題曲", "插曲", "lyric", "Lyrics")


def chinese_year(year: str) -> str:
    text = str(year).strip()
    if text.isdigit():
        return "".join(_YEAR_DIGITS[int(digit)] for digit in text)
    return text


def _sentence(text: str) -> str:
    text = " ".join(str(text).split())
    if not text:
        return ""
    if text[-1] in _STOPS or text[-1] in "」』":
        return text
    return text + "。"


def _named(value) -> bool:
    return str(value or "").strip() not in {"", "不詳", "未知", "佚名"}


def kotobagaki(song: dict) -> str:
    """Date, credits, and occasion, as the prose note above the lyric."""
    sentences: list[str] = []
    if song.get("year"):
        sentences.append(f"{chinese_year(song['year'])}年。")
    credits: list[str] = []
    if _named(song.get("lyricist")):
        credits.append(f"{song['lyricist']}填詞")
    if _named(song.get("composer")):
        credits.append(f"{song['composer']}作曲")
    if _named(song.get("singer")):
        credits.append(f"{song['singer']}唱")
    if song.get("original_tune"):
        tune = str(song["original_tune"]).strip()
        if tune.startswith(("《", "「")):
            credits.append(f"原曲{tune}")
        else:
            credits.append(f"原曲《{tune}》")
    if credits:
        sentences.append("，".join(credits) + "。")
    if song.get("notes"):
        sentences.append(_sentence(song["notes"]))
    return "".join(sentences)


def _is_disclaimer(line: str) -> bool:
    text = line.strip()
    if not text:
        return False
    if text.startswith(("***", "＊＊")):
        return True
    if text.startswith("*") and text.endswith("*") and len(text) > 8:
        return True
    return any(marker in text for marker in _DISCLAIMER_MARKERS)


def _is_repeated_title(line: str, title: str) -> bool:
    raw = line.strip()
    if not raw or not title:
        return False
    bare = raw.strip(" \t《》「」『』\"'")
    compact = re.sub(r"\s+", "", bare)
    folded = re.sub(r"\s+", "", title.strip())
    if not folded or not compact.startswith(folded):
        return False
    rest = compact[len(folded) :]
    if rest == "":
        return True
    if rest in _TITLE_SUFFIXES or rest.startswith("歌詞"):
        return True
    if compact.endswith("歌詞") and len(compact) <= len(folded) + 16:
        return True
    return rest[0] in "-—－–~～:："


def _is_header_line(line: str, title: str) -> bool:
    text = line.strip()
    if not text:
        return False
    if text.lower() in {"lyrics", "lyrics:", "lyric", "歌詞"}:
        return True
    return (
        _is_disclaimer(text)
        or _CREDIT_RE.match(text) is not None
        or _OCCASION_RE.match(text) is not None
        or _is_repeated_title(text, title)
    )


def strip_scrape_header(text: str, title: str) -> str:
    """Drop a leading disclaimer, repeated title, or 詞／曲 credit block.

    Lyric lines after that block are kept, including a text that is the wrong song.
    If the trim would leave nothing, the original text is kept.
    """
    lines = text.splitlines()
    index = 0
    removed = False
    while index < len(lines):
        if lines[index].strip() == "":
            if not removed:
                index += 1
                continue
            look = index + 1
            while look < len(lines) and lines[look].strip() == "":
                look += 1
            if look < len(lines) and _is_header_line(lines[look], title):
                index = look
                continue
            break
        if _is_header_line(lines[index], title):
            removed = True
            index += 1
            continue
        break
    cleaned = "\n".join(lines[index:]).strip()
    if removed and not cleaned:
        return text.strip()
    return cleaned


def lyric_body(text: str) -> str:
    stanza: list[str] = []
    stanzas: list[list[str]] = []
    for line in text.splitlines():
        if _SECTION_RE.match(line.strip()):
            if stanza:
                stanzas.append(stanza)
                stanza = []
            continue
        if line.strip() == "":
            if stanza:
                stanzas.append(stanza)
                stanza = []
        else:
            # \par, not \\: a following line that starts with [ must not be read as \\[length].
            stanza.append(ruby_latex(line) + r"\par")
    if stanza:
        stanzas.append(stanza)
    return "\n\\stanzabreak\n".join("\n".join(stanza) for stanza in stanzas)


def song_block(title: str, note: str, text: str | None) -> str:
    title_tex = ruby_latex(title)
    note_tex = ruby_latex(note)
    if not text or not text.strip():
        return f"\\songnotext{{{title_tex}}}{{{note_tex}}}\n"
    return (
        f"\\song{{{title_tex}}}{{{note_tex}}}\n"
        "\\begin{songverse}\n"
        f"{lyric_body(text)}\n"
        "\\end{songverse}\n"
    )


def _manual_record(record: dict) -> bool:
    source = str(record.get("source") or "")
    return source == "book-manual" or source.startswith("primary")


def reading_text(song: dict) -> str | None:
    """The stored text that still reads as this song's lyric, or nothing."""
    title = song.get("title") or ""
    ranked: list[tuple] = []
    for record in load_json_records(song["id"]):
        raw = record.get("text") or ""
        if not raw.strip() or credits_contradict(song, raw):
            continue
        cleaned = usable_reading(raw, title)
        if not cleaned:
            continue
        lines = [line for line in cleaned.splitlines() if line.strip()]
        ranked.append((
            int(_manual_record(record)),
            len(lines),
            -sum(len(line) for line in lines),
            cleaned,
        ))
    if not ranked:
        return None
    ranked.sort(reverse=True)
    return ranked[0][-1]


def song_item(song: dict) -> str:
    title = song.get("title") or song["id"]
    return song_block(title, kotobagaki(song), reading_text(song))


def chapter(category: str, songs: list[dict], comparison: dict) -> str:
    del comparison  # selection reads the corpus; compare is a separate step
    items = []
    for song in songs:
        if song["category"] != category:
            continue
        items.append(song_item(song))
    title = CATEGORY_TITLES[category]
    body = "\n".join(items)
    return f"""% {GENERATED_MARK} Do not edit by hand.
% Re-run: python tools/run.py build
{chapter_heading(title)}

{body}
"""


def unmatched_section() -> str:
    path = DATA / "unmatched-book.json"
    if not path.exists():
        return ""
    items = json.loads(path.read_text(encoding="utf-8"))
    if not items:
        return ""
    blocks = []
    for item in items:
        text = item.get("text") or ""
        if not text:
            continue
        reason = item.get("reason") or "未能唯一對上目錄"
        heading = item.get("heading") or "（無題）"
        blocks.append(song_block(heading, reason, prepare_reading(text, heading) or None))
    if not blocks:
        return ""
    return chapter_heading("尚未對上目錄") + "\n\n" + "\n".join(blocks)


def score_table(scores: list[dict], heading: bool) -> str:
    rows = []
    for score in scores:
        role = score.get("role") or ""
        partners = score.get("collaborators") or ""
        duty = "；".join(part for part in (role, partners) if part)
        notes = (score.get("notes") or "").replace("\n", "；")
        cells = [
            ruby_latex(str(score.get("year") or "")),
            ruby_latex(score.get("film") or ""),
            ruby_latex(duty),
            ruby_latex(notes),
        ]
        rows.append(" & ".join(cells) + r" \\")
    head = chapter_heading("參與的配樂") + "\n\n" if heading else ""
    intro = ruby_latex("以下是目錄裡「參與的配樂」，記的是電影署名，不是一首一首的歌詞。")
    labels = " & ".join(ruby_latex(cell) for cell in ("年份", "電影", "擔當", "備註")) + r" \\"
    return f"""% {GENERATED_MARK} Do not edit by hand.
% Re-run: python tools/run.py build
{head}{intro}

\\begin{{longtable}}{{p{{0.11\\textwidth}}p{{0.20\\textwidth}}p{{0.28\\textwidth}}p{{0.27\\textwidth}}}}
\\hline
{labels}
\\hline
\\endhead
{chr(10).join(rows)}
\\hline
\\end{{longtable}}
"""


def manuscript_text_count(category: str) -> int:
    path = CHAPTER_FILES[category]
    if not path.exists():
        return 0
    text = path.read_text(encoding="utf-8")
    if GENERATED_MARK in text:
        return 0
    return sum(1 for item in parse_items(text) if item["text"])


def corpus_text_count(category: str, songs: list[dict]) -> int:
    total = 0
    for song in songs:
        if song["category"] != category:
            continue
        if any(record.get("text") for record in load_json_records(song["id"])):
            total += 1
    return total


def build() -> None:
    songs = load_songs()
    scores = load_scores()
    comparison_path = DATA / "comparison.json"
    if not comparison_path.exists():
        raise SystemExit("data/comparison.json is missing. Run compare before build.")
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))

    for category, path in CHAPTER_FILES.items():
        archive_once(path)
        existing = manuscript_text_count(category)
        stored = corpus_text_count(category, songs)
        if existing and stored < existing:
            raise SystemExit(
                f"Refusing to overwrite {path.name}: manuscript has {existing} lyric texts "
                f"but the corpus has {stored}. Import with `python tools/run.py crawl --source book-manual` first."
            )
        path.write_text(chapter(category, songs, comparison), encoding="utf-8")
        print(f"wrote {path}")

    extra_path = CHAPTERS / "unmatched.tex"
    extra = unmatched_section()
    if not extra:
        extra = f"% {GENERATED_MARK} Do not edit by hand.\n% No unmatched manuscript texts.\n"
    else:
        extra = f"% {GENERATED_MARK} Do not edit by hand.\n" + extra
    extra_path.write_text(extra, encoding="utf-8")
    print(f"wrote {extra_path}")

    for path in (CHAPTERS / "score-works.tex", COLLECTION_LISTS / "score-works.tex"):
        archive_once(path)
    (CHAPTERS / "score-works.tex").write_text(score_table(scores, heading=True), encoding="utf-8")
    (COLLECTION_LISTS / "score-works.tex").write_text(score_table(scores, heading=False), encoding="utf-8")
    print("wrote score-works.tex")


def main() -> None:
    build()


if __name__ == "__main__":
    main()
