"""命令行入口：scan 只看命中，run 出片。

支持两种用法：
- 单任务：--input + --phrases + --pre/--post/--dedup（同一套时间参数）
- 多任务：--tasks tasks.json，每个任务独立目录与逐关键词参数，依次执行
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from .config import RuleSet, Settings, Task
from .core.orchestrator.cache import default_cache_dir
from .core.orchestrator.scheduler import TaskResult, run_tasks
from .core.timecode import shift_time
from .log import setup
from .plan import load_tasks_file
from .store.models import VideoResult


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="goal-clipper",
        description="基于语音关键词识别进球时刻并自动剪辑",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (("scan", "只识别并列出命中时间点"),
                            ("run", "识别并导出剪辑片段")):
        p = sub.add_parser(name, help=help_text)
        _add_common(p)
        if name == "run":
            p.add_argument("--output", type=Path, help="成片输出目录（单任务模式）")
    return parser


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--input", type=Path, help="源视频所在目录（单任务模式）")
    p.add_argument("--tasks", type=Path,
                   help='多任务 JSON：{"tasks":[{"source":..,"output":..,"rules":'
                        '[{"phrase":..,"pre":..,"post":..,"dedup":..}]}]}')
    p.add_argument("--phrases", nargs="+", default=None, help="单任务模式的关键词，可多个")
    p.add_argument("--near", nargs="*", default=[], help="近似但不计入的短语，用于复核")
    p.add_argument("--pre", type=float, default=15.0, help="关键词前保留秒数（单任务）")
    p.add_argument("--post", type=float, default=0.3, help="关键词结束后保留秒数（单任务）")
    p.add_argument("--dedup", type=float, default=10.0, help="去重窗口秒数（单任务）")
    p.add_argument("--model", default=None, help="Whisper 模型名或本地目录")
    p.add_argument("--device", default=None, help="cuda / cpu")
    p.add_argument("--compute-type", default=None, help="float16 / int8 / float32")
    p.add_argument("--language", default="zh", help="识别语言")
    p.add_argument("--work", type=Path, default=None,
                   help="统一缓存目录；默认放在各源目录下的 .goal_clipper")
    p.add_argument("--db", type=Path, default=None, help="SQLite 路径")
    p.add_argument("--ffmpeg", default="", help="ffmpeg 可执行文件")
    p.add_argument("--ffprobe", default="", help="ffprobe 可执行文件")
    p.add_argument("--crf", type=int, default=18, help="x264 质量，越小越好")
    p.add_argument("--preset", default="fast", help="x264 preset")
    p.add_argument("--fresh", action="store_true", help="忽略缓存重新识别")
    p.add_argument("--csv", type=Path, default=None, help="导出命中清单 CSV")
    p.add_argument("--quiet", action="store_true", help="减少日志输出")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)

    tasks = load_tasks(args)
    settings = Settings(
        input_dir=tasks[0].source,
        output_dir=tasks[0].output,
        work_dir=args.work or default_cache_dir(tasks[0].source),
        per_task_cache=(args.work is None),
        rules=tasks[0].rules,
        ffmpeg=args.ffmpeg,
        ffprobe=args.ffprobe,
        crf=args.crf,
        preset=args.preset,
        dry_run=(args.command == "scan"),
        fresh=args.fresh,
        db_path=args.db,
    )
    if args.model:
        settings.model = args.model
    if args.device:
        settings.device = args.device
    if args.compute_type:
        settings.compute_type = args.compute_type
    settings.language = args.language

    setup(40 if args.quiet else 20)
    results = run_tasks(tasks, settings)

    print_report(results, args.command)
    if args.csv:
        export_csv(results, args.csv)
    return 0 if all(not item.error for item in results) else 1


def load_tasks(args: argparse.Namespace) -> list[Task]:
    """多任务从 JSON 读，单任务从命令行参数拼。"""
    if args.tasks:
        try:
            return load_tasks_file(args.tasks)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc

    if not args.input:
        raise SystemExit("单任务模式需要 --input，或用 --tasks 指定任务文件")
    rules = RuleSet.from_phrases(args.phrases or ["进球了"], args.pre, args.post, args.dedup)
    rules.near = args.near
    output = args.output or (args.input / "_clips")
    return [Task(source=args.input, output=output, rules=rules)]


def print_report(items: list[TaskResult], command: str) -> None:
    total_hits = sum(len(video.hits) for item in items for video in item.results)
    total_kept = sum(1 for item in items for video in item.results
                     for hit in video.hits if hit.kept)
    total_clips = sum(item.clips for item in items)
    print()
    for item in items:
        print(f"任务：{item.task.label()}  {item.task.source} → {item.task.output}")
        if item.error:
            print(f"  失败：{item.error}")
            continue
        for res in sorted(item.results, key=lambda r: r.video):
            print_video(res, command)
    print()
    print(f"命中 {total_hits} 处，保留 {total_kept} 处，"
          f"{'仅识别未导出' if command == 'scan' else '导出 ' + str(total_clips) + ' 段'}")


def print_video(res: VideoResult, command: str) -> None:
    name = Path(res.video).name
    if res.error:
        print(f"  {name}  失败：{res.error}")
        return
    extra = (f"  录制起点 {res.start_time}（{res.time_source}）"
             if res.start_time else "")
    print(f"  {name}  时长 {fmt_time(res.duration)}{extra}")
    rows = sorted(res.hits, key=lambda h: h.start)
    if not rows:
        print("    (无命中)")
        return
    for hit in rows:
        if hit.kept and command != "scan":
            clip = next((c for c in res.clips if c.hit is hit), None)
            tail = "-" if not clip or clip.tail_db is None else f"{clip.tail_db:.1f} dB"
            state = f"已导出 {Path(clip.path).name} 末段 {tail}" if clip else "已导出"
        elif hit.kept:
            state = "保留"
        else:
            state = f"丢弃({hit.drop_reason})"
        start = hit.cut_start
        end = hit.cut_end(res.duration)
        actual = shift_time(res.start_time, hit.start)
        stamp = f"{actual}  " if actual else ""
        print(f"    {fmt_time(hit.start)}  {hit.team or '-':<4}  "
              f"{fmt_time(start)}~{fmt_time(end)}  {end - start:5.2f}s  {stamp}{state}")


CSV_HEADER = ["task", "video", "team", "phrase", "hit_start", "hit_end",
              "cut_start", "cut_end", "duration", "kept", "drop_reason", "clip",
              "recorded_at"]


def csv_rows(items: list[TaskResult]) -> list[list]:
    """命中清单的表格行，GUI 与 CLI 共用。"""
    rows: list[list] = [list(CSV_HEADER)]
    for item in items:
        for res in item.results:
            for hit in res.hits:
                clip = next((c for c in res.clips if c.hit is hit), None)
                start = hit.cut_start
                end = hit.cut_end(res.duration)
                rows.append([item.task.label(), Path(res.video).name,
                             hit.team, hit.phrase,
                             f"{hit.start:.2f}", f"{hit.end:.2f}",
                             f"{start:.2f}", f"{end:.2f}", f"{end - start:.2f}",
                             int(hit.kept), hit.drop_reason,
                             clip.path if clip else "",
                             shift_time(res.start_time, hit.start)])
    return rows


def export_csv(items: list[TaskResult], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(csv_rows(items))
    print(f"清单已写入 {path}")


def fmt_time(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes:02d}:{seconds - minutes * 60:05.2f}"


if __name__ == "__main__":
    raise SystemExit(main())
