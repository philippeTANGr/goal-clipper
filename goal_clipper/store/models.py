"""数据层实体。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Source:
    path: str
    size: int
    mtime_ns: int
    duration: float
    fingerprint: str


@dataclass
class Hit:
    team: str
    phrase: str
    start: float
    end: float
    context: str = ""
    kept: bool = True
    drop_reason: str = ""
    pre: float = 0.0
    post: float = 0.0
    dedup: float = 0.0

    @property
    def cut_start(self) -> float:
        return max(0.0, self.start - self.pre)

    def cut_end(self, duration: float) -> float:
        end = self.end + self.post
        return min(duration, end) if duration > 0 else end


@dataclass
class Clip:
    hit: Hit
    path: str
    start: float
    end: float
    duration: float = 0.0
    size: int = 0
    tail_db: float | None = None
    verified: bool = False


@dataclass
class VideoResult:
    video: str
    duration: float
    hits: list[Hit] = field(default_factory=list)
    clips: list[Clip] = field(default_factory=list)
    error: str = ""
    start_time: str = ""
    time_source: str = ""
