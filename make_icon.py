# -*- coding: utf-8 -*-
"""生成托盘图标 bubble.ico（与主页一致的对话气泡）。

用法：python make_icon.py
"""
import os

from PIL import Image, ImageDraw

MINT = (0, 126, 120)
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
    for y, end in ((84, 178), (126, 144)):
        d.rounded_rectangle((67*u, y*u, end*u, (y+16)*u), radius=8*u, fill='white')
    d.ellipse((169*u, 3*u, 249*u, 83*u), fill='white')
    d.ellipse((181*u, 15*u, 237*u, 71*u), fill='#FF875B')
    return big.resize((SIZE, SIZE), Image.LANCZOS)


def main():
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bubble.ico")
    draw_icon().save(out, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", out)


if __name__ == "__main__":
    main()
