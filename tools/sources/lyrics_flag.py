"""Decide whether fetched text is this song's lyric."""

from __future__ import annotations

import re
import statistics

from matching import fold

CJK = re.compile(r"[\u4e00-\u9fff]")
TIMESTAMP = re.compile(r"\[(?:\d+:)?\d{1,2}:\d{2}(?:\.\d+)?\]")
_TILDE_BETWEEN_CJK = re.compile(r"(?<=[\u4e00-\u9fff])[~～]+(?=[\u4e00-\u9fff])")
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_CREDIT_RE = re.compile(
    r"^(?:作詞|作词|作曲|填詞|填词|演唱者|原唱|主唱|歌手|編曲|编曲|監製|监制|原曲|歌名|畫作|演唱|唱|詞|词|曲)\s*[:：]"
)
_LYRICIST_RE = re.compile(r"^(?:作詞|作词|填詞|填词|詞|词)\s*[:：]\s*(.+)$")
_SINGER_RE = re.compile(r"^(?:演唱者|原唱|主唱|歌手|演唱|唱)\s*[:：]\s*(.+)$")
_META_RE = re.compile(
    r"^(?:導演|导演|編劇|编剧|編審|編導|主演|領銜主演|主唱|類型|类型|製片|制片|語言|语言|"
    r"上映|片長|片长|又名|改編|改编|原著|出品|故事|混音|製作人|制作人|製作|制作|地區|地区)"
    r"[^\n:：]{0,12}\s*[:：]"
)
_NARRATIVE = ("故事", "講述", "此劇", "拍攝", "播出", "觀眾", "公司", "劇集", "簡介", "主演", "導演", "导演")
_CAST_RE = re.compile(r"飾")
_SECTION_RE = re.compile(
    r"^\[(?:chorus|verse|bridge|intro|outro|hook|pre-chorus|refrain|interlude)(?:\s*\d+)?\]$",
    re.IGNORECASE,
)
_PROMO_RE = re.compile(
    r"請各位關注|本頻道|請自行買|音質是|訂閱|播放清單|playlist|點擊播放|點擊完整|"
    r"Source\s*:|youtube|facebook|spotify|itunes|本影片|歡迎訂|頻道訂閱|"
    r"AI\s*重新|Logic Pro|好歌奔放|請到下面|音樂版|逢星期|公眾假期|行人專用區",
    re.IGNORECASE,
)
_PROSE_CUES = (
    "唱片",
    "頻道",
    "訂閱",
    "影片",
    "播放",
    "記述",
    "推出",
    "網址",
    "專輯",
    "專訪",
    "收錄",
    "作曲",
    "作詞",
    "填詞",
    "編曲",
    "點擊",
    "分鐘",
    "膠卷",
    "http",
    "www.",
    "年代",
    "移居",
    "任職",
    "任职",
    "投稿",
    "文壇",
    "文坛",
    "作家",
    "文學",
    "文学",
    "酷愛",
    "酷爱",
    "作品",
    "算術",
    "算术",
    "唱功",
    "澎湃",
    "主唱",
    "對於我",
    "对于我",
    "這首歌",
    "这首歌",
    "出生",
    "逝世",
    "原名",
    "畢業",
    "毕业",
)
_YEAR_CUE = re.compile(r"(?:19|20)\d{2}\s*年")
_BLANK_DECOR = re.compile(r"^[☆★＊*\s~～\-—_]+$")
_OCCASION_RE = re.compile(
    r"^(?:電視劇|電影|舞台劇|廣播劇|無線|麗的|佳藝|亞視).{0,40}(?:主題曲|插曲|片尾曲|片頭曲|歌曲)\s*$"
)
_UNKNOWN = {"不詳", "未知", "佚名", ""}
# This book is 黃霑's. A credit line that names him agrees with the book even when
# the catalogue column holds the singer instead.
_BOOK_LYRICISTS = ("黃霑", "黃沾", "黄霑", "黄沾")


