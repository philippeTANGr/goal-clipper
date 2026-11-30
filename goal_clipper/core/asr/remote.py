"""ASR 子进程客户端。

把识别放到独立进程：父进程轮询事件文件，一旦取消就 kill 子进程，
不受“当前句子还没解码完”的限制。

进度不走 stdout —— 打包成无控制台 exe 后 stdout 是 None，
所以统一用临时文件传递事件与错误输出，两种运行方式一致。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from ...errors import OperationCanceled
from ...log import get
from .engine import AsrEngine

_CREATE_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


class RemoteTranscriber(AsrEngine):
    def __init__(self, model: str, device: str = "cuda", compute_type: str = "float16",
                 language: str = "zh", poll: float = 0.12):
        self.model = model
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.poll = poll

    def transcribe(self, wav_path: Path,
                   on_progress: Callable[[float], None] | None = None,
                   should_cancel: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
        handle, out_name = tempfile.mkstemp(prefix="asr_", suffix=".json")
        os.close(handle)
        out_path = Path(out_name)
        events_path = out_path.with_suffix(".events")
        err_path = out_path.with_suffix(".err")

        cmd = _worker_cmd(self.model, self.device, self.compute_type, self.language,
                          wav_path, out_path, events_path)
        env = os.environ.copy()
        env.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        if not getattr(sys, "frozen", False):
            env["PYTHONPATH"] = str(_PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")

        with open(err_path, "w", encoding="utf-8") as err_file:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err_file,
                                    env=env, creationflags=_CREATE_FLAGS)

        error_msg = ""
        finished = False
        handled = 0
        try:
            while True:
                lines, handled = _read_events(events_path, handled, get())
                for msg in lines:
                    if msg is None:
                        continue
                    kind = msg.get("type")
                    if kind == "progress" and on_progress:
                        on_progress(float(msg.get("value", 0.0)))
                    elif kind == "error":
                        error_msg = str(msg.get("msg", "未知错误"))
                    elif kind == "done":
                        finished = True
                if finished or error_msg:
                    break
                if proc.poll() is not None:
                    break
                if should_cancel and should_cancel():
                    _kill(proc)
                    raise OperationCanceled()
                time.sleep(self.poll)

            try:
                code = proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                _kill(proc)
                raise RuntimeError("ASR 子进程未按时退出")
        finally:
            if proc.poll() is None:
                _kill(proc)
            events_path.unlink(missing_ok=True)

        try:
            if error_msg:
                raise RuntimeError(f"ASR 子进程失败：{error_msg}")
            if code != 0 or not finished:
                tail = _tail_text(err_path)
                hint = f"：{tail}" if tail else ""
                raise RuntimeError(f"ASR 子进程退出码 {code}{hint}")
            return json.loads(out_path.read_text(encoding="utf-8"))
        finally:
            for path in (out_path, err_path):
                path.unlink(missing_ok=True)


def _worker_cmd(model: str, device: str, compute_type: str, language: str,
                wav: Path, out: Path, events: Path) -> list[str]:
    args = ["--wav", str(wav), "--model", model, "--device", device,
            "--compute-type", compute_type, "--language", language,
            "--out", str(out), "--events", str(events)]
    if getattr(sys, "frozen", False):  # 打包后同一个 exe 用参数切换成 worker
        return [sys.executable, "--asr-worker", *args]
    return [sys.executable, "-X", "utf8", "-m",
            "goal_clipper.core.asr.worker", *args]


def _read_events(path: Path, handled: int, logger) -> tuple[list[dict | None], int]:
    """读取事件文件中新增的完整行；不完整的尾行留到下次。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return [], handled
    lines = text.splitlines()
    if text and not text.endswith("\n"):
        lines = lines[:-1]
    new = lines[handled:]
    parsed: list[dict | None] = []
    for line in new:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            logger.debug("忽略非 JSON 输出: %s", line.strip()[:120])
            parsed.append(None)
            continue
        parsed.append(value if isinstance(value, dict) else None)
    return parsed, handled + len(new)


def _tail_text(path: Path, limit: int = 6) -> str:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return " | ".join(line for line in lines[-limit:] if line.strip())


def _kill(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except OSError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


__all__ = ["RemoteTranscriber"]
