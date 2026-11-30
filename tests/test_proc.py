"""子进程取消：确认 kill 生效，而不是等命令自然结束。"""

from __future__ import annotations

import sys
import threading
import time

import pytest

from goal_clipper.core.media.proc import run_cancellable
from goal_clipper.core.orchestrator.control import Control
from goal_clipper.errors import OperationCanceled


def test_cancel_kills_running_process():
    control = Control()
    timer = threading.Timer(0.3, control.cancel)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(OperationCanceled):
            run_cancellable([sys.executable, "-c", "import time; time.sleep(30)"], control)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 10


def test_normal_command_returns_code():
    code, _err = run_cancellable([sys.executable, "-c", "print('ok')"])
    assert code == 0
