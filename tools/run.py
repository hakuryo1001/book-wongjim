#!/usr/bin/env python3
"""Crawl, compare, and build the Wong Jim corpus.

Web adapters store where a page was found. They do not copy lyric bodies.
Text enters the corpus from the manuscript already in this project, or from
files placed in corpus/<song-id>/primary/.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import CORPUS, DATA, OUT, ensure_dirs, load_songs, sha256_text, utc_now
from compare import compare_all
from extract_catalog import main as extract_main
from matching import ACCEPT, REVIEW, score_match
from report import main as report_main
from sources.baidu import BaiduAdapter
from sources.book_manual import BookManualAdapter
from sources.httputil import HostGate
from sources.joox import JooxAdapter
from sources.kkbox import KkboxAdapter
from sources.manual import ManualAdapter
from sources.mojim import MojimAdapter
from sources.netease import NeteaseAdapter
from sources.wikipedia import WikipediaAdapter
from sources.youtube import YoutubeAdapter
from build_tex import build

WEB = {
    "mojim": MojimAdapter,
    "wikipedia": WikipediaAdapter,
    "baidu": BaiduAdapter,
    "kkbox": KkboxAdapter,
    "manual": ManualAdapter,
    "youtube": YoutubeAdapter,
    "joox": JooxAdapter,
    "netease": NeteaseAdapter,
}


def write_record(song: dict, source: str, candidate, result, score: float, reasons: list[str]) -> str:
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


def merge_review(new_items: list[dict], replaced: set[tuple[str, str]]) -> None:
    path = DATA / "needs_review.json"
    old_items = []
    if path.exists():
        old_items = json.loads(path.read_text(encoding="utf-8")).get("items") or []
    kept = [item for item in old_items if (item.get("song_id"), item.get("source")) not in replaced]
    doc = {"generated_at": utc_now(), "items": kept + new_items}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def crawl(source_names: list[str], categories: set[str] | None, limit: int, delay: float, refresh: bool) -> None:
    ensure_dirs()
    songs = load_songs()
    if categories:
        songs = [song for song in songs if song["category"] in categories]
    if limit:
        songs = songs[:limit]
    review: list[dict] = []
    replaced: set[tuple[str, str]] = set()
    log_path = OUT / "crawl-log.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(event: dict) -> None:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")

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

    gate = HostGate(delay=delay)
    for name in web_names:
        adapter = WEB[name](gate, refresh=refresh)
        accepted_n = 0
        review_n = 0
        for index, song in enumerate(songs, start=1):
            if index == 1 or index % 25 == 0:
                print(f"{name}: {index}/{len(songs)} {song['title']}", flush=True)
            replaced.add((song["id"], name))
            try:
                candidates = adapter.search(song)
            except Exception as exc:  # keep one site from aborting the category
                log({"song": song["id"], "source": name, "error": str(exc)})
                continue
            scored = []
            for candidate in candidates[:20]:
                score, reasons = score_match(
                    song,
                    title=candidate.title,
                    singer=candidate.singer,
                    year=candidate.year,
                )
                scored.append((score, reasons, candidate))
            scored.sort(key=lambda item: item[0], reverse=True)
            accepted = [item for item in scored if item[0] >= ACCEPT][: getattr(adapter, "max_stored", 3)]
            if len(accepted) >= 2 and accepted[0][0] - accepted[1][0] < 8:
                review.append(
                    {
                        "song_id": song["id"],
                        "title": song["title"],
                        "source": name,
                        "reason": "ambiguous accept",
                        "candidates": [
                            {"title": item[2].title, "url": item[2].url, "score": item[0]}
                            for item in accepted
                        ],
                    }
                )
            for score, reasons, candidate in accepted:
                result = adapter.fetch(candidate)
                write_record(song, name, candidate, result, score, reasons)
                accepted_n += 1
                log(
                    {
                        "song": song["id"],
                        "source": name,
                        "band": "accept",
                        "score": score,
                        "url": result.url or candidate.url,
                        "error": result.error,
                    }
                )
            for score, reasons, candidate in scored:
                if REVIEW <= score < ACCEPT:
                    review_n += 1
                    review.append(
                        {
                            "song_id": song["id"],
                            "title": song["title"],
                            "source": name,
                            "candidate_title": candidate.title,
                            "url": candidate.url,
                            "score": score,
                            "reasons": reasons,
                        }
                    )
        for message in getattr(adapter, "errors", []):
            log({"source": name, "error": message})
        print(f"{name}: accepted {accepted_n}, review {review_n}, songs {len(songs)}")

    merge_review(review, replaced)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Wong Jim lyrics corpus tools")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("extract")
    crawl_parser = sub.add_parser("crawl")
    crawl_parser.add_argument("--source", action="append", help="book-manual, mojim, wikipedia, baidu, kkbox, manual")
    crawl_parser.add_argument("--category", action="append", choices=("tv", "film", "other"))
    crawl_parser.add_argument("--limit", type=int, default=0)
    crawl_parser.add_argument("--delay", type=float, default=3.5)
    crawl_parser.add_argument("--refresh", action="store_true")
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
        crawl(names, categories, args.limit, args.delay, args.refresh)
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
