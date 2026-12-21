"""纯 Tk 自绘的文件选择器。

打包成 exe 后调用 Tk 的系统文件对话框（filedialog / messagebox）会在本机
触发 Windows 访问越界（tk86t.dll 崩溃，进程直接消失），因此这里完全不调用
系统对话框，用 Listbox 自己浏览目录，任何环境下都能稳定工作。
"""

from __future__ import annotations

import ctypes
import json
import os
import string
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from goal_clipper import log as applog

VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".ts", ".mpg",
                  ".mpeg", ".wmv"}
_DIR_MARK = "[目录] "
_STATE_PATH = (Path(os.environ.get("APPDATA", str(Path.home())))
               / "goal-clipper" / "picker_state.json")


def _load_last_dir() -> Path | None:
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        path = Path(str(data.get("last_dir", "")))
        return path if path.is_dir() else None
    except (OSError, ValueError):
        return None


def _save_last_dir(path: Path) -> None:
    try:
        _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _STATE_PATH.write_text(json.dumps({"last_dir": str(path)}),
                               encoding="utf-8")
    except OSError:
        pass


def _is_hidden(path: Path) -> bool:
    if path.name.startswith("."):
        return True
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1:
            return False
        return bool(attrs & 0x2)
    except (AttributeError, OSError):
        return False


