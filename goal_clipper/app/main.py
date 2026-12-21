"""桌面客户端（Tkinter）。

界面负责收集多任务配置（源目录 / 输出目录 / 逐关键词规则），处理全部交给
同一条调度器，保证 GUI 与 CLI 行为一致；任务依次执行，取消通过 Control 传递。
"""

from __future__ import annotations

import atexit
import csv
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import ttk

from goal_clipper import log as applog
from goal_clipper.app.pickers import (ask_confirm, ask_directory, ask_files,
                                      ask_open_file, ask_save_file)
from goal_clipper.cli import csv_rows, fmt_time
from goal_clipper.config import Rule, RuleSet, Settings, Task
from goal_clipper.core.media.concat import concat_videos
from goal_clipper.core.orchestrator.cache import default_cache_dir
from goal_clipper.core.orchestrator.control import Control
from goal_clipper.core.orchestrator.pipeline import iter_videos
from goal_clipper.core.orchestrator.scheduler import TaskResult, run_tasks
from goal_clipper.core.timecode import shift_time
from goal_clipper.errors import OperationCanceled
from goal_clipper.plan import (load_tasks_file, parse_tasks, save_tasks_file,
                               tasks_to_dict)
from goal_clipper.store.db import Database

# 新增任务 / 新增关键词时的默认截取参数
DEFAULT_PRE = 10.0
DEFAULT_POST = 0.5
DEFAULT_DEDUP = 5.0


class QueueHandler(logging.Handler):
    def __init__(self, sink: queue.Queue):
        super().__init__()
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        self.sink.put(("log", self.format(record)))


