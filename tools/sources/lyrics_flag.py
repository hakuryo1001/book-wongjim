"""Decide whether a description looks like lyrics. The text is not returned or stored."""

from __future__ import annotations

import re

CJK = re.compile(r"[\u4e00-\u9fff]")


def looks_like_lyrics(text: str) -> bool:
    """True when several lines are running Chinese, not a one-line credit."""
    lines = []
    for raw in (text or "").splitlines():
        line = re.sub(r"^(?:\[[^\]]*\])+", "", raw).strip()
        if not line:
            continue
        cjk = len(CJK.findall(line))
        compact = re.sub(r"\s+", "", line)
        if cjk >= 4 and compact and cjk / len(compact) >= 0.45:
            lines.append(cjk)
    return len(lines) >= 4
