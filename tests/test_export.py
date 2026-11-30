"""命中清单导出：任务列、逐关键词裁剪区间与成片路径。"""

from __future__ import annotations

from pathlib import Path

from goal_clipper.cli import CSV_HEADER, csv_rows
from goal_clipper.config import Rule, RuleSet, Task
from goal_clipper.core.orchestrator.pipeline import clip_name
from goal_clipper.core.orchestrator.scheduler import TaskResult
from goal_clipper.store.models import Clip, Hit, VideoResult


def test_csv_rows_use_per_rule_cut():
    hit = Hit(team="蓝队", phrase="蓝队进球了", start=100.0, end=101.0,
              pre=12.0, post=0.3, dedup=5.0)
    clip = Clip(hit=hit, path="out/clip.mp4", start=88.0, end=101.3,
                duration=13.3, size=1024, tail_db=-3.0, verified=True)
    video = VideoResult(video="v.mp4", duration=200.0, hits=[hit], clips=[clip])
    task = Task(source=Path("in"), output=Path("out"),
                rules=RuleSet(rules=[Rule("蓝队进球了", 12.0, 0.3, 5.0)]), name="t1")

    rows = csv_rows([TaskResult(task=task, results=[video])])

    assert rows[0] == CSV_HEADER
    assert len(rows) == 2
    row = rows[1]
    assert row[0] == "t1"
    assert row[1] == "v.mp4"
    assert (row[4], row[5]) == ("100.00", "101.00")
    assert row[6] == "88.00"
    assert row[7] == "101.30"
    assert row[8] == "13.30"
    assert row[9] == 1
    assert row[11] == "out/clip.mp4"


def test_csv_rows_clamps_to_video_end():
    hit = Hit(team="", phrase="进球了", start=11.0, end=11.6, pre=5.0, post=1.0)
    video = VideoResult(video="v.mp4", duration=12.0, hits=[hit])
    task = Task(source=Path("in"), output=Path("out"),
                rules=RuleSet(rules=[Rule("进球了")]), name="t")

    row = csv_rows([TaskResult(task=task, results=[video])])[1]
    assert row[6] == "6.00"
    assert row[7] == "12.00"
    assert row[10] == ""


def test_clip_name_uses_phrase_and_actual_time():
    hit = Hit(team="蓝队", phrase="蓝队进球了", start=417.28, end=418.5)
    assert clip_name(hit, "2026-11-27 20:10:46") == "蓝队进球了_2026-11-27_20-10-46.mp4"
    assert clip_name(hit, "") == "蓝队进球了_06m57s.mp4"
