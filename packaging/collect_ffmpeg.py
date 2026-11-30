"""把 ffmpeg / ffprobe / ffplay 及其递归 DLL 依赖复制进 dist，脱离 conda 也能跑。

用法：python packaging/collect_ffmpeg.py <conda Library\\bin> <dist 目标目录>
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pefile

EXES = ["ffmpeg.exe", "ffprobe.exe", "ffplay.exe"]


def imports(path: Path) -> list[str]:
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[
        pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
        pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
    ])
    names: list[str] = []
    for attr in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
        for entry in getattr(pe, attr, []) or []:
            names.append(entry.dll.decode())
    pe.close()
    return names


def main() -> int:
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    dst.mkdir(parents=True, exist_ok=True)

    queue = [src / name for name in EXES]
    seen: set[str] = set()
    copied = 0
    while queue:
        path = queue.pop()
        key = path.name.lower()
        if key in seen or not path.exists():
            continue
        seen.add(key)
        shutil.copy2(path, dst / path.name)
        copied += 1
        for dll in imports(path):
            if dll.lower() not in seen:
                queue.append(src / dll)

    total = sum(p.stat().st_size for p in dst.iterdir() if p.is_file())
    print(f"copied {copied} files, {total / 1048576:.1f} MB -> {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
