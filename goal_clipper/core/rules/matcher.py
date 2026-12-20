"""关键词匹配：把词级时间戳铺成字符流，再做短语匹配。

字幕模型给出的时间粒度是“词”，中文一个词常含多字，这里把词的时长
按字数均分到每个字，命中短语的首字起点即喊话起点，末字终点即喊话终点。

匹配先按字符精确比较，未命中的位置再按无声调拼音比较：
ASR 把「蓝队进球了」写成「兰队进求了」时，字符对不上但音节序列一致，
仍然记为命中，避免同音字与声调差异导致的漏检。
"""

from __future__ import annotations

from typing import Any

from ...config import RuleSet
from ...store.models import Hit
from ..asr.lexicon import normalize
from .pinyin import syllable
from .teams import team_of_phrase


def _char_stream(segments: list[dict[str, Any]], lexicon: dict[str, str]):
    """返回 [(字符, 起, 止, 片段下标)]，空字符自动剔除。"""
    chars: list[tuple[str, float, float, int]] = []
    for si, seg in enumerate(segments):
        words = seg.get("words") or []
        if words:
            for w in words:
                text = normalize(w.get("w", ""), lexicon)
                if not text:
                    continue
                span = max(1e-3, float(w["e"]) - float(w["s"])) / len(text)
                for k, ch in enumerate(text):
                    chars.append((ch, float(w["s"]) + k * span,
                                  float(w["s"]) + (k + 1) * span, si))
        else:
            text = normalize(seg.get("text", ""), lexicon)
            if not text:
                continue
            span = max(1e-3, float(seg["e"]) - float(seg["s"])) / len(text)
            for k, ch in enumerate(text):
                chars.append((ch, float(seg["s"]) + k * span,
                              float(seg["s"]) + (k + 1) * span, si))
    return chars


def _exact_spans(chars: list[tuple], target: str) -> list[tuple[int, int]]:
    flat = "".join(c[0] for c in chars)
    spans: list[tuple[int, int]] = []
    idx = flat.find(target)
    while idx != -1:
        spans.append((idx, idx + len(target) - 1))
        idx = flat.find(target, idx + 1)
    return spans


def _pinyin_spans(chars: list[tuple], target: str) -> list[tuple[int, int]]:
    """按音节序列定位；返回的下标仍指向字符流，便于取时间。"""
    target_syl = [s for s in (syllable(ch) for ch in target) if s]
    if len(target_syl) < 2:
        return []
    seq: list[tuple[str, int]] = []
    for i, char in enumerate(chars):
        syl = syllable(char[0])
        if syl:
            seq.append((syl, i))
    if len(seq) < len(target_syl):
        return []
    toks = [s for s, _ in seq]
    width = len(target_syl)
    spans: list[tuple[int, int]] = []
    for k in range(len(toks) - width + 1):
        if toks[k:k + width] == target_syl:
            spans.append((seq[k][1], seq[k + width - 1][1]))
    return spans


def _locate(chars: list[tuple], target: str) -> list[tuple[int, int]]:
    """精确字符匹配 + 拼音容错匹配；同一处的重复定位只保留一次。"""
    spans = sorted(set(_exact_spans(chars, target) + _pinyin_spans(chars, target)))
    picked: list[tuple[int, int]] = []
    for span in spans:
        if any(not (span[1] < kept[0] or span[0] > kept[1]) for kept in picked):
            continue
        picked.append(span)
    return picked


def find_hits(segments: list[dict[str, Any]], rules: RuleSet) -> list[Hit]:
    chars = _char_stream(segments, rules.lexicon)
    if not chars:
        return []
    hits: list[Hit] = []
    seen: set[str] = set()
    for rule in rules.rules:
        target = normalize(rule.phrase, rules.lexicon)
        if len(target) < 2 or target in seen:
            continue
        seen.add(target)
        for first_idx, last_idx in _locate(chars, target):
            first, last = chars[first_idx], chars[last_idx]
            hits.append(Hit(
                team=team_of_phrase(target, rules.team_by_name),
                phrase=target,
                start=round(first[1], 2),
                end=round(last[2], 2),
                context=segments[first[3]].get("text", ""),
                pre=rule.pre,
                post=rule.post,
                dedup=rule.dedup,
            ))
    return sorted(hits, key=lambda h: h.start)


def find_near_misses(segments: list[dict[str, Any]], rules: RuleSet,
                     hits: list[Hit]) -> list[Hit]:
    """记录“像但不是”的短语，便于人工复核；与真实命中重叠的一律忽略。"""
    if not rules.near:
        return []
    chars = _char_stream(segments, rules.lexicon)
    if not chars:
        return []
    out: list[Hit] = []
    for phrase in rules.near:
        target = normalize(phrase, rules.lexicon)
        if not target:
            continue
        for first_idx, last_idx in _locate(chars, target):
            start = round(chars[first_idx][1], 2)
            end = round(chars[last_idx][2], 2)
            overlap = any(not (end < h.start or start > h.end) for h in hits)
            if not overlap:
                out.append(Hit(team="", phrase=target, start=start, end=end,
                               context=segments[chars[first_idx][3]].get("text", ""),
                               kept=False, drop_reason="near_miss"))
    return out
