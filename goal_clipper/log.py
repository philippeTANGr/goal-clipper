"""统一日志出口，便于 CLI 与 GUI 复用。"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

LOGGER_NAME = "goal_clipper"


def setup(level: int = logging.INFO) -> logging.Logger:
    _enable_faulthandler()
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    handler: logging.Handler
    if sys.stderr is not None:
        handler = logging.StreamHandler(sys.stderr)
    else:
        # 无控制台运行（pythonw / 打包后的窗口程序）时 stderr 为 None，
        # 继续用 StreamHandler 会让每次日志调用都抛异常，改为写文件。
        handler = logging.FileHandler(_fallback_path(), encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(message)s",
                                           "%H:%M:%S"))
    logger.handlers[:] = [handler]
    logger.propagate = False
    return logger


def _enable_faulthandler() -> None:
    """原生崩溃（段错误/abort）不会留下 Python 回溯，用 faulthandler 把现场写进 crash.log。"""
    try:
        import faulthandler

        fh = open(_fallback_path().with_name("crash.log"), "a", encoding="utf-8")
        faulthandler.enable(file=fh, all_threads=True)
    except (OSError, ValueError, RuntimeError, ImportError):
        pass


def _fallback_path() -> Path:
    base = Path(os.environ.get("APPDATA", str(Path.home()))) / "goal-clipper"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        base = Path(os.environ.get("TEMP", str(Path.home())))
    return base / "app.log"


def get() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)
