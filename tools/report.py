"""Write out/lyrics-status.html and out/lyrics-status.csv from the comparison."""

from __future__ import annotations

import csv
import html
import json
from collections import Counter

from common import CATEGORY_TITLES, DATA, OUT, load_songs

PRIMARY_HINTS = [
    "CASH 作品資料庫（作曲家及作詞家協會）核對署名",
    "香港電影資料館：電影歌曲",
    "香港公共圖書館多媒體及唱片藏品",
    "原裝唱片封套。目錄已記的例子：《大家樂》LSLP-1976-1、《上海之夜》LP582",
]


def load_comparison() -> dict:
    path = DATA / "comparison.json"
    if not path.exists():
        raise SystemExit("data/comparison.json is missing. Run: python tools/run.py compare")
    return json.loads(path.read_text(encoding="utf-8"))


def hunk_text(hunk: dict) -> str:
    removed = hunk.get("removed") or "∅"
    added = hunk.get("added") or "∅"
    return f"{hunk.get('context', '')}〔{removed} / {added}〕{hunk.get('after', '')}"


def conflict_summary(row: dict) -> str:
    parts = []
    for conflict in row.get("conflicts") or []:
        hunks = " ".join(hunk_text(hunk) for hunk in conflict.get("hunks") or [])
        parts.append(f"{conflict.get('source')}: {hunks}")
    return " | ".join(parts)


def locator_summary(row: dict) -> str:
    parts = []
    for locator in row.get("locators") or []:
        if locator.get("error") and not locator.get("url"):
            continue
        flag = locator.get("description_looks_like_lyrics")
        mark = ""
        if flag is True:
            mark = " 描述像有歌詞"
        elif flag is False:
            mark = " 描述不像歌詞"
        bits = [locator.get("source") or "", locator.get("page_title") or "", locator.get("url") or "", mark.strip()]
        parts.append(" ".join(bit for bit in bits if bit))
    return " | ".join(parts)


def rows(songs: list[dict], comparison: dict) -> list[dict]:
    by_id = comparison.get("songs") or {}
    output = []
    for song in songs:
        row = by_id.get(song["id"]) or {
            "status": "missing",
            "text_sources": [],
            "locators": [],
            "conflicts": [],
        }
        output.append(
            {
                "id": song["id"],
                "category": song["category"],
                "year": song.get("year") or "",
                "title": song.get("title") or "",
                "parent": song.get("parent") or "",
                "from_note": "yes" if song.get("from_note") else "",
                "singer": song.get("singer") or "",
                "status": row.get("status") or "missing",
                "text_sources": " ".join(row.get("text_sources") or []),
                "locators": locator_summary(row),
                "conflicts": conflict_summary(row),
                "provisional": "yes" if song.get("provisional") else "",
                "languages": " ".join(song.get("languages") or []),
            }
        )
    return output


