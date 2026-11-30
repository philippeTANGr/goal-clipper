"""任务配置的读写：GUI 与 CLI 共用同一份 JSON 结构。

结构：
{"tasks": [{"name": ..., "source": ..., "output": ...,
            "rules": [{"phrase": ..., "pre": ..., "post": ..., "dedup": ...}]}]}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Rule, RuleSet, Task


def task_to_dict(task: Task) -> dict[str, Any]:
    return {
        "name": task.name or task.label(),
        "source": str(task.source),
        "output": str(task.output),
        "rules": [
            {"phrase": rule.phrase, "pre": rule.pre,
             "post": rule.post, "dedup": rule.dedup}
            for rule in task.rules.rules
        ],
    }


def tasks_to_dict(tasks: list[Task]) -> dict[str, Any]:
    return {"tasks": [task_to_dict(task) for task in tasks]}


def parse_rules(items: list[dict[str, Any]], *, required: bool = True) -> RuleSet:
    rules: list[Rule] = []
    for item in items:
        phrase = str(item.get("phrase", "")).strip()
        if not phrase:
            continue
        rules.append(Rule(
            phrase=phrase,
            pre=float(item.get("pre", 15.0)),
            post=float(item.get("post", 0.3)),
            dedup=float(item.get("dedup", 10.0)),
        ))
    if not rules and required:
        raise ValueError("任务的 rules 不能为空")
    return RuleSet(rules=rules)


def parse_tasks(data: Any, *, require_rules: bool = True) -> list[Task]:
    raw = data.get("tasks") if isinstance(data, dict) else data
    if not raw:
        raise ValueError("配置里没有 tasks")
    tasks: list[Task] = []
    for item in raw:
        if not item.get("source") or not item.get("output"):
            raise ValueError("每个任务都需要 source 与 output")
        tasks.append(Task(
            source=Path(item["source"]),
            output=Path(item["output"]),
            rules=parse_rules(item.get("rules") or [], required=require_rules),
            name=str(item.get("name", "")),
        ))
    return tasks


def load_tasks_file(path: Path, *, require_rules: bool = True) -> list[Task]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_tasks(data, require_rules=require_rules)


def save_tasks_file(path: Path, tasks: list[Task]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tasks_to_dict(tasks), ensure_ascii=False, indent=2),
                    encoding="utf-8")
