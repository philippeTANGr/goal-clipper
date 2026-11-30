"""录制时间解析：文件名时间戳 > 文件元数据 > 画面时间码（OCR）。

画面时间码的位置因机型而异，这里按“顶部整条 / 底部整条”两条带扫描，命中即停；
OCR 依赖 rapidocr_onnxruntime，未安装时自动跳过。解析结果（包括“没找到”）
写入素材缓存目录，同一素材只识别一次。
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

# CAM_20261030195707_0001_D.mp4 / 2026-10-30_19-57-07.mp4
_NAME_RE = re.compile(r"(20\d{2})(\d{2})(\d{2})[_\-T ]?(\d{2})(\d{2})(\d{2})")
# 2026-11-06 19:30:12 / 2026/11/06 19:30 / 2026年11月6日 19:30:12
_DT_RE = re.compile(
    r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?")
# 19:30:12
_TM_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d):([0-5]\d)(?!\d)")

# 时间码一般在片头，取 1 秒与 30 秒两帧，避免开场黑屏
_OSD_OFFSETS = (1.0, 30.0)


@dataclass
class StartTime:
    text: str
    source: str  # filename / metadata / osd


def resolve_start_time(video: Path, ffmpeg: str, ffprobe: str,
                       cache_dir: Path) -> StartTime | None:
    cached, value = _load_cache(cache_dir)
    if cached:
        return value
    found = (_from_filename(video) or _from_metadata(video, ffprobe)
             or _from_osd(video, ffmpeg))
    _save_cache(cache_dir, found)
    return found


def shift_time(text: str, seconds: float) -> str:
    """把录制起点加上片段偏移，得到该处的实际时间。"""
    if not text:
        return ""
    try:
        if len(text) == 8:  # 只有时分秒，按 24 小时回绕
            base = datetime.strptime(text, "%H:%M:%S")
            return (base + timedelta(seconds=seconds)).strftime("%H:%M:%S")
        base = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        return (base + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text


def _from_filename(video: Path) -> StartTime | None:
    for match in _NAME_RE.finditer(Path(video).stem):
        parts = [int(group) for group in match.groups()]
        try:
            stamp = datetime(*parts)
        except ValueError:
            continue
        return StartTime(stamp.strftime("%Y-%m-%d %H:%M:%S"), "filename")
    return None


def _from_metadata(video: Path, ffprobe: str) -> StartTime | None:
    try:
        done = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries",
             "format_tags=creation_time:stream_tags=creation_time",
             "-of", "json", str(video)],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(done.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    stamps = [data.get("format", {}).get("tags", {}).get("creation_time", "")]
    stamps += [stream.get("tags", {}).get("creation_time", "")
               for stream in data.get("streams", [])]
    for raw in stamps:
        if not raw:
            continue
        try:
            stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone().replace(tzinfo=None)
        return StartTime(stamp.strftime("%Y-%m-%d %H:%M:%S"), "metadata")
    return None


def _from_osd(video: Path, ffmpeg: str) -> StartTime | None:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:  # 未安装 OCR 依赖时跳过，不阻断剪辑
        return None
    try:
        engine = RapidOCR()
    except Exception:
        return None
    for offset in _OSD_OFFSETS:
        parsed = _ocr_frame(video, ffmpeg, engine, offset)
        if parsed:
            return StartTime(parsed, "osd")
    return None


def _ocr_frame(video: Path, ffmpeg: str, engine, offset: float) -> str:
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "frame.png"
        try:
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-ss", str(offset), "-i", str(video),
                 "-frames:v", "1", "-vf", "scale=1920:-1", str(png)],
                capture_output=True, timeout=180,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if not png.exists():
            return ""
        image = Image.open(png)
        width, height = image.size
        strips = [(0, 0, width, int(height * 0.18)),
                  (0, int(height * 0.82), width, height)]
        for box in strips:
            parsed = _scan_region(image.crop(box), engine)
            if parsed:
                return parsed
    return ""


def _scan_region(crop, engine) -> str:
    """先整条扫；没读到再把条带切成三段重扫，兼顾速度与窄幅时间码。"""
    from PIL import Image

    regions = [crop]
    step = crop.width // 3
    if step > 200:
        for left in (0, step, 2 * step):
            right = min(left + step + step // 5, crop.width)
            regions.append(crop.crop((left, 0, right, crop.height)))
    for region in regions:
        scaled = region.resize((region.width * 2, region.height * 2), Image.LANCZOS)
        for text in _ocr_texts(engine, scaled):
            parsed = _parse_time(text)
            if parsed:
                return parsed
    return ""


def _ocr_texts(engine, image) -> list[str]:
    import numpy as np

    result = engine(np.asarray(image))
    items = result[0] if isinstance(result, tuple) else result
    if not items:
        return []
    return [item[1] for item in items if len(item) > 1]


def _parse_time(text: str) -> str:
    match = _DT_RE.search(text.replace(" ", ""))
    if match:
        year, month, day, hour, minute, second = match.groups()
        return (f"{year}-{int(month):02d}-{int(day):02d} "
                f"{int(hour):02d}:{int(minute):02d}:{int(second or 0):02d}")
    match = _TM_RE.search(text)
    if match:
        hour, minute, second = (int(group) for group in match.groups())
        return f"{hour:02d}:{minute:02d}:{second:02d}"
    return ""


def _load_cache(cache_dir: Path) -> tuple[bool, StartTime | None]:
    path = Path(cache_dir) / "timecode.json"
    if not path.exists():
        return False, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    text = str(data.get("text", ""))
    if not text:
        return True, None  # 之前确认过没有时间码
    return True, StartTime(text, str(data.get("source", "")))


def _save_cache(cache_dir: Path, value: StartTime | None) -> None:
    path = Path(cache_dir) / "timecode.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"text": value.text, "source": value.source} if value else {"text": ""}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