def clean_lyric_text(text: str) -> str:
    lines = []
    for raw in (text or "").splitlines():
        line = TIMESTAMP.sub("", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _cjk_count(line: str) -> int:
    return len(CJK.findall(line))


def _compact(line: str) -> str:
    return re.sub(r"\s+", "", line)


def _is_short_cjk(line: str) -> bool:
    compact = _compact(line)
    if not compact or len(compact) > 48:
        return False
    cjk = _cjk_count(line)
    return cjk >= 1 and cjk / len(compact) >= 0.45


def _is_cjk_lyric_line(line: str) -> bool:
    compact = _compact(line)
    cjk = _cjk_count(line)
    return bool(compact) and cjk >= 4 and cjk / len(compact) >= 0.45 and len(compact) <= 48


def _is_verse_line(line: str) -> bool:
    return _is_short_cjk(line) and not _has_prose_cue(line)


def _is_tilde_banner(line: str) -> bool:
    if line.count("~") + line.count("～") < 2:
        return False
    core = re.sub(r"[~～\s]+", "", line)
    return bool(re.fullmatch(r"[A-Za-z]{0,16}", core))


def _has_prose_cue(line: str) -> bool:
    folded = line.lower()
    if _YEAR_CUE.search(line):
        return True
    return any(cue.lower() in folded for cue in _PROSE_CUES)


def _is_junk_line(line: str) -> bool:
    text = line.strip()
    if not text:
        return False
    if _URL_RE.search(text) or _PROMO_RE.search(text) or _OCCASION_RE.match(text):
        return True
    if _CREDIT_RE.match(text) or _META_RE.match(text) or _SECTION_RE.match(text):
        return True
    if _CAST_RE.search(text) and ("（" in text or "(" in text or len(text) <= 24):
        return True
    if text in {"演員", "演员", "劇情簡介", "剧情简介", "簡介", "简介"}:
        return True
    if re.fullmatch(r"(?:主唱|原唱|演唱)\s+\S{1,12}", text):
        return True
    if _BLANK_DECOR.match(text) or _is_tilde_banner(text):
        return True
    if text.lower() in {"lyrics", "lyrics:", "lyric", "歌詞"}:
        return True
    if re.search(r"[（(](?:19|20)\d{2}[）)]\s*$", text) and len(text) <= 40:
        return True
    if re.search(r"(?:主題曲|插曲|片尾曲|片頭曲)\s*$", text) and len(_compact(text)) <= 24:
        return True
    if re.match(r"^[A-D]\s+\S", text):
        return True
    if text.startswith(("***", "＊＊", "//")):
        return True
    if text.startswith("*") and text.endswith("*") and len(text) > 8:
        return True
    compact = _compact(text)
    cjk = _cjk_count(text)
    if compact and cjk / len(compact) < 0.45 and len(text) > 60:
        return True
    return False


def strip_syllable_tildes(text: str) -> str:
    """Drop tildes that sit between Chinese characters. Leave Yeah~ alone."""
    return _TILDE_BETWEEN_CJK.sub("", text or "")


def _split_packed_verse(line: str) -> list[str]:
    """A manuscript sometimes stores a whole stanza as one punctuated line."""
    compact = _compact(line)
    if len(compact) <= 22 or _has_prose_cue(line) or _cjk_count(line) < 8:
        return [line]
    if any(word in line for word in _NARRATIVE):
        return [line]
    if _cjk_count(line) / max(len(compact), 1) < 0.45:
        return [line]
    parts = [part.strip(" \t　") for part in re.split(r"[，。！？；…]+", line)]
    parts = [part for part in parts if part]
    if len(parts) < 4:
        return [line]
    lengths = [len(_compact(part)) for part in parts]
    if max(lengths) > 16 or statistics.median(lengths) > 12:
        return [line]
    return parts


def prepare_reading(text: str, title: str = "") -> str:
    """Lyric lines only. A Chinese verse buried under a description is kept."""
    text = strip_syllable_tildes(text or "")
    kept: list[str] = []
    blank = False
    for raw in text.splitlines():
        line = TIMESTAMP.sub("", raw).strip()
        if not line:
            blank = True
            continue
        if _is_junk_line(line) or _is_title_banner(line, title):
            blank = True
            continue
        for piece in _split_packed_verse(line):
            if _is_junk_line(piece) or _is_title_banner(piece, title):
                blank = True
                continue
            if blank and kept:
                kept.append("")
            blank = False
            kept.append(piece)
    verse = [line for line in kept if line and _is_cjk_lyric_line(line) and not _has_prose_cue(line)]
    if len(verse) >= 4:
        # Sung lines, including a short refrain. The translation and the essay go.
        kept = [line for line in kept if line == "" or _is_verse_line(line)]
    elif kept and _prose_ratio(kept) >= 0.34:
        run = _longest_clean_run(kept)
        kept = run if len(run) >= 4 else []
    return _collapse_blanks(kept)


def _prose_ratio(lines: list[str]) -> float:
    body = [line for line in lines if line]
    if not body:
        return 0.0
    marked = sum(
        1
        for line in body
        if _has_prose_cue(line) or (not _is_cjk_lyric_line(line) and _cjk_count(line) >= 4)
    )
    return marked / len(body)


def _longest_clean_run(lines: list[str]) -> list[str]:
    best: list[str] = []
    current: list[str] = []
    for line in lines:
        if line and _is_cjk_lyric_line(line) and not _has_prose_cue(line):
            current.append(line)
        else:
            if len(current) > len(best):
                best = current
            current = []
    if len(current) > len(best):
        best = current
    return best


def _collapse_blanks(lines: list[str]) -> str:
    collapsed: list[str] = []
    for line in lines:
        if line == "":
            if collapsed and collapsed[-1] != "":
                collapsed.append("")
            continue
        collapsed.append(line)
    while collapsed and collapsed[-1] == "":
        collapsed.pop()
    return "\n".join(collapsed)


def is_short_english_lyric(text: str) -> bool:
    """An English song, kept only when no Chinese lyric was found underneath it."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) < 4:
        return False
    if any(_is_cjk_lyric_line(line) for line in lines):
        return False
    short = [line for line in lines if len(line) <= 80 and not _is_junk_line(line)]
    return len(short) >= 4


def _name_parts(value: str) -> list[str]:
    text = re.sub(r"[（(][^）)]*[）)]", " ", value or "")
    parts = re.split(r"[、，,/／&]|和", text)
    names = []
    for part in parts:
        part = part.strip()
        if len(part) >= 2 and part not in names:
            names.append(part)
    return names


def _names_overlap(catalogue: str, found: list[str]) -> bool:
    catalogue_names = _name_parts(catalogue)
    if not catalogue_names or not found:
        return False
    for name in found:
        for known in catalogue_names:
            if name in known or known in name:
                return True
    return False


def _contradicts(catalogue: str, found: list[str]) -> bool:
    if not found or (catalogue or "").strip() in _UNKNOWN:
        return False
    return not _names_overlap(catalogue, found)


def _matches_book(names: list[str]) -> bool:
    return any(_names_overlap(name, names) for name in _BOOK_LYRICISTS)


def _dash_contradicts(song: dict, names: list[str]) -> bool:
    """Refuse a title-dash singer only when the catalogue singer is someone else."""
    if not names:
        return False
    singer = (song.get("singer") or "").strip()
    if singer in _UNKNOWN:
        return False
    if _names_overlap(singer, names) or _matches_book(names):
        return False
    lyricist = (song.get("lyricist") or "").strip()
    if lyricist not in _UNKNOWN and _names_overlap(lyricist, names):
        return False
    return True


def credits_contradict(song: dict, text: str) -> bool:
    """True when the opening credit block names a different lyricist or singer."""
    title = song.get("title") or ""
    lyricists: list[str] = []
    singers: list[str] = []
    dashed: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        lyricist = _LYRICIST_RE.match(line)
        singer = _SINGER_RE.match(line)
        if lyricist:
            lyricists.extend(_name_parts(lyricist.group(1)))
            continue
        if singer:
            singers.extend(_name_parts(singer.group(1)))
            continue
        if title and _is_repeated_title(line, title) and re.search(r"[-—－–]", line):
            tail = re.split(r"[-—－–]", line, maxsplit=1)[-1]
            tail = re.sub(r"歌詞$", "", tail).strip()
            dashed.extend(_name_parts(tail))
            continue
        if _is_junk_line(line) or (title and _is_repeated_title(line, title)):
            continue
        break
    if lyricists and _contradicts(song.get("lyricist") or "", lyricists) and not _matches_book(lyricists):
        return True
    if _contradicts(song.get("singer") or "", singers):
        return True
    return _dash_contradicts(song, dashed)


def _is_title_banner(line: str, title: str) -> bool:
    """A scrape title, or 'singer - title', sitting above the verse."""
    if _is_repeated_title(line, title):
        return True
    folded = re.sub(r"\s+", "", (title or "").strip())
    if not folded:
        return False
    compact = re.sub(r"\s+", "", line.strip(" 《》「」『』"))
    if folded not in compact or not re.search(r"[-—－–]", line):
        return False
    return len(compact) <= len(folded) + 16


def _is_repeated_title(line: str, title: str) -> bool:
    raw = line.strip()
    if not raw or not title:
        return False
    bare = raw.strip(" \t《》「」『』\"'")
    compact = re.sub(r"\s+", "", bare)
    folded = re.sub(r"\s+", "", title.strip())
    if not folded or not compact.startswith(folded):
        return False
    rest = compact[len(folded):]
    if rest == "":
        return True
    if rest in {"歌詞", "主題曲", "插曲", "lyric", "Lyrics"} or rest.startswith("歌詞"):
        return True
    if compact.endswith("歌詞") and len(compact) <= len(folded) + 16:
        return True
    return rest[0] in "-—－–~～:："


def usable_reading(text: str, title: str = "") -> str | None:
    """The lyric left after the line cleaner, or nothing when that remainder is not a lyric."""
    cleaned = prepare_reading(text, title)
    if cleaned and (looks_like_lyrics(cleaned) or is_short_english_lyric(cleaned)):
        return cleaned
    return None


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
