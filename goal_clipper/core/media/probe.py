"""ffprobe 封装：时长探测与文件指纹。"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

_CHUNK = 1 << 20


def probe_duration(path: Path, ffprobe: str) -> float:
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(proc.stdout.strip())
    except ValueError:
        raise RuntimeError(f"无法读取视频时长: {path} ({proc.stderr.strip()[:200]})")


def fingerprint(path: Path) -> str:
    """快速指纹：大小 + mtime + 首尾 1MB，几 GB 文件也只需毫秒级。

    用于缓存键，不要求密码学强度，但能可靠区分不同素材与重新录制。
    """
    st = path.stat()
    digest = hashlib.sha1()
    digest.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
    with open(path, "rb") as fh:
        digest.update(fh.read(_CHUNK))
        if st.st_size > _CHUNK * 2:
            fh.seek(-_CHUNK, 2)
            digest.update(fh.read(_CHUNK))
    return digest.hexdigest()[:12]
