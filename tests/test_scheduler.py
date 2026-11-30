"""多任务调度：依次执行、各自输出目录、逐任务进度与容错。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from goal_clipper.config import Rule, RuleSet, Settings, Task
from goal_clipper.core.orchestrator.scheduler import run_tasks
from goal_clipper.store.db import Database


def _tool(name: str) -> str | None:
    ff_dir = os.environ.get("FFMPEG_DIR", "")
    if ff_dir and (Path(ff_dir) / (name + ".exe")).exists():
        return str(Path(ff_dir) / (name + ".exe"))
    return shutil.which(name)


FFMPEG = _tool("ffmpeg")
FFPROBE = _tool("ffprobe")

pytestmark = pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="需要 ffmpeg/ffprobe")

SEGMENTS = [{
    "s": 6.0, "e": 6.8, "text": "蓝队进球了",
    "words": [{"w": "蓝队", "s": 6.0, "e": 6.4},
              {"w": "进球了", "s": 6.4, "e": 6.8}],
}]


class StubTranscriber:
    def transcribe(self, wav_path, on_progress=None, should_cancel=None):  # noqa: ARG002
        if on_progress:
            on_progress(1.0)
        return SEGMENTS


def _make_video(path: Path) -> None:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error",
         "-f", "lavfi", "-i", "color=c=black:s=320x180:r=10",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
         "-t", "12", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(path)],
        check=True, capture_output=True,
    )


def _task(tmp_path: Path, name: str, pre: float) -> Task:
    src = tmp_path / name / "input"
    src.mkdir(parents=True)
    _make_video(src / f"match-{name}-blue.mp4")
    return Task(
        source=src,
        output=tmp_path / name / "output",
        rules=RuleSet(rules=[Rule("蓝队进球了", pre=pre, post=0.3, dedup=5.0)]),
        name=name,
    )


def _settings(tmp_path: Path, task: Task) -> Settings:
    return Settings(
        input_dir=task.source, output_dir=task.output, work_dir=tmp_path / "work",
        rules=task.rules, ffmpeg=FFMPEG, ffprobe=FFPROBE, preset="ultrafast",
    )


def test_tasks_run_in_order_with_own_output(tmp_path):
    first = _task(tmp_path, "a", pre=2.0)
    second = _task(tmp_path, "b", pre=4.0)
    events: list[tuple[str, dict]] = []

    results = run_tasks(
        [first, second], _settings(tmp_path, first),
        db=Database(tmp_path / "db.sqlite3"), transcriber=StubTranscriber(),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )

    assert [item.task.name for item in results] == ["a", "b"]
    assert all(item.error == "" for item in results)
    assert [item.clips for item in results] == [1, 1]
    assert list((tmp_path / "a" / "output").glob("*.mp4"))
    assert list((tmp_path / "b" / "output").glob("*.mp4"))
    assert (tmp_path / "a" / "input" / ".goal_clipper").is_dir()
    assert (tmp_path / "b" / "input" / ".goal_clipper").is_dir()

    order = [payload["name"] for kind, payload in events if kind == "task"]
    assert order == ["a", "b"]

    progress = [payload["value"] for kind, payload in events if kind == "progress"]
    assert progress == sorted(progress)
    assert progress[-1] == 1.0

    durs = [item.results[0].clips[0].duration for item in results]
    assert durs[0] < durs[1]


def test_missing_source_does_not_block_next(tmp_path):
    broken = Task(source=tmp_path / "nope", output=tmp_path / "nope_out",
                  rules=RuleSet(rules=[Rule("蓝队进球了")]), name="broken")
    good = _task(tmp_path, "ok", pre=2.0)

    results = run_tasks([broken, good], _settings(tmp_path, good),
                        db=Database(tmp_path / "db.sqlite3"),
                        transcriber=StubTranscriber())

    assert results[0].error.startswith("源目录不存在")
    assert results[1].error == ""
    assert results[1].clips == 1
