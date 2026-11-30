"""在 dist 目录里查找哪些二进制依赖 mkl，用于安全裁剪。"""

from __future__ import annotations

import sys
from pathlib import Path

import pefile


def deps(path: Path) -> list[str]:
    try:
        pe = pefile.PE(str(path), fast_load=True)
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ])
    except Exception:
        return []
    names: list[str] = []
    for attr in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
        for entry in getattr(pe, attr, []) or []:
            names.append(entry.dll.decode().lower())
    pe.close()
    return names


def main() -> int:
    root = Path(sys.argv[1])
    for path in root.rglob("*"):
        if path.suffix.lower() not in {".pyd", ".dll", ".exe"}:
            continue
        hits = [name for name in deps(path) if "mkl" in name or "iomp" in name]
        if hits:
            print(f"{path.relative_to(root)} -> {sorted(set(hits))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
