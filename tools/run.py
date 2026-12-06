#!/usr/bin/env python3
"""Crawl, compare, and build the Wong Jim corpus.

A web hit is stored when it is this song's lyric. It is dropped only when the
title or the lyric body is a different song. Manuscript text still comes from
files placed in corpus/<song-id>/primary/ and from the book already in this project.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import CORPUS, DATA, OUT, ensure_dirs, load_songs, sha256_text, utc_now
from compare import compare_all
from extract_catalog import main as extract_main
from matching import ACCEPT, REVIEW, score_match
from report import main as report_main
from sources.lyrics_flag import clean_lyric_text, lyric_verdict
from sources.base import Candidate, FetchResult
from sources.baidu import BaiduAdapter
from sources.book_manual import BookManualAdapter
from sources.httputil import HostGate
from sources.jgospel import JgospelAdapter
from sources.joox import JooxAdapter
from sources.kkbox import KkboxAdapter
from sources.manual import ManualAdapter
from sources.mojim import MojimAdapter
from sources.netease import NeteaseAdapter
from sources.wikipedia import WikipediaAdapter
from sources.youtube import YoutubeAdapter, video_id
from build_tex import build

WEB = {
    "mojim": MojimAdapter,
    "wikipedia": WikipediaAdapter,
    "baidu": BaiduAdapter,
    "kkbox": KkboxAdapter,
    "manual": ManualAdapter,
    "youtube": YoutubeAdapter,
    "jgospel": JgospelAdapter,
    "joox": JooxAdapter,
    "netease": NeteaseAdapter,
}

_io_lock = threading.Lock()
_print_lock = threading.Lock()


def announce(line: str) -> None:
    with _print_lock:
        print(line, flush=True)


def write_record(song: dict, source: str, candidate, result, score: float, reasons: list[str]) -> str:
    with _io_lock:
        return _write_record(song, source, candidate, result, score, reasons)


def _write_record(song: dict, source: str, candidate, result, score: float, reasons: list[str]) -> str:
    folder = CORPUS / song["id"]
    folder.mkdir(parents=True, exist_ok=True)
    record = {
        "song_id": song["id"],
        "source": source,
        "kind": "text" if result.text else "locator",
        "url": result.url or candidate.url,
        "retrieved_at": result.retrieved_at,
        "sha256": result.sha256,
        "page_title": result.page_title or candidate.title,
        "candidate_title": candidate.title,
        "candidate_singer": candidate.singer,
        "query": candidate.query,
        "text": result.text,
        "status_code": result.status_code,
        "note": result.note,
        "error": result.error,
        "score": score,
        "reasons": reasons,
        "description_looks_like_lyrics": getattr(candidate, "looks_like_lyrics", None),
        "channel": getattr(candidate, "channel", "") or "",
    }
    for path in folder.glob(f"{source}-*.json"):
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if old.get("url") == record["url"] and old.get("sha256") == record["sha256"] and old.get("text") == record["text"]:
            return "unchanged"
    day = utc_now()[:10]
    dest = folder / f"{source}-{day}.json"
    if dest.exists():
        dest = folder / f"{source}-{day}-{sha256_text(record['url'])[:6]}.json"
    dest.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return "wrote"


def stored_candidates(song_id: str, source: str) -> list[Candidate]:
    folder = CORPUS / song_id
    if not folder.exists():
        return []
    found = []
    seen: set[str] = set()
    for path in sorted(folder.glob(f"{source}-*.json")):
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        url = old.get("url") or ""
        if not url or url in seen:
            continue
        seen.add(url)
        found.append(
            Candidate(
                title=old.get("page_title") or old.get("candidate_title") or "",
                url=url,
                singer=old.get("candidate_singer") or "",
                channel=old.get("channel") or "",
                source=source,
                query=old.get("query") or "",
            )
        )
    return found


def missing_song_ids() -> set[str]:
    path = OUT / "missing.md"
    if path.exists():
        ids = set(re.findall(r"\b((?:tv|film|other)-\d+)\b", path.read_text(encoding="utf-8")))
        if ids:
            return ids
    comparison = DATA / "comparison.json"
    if not comparison.exists():
        raise SystemExit("out/missing.md has no song ids and data/comparison.json is missing")
    doc = json.loads(comparison.read_text(encoding="utf-8"))
    return {sid for sid, row in (doc.get("songs") or {}).items() if row.get("status") == "missing"}


def take_lyric(song: dict, catalog: list[dict], candidate, result) -> str:
    """Store the body, keep a locator, or drop a different song. Returns the band."""
    if not (result.text or "").strip():
        result.text = None
        result.stores_text = False
        candidate.looks_like_lyrics = False
        if not result.note and not result.error:
            result.note = "No lyric text on the page."
        return "locator"
    verdict = lyric_verdict(song, result.text, catalog)
    if verdict == "wrong":
        return "wrong"
    if verdict == "chrome":
        result.text = None
        result.stores_text = False
        candidate.looks_like_lyrics = False
        result.note = "Page is not a lyric body."
        return "locator"
    result.text = clean_lyric_text(result.text)
    result.stores_text = True
    result.sha256 = sha256_text(result.text)
    candidate.looks_like_lyrics = True
    result.note = "Lyric text stored."
    return "lyric"


def merge_review(new_items: list[dict], replaced: set[tuple[str, str]]) -> None:
    path = DATA / "needs_review.json"
    old_items = []
    if path.exists():
        old_items = json.loads(path.read_text(encoding="utf-8")).get("items") or []
    kept = [item for item in old_items if (item.get("song_id"), item.get("source")) not in replaced]
    doc = {"generated_at": utc_now(), "items": kept + new_items}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def lookup_description(texts: dict[str, str], url: str) -> str:
    if url in texts:
        return texts[url]
    found = video_id(url)
    if found and found in texts:
        return texts[found]
    if found:
        return texts.get("https://www.youtube.com/watch?v=" + found, "")
    return ""


def song_candidates(adapter, song: dict, source: str) -> list[Candidate]:
    candidates = list(adapter.search(song))
    seen = {item.url for item in candidates}
    for extra in stored_candidates(song["id"], source):
        if extra.url not in seen:
            candidates.append(extra)
            seen.add(extra.url)
    return candidates


def score_candidates(song: dict, candidates: list[Candidate]) -> tuple[list[tuple], list[tuple]]:
    scored = []
    rejected = []
    for candidate in candidates:
        score, reasons = score_match(
            song,
            title=candidate.title,
            singer=candidate.singer,
            year=candidate.year,
        )
        if score < REVIEW:
            rejected.append((score, candidate))
            continue
        scored.append((score, reasons, candidate))
    return scored, rejected


def fetched_results(adapter, scored: list[tuple]) -> list[tuple]:
    if hasattr(adapter, "fetch_descriptions"):
        texts = adapter.fetch_descriptions([candidate.url for _score, _reasons, candidate in scored])
        rows = []
        for score, reasons, candidate in scored:
            description = lookup_description(texts, candidate.url)
            channel = f" Channel: {candidate.channel}." if candidate.channel else ""
            result = FetchResult(
                url=candidate.url,
                retrieved_at=utc_now(),
                sha256=sha256_text(description or candidate.url),
                page_title=candidate.title,
                text=description or None,
                stores_text=bool(description),
                note=f"Description fetched.{channel}",
            )
            rows.append((score, reasons, candidate, result))
        return rows
    rows = []
    for score, reasons, candidate in scored:
        try:
            result = adapter.fetch(candidate)
        except Exception as exc:
            result = FetchResult(url=candidate.url, retrieved_at=utc_now(), error=str(exc))
        rows.append((score, reasons, candidate, result))
    return rows


def crawl(
    source_names: list[str],
    categories: set[str] | None,
    limit: int,
    delay: float,
    refresh: bool,
    missing_only: bool,
    workers: int,
) -> None:
    ensure_dirs()
    catalog = load_songs()
    songs = catalog
    if categories:
        songs = [song for song in songs if song["category"] in categories]
    if missing_only:
        wanted = missing_song_ids()
        songs = [song for song in songs if song["id"] in wanted]
        print(f"missing songs: {len(songs)}", flush=True)
    if limit:
        songs = songs[:limit]
    review: list[dict] = []
    replaced: set[tuple[str, str]] = set()
    log_path = OUT / "crawl-log.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(event: dict) -> None:
        line = json.dumps(event, ensure_ascii=False) + "\n"
        with _io_lock:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)

    if "book-manual" in source_names:
        adapter = BookManualAdapter(load_songs())
        kept = 0
        for song in songs:
            for candidate in adapter.search(song):
                result = adapter.fetch(candidate)
                if not result.text:
                    log({"song": song["id"], "source": "book-manual", "error": result.error})
                    continue
                action = write_record(
                    song,
                    "book-manual",
                    candidate,
                    result,
                    float((result.extra or {}).get("match_score") or ACCEPT),
                    (result.extra or {}).get("reasons") or [],
                )
                if action == "wrote":
                    kept += 1
                replaced.add((song["id"], "book-manual"))
        if adapter.parsed_manuscript:
            (DATA / "unmatched-book.json").write_text(
                json.dumps(adapter.unmatched, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        for message in adapter.errors:
            log({"source": "book-manual", "error": message})
        print(f"book-manual: wrote {kept} texts, unmatched {len(adapter.unmatched)}")

    web_names = [name for name in source_names if name in WEB]
    if not web_names:
        merge_review(review, replaced)
        return

    gate = HostGate(delay=delay, workers=workers)
    slots = threading.Semaphore(max(1, workers))
    pool_size = max(1, workers)

    def run_source(name: str) -> None:
        adapter = WEB[name](gate, refresh=refresh)
        if isinstance(adapter, YoutubeAdapter):
            adapter.slots = slots
        total = len(songs)

        def one(index: int, song: dict) -> tuple[int, int, int]:
            with _io_lock:
                replaced.add((song["id"], name))
            lyric_n = 0
            locator_n = 0
            wrong_n = 0
            try:
                candidates = song_candidates(adapter, song, name)
            except Exception as exc:  # keep one site from aborting the category
                log({"song": song["id"], "source": name, "error": str(exc)})
                announce(f"{name}: {index}/{total} {song['title']}")
                return 0, 0, 0
            scored, rejected = score_candidates(song, candidates)
            for score, candidate in rejected:
                wrong_n += 1
                log(
                    {
                        "song": song["id"],
                        "source": name,
                        "band": "wrong-title",
                        "score": score,
                        "url": candidate.url,
                        "title": candidate.title,
                    }
                )
            try:
                results = fetched_results(adapter, scored)
            except Exception as exc:
                log({"song": song["id"], "source": name, "error": str(exc)})
                announce(f"{name}: {index}/{total} {song['title']}")
                return lyric_n, locator_n, wrong_n
            for score, reasons, candidate, result in results:
                band = take_lyric(song, catalog, candidate, result)
                if band == "wrong":
                    wrong_n += 1
                    log(
                        {
                            "song": song["id"],
                            "source": name,
                            "band": "wrong-lyric",
                            "score": score,
                            "url": result.url or candidate.url,
                            "title": candidate.title,
                        }
                    )
                    continue
                write_record(song, name, candidate, result, score, reasons)
                if band == "lyric":
                    lyric_n += 1
                else:
                    locator_n += 1
                log(
                    {
                        "song": song["id"],
                        "source": name,
                        "band": band,
                        "score": score,
                        "url": result.url or candidate.url,
                        "error": result.error,
                    }
                )
            announce(f"{name}: {index}/{total} {song['title']}")
            return lyric_n, locator_n, wrong_n

        with ThreadPoolExecutor(max_workers=pool_size) as pool:
            totals = list(pool.map(lambda pair: one(pair[0], pair[1]), list(enumerate(songs, start=1))))
        lyric_n = sum(item[0] for item in totals)
        locator_n = sum(item[1] for item in totals)
        wrong_n = sum(item[2] for item in totals)
        for message in getattr(adapter, "errors", []):
            log({"source": name, "error": message})
        announce(f"{name}: lyrics {lyric_n}, locators {locator_n}, wrong {wrong_n}, songs {len(songs)}")

    with ThreadPoolExecutor(max_workers=max(1, len(web_names))) as pool:
        list(pool.map(run_source, web_names))

    merge_review(review, replaced)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Wong Jim lyrics corpus tools")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("extract")
    crawl_parser = sub.add_parser("crawl")
    crawl_parser.add_argument(
        "--source",
        action="append",
        help="book-manual, mojim, wikipedia, baidu, kkbox, manual, youtube, joox, netease, jgospel",
    )
    crawl_parser.add_argument("--category", action="append", choices=("tv", "film", "other"))
    crawl_parser.add_argument("--limit", type=int, default=0)
    crawl_parser.add_argument("--delay", type=float, default=3.5)
    crawl_parser.add_argument("--refresh", action="store_true")
    crawl_parser.add_argument("--missing", action="store_true", help="only songs listed in out/missing.md")
    crawl_parser.add_argument("--workers", type=int, default=8, help="songs at once per source, and in-flight requests per host")
    sub.add_parser("compare")
    sub.add_parser("report")
    sub.add_parser("build")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    ensure_dirs()
    if args.cmd == "extract":
        extract_main()
    elif args.cmd == "crawl":
        names = args.source or ["book-manual", *WEB.keys()]
        categories = set(args.category) if args.category else None
        crawl(names, categories, args.limit, args.delay, args.refresh, args.missing, max(1, args.workers))
    elif args.cmd == "compare":
        compare_all()
    elif args.cmd == "report":
        report_main()
    elif args.cmd == "build":
        build()
    else:
        raise SystemExit(f"unknown command {args.cmd}")


if __name__ == "__main__":
    main()
