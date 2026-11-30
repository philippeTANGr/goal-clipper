"""按时间区间裁剪片段。"""

from __future__ import annotations

from pathlib import Path

from ...errors import OperationCanceled
from .proc import Cancellable, run_cancellable


def cut_clip(src: Path, dst: Path, start: float, duration: float, ffmpeg: str,
             crf: int = 18, preset: str = "fast",
             control: Cancellable | None = None) -> Path:
    """start 放在 -i 之前做关键帧级快速定位，再精确重编码。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{max(0.0, start):.3f}", "-i", str(src), "-t", f"{duration:.3f}",
           "-map", "0:v:0", "-map", "0:a:0?",
           "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)]
    try:
        code, err = run_cancellable(cmd, control)
    except OperationCanceled:
        dst.unlink(missing_ok=True)
        raise
    if code != 0 or not dst.exists():
        dst.unlink(missing_ok=True)
        raise RuntimeError(f"裁剪失败: {dst.name} ({err.strip()[:300]})")
    return dst
