"""海盐薄荷的共享色板和嵌入式图标。"""
from functools import lru_cache
from pathlib import Path

from PIL import Image

BLUE, SEA = '#149DC6', '#22BCA5'
INK, TEAL, MUTED = '#102D40', '#036E85', '#4E697A'
PAGE, WHITE, MINT = '#F1F8FA', '#FFFFFF', '#DFF7F4'
LINE, CORAL = '#CEE4E9', '#FF875B'
PRESSED, HOVER = '#065F73', '#C4EEE9'


@lru_cache(maxsize=32)
def logo(size, dark=False):
    """读取编译好的对应尺寸，运行时无需 SVG 渲染库。"""
    root = Path(__file__).resolve().parent
    path = root / ('assets/dark.ico' if dark else 'bubble.ico')
    with Image.open(path) as source:
        sizes = sorted(source.ico.sizes())
        frame = next((pair for pair in sizes if pair[0] >= size), sizes[-1])
        image = source.ico.getimage(frame).convert('RGBA')
    return image if frame[0] == size else image.resize((size, size), Image.Resampling.LANCZOS)
