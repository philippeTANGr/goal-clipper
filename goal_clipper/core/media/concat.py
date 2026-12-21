"""把多个视频按顺序拼接成一个文件。

优先无损：所有输入的分辨率、帧率、编码一致时，用 concat 分离器直接复制流，
速度快且不损失画质；参数不一致时退回 concat 滤镜，统一分辨率、帧率、音频格式
后重编码，保证任何素材都能拼上。
"""

from __future__ import annotations

import json
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ...errors import OperationCanceled
from ...log import get
from .proc import Cancellable

_CREATE_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TARGET_SR = 48000


@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    vcodec: str
    acodec: str


def probe_media(path: Path, ffprobe: str) -> MediaInfo:
    """读取拼接需要的关键参数：时长、分辨率、帧率、编码、有无音轨。"""
    cmd = [ffprobe, "-v", "error", "-show_entries",
           "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate",
           "-of", "json", str(path)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError(f"无法读取视频信息：{Path(path).name} {done.stderr.strip()[:200]}")
    data = json.loads(done.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise RuntimeError(f"没有视频轨道：{Path(path).name}")
    try:
        duration = float((data.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return MediaInfo(
        duration=duration,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=_rate(video.get("avg_frame_rate")),
        has_audio=audio is not None,
        vcodec=str(video.get("codec_name") or ""),
        acodec=str((audio or {}).get("codec_name") or ""),
    )


def _rate(text: str | None) -> float:
    if not text:
        return 0.0
    try:
        if "/" in text:
            num, den = text.split("/", 1)
            return float(num) / float(den) if float(den) else 0.0
        return float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def can_stream_copy(infos: list[MediaInfo]) -> bool:
    """所有输入参数一致时才允许无损拼接，否则音画会错位。"""
    if not infos:
        return False
    first = infos[0]
    for info in infos[1:]:
        if (info.vcodec, info.width, info.height) != (first.vcodec, first.width, first.height):
            return False
        if info.has_audio != first.has_audio or info.acodec != first.acodec:
            return False
        if abs(info.fps - first.fps) > 0.01:
            return False
    return True


def concat_videos(paths: list[Path], output: Path, ffmpeg: str, ffprobe: str,
                  mode: str = "auto", crf: int = 18, preset: str = "fast",
                  control: Cancellable | None = None,
                  on_progress: Callable[[float], None] | None = None) -> Path:
    """按 paths 顺序拼接，返回成片路径。mode: auto / copy / encode。"""
    files = [Path(p) for p in paths]
    if len(files) < 2:
        raise ValueError("至少需要 2 个视频才能拼接")
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(f"视频不存在：{path}")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    infos = [probe_media(path, ffprobe) for path in files]
    total = sum(info.duration for info in infos)
    get().info("拼接 %d 个视频，总时长 %s", len(files), _fmt(total))

    if mode == "copy" or (mode == "auto" and can_stream_copy(infos)):
        try:
            _concat_copy(files, output, ffmpeg, control, total, on_progress)
            if on_progress:
                on_progress(1.0)
            return output
        except (RuntimeError, OperationCanceled) as exc:
            if isinstance(exc, OperationCanceled) or mode == "copy":
                output.unlink(missing_ok=True)
                raise
            get().warning("无损拼接失败，改用重编码：%s", exc)

    _concat_encode(files, infos, output, ffmpeg, crf, preset, total, control, on_progress)
    return output


def _concat_copy(files: list[Path], output: Path, ffmpeg: str,
                 control: Cancellable | None, total: float = 0.0,
                 on_progress: Callable[[float], None] | None = None) -> None:
    """参数一致时直接复制流，几秒到十几秒即可完成。"""
    with tempfile.TemporaryDirectory(prefix="gc_concat_") as tmp:
        listing = Path(tmp) / "list.txt"
        listing.write_text("\n".join(_list_line(p) for p in files) + "\n",
                           encoding="utf-8")
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
               "-progress", "pipe:1", "-nostats",
               "-f", "concat", "-safe", "0", "-i", str(listing),
               "-c", "copy", "-movflags", "+faststart", str(output)]
        get().info("参数一致，直接复制流拼接")
        started = time.time()
        code, err = _run_progress(cmd, total, control, on_progress)
    size = output.stat().st_size if output.exists() else 0
    if code != 0 or size == 0:
        output.unlink(missing_ok=True)
        raise RuntimeError(err.strip()[:300] or f"ffmpeg 退出码 {code}")
    get().info("拼接完成：%s，%.1f MB，用时 %.0f 秒", output.name,
               size / 1048576, time.time() - started)


def _list_line(path: Path) -> str:
    """concat 分离器要求单引号包裹，内部单引号需转义。"""
    text = str(Path(path).resolve()).replace("\\", "/")
    return "file '" + text.replace("'", "'\\''") + "'"


def build_filter(infos: list[MediaInfo]) -> tuple[str, int, int, float]:
    """构造 concat 滤镜：统一画布尺寸、帧率与音频格式，返回 (表达式, 宽, 高, 帧率)。"""
    width, height = _canvas(infos)
    fps = max(1.0, max(info.fps for info in infos))
    parts: list[str] = []
    labels: list[str] = []
    for index, info in enumerate(infos):
        parts.append(
            f"[{index}:v:0]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,fps={fps:.3f},format=yuv420p[v{index}]")
        if info.has_audio:
            parts.append(
                f"[{index}:a:0]aresample={_TARGET_SR},"
                f"aformat=sample_fmts=fltp:sample_rates={_TARGET_SR}:"
                f"channel_layouts=stereo[a{index}]")
        else:
            parts.append(
                f"anullsrc=r={_TARGET_SR}:cl=stereo,"
                f"atrim=0:{max(0.05, info.duration):.3f},asetpts=N/SR/TB[a{index}]")
        labels.append(f"[v{index}][a{index}]")
    stream = "".join(labels) + f"concat=n={len(infos)}:v=1:a=1[v][a]"
    parts.append(stream)
    return ";".join(parts), width, height, fps


def _canvas(infos: list[MediaInfo]) -> tuple[int, int]:
    """以面积最大的输入为基准画布，宽高取偶数满足 yuv420p。"""
    biggest = max(infos, key=lambda i: max(1, i.width * i.height))
    width = max(2, biggest.width - biggest.width % 2)
    height = max(2, biggest.height - biggest.height % 2)
    return width, height


def _concat_encode(files: list[Path], infos: list[MediaInfo], output: Path, ffmpeg: str,
                   crf: int, preset: str, total: float,
                   control: Cancellable | None,
                   on_progress: Callable[[float], None] | None) -> None:
    graph, width, height, fps = build_filter(infos)
    get().info("统一为 %dx%d @ %.2ffps 后重编码拼接", width, height, fps)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-progress", "pipe:1", "-nostats"]
    for path in files:
        cmd += ["-i", str(path)]
    cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(output)]
    code, err = _run_progress(cmd, total, control, on_progress)
    if code != 0 or not output.exists() or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        raise RuntimeError(err.strip()[:300] or f"ffmpeg 退出码 {code}")
    get().info("拼接完成：%s，%.1f MB", output.name,
               output.stat().st_size / 1048576)


def _run_progress(cmd: list[str], total: float, control: Cancellable | None,
                  on_progress: Callable[[float], None] | None) -> tuple[int, str]:
    """执行 ffmpeg 并从 -progress 读取进度；取消时立即终止。"""
    lines: queue.Queue[str | None] = queue.Queue()
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=_CREATE_FLAGS)
        assert proc.stdout is not None

        def pump() -> None:
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        try:
            while True:
                try:
                    line = lines.get(timeout=0.15)
                except queue.Empty:
                    if control is not None and control.canceled:
                        _kill(proc)
                        raise OperationCanceled()
                    continue
                if line is None:
                    break
                if on_progress and total > 0 and line.startswith("out_time_us="):
                    value = line.split("=", 1)[1].strip()
                    if value.isdigit():
                        on_progress(min(0.99, int(value) / 1e6 / total))
            code = proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                _kill(proc)
        err.seek(0)
        return code, err.read().decode("utf-8", "replace")


def _kill(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except OSError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _fmt(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} 分 {rest} 秒"
