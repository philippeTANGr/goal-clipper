"""跨层共享的异常类型。"""

from __future__ import annotations


class OperationCanceled(Exception):
    """用户主动取消当前任务。"""
