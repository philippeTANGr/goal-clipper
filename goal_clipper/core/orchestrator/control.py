"""取消令牌：界面线程置位，流水线在各检查点读取。"""

from __future__ import annotations

import threading

from ...errors import OperationCanceled


class Control:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def canceled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise OperationCanceled()
