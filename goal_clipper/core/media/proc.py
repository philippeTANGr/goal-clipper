"""子进程执行助手：取消时立即终止 ffmpeg，而不是等它自然结束。

stdout/stderr 重定向到临时文件，避免管道缓冲区写满导致死锁；
Windows 下附带 CREATE_NO_WINDOW，GUI 调起 ffmpeg 时不会闪黑框。
"""

from __future__ import annotations

import subprocess
import tempfile
from typing import Protocol

from ...errors import OperationCanceled

_CREATE_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancellable(Protocol):
    @property
    def canceled(self) -> bool:
        ...


def run_cancellable(cmd: list[str], control: Cancellable | None = None,
                    poll: float = 0.15) -> tuple[int, str]:
    """执行命令，返回 (返回码, stderr)。取消时 kill 子进程并抛 OperationCanceled。"""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err, creationflags=_CREATE_FLAGS)
        code = -1
        try:
            while True:
                try:
                    code = proc.wait(timeout=poll)
                    break
                except subprocess.TimeoutExpired:
                    if control is not None and control.canceled:
                        _kill(proc)
                        raise OperationCanceled()
        finally:
            if proc.poll() is None:
                _kill(proc)
        out.seek(0)
        err.seek(0)
        return code, err.read().decode("utf-8", "replace")


def _kill(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except OSError:
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