class _Picker(tk.Toplevel):
    """目录 / 多选文件 / 单选文件 / 另存为，四种模式共用一个浏览窗口。"""

    def __init__(self, parent: tk.Misc, title: str, mode: str,
                 initial: str = "", default_name: str = "",
                 suffixes: set[str] | None = None) -> None:
        super().__init__(parent)
        self.title(title)
        self.mode = mode
        self.suffixes = set(suffixes) if suffixes else set()
        self.result: str | list[str] | None = None
        self._items: list[Path] = []
        self._cwd = _start_dir(initial, default_name)
        applog.get().info("打开选择器：%s -> %s", title, self._cwd)
        self.geometry("680x480")
        self.transient(parent)
        self._build(default_name)
        self._load(self._cwd)
        self.bind("<Escape>", lambda _e: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._center_on_parent(parent)
        self.deiconify()
        self.lift()
        self.wait_visibility()
        self.grab_set()
        self.focus_force()

    def _center_on_parent(self, parent: tk.Misc) -> None:
        """显式居中到主窗口，避免出现在屏幕左上角或被主窗口挡住。"""
        self.update_idletasks()
        try:
            host = parent.winfo_toplevel()
            host_x, host_y = host.winfo_rootx(), host.winfo_rooty()
            host_w, host_h = host.winfo_width(), host.winfo_height()
        except tk.TclError:
            return
        width = max(480, self.winfo_width())
        height = max(360, self.winfo_height())
        x = max(0, host_x + (host_w - width) // 2)
        y = max(0, host_y + (host_h - height) // 3)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _close(self) -> None:
        _save_last_dir(self._cwd)
        self.destroy()

    # ---------------- 界面 ----------------

    def _build(self, default_name: str) -> None:
        bar = ttk.Frame(self, padding=(10, 10, 10, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="上一级", command=self._up).pack(side="left")
        self.drive_var = tk.StringVar()
        drives = [f"{letter}:\\" for letter in string.ascii_uppercase
                  if Path(f"{letter}:\\").exists()]
        drive = ttk.Combobox(bar, textvariable=self.drive_var, values=drives,
                             width=7, state="readonly")
        drive.pack(side="left", padx=(8, 4))
        drive.bind("<<ComboboxSelected>>",
                   lambda _e: self._load(Path(self.drive_var.get())))
        self.path_var = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.path_var)
        entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
        entry.bind("<Return>", lambda _e: self._goto())
        ttk.Button(bar, text="转到", command=self._goto).pack(side="left")
        self.show_hidden = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="显示隐藏项", variable=self.show_hidden,
                        command=lambda: self._load(self._cwd)).pack(
            side="left", padx=(8, 0))

        body = ttk.Frame(self, padding=(10, 8))
        body.pack(fill="both", expand=True)
        self.listing = tk.Listbox(body, selectmode="extended", activestyle="none")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.listing.yview)
        self.listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.listing.pack(side="left", fill="both", expand=True)
        self.listing.bind("<Double-1>", self._double_click)

        if self.mode == "save":
            row = ttk.Frame(self, padding=(10, 0))
            row.pack(fill="x")
            ttk.Label(row, text="文件名").pack(side="left")
            self.name_var = tk.StringVar(value=default_name)
            ttk.Entry(row, textvariable=self.name_var).pack(
                side="left", fill="x", expand=True, padx=6)

        footer = ttk.Frame(self, padding=(10, 8, 10, 10))
        footer.pack(fill="x")
        self.status = tk.StringVar(value="")
        ttk.Label(footer, textvariable=self.status,
                  foreground="#6B7280").pack(side="left")
        ttk.Button(footer, text="取消", command=self._close).pack(side="right")
        ttk.Button(footer, text="确定", command=self._confirm).pack(
            side="right", padx=6)

    # ---------------- 目录浏览 ----------------

    def _load(self, path: Path) -> None:
        try:
            target = path.expanduser().resolve()
            entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
        except (OSError, ValueError):
            self.status.set(f"无法打开：{path}")
            return
        self._cwd = target
        self.path_var.set(str(target))
        self.drive_var.set(target.drive + "\\")
        self.listing.delete(0, "end")
        self._items = []
        show_hidden = self.show_hidden.get()
        entries = [item for item in entries
                   if show_hidden or not _is_hidden(item)]
        dirs = [item for item in entries if item.is_dir()]
        files = [item for item in entries
                 if item.is_file()
                 and (not self.suffixes or item.suffix.lower() in self.suffixes)]
        for folder in dirs:
            self.listing.insert("end", _DIR_MARK + folder.name)
            self._items.append(folder)
        for file in files:
            self.listing.insert("end", file.name)
            self._items.append(file)
        self.status.set(f"{len(dirs)} 个文件夹，{len(files)} 个可选文件")

    def _up(self) -> None:
        parent = self._cwd.parent
        if parent != self._cwd:
            self._load(parent)

    def _goto(self) -> None:
        text = self.path_var.get().strip()
        if text:
            self._load(Path(text))

    def _double_click(self, _event: tk.Event) -> None:
        selection = self.listing.curselection()
        if not selection:
            return
        target = self._items[selection[0]]
        if target.is_dir():
            self._load(target)
        elif self.mode == "save":
            self.name_var.set(target.name)
            self._confirm()
        else:
            self._confirm()

    # ---------------- 结果 ----------------

    def _selected_files(self) -> list[Path]:
        return [self._items[index] for index in self.listing.curselection()
                if self._items[index].is_file()]

    def _confirm(self) -> None:
        if self.mode == "dir":
            self.result = str(self._cwd)
        elif self.mode == "save":
            name = self.name_var.get().strip()
            if not name:
                self.status.set("请填写文件名")
                return
            target = self._cwd / name
            if not target.suffix and self.suffixes:
                target = target.with_suffix(sorted(self.suffixes)[0])
            self.result = str(target)
        else:
            files = self._selected_files()
            if not files:
                self.status.set("请先选择文件（按住 Ctrl 可多选）")
                return
            if self.mode == "files":
                self.result = [str(item) for item in files]
            else:
                self.result = str(files[0])
        self._close()


def _start_dir(initial: str, default_name: str) -> Path:
    """初始目录：显式路径 > 上次使用的目录 > 用户主目录。"""
    if initial:
        path = Path(initial)
        if not default_name:
            path = path.parent if path.suffix else path
        if path.is_dir():
            return path
        if path.parent.is_dir():
            return path.parent
    return _load_last_dir() or Path.home()


def _run(dialog: _Picker):
    dialog.wait_window()
    return dialog.result


# ---------------- 对外接口 ----------------

def ask_directory(parent: tk.Misc, title: str = "选择文件夹",
                  initial: str = "") -> str | None:
    return _run(_Picker(parent, title, "dir", initial))


def ask_files(parent: tk.Misc, title: str = "选择文件", initial: str = "",
              suffixes: set[str] | None = None) -> list[str]:
    result = _run(_Picker(parent, title, "files", initial,
                          suffixes=suffixes or VIDEO_SUFFIXES))
    return list(result or [])


def ask_open_file(parent: tk.Misc, title: str = "选择文件", initial: str = "",
                  suffixes: set[str] | None = None) -> str | None:
    return _run(_Picker(parent, title, "open", initial,
                        suffixes=suffixes or VIDEO_SUFFIXES))


def ask_save_file(parent: tk.Misc, title: str = "保存为", initial: str = "",
                  default_name: str = "",
                  suffixes: set[str] | None = None) -> str | None:
    if initial and not default_name:
        default_name = Path(initial).name
    return _run(_Picker(parent, title, "save", initial, default_name, suffixes))


def ask_confirm(parent: tk.Misc, title: str, message: str,
                yes: str = "是", no: str = "否") -> bool:
    """替代 messagebox，避免调用系统对话框。"""
    box = tk.Toplevel(parent)
    box.title(title)
    box.transient(parent)
    box.resizable(False, False)
    answer = {"value": False}
    ttk.Label(box, text=message, padding=(20, 18)).pack()
    row = ttk.Frame(box, padding=(12, 0, 12, 12))
    row.pack()
    def close(value: bool) -> None:
        answer["value"] = value
        box.destroy()
    ttk.Button(row, text=yes, command=lambda: close(True)).pack(side="left")
    ttk.Button(row, text=no, command=lambda: close(False)).pack(side="left", padx=8)
    box.bind("<Escape>", lambda _e: close(False))
    box.grab_set()
    box.wait_window()
    return answer["value"]


__all__ = ["ask_confirm", "ask_directory", "ask_files", "ask_open_file",
           "ask_save_file", "VIDEO_SUFFIXES"]
