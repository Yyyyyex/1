# -*- coding: utf-8 -*-
"""生成托盘图标 bubble.ico（薄荷绿的小气泡，里面一个"译"字）。

用法：python make_icon.py
"""
import os

from PIL import Image, ImageDraw, ImageFont

MINT = (47, 191, 159)
SIZE = 256
SCALE = 4


def draw_icon():
    big = Image.new("RGBA", (SIZE * SCALE, SIZE * SCALE), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    u = SCALE
    # 气泡主体
    d.rounded_rectangle((20 * u, 28 * u, 236 * u, 196 * u), radius=52 * u, fill=MINT + (255,))
    # 小尾巴
    d.polygon([(64 * u, 190 * u), (52 * u, 236 * u), (116 * u, 192 * u)], fill=MINT + (255,))
    font = None
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf"):
        try:
            font = ImageFont.truetype(name, 118 * u)
            break
        except OSError:
            continue
    if font is not None:
        d.text((128 * u, 110 * u), "译", font=font, fill=(255, 255, 255, 255), anchor="mm")
    return big.resize((SIZE, SIZE), Image.LANCZOS)


def main():
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bubble.ico")
    draw_icon().save(out, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", out)


if __name__ == "__main__":
    main()
