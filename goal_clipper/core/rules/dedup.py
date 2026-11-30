"""去重：窗口内多次喊话只保留首次。"""

from __future__ import annotations

from ...store.models import Hit


def dedup(hits: list[Hit], window: float) -> tuple[list[Hit], list[Hit]]:
    """返回 (保留, 丢弃)。丢弃项保留原因，便于在报告里解释。"""
    kept: list[Hit] = []
    dropped: list[Hit] = []
    for hit in sorted(hits, key=lambda h: h.start):
        if kept and hit.start - kept[-1].start < window:
            hit.kept = False
            hit.drop_reason = f"dedup<{window:g}s"
            dropped.append(hit)
            continue
        kept.append(hit)
    return kept, dropped


def dedup_by_phrase(hits: list[Hit]) -> tuple[list[Hit], list[Hit]]:
    """按关键词分别去重：每个词用自己的窗口，互不影响。

    同一关键词在窗口内重复喊叫只保留首次；不同关键词即使紧邻也各算各的。
    """
    kept: list[Hit] = []
    dropped: list[Hit] = []
    last_start: dict[str, float] = {}
    for hit in sorted(hits, key=lambda h: h.start):
        window = hit.dedup
        previous = last_start.get(hit.phrase)
        if previous is not None and hit.start - previous < window:
            hit.kept = False
            hit.drop_reason = f"dedup<{window:g}s"
            dropped.append(hit)
            continue
        last_start[hit.phrase] = hit.start
        kept.append(hit)
    return kept, dropped
