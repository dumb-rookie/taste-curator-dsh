#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 taste-curator 的图标：白底 + 「我选我爱」四个字（2×2），「爱」用橙红。

字体会按真实墨迹测量来自动定字号——目标是把框填满（约 84% 宽高），
换字体不用手调数字。

用法：python assets/gen_icon.py [字体路径]
输出：assets/icon.png（512）、_icon.png（WorkBuddy 技能根目录用的同图）
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
S = 2048            # 超采样，最后缩到 512
OUT = 512

DEFAULT_FONT = r"D:\z字体\【已经使用】\TanXianWeiZhengHeiJianTi-1.ttf"
FALLBACK_FONT = "C:/Windows/Fonts/msyhbd.ttc"

INK = (11, 107, 88, 255)                  # 深绿：我 / 选 / 我
ACCENT = (228, 87, 46, 255)               # 橙红：只给「爱」
BORDER = (0, 0, 0, 20)

# 布局目标：整块文字占画布的 84%，字间留 5%，行间留 6%
TARGET = 0.84
GAP_X = 0.05
GAP_Y = 0.06
# 这个字体笔画偏细，缩到 32–64px 会糊；描一圈同色细边把它「加厚」一点，
# 大图几乎看不出来，小图清晰度明显不同。
STROKE = 0.006

GRID = [("我", INK), ("选", INK), ("我", INK), ("爱", ACCENT)]


def rounded_mask(size: int, radius_ratio: float = 0.22) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * radius_ratio), fill=255
    )
    return mask


def pick_font() -> ImageFont.FreeTypeFont:
    candidates = [sys.argv[1] if len(sys.argv) > 1 else DEFAULT_FONT, FALLBACK_FONT]
    for path in candidates:
        if not Path(path).exists():
            continue
        try:
            font = ImageFont.truetype(path, 200)
            # 确认真的能画中文：量一下「爱」的墨迹宽度
            box = ImageDraw.Draw(Image.new("L", (10, 10))).textbbox((0, 0), "爱", font=font)
            if box[2] - box[0] > 10:
                print(f"字体：{path}")
                return font, path
        except OSError:
            continue
    raise SystemExit("找不到可用的中文字体")


def main() -> None:
    ref, font_path = pick_font()
    draw = ImageDraw.Draw(Image.new("L", (10, 10)))

    ref_size = 200
    metrics = []
    for ch, _ in GRID:
        box = draw.textbbox((0, 0), ch, font=ref)
        metrics.append((box[2] - box[0], box[3] - box[1]))
    w_ratio = max(w for w, _ in metrics) / ref_size
    h_ratio = max(h for _, h in metrics) / ref_size

    # 由「填满 84% 宽」反推字号，再用高度校一次
    per_size_w = (S * TARGET - S * GAP_X) / 2 / w_ratio
    per_size_h = (S * TARGET - S * GAP_Y) / 2 / h_ratio
    font_size = int(min(per_size_w, per_size_h))
    font = ImageFont.truetype(font_path, font_size)

    ink_w = w_ratio * font_size
    ink_h = h_ratio * font_size
    dx = (ink_w + S * GAP_X) / 2
    dy = (ink_h + S * GAP_Y) / 2
    cells = [
        (GRID[0][0], GRID[0][1], S / 2 - dx, S / 2 - dy),
        (GRID[1][0], GRID[1][1], S / 2 + dx, S / 2 - dy),
        (GRID[2][0], GRID[2][1], S / 2 - dx, S / 2 + dy),
        (GRID[3][0], GRID[3][1], S / 2 + dx, S / 2 + dy),
    ]

    canvas = Image.new("RGBA", (S, S), (255, 255, 255, 255))
    canvas.putalpha(rounded_mask(S))
    d = ImageDraw.Draw(canvas)

    stroke = max(1, int(S * STROKE))
    for ch, color, cx, cy in cells:
        box = d.textbbox((0, 0), ch, font=font, stroke_width=stroke)
        w, h = box[2] - box[0], box[3] - box[1]
        d.text((cx - w / 2 - box[0], cy - h / 2 - box[1]), ch, font=font, fill=color,
               stroke_width=stroke, stroke_fill=color)

    # 极淡描边：白底图标放在白卡片上时不至于消失
    d.rounded_rectangle(
        [0, 0, S - 1, S - 1], radius=int(S * 0.22), outline=BORDER, width=max(2, int(S * 0.004))
    )

    icon = canvas.resize((OUT, OUT), Image.LANCZOS)
    icon.save(ROOT / "assets" / "icon.png")
    icon.save(ROOT / "_icon.png")
    print(f"已生成（字号 {font_size}/{S}，墨迹 {ink_w:.0f}×{ink_h:.0f}）")


if __name__ == "__main__":
    main()
