"""生成桌面应用图标（``assets/kagent.ico``）。

为什么要脚本而不是塞一个二进制文件进仓库：图标要跟品牌色（前端 ``--accent``）
保持一致，哪天配色改了，重跑一次即可。产物是一个多尺寸 ICO（16~256），
Windows 任务栏/资源管理器/Alt-Tab 各取所需。

用法::

    python scripts/make_icon.py            # 写 assets/kagent.ico
    python scripts/make_icon.py --png      # 同时写 assets/kagent.png（PNG 后备）

图形：深色圆角底 + 一段向上折线（"K" 化的行情走势），点缀上涨红。
"""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"

# 与 frontend/src/styles.css 的调色板一致
BG_TOP = (17, 24, 34)
BG_BOTTOM = (8, 11, 17)
ACCENT = (63, 169, 255)
UP = (246, 70, 93)
SIZES = (16, 24, 32, 48, 64, 128, 256)


def _rounded(size: int) -> Image.Image:
    """超采样 4× 再缩小 —— 圆角与折线的抗锯齿靠这一步。"""
    scale = 4
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 深浅渐变底（逐行插值）
    radius = int(big * 0.22)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=radius, fill=255)
    grad = Image.new("RGBA", (big, big))
    gd = ImageDraw.Draw(grad)
    for y in range(big):
        t = y / max(1, big - 1)
        c = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3))
        gd.line([(0, y), (big, y)], fill=(*c, 255))
    img.paste(grad, (0, 0), mask)

    # 边框微光
    d.rounded_rectangle(
        (big * 0.02, big * 0.02, big * 0.98, big * 0.98),
        radius=radius, outline=(40, 56, 78, 255), width=max(1, int(big * 0.012)),
    )

    # 折线：低 → 高（左低右高的行情走势），末端点一个上涨红
    pts = [(0.20, 0.70), (0.38, 0.52), (0.52, 0.62), (0.80, 0.30)]
    stroke = max(2, int(big * 0.085))
    pixel_pts = [(x * big, y * big) for x, y in pts]
    d.line(pixel_pts, fill=(*ACCENT, 255), width=stroke, joint="curve")
    # 末端接头（圆角）
    for x, y in (pixel_pts[0], pixel_pts[-1]):
        r = stroke / 2
        d.ellipse((x - r, y - r, x + r, y + r), fill=(*ACCENT, 255))
    # 上涨点
    cx, cy = pixel_pts[-1]
    r = stroke * 0.95
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*UP, 255))

    return img.resize((size, size), Image.LANCZOS)


def build_ico(path: Path) -> None:
    # Pillow 的 ICO writer 会从**源图**生成 sizes 列表中的全部帧；给 256px
    # 母图才会得到真正的 16~256 多尺寸图标（给 16px 母图只会写出一帧 16px，
    # electron-builder 会直接报 "Icon must be at least 256x256 pixels"）。
    base = _rounded(max(SIZES))
    path.parent.mkdir(parents=True, exist_ok=True)
    base.save(path, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"wrote {path} ({path.stat().st_size} bytes, {len(SIZES)} sizes)")


def build_png(path: Path) -> None:
    _rounded(512).save(path, format="PNG")
    print(f"wrote {path} ({path.stat().st_size} bytes)")


def _png_frame(path: Path) -> bytes:
    return path.read_bytes()


def main() -> None:
    ap = argparse.ArgumentParser(description="生成 Kagent 桌面图标")
    ap.add_argument("--png", action="store_true", help="同时输出 512px PNG 后备")
    args = ap.parse_args()

    ico = ASSETS / "kagent.ico"
    build_ico(ico)
    if args.png:
        build_png(ASSETS / "kagent.png")
    _ = struct  # 保留：ICO 手工组装时用得着，当前走 Pillow 路径


if __name__ == "__main__":
    main()
