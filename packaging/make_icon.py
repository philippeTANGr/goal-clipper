"""生成程序图标 assets/app.ico。

视觉：深绿圆角底 + 白色足球 + 黑色五边形，像一个「进球」标志。
基图 1024 渲染后逐级缩小，输出 16/24/32/48/64/128/256 多尺寸。

用法：.venv-pack\\Scripts\\python.exe packaging\\make_icon.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "app.ico"
S = 1024


def pentagon(cx: float, cy: float, r: float, start: float = -90.0,
             n: int = 5) -> list[tuple[float, float]]:
    return [(cx + r * math.cos(math.radians(start + i * 360 / n)),
             cy + r * math.sin(math.radians(start + i * 360 / n)))
            for i in range(n)]


def render() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 圆角矩形深绿底，带一点纵向渐变
    pad = 40
    radius = 200
    for y in range(pad, S - pad):
        t = (y - pad) / (S - 2 * pad)
        color = (int(16 + 18 * t), int(94 + 40 * t), int(52 + 24 * t), 255)
        d.line([(pad, y), (S - pad, y)], fill=color)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, S - pad, S - pad],
                                           radius=radius, fill=255)
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    base.paste(img, (0, 0), mask)
    img = base
    d = ImageDraw.Draw(img)

    # 白色球体 + 阴影
    cx = cy = S / 2
    ball = 300
    d.ellipse([cx - ball + 14, cy - ball + 24, cx + ball + 14, cy + ball + 24],
              fill=(0, 0, 0, 60))
    d.ellipse([cx - ball, cy - ball, cx + ball, cy + ball], fill=(252, 252, 252, 255))
    d.ellipse([cx - ball, cy - ball, cx + ball, cy + ball],
              outline=(205, 210, 208, 255), width=10)

    ink = (24, 28, 30, 255)
    inner = pentagon(cx, cy, 106)
    outer = []
    for i in range(5):
        ang = -90 + i * 72
        px = cx + 226 * math.cos(math.radians(ang))
        py = cy + 226 * math.sin(math.radians(ang))
        outer.append(pentagon(px, py, 84, start=ang + 180))
    outer_pts = [pt for penta in outer for pt in penta]

    # 花纹先画在独立图层，最后按球面圆形裁切，避免溢出球体
    pattern = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pattern)
    for penta in outer:
        pd.polygon(penta, fill=ink)
    pd.polygon(inner, fill=ink)
    # 每个内五边形顶点连到最近的外五边形顶点，形成足球缝线
    for pt in inner:
        near = min(outer_pts, key=lambda q: (q[0] - pt[0]) ** 2 + (q[1] - pt[1]) ** 2)
        pd.line([pt, near], fill=ink, width=12)
    ball_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(ball_mask).ellipse(
        [cx - ball, cy - ball, cx + ball, cy + ball], fill=255)
    img.paste(pattern, (0, 0), ball_mask)
    return img


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    master = render()
    sizes = [256, 128, 96, 64, 48, 32, 24, 16]
    frames = [master.resize((s, s), Image.LANCZOS) for s in sizes]
    frames[0].save(OUT, format="ICO",
                   sizes=[(s, s) for s in sizes], append_images=frames[1:])
    print(f"icon -> {OUT} ({OUT.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