def write_csv(path, table: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(table[0].keys()) if table else ["id"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(table)


def write_html(path, table: list[dict], generated_at: str) -> None:
    counts = Counter(row["status"] for row in table)
    located = sum(1 for row in table if row["locators"])
    hint_items = "".join(f"<li>{html.escape(hint)}</li>" for hint in PRIMARY_HINTS)
    body_rows = []
    for row in table:
        cells = []
        for key in (
            "id",
            "category",
            "year",
            "title",
            "status",
            "text_sources",
            "from_note",
            "singer",
            "locators",
            "conflicts",
        ):
            cells.append(f"<td>{html.escape(str(row.get(key) or ''))}</td>")
        body_rows.append(f"<tr class=\"{html.escape(row['status'])}\">{''.join(cells)}</tr>")
    count_line = " ".join(f"{name} {counts[name]}" for name in ("missing", "single-source", "agreeing", "conflicting", "primary-verified"))
    document = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<title>黃霑歌詞對校狀態</title>
<style>
body {{ font-family: "Source Han Serif TC", "Songti TC", serif; margin: 1.5rem; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
th, td {{ border-bottom: 1px solid #ccc; padding: 0.3rem 0.45rem; vertical-align: top; }}
th {{ text-align: left; position: sticky; top: 0; background: #fff; }}
tr.missing {{ background: #f6f6f6; }}
tr.conflicting, tr.primary-verified {{ background: #fff6e8; }}
td:nth-child(9), td:nth-child(10) {{ max-width: 28rem; word-break: break-all; }}
</style>
</head>
<body>
<h1>黃霑歌詞對校狀態</h1>
<p>生成時間：{html.escape(generated_at)}。{html.escape(count_line)}。已有網上定位 {located} 首。</p>
<p>屬於這首歌的歌詞會寫進庫。對不上這首歌的歌詞會丟掉。書稿和 <code>corpus/&lt;id&gt;/primary/</code> 的一手轉錄仍然算正文。</p>
<h2>仍須對一手來源</h2>
<ul>{hint_items}</ul>
<table>
<thead><tr><th>id</th><th>類</th><th>年</th><th>題</th><th>狀態</th><th>正文來源</th><th>從備註拆出</th><th>原唱</th><th>定位</th><th>異文</th></tr></thead>
<tbody>
{''.join(body_rows)}
</tbody>
</table>
</body>
</html>
"""
    path.write_text(document, encoding="utf-8")


def markdown_cell(value: str) -> str:
    return (value or "").replace("|", "｜").replace("\n", " ")


def missing_section(heading: str, pairs: list[tuple[dict, dict]]) -> list[str]:
    lines = [f"## {heading}", ""]
    for category in ("tv", "film", "other"):
        group = [(song, row) for song, row in pairs if song.get("category") == category]
        lines.append(f"### {CATEGORY_TITLES[category]}（{len(group)}）")
        lines.append("")
        lines.append("| 編號 | 年份 | 題名 | 原唱 | 網上定位 | 備註 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for song, row in group:
            title = song.get("title") or ""
            if song.get("from_note"):
                title += "（備註題名）"
            sources = []
            for locator in row.get("locators") or []:
                source = locator.get("source") or ""
                if source and source not in sources:
                    sources.append(source)
            where = "、".join(sources) if sources else "—"
            cells = [
                song.get("id") or "",
                str(song.get("year") or ""),
                title,
                song.get("singer") or "",
                where,
                song.get("notes") or "",
            ]
            lines.append("| " + " | ".join(markdown_cell(cell) for cell in cells) + " |")
        lines.append("")
    return lines


def write_missing(path, songs: list[dict], comparison: dict) -> None:
    by_id = comparison.get("songs") or {}
    missing = []
    for song in songs:
        row = by_id.get(song["id"]) or {"status": "missing", "locators": []}
        if (row.get("status") or "missing") == "missing":
            missing.append((song, row))
    located = [(song, row) for song, row in missing if row.get("locators")]
    bare = [(song, row) for song, row in missing if not row.get("locators")]
    generated = comparison.get("generated_at") or ""
    lines = [
        "# 未收歌詞",
        "",
        f"對照目錄 {len(songs)} 首與 {generated} 的比對結果。沒有正文的歌列在下面。網上頁面裡屬於這首歌的歌詞會計入正文。",
        "",
        "| 項目 | 首數 |",
        "| --- | ---: |",
        f"| 目錄 | {len(songs)} |",
        f"| 已有正文 | {len(songs) - len(missing)} |",
        f"| 沒有正文 | {len(missing)} |",
        f"| 沒有正文，也沒有網上定位 | {len(bare)} |",
        f"| 沒有正文，但有網上定位 | {len(located)} |",
        "",
    ]
    lines.extend(missing_section("沒有正文，也沒有網上定位", bare))
    lines.extend(missing_section("沒有正文，但有網上定位", located))
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main() -> None:
    comparison = load_comparison()
    songs = load_songs()
    table = rows(songs, comparison)
    OUT.mkdir(parents=True, exist_ok=True)
    write_csv(OUT / "lyrics-status.csv", table)
    write_html(OUT / "lyrics-status.html", table, comparison.get("generated_at") or "")
    write_missing(OUT / "missing.md", songs, comparison)
    print(f"wrote {len(table)} rows to out/lyrics-status.csv, out/lyrics-status.html, and out/missing.md")


if __name__ == "__main__":
    main()