def _icon_path() -> Path:
    """窗口图标：打包后在 _MEIPASS/assets，源码运行时在项目根目录 assets。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets" / "app.ico"
    return Path(__file__).resolve().parents[2] / "assets" / "app.ico"


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("进球视频剪辑")
        self.geometry("1000x780")
        self.minsize(880, 640)
        icon = _icon_path()
        if icon.exists():
            try:
                self.iconbitmap(str(icon))
            except tk.TclError:
                pass

        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.control: Control | None = None
        self.run_index: int | None = None
        self.ui_tasks: list[dict] = []
        self.clip_paths: dict[str, str] = {}
        self.player: subprocess.Popen | None = None
        self.last_ffmpeg = ""
        self.last_results: list[TaskResult] = []
        self.state_path = (Path(os.environ.get("APPDATA", str(Path.home())))
                           / "goal-clipper" / "ui_state.json")

        self.progress_var = tk.DoubleVar(value=0.0)
        self.status_var = tk.StringVar(value="就绪")

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if not self._restore_state():
            first = self._add_task(with_default_rule=False)
            self._add_rule_row(first, "进球了", DEFAULT_PRE, DEFAULT_POST, DEFAULT_DEDUP)

    # ---------------- 界面骨架 ----------------

    def _build(self) -> None:
        footer = ttk.Frame(self, padding=(12, 8, 12, 10))
        footer.pack(fill="x", side="bottom")
        ttk.Button(footer, text="+ 新建任务", command=self._add_task).pack(side="left")
        self.start_btn = ttk.Button(footer, text="开始处理", command=self._start)
        self.start_btn.pack(side="left", padx=(6, 0))
        self.cancel_btn = ttk.Button(footer, text="取消", command=self._cancel)
        self.cancel_btn.pack(side="left", padx=(6, 0))
        self.cancel_btn.state(["disabled"])
        ttk.Progressbar(footer, maximum=100, variable=self.progress_var).pack(
            side="left", fill="x", expand=True, padx=12)
        ttk.Label(footer, textvariable=self.status_var, width=16).pack(side="left")
        ttk.Button(footer, text="保存配置", command=self._save_config).pack(side="right")
        ttk.Button(footer, text="载入配置", command=self._load_config).pack(
            side="right", padx=6)
        ttk.Button(footer, text="导出清单", command=self._export_csv).pack(
            side="right", padx=(0, 10))

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        clip_tab = ttk.Frame(self.notebook)
        self.notebook.add(clip_tab, text="  视频剪辑  ")

        panes = ttk.Panedwindow(clip_tab, orient="vertical")
        panes.pack(fill="both", expand=True)

        task_pane = ttk.Frame(panes)
        self.canvas = tk.Canvas(task_pane, highlightthickness=0, borderwidth=0, height=360)
        task_scroll = ttk.Scrollbar(task_pane, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=task_scroll.set)
        task_scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.task_host = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.task_host, anchor="nw")
        self.task_host.bind("<Configure>", lambda _e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self._window, width=e.width))
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))
        panes.add(task_pane, weight=4)

        tree_pane = ttk.Frame(panes)
        columns = ("task", "video", "recorded", "time", "team", "range", "dur", "state")
        self.tree = ttk.Treeview(tree_pane, columns=columns, show="headings")
        for key, title, width in (("task", "任务", 100), ("video", "视频", 130),
                                  ("recorded", "实际时间", 150),
                                  ("time", "喊话时间", 90), ("team", "队伍", 50),
                                  ("range", "裁剪区间", 150), ("dur", "时长", 55),
                                  ("state", "状态", 210)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="w")
        tree_scroll = ttk.Scrollbar(tree_pane, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", self._preview)
        panes.add(tree_pane, weight=4)

        self.logw = tk.Text(panes, height=6, state="disabled", wrap="none")
        panes.add(self.logw, weight=2)

        self.concat = ConcatPanel(self.notebook, self)
        self.notebook.add(self.concat, text="  视频拼接  ")

    # ---------------- 任务卡片 ----------------

    def _add_task(self, with_default_rule: bool = True) -> dict:
        task = {
            "source": tk.StringVar(),
            "output": tk.StringVar(),
            "rules": [],
            "status": tk.StringVar(value="待配置"),
        }
        card = ttk.LabelFrame(self.task_host, text="", padding=(10, 6, 10, 8))
        card.pack(fill="x", pady=(0, 8))
        card.columnconfigure(1, weight=1)

        for row, (label, var) in enumerate((("源目录", task["source"]),
                                            ("输出目录", task["output"]))):
            ttk.Label(card, text=label).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Entry(card, textvariable=var).grid(row=row, column=1, sticky="we",
                                                   pady=2, padx=(6, 0))
            ttk.Button(card, text="浏览", width=5,
                       command=lambda v=var: self._pick(v)).grid(
                row=row, column=2, padx=(6, 0))

        rules_frame = ttk.Frame(card)
        rules_frame.grid(row=2, column=0, columnspan=3, sticky="we", pady=(8, 0))
        rules_frame.columnconfigure(0, weight=1)
        for col in (1, 2, 3):
            rules_frame.columnconfigure(col, minsize=74)
        rules_frame.columnconfigure(4, minsize=32)
        ttk.Label(rules_frame, text="关键词",
                  foreground="#6B7280").grid(row=0, column=0, sticky="w")
        for col, text in ((1, "前置(秒)"), (2, "收尾(秒)"), (3, "去重(秒)")):
            ttk.Label(rules_frame, text=text, foreground="#6B7280").grid(
                row=0, column=col, sticky="e", padx=(6, 0))
        task["rules_frame"] = rules_frame

        footer = ttk.Frame(card)
        footer.grid(row=3, column=0, columnspan=3, sticky="we", pady=(6, 0))
        ttk.Button(footer, text="+ 添加关键词",
                   command=lambda t=task: self._add_rule_row(
                       t, "", DEFAULT_PRE, DEFAULT_POST, DEFAULT_DEDUP, True)
                   ).pack(side="left")
        ttk.Button(footer, text="删除任务",
                   command=lambda t=task: self._remove_task(t)).pack(side="right")
        ttk.Label(footer, textvariable=task["status"],
                  foreground="#6B7280").pack(side="right", padx=(0, 10))

        task["card"] = card
        self.ui_tasks.append(task)
        self._renumber()
        if with_default_rule:
            self._add_rule_row(task, "", DEFAULT_PRE, DEFAULT_POST, DEFAULT_DEDUP, True)
        return task

    def _add_rule_row(self, task: dict, phrase: str, pre: float, post: float,
                      dedup: float, focus: bool = False) -> None:
        row = {
            "phrase": tk.StringVar(value=phrase),
            "pre": tk.DoubleVar(value=pre),
            "post": tk.DoubleVar(value=post),
            "dedup": tk.DoubleVar(value=dedup),
            "widgets": [],
        }
        frame = task["rules_frame"]
        widgets = [ttk.Entry(frame, textvariable=row["phrase"])]
        for var in (row["pre"], row["post"], row["dedup"]):
            widgets.append(ttk.Spinbox(frame, from_=0, to=3600, increment=0.5,
                                       width=4, textvariable=var))
        widgets.append(ttk.Button(frame, text="×", width=3,
                                  command=lambda: self._remove_rule(task, row)))
        row["widgets"] = widgets
        task["rules"].append(row)
        self._regrid_rules(task)
        if focus:
            widgets[0].focus_set()

    def _regrid_rules(self, task: dict) -> None:
        """所有行放在同一网格里，列宽固定，表头与数字框严格对齐。"""
        for index, row in enumerate(task["rules"], 1):
            widgets = row["widgets"]
            widgets[0].grid(row=index, column=0, sticky="ew", pady=2)
            for col, widget in enumerate(widgets[1:4], 1):
                widget.grid(row=index, column=col, sticky="ew", padx=(6, 0), pady=2)
            widgets[4].grid(row=index, column=4, sticky="e", padx=(6, 0), pady=2)

    def _remove_rule(self, task: dict, row: dict) -> None:
        for widget in row["widgets"]:
            widget.destroy()
        task["rules"].remove(row)
        self._regrid_rules(task)

    def _remove_task(self, task: dict) -> None:
        if len(self.ui_tasks) <= 1:
            self._append("至少保留一个任务")
            return
        task["card"].destroy()
        self.ui_tasks.remove(task)
        self._renumber()

    def _renumber(self) -> None:
        for index, task in enumerate(self.ui_tasks, 1):
            task["card"].configure(text=f"任务 {index}")

    # ---------------- 运行 ----------------

    def _collect(self) -> tuple[list[Task], list[str]]:
        tasks: list[Task] = []
        problems: list[str] = []
        for index, ui in enumerate(self.ui_tasks, 1):
            source = ui["source"].get().strip()
            output = ui["output"].get().strip()
            if not source:
                problems.append(f"任务 {index} 缺少源目录")
            if not output:
                problems.append(f"任务 {index} 缺少输出目录")
            rules: list[Rule] = []
            for row in ui["rules"]:
                phrase = row["phrase"].get().strip()
                if not phrase:
                    problems.append(f"任务 {index} 有关键词未填写")
                    continue
                rules.append(Rule(phrase=phrase, pre=row["pre"].get(),
                                  post=row["post"].get(), dedup=row["dedup"].get()))
            if not rules:
                problems.append(f"任务 {index} 没有关键词")
            tasks.append(Task(source=Path(source), output=Path(output),
                              rules=RuleSet(rules=rules or [Rule("进球了")]),
                              name=Path(source).name or f"任务{index}"))
        return tasks, problems

    def _start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        tasks, problems = self._collect()
        if problems:
            self._append("无法开始：" + problems[0])
            self.status_var.set("配置不完整")
            return

        settings = Settings(
            input_dir=tasks[0].source,
            output_dir=tasks[0].output,
            work_dir=default_cache_dir(tasks[0].source),
            per_task_cache=True,
            rules=tasks[0].rules,
        )
        try:
            settings.resolve_tools()
        except RuntimeError as exc:
            self._append(f"无法开始：{exc}")
            self.status_var.set("缺少 ffmpeg")
            return
        self.last_ffmpeg = settings.ffmpeg
        self._save_state()
        self.tree.delete(*self.tree.get_children())
        self.last_results = []
        self.progress_var.set(0)
        self.status_var.set("准备中")
        self.run_index = None
        for task in self.ui_tasks:
            task["status"].set("排队中")
        self.control = Control()
        self._set_running(True)
        self.worker = threading.Thread(target=self._work,
                                       args=(tasks, settings, self.control), daemon=True)
        self.worker.start()
        self.after(120, self._drain)

    def _work(self, tasks: list[Task], settings: Settings, control: Control) -> None:
        logger = applog.get()
        handler = QueueHandler(self.events)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        try:
            settings.resolve_tools()
            db = Database(settings.db_path or settings.work_dir / "goal_clipper.sqlite3")
            results = run_tasks(tasks, settings, db=db, control=control,
                                on_event=lambda kind, payload: self.events.put((kind, payload)))
            self.events.put(("done", results))
        except Exception as exc:  # 界面必须给出可读的失败原因
            self.events.put(("log", f"失败：{exc}"))
            self.events.put(("done", []))
        finally:
            logger.removeHandler(handler)

    def _drain(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._append(payload)
                elif kind == "task":
                    self.run_index = int(payload["index"]) - 1
                    self.status_var.set(f"任务 {payload['index']}/{payload['total']}"
                                        f" · {payload['name']}")
                    self._task_status(self.run_index, "识别中")
                elif kind == "progress":
                    value = float(payload.get("value", 0.0))
                    self.progress_var.set(value * 100)
                    text = payload.get("text", "")
                    if self.run_index is not None and value < 1:
                        self._task_status(self.run_index, f"{text} {round(value * 100)}%")
                elif kind == "cut":
                    self._append(f"  已生成 {payload['clip']}")
                elif kind == "task_done":
                    index = int(payload["index"]) - 1
                    error = payload.get("error", "")
                    if error == "已取消":
                        self._task_status(index, "已取消")
                    elif error:
                        self._task_status(index, f"失败：{error}")
                    else:
                        self._task_status(index, f"完成 · 导出 {payload['clips']} 段")
                elif kind == "canceled":
                    self.status_var.set("已取消")
                elif kind == "done":
                    self._render(payload)
        except queue.Empty:
            pass
        if self.worker and self.worker.is_alive():
            self.after(120, self._drain)

    def _task_status(self, index: int, text: str) -> None:
        if 0 <= index < len(self.ui_tasks):
            self.ui_tasks[index]["status"].set(text)

    def _cancel(self) -> None:
        if self.control is not None:
            self.control.cancel()
        self.cancel_btn.state(["disabled"])
        self.status_var.set("正在取消…")
        self._append("已请求取消，正在停止当前进程")

    def _set_running(self, running: bool) -> None:
        self.start_btn.state(["disabled"] if running else ["!disabled"])
        self.cancel_btn.state(["!disabled"] if running else ["disabled"])

    # ---------------- 结果 ----------------

    def _render(self, results: list[TaskResult]) -> None:
        self.clip_paths.clear()
        self.last_results = results
        for item in results:
            name = item.task.label()
            for res in item.results:
                for hit in sorted(res.hits, key=lambda h: h.start):
                    start = hit.cut_start
                    end = hit.cut_end(res.duration)
                    clip = next((c for c in res.clips if c.hit is hit), None)
                    if hit.kept:
                        state = "已导出" if clip is not None else "保留"
                    else:
                        state = f"丢弃({hit.drop_reason})"
                    iid = self.tree.insert("", "end", values=(
                        name, Path(res.video).name,
                        shift_time(res.start_time, hit.start) or "-",
                        fmt_time(hit.start),
                        hit.team or "-", f"{fmt_time(start)}~{fmt_time(end)}",
                        f"{end - start:.2f}s", state,
                    ))
                    if clip is not None:
                        self.clip_paths[iid] = clip.path
        self._set_running(False)
        if self.control is not None and self.control.canceled:
            self.status_var.set("已取消")
        else:
            clips = sum(item.clips for item in results)
            self.status_var.set(f"完成 · 导出 {clips} 段")
            self.progress_var.set(100)
        self._append("提示：双击结果行用 ffplay 预览（960×540 小窗，可拖动边框缩放）")

    # ---------------- 配置保存 / 载入 ----------------

    def _snapshot(self) -> list[Task]:
        tasks: list[Task] = []
        for index, ui in enumerate(self.ui_tasks, 1):
            rules = [
                Rule(phrase=row["phrase"].get().strip(),
                     pre=row["pre"].get(), post=row["post"].get(), dedup=row["dedup"].get())
                for row in ui["rules"] if row["phrase"].get().strip()
            ]
            source = ui["source"].get().strip()
            output = ui["output"].get().strip()
            tasks.append(Task(
                source=Path(source or "."),
                output=Path(output or "."),
                rules=RuleSet(rules=rules),
                name=Path(source).name if source else f"任务{index}",
            ))
        return tasks

    def _save_config(self) -> None:
        path = ask_save_file(self, "保存任务配置", default_name="tasks.json",
                             suffixes={".json"})
        if not path:
            return
        try:
            save_tasks_file(Path(path), self._snapshot())
        except OSError as exc:
            self._append(f"保存失败：{exc}")
            return
        self._append(f"配置已保存 {path}")

    def _load_config(self) -> None:
        path = ask_open_file(self, "载入任务配置", suffixes={".json"})
        if not path:
            return
        try:
            specs = load_tasks_file(Path(path), require_rules=False)
        except (OSError, ValueError) as exc:
            self._append(f"载入失败：{exc}")
            return
        for task in list(self.ui_tasks):
            task["card"].destroy()
        self.ui_tasks.clear()
        for spec in specs:
            self._apply_task(spec)
        self._renumber()
        self._append(f"已载入 {len(specs)} 个任务")

    def _apply_task(self, spec: Task) -> None:
        ui = self._add_task(with_default_rule=False)
        ui["source"].set("" if str(spec.source) == "." else str(spec.source))
        ui["output"].set("" if str(spec.output) == "." else str(spec.output))
        if not spec.rules.rules:
            self._add_rule_row(ui, "", DEFAULT_PRE, DEFAULT_POST, DEFAULT_DEDUP)
        for rule in spec.rules.rules:
            self._add_rule_row(ui, rule.phrase, rule.pre, rule.post, rule.dedup)

    # ---------------- 预览 ----------------

    def _preview(self, event: tk.Event | None = None) -> None:
        iid = self.tree.identify_row(event.y) if event is not None else ""
        if not iid:
            iid = self.tree.focus()
        path = self.clip_paths.get(iid, "")
        if not path:
            self._append("该行没有成片可预览（仅已导出的行能播放）")
            return
        self._play(path)

    def _play(self, path: str) -> None:
        player = self._ffplay_path()
        if not player:
            self._append("未找到 ffplay，请安装完整 ffmpeg 或用 FFMPEG_DIR 指定")
            return
        if self.player is not None and self.player.poll() is None:
            self.player.terminate()
        try:
            # 固定 960x540 的小窗，可拖动边框自由缩放；不用全屏
            self.player = subprocess.Popen(
                [player, "-autoexit", "-window_title", Path(path).name,
                 "-x", "960", "-y", "540", path],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            self._append(f"无法启动播放器：{exc}")

    def _ffplay_path(self) -> str:
        if self.last_ffmpeg:
            candidate = Path(self.last_ffmpeg).with_name("ffplay.exe")
            if candidate.exists():
                return str(candidate)
        return shutil.which("ffplay") or ""

    # ---------------- 状态保存 / 清单导出 ----------------

    def _restore_state(self) -> bool:
        if not self.state_path.exists():
            return False
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            specs = parse_tasks(data, require_rules=False)
        except (OSError, ValueError):
            return False
        for spec in specs:
            self._apply_task(spec)
        self._append(f"已恢复上次配置：{len(specs)} 个任务")
        return True

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = tasks_to_dict(self._snapshot())
            self.state_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _report_error(self, exc_type, exc, tb) -> None:
        """界面回调里的未捕获异常：写日志并提示，不让程序静默退出。"""
        applog.get().error("界面异常：\n%s",
                           "".join(traceback.format_exception(exc_type, exc, tb)))
        try:
            self._append(f"界面异常：{exc}（详情见 %APPDATA%\\goal-clipper\\app.log）")
        except tk.TclError:
            pass

    def _on_close(self) -> None:
        self._save_state()
        if self.player is not None and self.player.poll() is None:
            self.player.terminate()
        self.concat.shutdown()
        self.destroy()

    def _export_csv(self) -> None:
        if not self.last_results:
            self._append("还没有结果可导出，先跑一次")
            return
        path = ask_save_file(self, "导出命中清单", default_name="hits.csv",
                             suffixes={".csv"})
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                csv.writer(fh).writerows(csv_rows(self.last_results))
        except OSError as exc:
            self._append(f"导出失败：{exc}")
            return
        self._append(f"清单已导出 {path}")

    # ---------------- 辅助 ----------------

    def _pick(self, var: tk.StringVar) -> None:
        chosen = ask_directory(self, initial=var.get().strip())
        if chosen:
            var.set(chosen)

    def _append(self, text: str) -> None:
        self.logw.configure(state="normal")
        self.logw.insert("end", text + "\n")
        self.logw.see("end")
        self.logw.configure(state="disabled")

    def _on_wheel(self, event: tk.Event) -> None:
        if self.task_host.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")


MODE_MAP = {"自动（参数一致时无损）": "auto", "无损复制": "copy", "重编码": "encode"}


class ConcatPanel(ttk.Frame):
    """主界面内的视频拼接页：选文件、调顺序、指定输出，参数一致时无损复制。"""

    def __init__(self, master: tk.Misc, app: "App") -> None:
        super().__init__(master, padding=12)
        self.app = app
        self.paths: list[str] = []
        self.worker: threading.Thread | None = None
        self.control: Control | None = None
        self.events: queue.Queue = queue.Queue()
        self._build()

    def _build(self) -> None:
        body = self

        ttk.Label(body, text="按列表顺序拼接，可用「上移 / 下移」调整先后").pack(anchor="w")

        list_row = ttk.Frame(body)
        list_row.pack(fill="both", expand=True, pady=(6, 0))
        self.listbox = tk.Listbox(list_row, height=9, activestyle="none",
                                  selectmode="extended")
        scroll = ttk.Scrollbar(list_row, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True)

        tools = ttk.Frame(body)
        tools.pack(fill="x", pady=(6, 0))
        ttk.Button(tools, text="添加视频", command=self._add_files).pack(side="left")
        ttk.Button(tools, text="添加文件夹", command=self._add_folder).pack(
            side="left", padx=6)
        ttk.Button(tools, text="上移", command=lambda: self._move(-1)).pack(side="left")
        ttk.Button(tools, text="下移", command=lambda: self._move(1)).pack(
            side="left", padx=6)
        ttk.Button(tools, text="移除", command=self._remove).pack(side="left")
        ttk.Button(tools, text="清空", command=self._clear).pack(side="left", padx=6)

        out_row = ttk.Frame(body)
        out_row.pack(fill="x", pady=(10, 0))
        ttk.Label(out_row, text="输出文件").pack(side="left")
        self.output_var = tk.StringVar()
        ttk.Entry(out_row, textvariable=self.output_var).pack(
            side="left", fill="x", expand=True, padx=6)
        ttk.Button(out_row, text="另存为", command=self._pick_output).pack(side="left")

        mode_row = ttk.Frame(body)
        mode_row.pack(fill="x", pady=(8, 0))
        ttk.Label(mode_row, text="拼接方式").pack(side="left")
        self.mode_var = tk.StringVar(value="自动（参数一致时无损）")
        ttk.Combobox(mode_row, textvariable=self.mode_var, state="readonly", width=24,
                     values=tuple(MODE_MAP)).pack(side="left", padx=6)
        ttk.Label(mode_row, text="参数不一致时自动改为重编码，不会失败",
                  foreground="#6B7280").pack(side="left")

        self.progress_var = tk.DoubleVar(value=0.0)
        ttk.Progressbar(body, maximum=100, variable=self.progress_var).pack(
            fill="x", pady=(10, 4))
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(body, textvariable=self.status_var).pack(anchor="w")

        self.logw = tk.Text(body, height=7, state="disabled", wrap="none")
        self.logw.pack(fill="both", expand=True, pady=(6, 0))

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        self.start_btn = ttk.Button(footer, text="开始拼接", command=self._start)
        self.start_btn.pack(side="left")
        self.cancel_btn = ttk.Button(footer, text="取消", command=self._cancel)
        self.cancel_btn.pack(side="left", padx=6)
        self.cancel_btn.state(["disabled"])
        ttk.Label(footer, text="拼接页与剪辑任务互不影响，可随时切回「视频剪辑」",
                  foreground="#6B7280").pack(side="right")

    # ---------------- 文件列表 ----------------

    def _add_files(self) -> None:
        initial = str(Path(self.paths[-1]).parent) if self.paths else ""
        chosen = ask_files(self, "选择要拼接的视频", initial=initial)
        if chosen:
            self._add_paths(chosen)

    def _add_folder(self) -> None:
        folder = ask_directory(self, "选择视频所在文件夹（含子文件夹）")
        if not folder:
            return
        try:
            found = iter_videos(Path(folder))
        except OSError as exc:
            self._append(f"读取文件夹失败：{exc}")
            return
        if not found:
            self._append("该文件夹里没有可识别的视频")
            return
        self._add_paths([str(p) for p in found])

    def _add_paths(self, items: list[str]) -> None:
        added = 0
        for item in items:
            if item not in self.paths:
                self.paths.append(item)
                added += 1
        self._refresh()
        if added and not self.output_var.get().strip():
            first = Path(self.paths[0])
            self.output_var.set(str(first.with_name(f"{first.stem}_拼接.mp4")))
        if added:
            self._append(f"已添加 {added} 个视频，共 {len(self.paths)} 个")

    def _refresh(self) -> None:
        self.listbox.delete(0, "end")
        for index, path in enumerate(self.paths, 1):
            self.listbox.insert("end", f"{index}. {Path(path).name}    {Path(path).parent}")

    def _move(self, delta: int) -> None:
        selection = list(self.listbox.curselection())
        if len(selection) != 1:
            self._append("请选中一个视频再调整顺序")
            return
        index = selection[0]
        target = index + delta
        if not 0 <= target < len(self.paths):
            return
        self.paths[index], self.paths[target] = self.paths[target], self.paths[index]
        self._refresh()
        self.listbox.selection_set(target)
        self.listbox.see(target)

    def _remove(self) -> None:
        selection = sorted(self.listbox.curselection(), reverse=True)
        for index in selection:
            del self.paths[index]
        self._refresh()
        if selection:
            self._append(f"已移除 {len(selection)} 个视频")

    def _clear(self) -> None:
        self.paths.clear()
        self._refresh()
        self.output_var.set("")

    def _pick_output(self) -> None:
        current = self.output_var.get().strip()
        chosen = ask_save_file(
            self, "拼接结果保存为", initial=current,
            default_name=Path(current).name if current else "拼接.mp4",
            suffixes={".mp4"})
        if chosen:
            self.output_var.set(chosen)

    # ---------------- 执行 ----------------

    def _start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if self.app.worker and self.app.worker.is_alive():
            self._set_status("剪辑任务正在执行，请先等待或取消")
            return
        if len(self.paths) < 2:
            self._set_status("至少需要 2 个视频")
            return
        output = self.output_var.get().strip()
        if not output:
            self._set_status("请先指定输出文件")
            return
        out_path = Path(output)
        if out_path.suffix.lower() not in {".mp4", ".mov", ".mkv"}:
            out_path = out_path.with_suffix(".mp4")
            self.output_var.set(str(out_path))
        if any(out_path == Path(p) for p in self.paths):
            self._set_status("输出文件不能与输入相同")
            return
        if out_path.exists() and not ask_confirm(
                self, "覆盖确认", f"{out_path.name} 已存在，是否覆盖？"):
            return
        try:
            settings = Settings(input_dir=Path("."), output_dir=Path("."),
                                work_dir=Path("."))
            settings.resolve_tools()
        except RuntimeError as exc:
            self._set_status("缺少 ffmpeg")
            self._append(str(exc))
            return
        self.app.last_ffmpeg = settings.ffmpeg
        self.control = Control()
        self._set_running(True)
        self.progress_var.set(0)
        self._pct = 0.0
        self._started_at = time.time()
        self._set_status("拼接中…")
        files = [Path(p) for p in self.paths]
        mode = MODE_MAP.get(self.mode_var.get(), "auto")
        self.worker = threading.Thread(
            target=self._work,
            args=(files, out_path, settings.ffmpeg, settings.ffprobe, mode, self.control),
            daemon=True)
        self.worker.start()
        self.after(120, self._drain)
        self.after(1000, self._tick)

    def _work(self, files: list[Path], output: Path, ffmpeg: str, ffprobe: str,
              mode: str, control: Control) -> None:
        logger = applog.get()
        handler = QueueHandler(self.events)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        try:
            concat_videos(files, output, ffmpeg, ffprobe, mode=mode, control=control,
                          on_progress=lambda value: self.events.put(("progress", value)))
            self.events.put(("done", str(output)))
        except OperationCanceled:
            self.events.put(("canceled", ""))
        except Exception as exc:  # 界面上给出可读原因
            self.events.put(("failed", str(exc)))
        finally:
            logger.removeHandler(handler)

    def _drain(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._append(payload)
                elif kind == "progress":
                    self._pct = float(payload) * 100
                    self.progress_var.set(self._pct)
                elif kind == "done":
                    self.progress_var.set(100)
                    self._set_status("完成")
                    applog.get().info("拼接完成：%s", payload)
                    self._append(f"拼接完成：{payload}")
                    self._set_running(False)
                elif kind == "canceled":
                    self._set_status("已取消")
                    applog.get().info("拼接已取消")
                    self._append("已取消，未保留未完成的文件")
                    self._set_running(False)
                elif kind == "failed":
                    self._set_status("失败")
                    applog.get().error("拼接失败：%s", payload)
                    self._append(f"拼接失败：{payload}")
                    self._set_running(False)
        except queue.Empty:
            pass
        if self.worker and self.worker.is_alive():
            self.after(120, self._drain)

    def _tick(self) -> None:
        """拼接期间每秒刷新一次已用时间，避免长时间复制时界面看起来像卡死。"""
        if not (self.worker and self.worker.is_alive()):
            return
        elapsed = int(time.time() - getattr(self, "_started_at", time.time()))
        self._set_status(f"拼接中… {int(getattr(self, '_pct', 0))}%  "
                         f"已用 {elapsed // 60} 分 {elapsed % 60} 秒")
        self.after(1000, self._tick)

    def _cancel(self) -> None:
        if self.control is not None:
            self.control.cancel()
        self.cancel_btn.state(["disabled"])
        self._set_status("正在取消…")

    def _set_running(self, running: bool) -> None:
        self.start_btn.state(["disabled"] if running else ["!disabled"])
        self.cancel_btn.state(["!disabled"] if running else ["disabled"])

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _append(self, text: str) -> None:
        self.logw.configure(state="normal")
        self.logw.insert("end", text + "\n")
        self.logw.see("end")
        self.logw.configure(state="disabled")

    def shutdown(self) -> None:
        """主窗口关闭时终止仍在运行的 ffmpeg。"""
        if self.control is not None and self.worker and self.worker.is_alive():
            self.control.cancel()


def _install_diagnostics(app: "App") -> None:
    """记录窗口被销毁的调用栈与进程退出，便于排查“点一下就退出”。"""
    logger = applog.get()
    original = app.destroy

    def traced_destroy() -> None:
        logger.error("窗口被销毁，调用栈：\n%s",
                     "".join(traceback.format_stack()[-8:]))
        original()

    app.destroy = traced_destroy
    atexit.register(lambda: logger.info("进程退出"))


def _heartbeat(logger: logging.Logger) -> None:
    """每 60 秒写一行；进程被强杀时日志会停在这里，便于判断退出时刻。"""
    while True:
        time.sleep(60)
        logger.info("运行中（心跳）")


def main() -> None:
    applog.setup()
    logger = applog.get()
    logger.info("启动：进球视频剪辑 pid=%s", os.getpid())
    threading.Thread(target=_heartbeat, args=(logger,), daemon=True).start()
    app = App()
    app.report_callback_exception = app._report_error
    _install_diagnostics(app)
    app.mainloop()
    applog.get().info("mainloop 已返回")


if __name__ == "__main__":
    main()
