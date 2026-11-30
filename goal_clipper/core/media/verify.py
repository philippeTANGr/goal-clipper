"""成片核验：容器时长 + 末段峰值音量，异常片段不会被静默交付。"""

from __future__ import annotations

import re
from pathlib import Path

from .probe import probe_duration
from .proc import Cancellable, run_cancellable

_MAX_RE = re.compile(r"max_volume:\s*(-?[\d.]+) dB")


def tail_max_db(path: Path, ffmpeg: str, duration: float, window: float = 3.0,
                control: Cancellable | None = None) -> float | None:
    start = max(0.0, duration - window)
    cmd = [ffmpeg, "-hide_banner", "-ss", f"{start:.3f}", "-i", str(path),
           "-af", "volumedetect", "-f", "null", "-"]
    _code, err = run_cancellable(cmd, control)
    match = _MAX_RE.search(err)
    return float(match.group(1)) if match else None


def verify_clip(path: Path, ffmpeg: str, ffprobe: str,
                control: Cancellable | None = None) -> tuple[float, float | None, bool]:
    """返回 (实际时长, 末段最大音量 dB, 是否通过基础核验)。"""
    duration = probe_duration(path, ffprobe)
    tail = tail_max_db(path, ffmpeg, duration, control=control)
    ok = duration > 0.5 and (tail is None or tail > -40.0)
    return duration, tail, ok
