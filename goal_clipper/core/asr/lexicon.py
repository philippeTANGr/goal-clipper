"""同音/近音归一。

ASR 对中文队名经常写成同音字（蓝→篮/懒/兰），直接精确匹配会漏检。
这里在匹配前把识别文本按词表归一，词表可在配置里覆盖。
"""

from __future__ import annotations

import re

_WS = re.compile(r"\s+")

# 单字层面的同音/繁简归一：ASR 常把“蓝/红”写成繁体或同音字，
# 且这类字可能被拆到不同词里，逐字替换才可靠。
_CHAR_MAP = {
    "籃": "蓝", "藍": "蓝", "懶": "蓝", "蘭": "蓝", "爛": "蓝", "男": "蓝",
    "紅": "红", "宏": "红", "洪": "红",
    "隊": "队",
}


def normalize(text: str, lexicon: dict[str, str]) -> str:
    if not text:
        return ""
    out = _WS.sub("", text)
    for bad, good in lexicon.items():
        if bad and bad != good:
            out = out.replace(bad, good)
    return "".join(_CHAR_MAP.get(ch, ch) for ch in out)
