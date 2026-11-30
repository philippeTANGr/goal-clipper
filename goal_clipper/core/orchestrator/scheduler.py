"""多任务调度：按顺序依次执行，每个任务有自己的目录与关键词规则。

识别子进程独占 GPU，所以刻意串行：前一个任务结束后再启动下一个，
避免模型反复抢占显存。进度按任务数平摊，事件里带任务名便于分组展示。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from ...config import Settings, Task
from ...errors import OperationCanceled
from ...log import get
from ...store.db import Database
from ...store.models import VideoResult
from ..asr.engine import AsrEngine
from .cache import default_cache_dir, ensure_cache_dir
from .control import Control
from .pipeline import run

EventFn = Callable[[str, dict[str, Any]], None]


@dataclass
class TaskResult:
    task: Task
    results: list[VideoResult] = field(default_factory=list)
    error: str = ""

    @property
    def clips(self) -> int:
        return sum(len(video.clips) for video in self.results)


def run_tasks(tasks: list[Task], settings: Settings, db: Database | None = None,
              transcriber: AsrEngine | None = None, on_event: EventFn | None = None,
              control: Control | None = None) -> list[TaskResult]:
    settings.resolve_tools()
    if not settings.per_task_cache:
        settings.work_dir.mkdir(parents=True, exist_ok=True)
        db = db or Database(settings.db_path or settings.work_dir / "goal_clipper.sqlite3")

    total = len(tasks)
    out: list[TaskResult] = []
    for index, task in enumerate(tasks, 1):
        if control is not None and control.canceled:
            break
        label = task.label()
        _emit(on_event, "task", {"index": index, "total": total, "name": label,
                                 "source": str(task.source), "output": str(task.output)})
        get().info("任务 %d/%d：%s → %s", index, total, task.source, task.output)

        if not Path(task.source).is_dir():
            item = TaskResult(task=task, error=f"源目录不存在：{task.source}")
            out.append(item)
            _emit(on_event, "task_done", {"index": index, "total": total, "name": label,
                                          "clips": 0, "error": item.error})
            continue

        work = (default_cache_dir(task.source) if settings.per_task_cache
                else settings.work_dir)
        ensure_cache_dir(work)
        get().info("缓存目录 %s", work)
        sub = replace(settings, input_dir=Path(task.source),
                      output_dir=Path(task.output), rules=task.rules,
                      work_dir=work)
        try:
            videos = run(sub, db=db, transcriber=transcriber,
                         on_event=_scaled_events(on_event, index - 1, total, label),
                         control=control)
            item = TaskResult(task=task, results=videos)
        except OperationCanceled:
            item = TaskResult(task=task, error="已取消")
        except Exception as exc:  # 单个任务失败不影响后续任务
            get().error("任务失败 %s: %s", label, exc)
            item = TaskResult(task=task, error=str(exc))

        out.append(item)
        _emit(on_event, "task_done", {"index": index, "total": total, "name": label,
                                      "clips": item.clips, "error": item.error})
        if item.error == "已取消":
            break

    if control is None or not control.canceled:
        _emit(on_event, "progress", {"value": 1.0, "text": "全部任务完成"})
    return out


def _scaled_events(on_event: EventFn | None, offset: int, total: int,
                   label: str) -> EventFn | None:
    """把单个任务的 0~1 进度映射到整批进度，并给事件补上任务名。"""
    if on_event is None:
        return None

    def report(kind: str, payload: dict[str, Any]) -> None:
        data = dict(payload)
        data.setdefault("task", label)
        if kind == "progress" and total:
            local = float(data.get("value", 0.0))
            data["value"] = round(min(1.0, (offset + local) / total), 4)
        on_event(kind, data)

    return report


def _emit(on_event: EventFn | None, kind: str, payload: dict[str, Any]) -> None:
    if on_event:
        on_event(kind, payload)
