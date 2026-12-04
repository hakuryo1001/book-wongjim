"""Generate song chapters and the film-credit table from the catalogue and corpus."""

from __future__ import annotations

import json
import shutil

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

CHAPTER_FILES = {
    "tv": CHAPTERS / "tv-songs.tex",
    "film": CHAPTERS / "movie-songs.tex",
    "other": CHAPTERS / "other-songs.tex",
}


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


def footnote(song: dict, row: dict) -> str:
    bits = []
    if song.get("year"):
        bits.append(f"{song['year']}年")
    if song.get("from_note") and song.get("parent"):
        bits.append(f"目錄把題名寫在上一首的備註，父條目 {song['parent']}")
    for label, key in (("填詞", "lyricist"), ("作曲", "composer"), ("原唱", "singer")):
        if song.get(key):
            bits.append(f"{label}：{song[key]}")
    if song.get("original_tune"):
        bits.append(f"原曲：{song['original_tune']}")
    if song.get("languages"):
        bits.append("語：" + "、".join(song["languages"]))
    if song.get("provisional"):
        bits.append("暫名")
    status = row.get("status") or "missing"
    labels = {
        "missing": "歌詞未見",
        "single-source": "僅單一正文來源",
        "agreeing": "多個正文來源經規範化後相同",
        "conflicting": "正文來源有異文",
        "primary-verified": "已有一手轉錄",
    }
    bits.append("狀態：" + labels.get(status, status))
    if row.get("text_sources"):
        bits.append("正文來源：" + "、".join(row["text_sources"]))
    locator_bits = []
    locators = list(row.get("locators") or [])
    locators.sort(
        key=lambda locator: (
            0 if locator.get("description_looks_like_lyrics") is True else 1 if locator.get("description_looks_like_lyrics") is False else 2,
            locator.get("source") or "",
        )
    )
    for locator in locators:
        if not locator.get("url"):
            continue
        flag = locator.get("description_looks_like_lyrics")
        mark = ""
        if flag is True:
            mark = "（描述像有歌詞）"
        elif flag is False:
            mark = "（描述不像歌詞）"
        locator_bits.append(f"{locator.get('source') or ''} {locator['url']}{mark}")
    if locator_bits:
        bits.append("網上只作定位，未錄正文：" + "；".join(locator_bits))
    if song.get("notes"):
        bits.append(song["notes"])
    return escape_latex("。".join(bits))


def lyric_body(text: str, conflicts: list[dict]) -> str:
    lines = [r"\ifpublicedition", r"\par 歌詞不載於公開本。"]
    if conflicts:
        lines.append(r"\par 存檔本記有異文。")
    lines.append(r"\else")
    stanza: list[str] = []
    stanzas: list[list[str]] = []
    for line in text.splitlines():
        if line.strip() == "":
            if stanza:
                stanzas.append(stanza)
                stanza = []
        else:
            stanza.append(escape_latex(line))
    if stanza:
        stanzas.append(stanza)
    rendered = "\n\n".join("\\\\\n".join(stanza) for stanza in stanzas)
    if rendered:
        lines.append(rendered)
    if conflicts:
        lines.append(r"\par {\small 異文：")
        shown = 0
        for conflict in conflicts:
            for hunk in conflict.get("hunks") or []:
                if shown >= 8:
                    break
                piece = (
                    f"{conflict.get('source')}: "
                    f"{hunk.get('context', '')}〔{hunk.get('removed') or '∅'}"
                    f" / {hunk.get('added') or '∅'}〕{hunk.get('after', '')}"
                )
                lines.append(r"\par " + escape_latex(piece))
                shown += 1
        lines.append(r"}")
    lines.append(r"\fi")
    return "\n".join(lines)


def song_item(song: dict, row: dict, text: str | None) -> str:
    title = escape_latex(song.get("title") or song["id"])
    note = footnote(song, row)
    if not text:
        return f"\\item {title}\\footnote{{{note}}}\n\\par 歌詞未見。\n"
    return f"\\item {title}\\footnote{{{note}}}\n{lyric_body(text, row.get('conflicts') or [])}\n"


def chosen_text(row: dict) -> str | None:
    path = row.get("chosen_file")
    if not path:
        return None
    from common import ROOT

    file_path = ROOT / path
    if not file_path.exists():
        return None
    record = json.loads(file_path.read_text(encoding="utf-8"))
    text = record.get("text")
    return text if text else None


def chapter(category: str, songs: list[dict], comparison: dict) -> str:
    by_id = comparison.get("songs") or {}
    items = []
    for song in songs:
        if song["category"] != category:
            continue
        row = by_id.get(song["id"]) or {"status": "missing", "locators": [], "conflicts": []}
        items.append(song_item(song, row, chosen_text(row)))
    title = CATEGORY_TITLES[category]
    body = "\n".join(items)
    return f"""% {GENERATED_MARK} Do not edit by hand.
% Re-run: python tools/run.py build
\\chapter{{{title}}}
本章由目錄與已入庫正文生成。網上歌詞網站只留下定位，不把正文抄進來。
沒有可靠正文的條目標「歌詞未見」。

\\begin{{itemize}}[leftmargin=1.5em,itemsep=0.7em]
{body}
\\end{{itemize}}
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
        heading = escape_latex(item.get("heading") or "（無題）")
        text = item.get("text") or ""
        if not text:
            continue
        reason = item.get("reason") or "未能唯一對上目錄"
        body = lyric_body(text, [])
        blocks.append(f"\\item {heading}\\footnote{{{escape_latex(reason)}}}\n{body}\n")
    if not blocks:
        return ""
    return (
        "\\chapter{尚未對上目錄}\n"
        "以下正文在書稿裡，但對目錄時不夠確定，所以沒有併入上一章，避免配錯歌。\n\n"
        "\\begin{itemize}[leftmargin=1.5em,itemsep=0.7em]\n"
        + "\n".join(blocks)
        + "\\end{itemize}\n"
    )


def score_table(scores: list[dict], heading: bool) -> str:
    rows = []
    for score in scores:
        role = score.get("role") or ""
        partners = score.get("collaborators") or ""
        duty = "；".join(part for part in (role, partners) if part)
        notes = (score.get("notes") or "").replace("\n", "；")
        cells = [
            escape_latex(score.get("year") or ""),
            escape_latex(score.get("film") or ""),
            escape_latex(duty),
            escape_latex(notes),
        ]
        rows.append(" & ".join(cells) + r" \\")
    head = "\\chapter{參與的配樂}\n\n" if heading else ""
    return f"""% {GENERATED_MARK} Do not edit by hand.
% Re-run: python tools/run.py build
{head}以下是目錄裡「參與的配樂」，記的是電影署名，不是一首一首的歌詞。

\\begin{{longtable}}{{p{{0.11\\textwidth}}p{{0.20\\textwidth}}p{{0.28\\textwidth}}p{{0.27\\textwidth}}}}
\\hline
年份 & 電影 & 擔當 & 備註 \\\\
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
