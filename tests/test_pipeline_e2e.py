"""端到端冒烟：合成一段带音频的短视频，注入转写结果，验证裁剪、核验、进度与取消。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from goal_clipper.config import Rule, RuleSet, Settings
from goal_clipper.core.orchestrator.control import Control
from goal_clipper.core.orchestrator.pipeline import run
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
    def __init__(self, segments):
        self.segments = segments

    def transcribe(self, wav_path, on_progress=None, should_cancel=None):  # noqa: ARG002
        if on_progress:
            on_progress(0.5)
            on_progress(1.0)
        return self.segments


def _make_video(path: Path) -> None:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error",
         "-f", "lavfi", "-i", "color=c=black:s=320x180:r=10",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
         "-t", "12", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(path)],
        check=True, capture_output=True,
    )


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        input_dir=tmp_path / "input",
        output_dir=tmp_path / "output",
        work_dir=tmp_path / "work",
        rules=RuleSet(rules=[Rule("蓝队进球了", pre=2.0, post=0.3, dedup=5.0)]),
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
        preset="ultrafast",
    )


def test_pipeline_exports_and_verifies(tmp_path):
    src = tmp_path / "input"
    src.mkdir()
    _make_video(src / "match-2-blue.mp4")

    events: list[tuple[str, dict]] = []
    results = run(_settings(tmp_path), db=Database(tmp_path / "db.sqlite3"),
                  transcriber=StubTranscriber(SEGMENTS),
                  on_event=lambda kind, payload: events.append((kind, payload)))

    assert len(results) == 1
    assert results[0].error == ""
    assert len(results[0].clips) == 1

    clip = results[0].clips[0]
    assert Path(clip.path).exists()
    assert 2.5 < clip.duration < 3.4
    assert clip.verified
    assert clip.hit.start == 6.0

    progress = [p["value"] for kind, p in events if kind == "progress"]
    assert progress == sorted(progress)
    assert progress[-1] == 1.0


def test_pipeline_stops_when_canceled(tmp_path):
    src = tmp_path / "input"
    src.mkdir()
    _make_video(src / "match-2-blue.mp4")

    control = Control()
    control.cancel()
    events: list[str] = []
    results = run(_settings(tmp_path), db=Database(tmp_path / "db.sqlite3"),
                  transcriber=StubTranscriber(SEGMENTS), control=control,
                  on_event=lambda kind, _payload: events.append(kind))

    assert results == []
    assert "canceled" in events
    assert not (tmp_path / "output").exists() or not list((tmp_path / "output").iterdir())
