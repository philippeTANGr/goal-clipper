"""任务阶段枚举：流水线状态机的唯一真相。"""

from __future__ import annotations

from enum import Enum


class Stage(str, Enum):
    QUEUED = "queued"
    PROBING = "probing"
    EXTRACTING_AUDIO = "extracting_audio"
    TRANSCRIBING = "transcribing"
    MATCHING = "matching"
    CUTTING = "cutting"
    VERIFYING = "verifying"
    DONE = "done"
    FAILED = "failed"
    CANCELED = "canceled"
