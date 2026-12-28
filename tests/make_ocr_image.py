# -*- coding: utf-8 -*-
"""生成自测用的图片：一张包含几段英文的图片（用来测试"截图识别"兜底）。

用法：python tests/make_ocr_image.py
"""
import os

from PIL import Image, ImageDraw, ImageFont

PARAS = [
    "The quick brown fox jumps over the lazy dog. This sentence is here only to give the "
    "recognizer enough words to work with, so that the paragraph can be picked up as one block.",
    "A second paragraph follows after a clear gap. When the mouse rests on any line of it, "
    "all of its lines should be joined together and sent to the translator as one piece.",
    "She popped down a large rabbit-hole under the hedge.",
]


def main():
    font = None
    for name in ("georgia.ttf", "times.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(name, 24)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    img = Image.new("RGB", (700, 420), "white")
    d = ImageDraw.Draw(img)
    y = 30
    for para in PARAS:
        line = ""
        for word in para.split():
            trial = (line + " " + word).strip()
            if d.textlength(trial, font=font) > 620:
                d.text((40, y), line, font=font, fill="black")
                y += 36
                line = word
            else:
                line = trial
        d.text((40, y), line, font=font, fill="black")
        y += 36 + 30
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ocr_article.png")
    img.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main()
