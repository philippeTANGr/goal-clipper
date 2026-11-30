"""任务配置读写：与 CLI 共用格式，往返不丢参数。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from goal_clipper.config import Rule, RuleSet, Task
from goal_clipper.plan import load_tasks_file, parse_tasks, save_tasks_file


def _tasks() -> list[Task]:
    return [
        Task(source=Path(r"D:\footage\1106\input"),
             output=Path(r"D:\footage\1106\output"),
             rules=RuleSet(rules=[Rule("蓝队进球了", 12.0, 0.3, 5.0),
                                  Rule("红队进球了", 8.0, 0.2, 6.0)]),
             name="1106"),
        Task(source=Path(r"C:\videos 360\input"),
             output=Path(r"C:\videos 360\output"),
             rules=RuleSet(rules=[Rule("进球了", 10.0, 0.3, 10.0)])),
    ]


def test_round_trip_keeps_per_rule_params(tmp_path):
    path = tmp_path / "tasks.json"
    save_tasks_file(path, _tasks())

    loaded = load_tasks_file(path)
    assert [task.label() for task in loaded] == ["1106", "input"]
    assert [(r.phrase, r.pre, r.post, r.dedup) for r in loaded[0].rules.rules] == [
        ("蓝队进球了", 12.0, 0.3, 5.0),
        ("红队进球了", 8.0, 0.2, 6.0),
    ]
    assert str(loaded[1].output) == r"C:\videos 360\output"

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["tasks"][0]["rules"][1]["dedup"] == 6.0


@pytest.mark.parametrize("payload", [
    {"tasks": []},
    {"tasks": [{"source": "x"}]},
    {"tasks": [{"source": "x", "output": "y", "rules": []}]},
])
def test_parse_rejects_incomplete(payload):
    with pytest.raises(ValueError):
        parse_tasks(payload)
