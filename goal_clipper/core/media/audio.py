"""抽取 ASR 需要的单声道 16kHz PCM wav。"""

from __future__ import annotations

from pathlib import Path

from ...errors import OperationCanceled
from .proc import Cancellable, run_cancellable


def extract_audio(src: Path, dst: Path, ffmpeg: str,
                  control: Cancellable | None = None) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
           "-c:a", "pcm_s16le", str(dst)]
    try:
        code, err = run_cancellable(cmd, control)
    except OperationCanceled:
        dst.unlink(missing_ok=True)  # 半截 wav 会被当成缓存，必须清掉
        raise
    if code != 0 or not dst.exists():
        dst.unlink(missing_ok=True)
        raise RuntimeError(f"抽取音频失败: {src} ({err.strip()[:300]})")
    return dst
