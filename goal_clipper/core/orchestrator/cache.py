"""中间产物缓存：按素材指纹分目录，按规则指纹分文件。

换规则不需要重新转写，换模型才需要；显式 --fresh 才会整体失效。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from ...config import RuleSet

_ILLEGAL = '\\/:*?"<>|'

CACHE_DIR_NAME = ".goal_clipper"


def default_cache_dir(source: Path) -> Path:
    """缓存跟着素材走：源目录下的隐藏目录。"""
    return Path(source) / CACHE_DIR_NAME


def ensure_cache_dir(root: Path) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    hide_dir(root)
    return root


def hide_dir(path: Path) -> None:
    """Windows 下设为隐藏属性，其他平台静默跳过。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
    except Exception:  # 隐藏失败不影响功能
        pass


def safe_name(text: str, limit: int = 60) -> str:
    cleaned = "".join(ch if ch not in _ILLEGAL else "_" for ch in text)
    return cleaned.strip()[:limit] or "video"


def rules_hash(rules: RuleSet) -> str:
    payload = json.dumps(rules.describe(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:10]


class Cache:
    def __init__(self, root: Path, video: Path, fingerprint: str, model_tag: str):
        self.dir = Path(root) / f"{safe_name(video.stem)}.{fingerprint}"
        self.model_tag = model_tag

    @property
    def wav(self) -> Path:
        return self.dir / "audio.wav"

    @property
    def transcript(self) -> Path:
        return self.dir / f"transcript.{safe_name(self.model_tag, 30)}.json"

    def hits(self, key: str) -> Path:
        return self.dir / f"hits.{key}.json"

    @property
    def clips(self) -> Path:
        return self.dir / "clips"

    def clear(self) -> None:
        if self.dir.exists():
            shutil.rmtree(self.dir, ignore_errors=True)
