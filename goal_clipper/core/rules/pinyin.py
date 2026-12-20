"""汉字 → 无声调拼音，用于同音容错匹配。

ASR 常把「蓝队进球了」写成「兰队进求了」，逐字比较会漏检；
转成不带声调的音节后只比音节序列，声调、同音字差异都不再影响命中。
pypinyin 未安装时自动降级为空串，匹配退回精确字符比较。
"""

from __future__ import annotations

from functools import lru_cache

try:  # 可选依赖：缺失时不影响主流程
    from pypinyin import lazy_pinyin
except Exception:  # pragma: no cover - 环境缺包
    lazy_pinyin = None


@lru_cache(maxsize=8192)
def syllable(char: str) -> str:
    """单字的无声调拼音；非汉字（标点、数字等）返回空串，不参与匹配。"""
    if lazy_pinyin is None or len(char) != 1:
        return ""
    try:
        parts = lazy_pinyin(char, errors="ignore")
    except Exception:
        return ""
    if not parts:
        return ""
    return str(parts[0]).strip().lower()


def syllables(text: str) -> list[str]:
    """连续文本的音节序列，已剔除无拼音字符。"""
    return [s for s in (syllable(ch) for ch in text) if s]
