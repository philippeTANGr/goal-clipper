"""流水线编排：探测 → 抽音 → 转写 → 匹配 → 裁剪 → 核验 → 归档。

每个阶段都落盘产物，重启后能按产物跳过，天然支持断点续跑。
成片先写缓存 staging，核验通过后再移动到输出目录，避免半成品污染成品区。
进度通过 on_event 上报（0~1），取消通过 Control 在各检查点响应。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

from ...config import Settings
from ...errors import OperationCanceled
from ...log import get
from ...store.db import Database
from ...store.models import Clip, Hit, VideoResult
from ..asr.engine import AsrEngine, load_transcript, save_transcript
from ..asr.remote import RemoteTranscriber
from ..media.audio import extract_audio
from ..media.cut import cut_clip
from ..media.probe import fingerprint, probe_duration
from ..media.verify import verify_clip
from ..rules.dedup import dedup_by_phrase
from ..rules.matcher import find_hits, find_near_misses
from ..rules.teams import expected_team
from ..timecode import resolve_start_time, shift_time
from .cache import Cache, safe_name
from .control import Control
from .state import Stage

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".ts", ".mpg", ".mpeg", ".wmv"}

EventFn = Callable[[str, dict[str, Any]], None]
ProgressFn = Callable[[float, str], None]

# 单个视频内部的进度分配：抽音 15%，转写 65%，匹配 5%，裁剪核验 15%
_AUDIO_END = 0.15
_ASR_END = 0.80
_MATCH_END = 0.85


def iter_videos(folder: Path) -> list[Path]:
    """递归收集源目录（含子文件夹）下的视频，按路径排序保证顺序稳定。"""
    return sorted(p for p in Path(folder).rglob("*")
                  if p.is_file() and p.suffix.lower() in VIDEO_EXTS)


def run(settings: Settings, db: Database | None = None,
        transcriber: AsrEngine | None = None, on_event: EventFn | None = None,
        control: Control | None = None) -> list[VideoResult]:
    settings.resolve_tools()
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    db = db or Database(settings.db_path or settings.work_dir / "goal_clipper.sqlite3")

    videos = iter_videos(settings.input_dir)
    if not videos:
        get().warning("目录内没有可处理的视频：%s", settings.input_dir)
        return []

    summary = "；".join(
        f"{rule.phrase}(前{rule.pre:g}s/后{rule.post:g}s/去重{rule.dedup:g}s)"
        for rule in settings.rules.rules
    )
    get().info("待处理 %d 个视频，规则=%s", len(videos), summary)

    results: list[VideoResult] = []
    total = len(videos)
    for i, video in enumerate(videos, 1):
        if control is not None and control.canceled:
            _emit(on_event, "canceled", {"video": video.name})
            break
        get().info("[%d/%d] %s", i, total, video.name)
        base = (i - 1) / total
        share = 1 / total
        progress = _video_progress(on_event, base, share, video.name)
        try:
            results.append(process_video(video, settings, db, transcriber,
                                         on_event, control, progress))
        except OperationCanceled:
            get().warning("已取消：%s", video.name)
            _emit(on_event, "canceled", {"video": video.name})
            break
        except Exception as exc:  # 单个视频失败不影响整批
            get().error("处理失败 %s: %s", video.name, exc)
            results.append(VideoResult(video=str(video), duration=0.0, error=str(exc)))

    if control is None or not control.canceled:
        _emit(on_event, "progress", {"value": 1.0, "text": "全部完成"})
    return results


def process_video(video: Path, settings: Settings, db: Database,
                  transcriber: AsrEngine | None = None,
                  on_event: EventFn | None = None,
                  control: Control | None = None,
                  progress: ProgressFn | None = None) -> VideoResult:
    ffmpeg, ffprobe = settings.ffmpeg, settings.ffprobe
    rules = settings.rules

    def rep(local: float, text: str) -> None:
        if progress:
            progress(min(1.0, max(0.0, local)), text)

    def guard() -> None:
        if control is not None:
            control.check()

    guard()
    rep(0.0, f"探测 {video.name}")
    fp = fingerprint(video)
    stat = video.stat()
    duration = probe_duration(video, ffprobe)
    cache = Cache(settings.work_dir, video, fp, settings.model_tag)
    if settings.fresh:
        cache.clear()

    source_id = db.upsert_source(str(video), stat.st_size, stat.st_mtime_ns, duration, fp)
    job_id = db.start_job(source_id, {
        "rules": rules.describe(), "model": settings.model,
        "device": settings.device, "language": settings.language,
    })
    result = VideoResult(video=str(video), duration=duration)
    try:
        start = resolve_start_time(video, ffmpeg, ffprobe, cache.dir)
    except Exception as exc:  # 时间码只是附加信息，失败不影响剪辑
        get().warning("时间码识别失败 %s: %s", video.name, exc)
        start = None
    if start is not None:
        result.start_time = start.text
        result.time_source = start.source
        get().info("录制起点 %s（来源 %s）", start.text, start.source)

    def stage(value: Stage) -> None:
        db.set_stage(job_id, value.value)
        _emit(on_event, "stage", {"video": video.name, "stage": value.value})

    staged: list[tuple[Hit, Path, float, float]] = []
    try:
        if not cache.wav.exists():
            stage(Stage.EXTRACTING_AUDIO)
            rep(0.02, "抽取音频")
            extract_audio(video, cache.wav, ffmpeg, control)
        else:
            get().info("  复用缓存音频 %s", cache.wav.name)
        guard()
        rep(_AUDIO_END, "音频就绪")

        stage(Stage.TRANSCRIBING)
        rep(_AUDIO_END + 0.01, "识别中")
        segments = load_transcript(cache.transcript)
        if segments is None:
            engine = transcriber or RemoteTranscriber(settings.model, settings.device,
                                                      settings.compute_type, settings.language)
            segments = engine.transcribe(
                cache.wav,
                on_progress=lambda f: rep(_AUDIO_END + (_ASR_END - _AUDIO_END) * f, "识别中"),
                should_cancel=(lambda: control.canceled) if control else None,
            )
            save_transcript(cache.transcript, segments)
            get().info("  转写完成，%d 段", len(segments))
        else:
            get().info("  复用缓存转写，%d 段", len(segments))
        guard()
        rep(_ASR_END, "匹配关键词")

        stage(Stage.MATCHING)
        raw_hits = find_hits(segments, rules)
        near = find_near_misses(segments, rules, raw_hits)

        team = expected_team(video.name, rules.team_by_name)
        candidates: list[Hit] = []
        rejected: list[Hit] = []
        for hit in raw_hits:
            if team and hit.team and hit.team != team:
                hit.kept = False
                hit.drop_reason = f"team!={team}"
                rejected.append(hit)
                continue
            candidates.append(hit)

        kept, dropped = dedup_by_phrase(candidates)
        result.hits = sorted(kept + dropped + rejected + near, key=lambda h: h.start)

        hit_ids: dict[int, int] = {}
        for hit in result.hits:
            hit_ids[id(hit)] = db.add_hit(job_id, hit.team, hit.phrase, hit.start, hit.end,
                                          hit.kept, hit.drop_reason, hit.context)
        _emit(on_event, "hits", {"video": video.name, "kept": len(kept),
                                 "total": len(result.hits)})
        rep(_MATCH_END, f"命中 {len(kept)} 处")

        if settings.dry_run:
            db.finish_job(job_id, Stage.DONE.value)
            rep(1.0, "完成")
            return result

        stage(Stage.CUTTING)
        for idx, hit in enumerate(kept, 1):
            guard()
            start = hit.cut_start
            end = hit.cut_end(duration)
            if end - start < 0.5:
                get().warning("  跳过过短片段 %.2fs", end - start)
                continue
            name = clip_name(hit, shift_time(result.start_time, hit.start))
            dst = cache.clips / name
            rep(_MATCH_END + 0.10 * (idx - 1) / max(1, len(kept)), f"裁剪 {idx}/{len(kept)}")
            cut_clip(video, dst, start, end - start, ffmpeg, settings.crf,
                     settings.preset, control)
            staged.append((hit, dst, start, end))
            _emit(on_event, "cut", {"video": video.name, "clip": name})

        stage(Stage.VERIFYING)
        rep(0.97, "核验中")
        for hit, src, start, end in staged:
            guard()
            dur, tail, ok = verify_clip(src, ffmpeg, ffprobe, control)
            final = _unique_path(settings.output_dir / src.name)
            shutil.move(str(src), str(final))
            clip = Clip(hit=hit, path=str(final), start=start, end=end,
                        duration=round(dur, 3), size=final.stat().st_size,
                        tail_db=tail, verified=ok)
            result.clips.append(clip)
            db.add_clip(hit_ids[id(hit)], clip.path, clip.start, clip.end, clip.duration,
                        clip.size, clip.tail_db, clip.verified)
            get().info("  %s %.2fs 末段 %s dB %s", final.name, dur,
                       "?" if tail is None else f"{tail:.1f}",
                       "OK" if ok else "需复核")

        db.finish_job(job_id, Stage.DONE.value)
        rep(1.0, "完成")
        return result
    except OperationCanceled:
        for _hit, path, _start, _end in staged:
            path.unlink(missing_ok=True)  # 清理半截 staging 文件
        db.finish_job(job_id, Stage.CANCELED.value, "用户取消")
        raise
    except Exception as exc:
        db.finish_job(job_id, Stage.FAILED.value, str(exc))
        raise


def clip_name(hit: Hit, actual: str) -> str:
    """成片命名：提示词 + 实际时间；没有时间码时退回相对时间。"""
    label = safe_name(hit.phrase or hit.team or "hit", 24)
    if actual:
        stamp = actual.replace(" ", "_").replace(":", "-")
    else:
        total = int(hit.start)
        stamp = f"{total // 60:02d}m{total % 60:02d}s"
    return f"{label}_{stamp}.mp4"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _video_progress(on_event: EventFn | None, base: float, share: float,
                    video: str) -> ProgressFn | None:
    if on_event is None:
        return None

    def report(local: float, text: str) -> None:
        on_event("progress", {"value": round(min(1.0, base + share * local), 4),
                              "text": text, "video": video})

    return report


def _emit(on_event: EventFn | None, kind: str, payload: dict[str, Any]) -> None:
    if on_event:
        on_event(kind, payload)
