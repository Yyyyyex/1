# -*- coding: utf-8 -*-
"""气泡、段落高亮、原文按钮、随行小圆点、单词解释气泡：全部是用位图绘制的置顶小窗口。"""
import logging
import math
import re
import time
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import winapi
from sea_salt import logo, BLUE, SEA

log = logging.getLogger("transbubble")

MINT = (3, 110, 133)
SUN = (255, 135, 91)
INK = (16, 45, 64)
GRAY = (80, 105, 118)
LIGHT = (206, 228, 233)
RED = (207, 34, 46)

MAX_CARD_W = 430          # 段落气泡默认最大宽度（96 dpi 下的像素）
MAX_WORD_W = 330          # 单词气泡最大宽度
NO_LINE_START = set("，。！？；：、）》」』”’…—·%,.;:!?)]}")
FONT_FILES = ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "segoeui.ttf", "arial.ttf")
BOLD_FONT_FILES = ("msyhbd.ttc", "simhei.ttf", "arialbd.ttf", "segoeuib.ttf")
IPA_FONT_FILES = ("segoeui.ttf", "arial.ttf", "consola.ttf", "l_10646.ttf", "cambria.ttc")
WORD_LABEL = re.compile(r"^(音标|词性|释义|句中|搭配)\s*[：:]\s*(.*)$")

# 字体族 → 依次尝试的字体文件（第一个系统里有的就用）
FONT_FAMILY_FILES = {
    "微软雅黑": FONT_FILES,
    "黑体": ("simhei.ttf", "msyh.ttc", "simsun.ttc", "segoeui.ttf", "arial.ttf"),
    "宋体": ("simsun.ttc", "msyh.ttc", "segoeui.ttf", "arial.ttf"),
    "Arial": ("arial.ttf", "segoeui.ttf", "msyh.ttc", "simhei.ttf", "simsun.ttc"),
}
BOLD_FONT_FAMILY_FILES = {
    "微软雅黑": BOLD_FONT_FILES,
    "黑体": ("simhei.ttf", "msyhbd.ttc", "arialbd.ttf", "segoeuib.ttf"),
    "宋体": ("msyhbd.ttc", "simhei.ttf", "arialbd.ttf", "segoeuib.ttf"),
    "Arial": ("arialbd.ttf", "segoeuib.ttf", "simhei.ttf", "msyhbd.ttc"),
}
THEMES = {
    "light": {
        "card": (255, 255, 255, 253), "border": LIGHT, "text": INK, "muted": GRAY,
        "line": LIGHT, "error": RED, "accent": MINT,
        "btn_fill": (242, 247, 248, 255), "btn_text": (49, 83, 99),
        "source_fill": (244, 248, 249, 255), "tint": (228, 246, 242, 255),
    },
    "dark": {
        "card": (16, 39, 55, 253), "border": (61, 92, 104), "text": (238, 248, 249),
        "muted": (166, 193, 202), "line": (56, 84, 97), "error": (255, 153, 132),
        "accent": (104, 224, 203), "btn_text": (213, 231, 237),
        "btn_fill": (35, 62, 78, 255), "source_fill": (25, 50, 66, 255),
        "tint": (22, 76, 80, 255),
    },
}
APPEARANCE = {"theme": "light", "font_family": "微软雅黑", "width": MAX_CARD_W, "side": "auto"}


def configure(theme=None, font_family=None, width=None, side=None):
    """设置气泡外观：主题（light/dark）、字体族、最大宽度（300-760）、位置（auto/below/above/cursor）。"""
    changed = False
    if theme in THEMES and theme != APPEARANCE["theme"]:
        APPEARANCE["theme"] = theme
        changed = True
    if font_family in FONT_FAMILY_FILES and font_family != APPEARANCE["font_family"]:
        APPEARANCE["font_family"] = font_family
        changed = True
    if width is not None:
        try:
            width = min(760, max(300, int(width)))
        except (TypeError, ValueError):
            width = MAX_CARD_W
        if width != APPEARANCE["width"]:
            APPEARANCE["width"] = width
            changed = True
    if side in ("auto", "below", "above", "cursor") and side != APPEARANCE["side"]:
        APPEARANCE["side"] = side
        changed = True
    return changed


def _theme():
    return APPEARANCE["theme"]


def _family():
    return APPEARANCE["font_family"]


# ---------------------------------------------------------------- 字体 ----
def _has_glyph(font, ch):
    """字体里有没有这个字符（没有的话会画成和 U+FFFF 一样的缺字符号）。"""
    try:
        return bytes(font.getmask(ch)) != bytes(font.getmask("\uffff"))
    except Exception:
        return False


@lru_cache(maxsize=None)
def _ipa_font_file():
    """能显示国际音标的字体（微软雅黑里没有音标符号）。"""
    for name in IPA_FONT_FILES:
        try:
            font = ImageFont.truetype(name, 20)
        except OSError:
            continue
        if all(_has_glyph(font, ch) for ch in "ˈɒəɪŋ"):
            return name
    return None


@lru_cache(maxsize=32)
def get_ipa_font(size, family=None):
    name = _ipa_font_file()
    if name is None:
        return get_font(size, family=family)
    try:
        return ImageFont.truetype(name, max(8, int(size)))
    except OSError:
        return get_font(size, family=family)


@lru_cache(maxsize=32)
def _font_file(bold=False, family=None):
    family = family or _family()
    if bold:
        candidates = BOLD_FONT_FAMILY_FILES.get(family, BOLD_FONT_FILES) + BOLD_FONT_FILES
    else:
        candidates = FONT_FAMILY_FILES.get(family, FONT_FILES) + FONT_FILES
    for name in candidates:
        try:
            ImageFont.truetype(name, 20)
            return name
        except OSError:
            continue
    return None


@lru_cache(maxsize=128)
def get_font(size, bold=False, family=None):
    family = family or _family()
    name = _font_file(bold, family)
    if name is None:
        return ImageFont.load_default()
    try:
        return ImageFont.truetype(name, max(8, int(size)))
    except OSError:
        return ImageFont.load_default()


class _Measure:
    """量文字宽度（按词缓存，流式输出时反复折行也很快）。"""

    def __init__(self, font):
        self.font = font
        self._cache = {}

    def width(self, text):
        w = self._cache.get(text)
        if w is None:
            w = self.font.getlength(text)
            if len(self._cache) > 4000:
                self._cache.clear()
            self._cache[text] = w
        return w

    def fit(self, text, max_width):
        """把一行文字截到指定宽度，超出部分用 … 代替。"""
        if self.width(text) <= max_width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.width(text[:mid] + "…") <= max_width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + "…"


_MEASURES = {}


def get_measure(font):
    m = _MEASURES.get(id(font))
    if m is None or m.font is not font:
        m = _MEASURES[id(font)] = _Measure(font)
    return m


def _tokens(text):
    """英文按单词、中文按字切分；空白并入前一个词，换行单独成项。"""
    out, buf = [], ""
    for ch in text:
        if ch == "\n":
            if buf:
                out.append(buf)
                buf = ""
            out.append("\n")
        elif ch.isspace():
            if buf:
                out.append(buf)
                buf = ""
            if out and out[-1] != "\n":
                out[-1] += ch              # 空白跟在上一项后面（折行时再去掉）
        elif ord(ch) < 0x2E80:
            buf += ch
        else:
            if buf:
                out.append(buf)
                buf = ""
            out.append(ch)
    if buf:
        out.append(buf)
    return out


def wrap_text(text, measure, max_width):
    """把文字折成若干行：英文不拆单词，中文避头尾（标点不放行首）。"""
    lines, cur = [], ""
    for tok in _tokens(text):
        if tok == "\n":
            lines.append(cur.rstrip())
            cur = ""
            continue
        if measure.width(tok) > max_width:       # 超长的词（比如网址）：逐字拆
            for ch in tok:
                if measure.width((cur + ch).rstrip()) <= max_width or not cur.strip():
                    cur += ch
                else:
                    lines.append(cur.rstrip())
                    cur = ch
            continue
        if measure.width((cur + tok).rstrip()) <= max_width or not cur.strip():
            cur += tok
            continue
        if tok.strip()[:1] in NO_LINE_START:
            cur += tok                           # 标点挤在上一行，不另起一行
            continue
        lines.append(cur.rstrip())
        cur = tok.lstrip()
    if cur.strip() or not lines:
        lines.append(cur.rstrip())
    return lines


# ---------------------------------------------------------------- 绘制 ----
def _supersampled(size, scale, draw_fn):
    """放大几倍画再缩小，边缘才平滑。"""
    big = Image.new("RGBA", (size[0] * scale, size[1] * scale), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(big), scale)
    return big.resize(size, Image.LANCZOS)


@lru_cache(maxsize=48)
def _card_bg(width, height, margin, dpi, theme=None, tail=0):
    """tail 的绝对值为尖角横坐标，正值向上，负值向下。"""
    theme = theme or _theme()
    s = dpi / 96
    light = theme == 'light'
    size = (width + 2 * margin, height + 2 * margin)
    edge = '#7ACBDC' if light else '#288597'
    top, bottom = ('#FFFFFF', '#E2F7F6') if light else ('#183949', '#102633')

    def outline(d, k):
        m, w, h, u = margin*k, width*k, height*k, s*k
        d.rounded_rectangle((m, m, m+w-1, m+h-1), round(21*u), 'white', edge, width=k)
        if tail:
            x = m + abs(tail)*k
            y, v = (m, u) if tail > 0 else (m+h-1, -u)
            # 两段曲线让尖角自然并入圆弧边框。
            points = []
            for sign in (-1, 1):
                for i in (range(13) if sign < 0 else range(12, -1, -1)):
                    t = i/12
                    points.append((x + sign*13*u*(1-t), y - v*10*t*t))
            d.polygon(points, fill='white')
            d.line(points, edge, width=k, joint='curve')

    rim = _supersampled(size, 3, outline)
    mask = rim.getchannel('A')
    fill = Image.new('RGB', (1, 2))
    fill.paste(top, (0, 0, 1, 1))
    fill.paste(bottom, (0, 1, 1, 2))
    body = fill.resize(size, Image.Resampling.BILINEAR)
    body = Image.composite(body, rim.convert('RGB'), rim.getchannel('R'))
    body.putalpha(mask)
    shadow = Image.new('RGBA', size, INK if light else 'black')
    shadow.putalpha(mask.filter(ImageFilter.GaussianBlur(6*s)).point(
        lambda a: a * (.20 if light else .42)))
    result = Image.new('RGBA', size)
    result.alpha_composite(shadow, (0, round(3*s)))
    result.alpha_composite(body)
    return result


@lru_cache(maxsize=128)
def render_button(active, dpi, label="原文", theme=None, family=None, hover=False):
    """图标保留完整点击区域，副操作不再使用文字底板。"""
    theme = theme or _theme()
    colors = THEMES[theme]
    w, h = button_size(label, dpi, family)
    m = 1
    ink = colors['accent'] if active or hover or label == '复制' else colors['muted']
    if not hover and not active and label in ('换模型', '重试', '复制原文'):
        ink += (175,)

    def draw(d, k):
        u = h*k/28
        def xy(*args):
            return tuple(round(m*k+i*u + (0 if n%2 else (w-h)*k/2)) for n,i in enumerate(args))
        weight = max(2, round(1.55*u))
        def line(*args):
            d.line(xy(*args), fill=ink, width=weight, joint='curve')
        def box(*args):
            d.rounded_rectangle(xy(*args), radius=round(2*u), outline=ink, width=weight)

        fill = colors['tint'] if hover or active else (0, 0, 0, 1)
        d.rounded_rectangle((m*k, m*k, (m+w)*k-1, (m+h)*k-1), radius=h*k//2, fill=fill)
        if label == '换模型':
            line(6,12, 14,7, 22,12, 14,16, 6,12)
            line(6,16, 14,21, 22,16)
        elif label == '重试':
            d.arc(xy(7,7,21,21), 10, 310, fill=ink, width=weight)
            line(19,6, 19,10, 15,10)
        elif label == '复制原文':
            box(7,7,21,22)
            d.rounded_rectangle(xy(10,5,18,10), radius=round(u), fill=ink)
            line(10,14,18,14)
            line(10,17,16,17)
        elif label == '已复制':
            line(6,14,12,20,22,8)
        elif label == '复制':
            box(10,10,22,22)
            line(7,17,6,17,6,6,17,6,17,7)
        else:
            line(6,20,6,8,11,8,14,10,17,8,22,8,22,20,17,20,14,22,11,20,6,20)
            line(14,10,14,22)
    return _supersampled((w+2*m, h+2*m), 4, draw), m


def button_size(label, dpi, family=None):
    side = round(28*dpi/96)
    return (round(34*dpi/96) if label == "已复制" else side), side


def render_copy_button(active, dpi, theme=None, family=None, hover=False):
    return render_button(bool(active), dpi, "已复制" if active else "复制", theme, family, hover)


@lru_cache(maxsize=6)
def render_highlight(w, h, dpi):
    s = dpi / 96.0
    m = 2

    def draw(d, k):
        d.rounded_rectangle((m * k, m * k, (m + w) * k - k, (m + h) * k - k),
                            radius=max(2, round(6 * s)) * k, fill=MINT + (23,),
                            outline=MINT + (120,), width=k)

    return _supersampled((w + 2 * m, h + 2 * m), 2, draw), m


@lru_cache(maxsize=4)
def render_dot(dpi):
    s = dpi / 96.0
    r, m = max(4, round(6 * s)), 2

    def draw(d, k):
        c, radius = (m + r) * k, r * k
        d.ellipse((c - radius, c - radius, c + radius, c + radius), fill=MINT,
                  outline=(255, 255, 255, 245), width=round(k * s))
        inner = round(radius * .42)
        d.ellipse((c - inner, c - inner, c + inner, c + inner), fill=SUN)

    return _supersampled((2 * r + 2 * m, 2 * r + 2 * m), 4, draw), m


def _motion_age(state, now):
    """连续流式输出只触发一次完成动效，按时间计算动画以免慢帧堆积。"""
    age = max(0., now - state['born'])
    ready = state.get('ready')
    if ready is None:
        return age, None
    return age, max(0., now - ready)


def _float_offset(age, result_age):
    # 先从下方浮起，再在译文出现时做一次短促的回弹。
    if age < .46:
        p = age/.46
        return 19*(1-p)**2*math.cos(2*math.pi*p)
    if result_age is not None and result_age < .48:
        p = result_age/.48
        return 10*math.sin(2*math.pi*p)*(1-p)
    return 0.


@lru_cache(maxsize=128)
def _bead(radius, color):
    """带弧形反光的小泡，运动时只需移动缓存的图像。"""
    size = radius*2+2
    def draw(d, k):
        d.ellipse((k,k,(size-1)*k,(size-1)*k), color, '#FFFFFF', width=k)
        edge = round((1 + radius*.32)*k)
        d.arc((edge,edge,size*k-edge,size*k-edge), 192,270,'white',width=max(k,radius*k//4))
    return _supersampled((size,size), 3, draw)


@lru_cache(maxsize=96)
def _corner_cluster(dpi, frame):
    """只在气泡刚出现及收到译文时摆动右上角的装饰，阅读时保持静止。"""
    s = dpi/96
    p = frame/32
    def draw(d, k):
        u = s*k
        for i, (dx, dy, radius, color, border) in enumerate((
                (-10, 6, 9, '#8FE4DA', '#42BDAF'),
                (2, 19, 4, '#C4F4EC', '#64CABF'),
                (3, -4, 3, '#FFAD83', '#FF9064'))):
            wave = math.sin(p*math.pi)*math.sin(2*math.tau*p - i*1.8)
            cx = (24+dx+wave*(1+i))*u
            cy = (16+dy-wave*(3+i))*u
            r = radius*u*(1+.12*wave)
            d.ellipse((cx-r,cy-r,cx+r,cy+r), color, border, width=k)
            d.arc((cx-r*.73,cy-r*.73,cx+r*.73,cy+r*.73),
                  192,274,'white',width=max(k,round(.2*r)))
            d.ellipse((cx+.2*r,cy+.2*r,cx+.5*r,cy+.5*r), 'white')
    return _supersampled((round(40*s),round(48*s)), 3, draw)


def _pearls(img, width, margin, s, age, result_age, loading):
    def pearl(x, y, radius, color, alpha=1.):
        bead = _bead(max(2, round(radius*s)), color)
        if alpha < 1:
            bead = bead.copy()
            bead.putalpha(bead.getchannel('A').point(lambda a: a*alpha))
        img.alpha_composite(bead, (round(margin+x-bead.width/2), round(margin+y-bead.height/2)))

    elapsed = age if result_age is None else result_age
    frame = round(32*elapsed/1.38) if (loading or result_age is not None) and elapsed < 1.38 else 0
    img.alpha_composite(_corner_cluster(round(96*s), frame%32), (margin+width-round(24*s),0))

    if loading:
        for i, color in enumerate((BLUE, SEA, '#FF9362')):
            wave = (.5+.5*math.cos(age*math.tau/1.08 - i*1.22))**2
            pearl((26+i*19)*s, (32-11*wave)*s, 6+3*wave, color)
    if result_age is None or result_age >= 1.4:
        return
    # 译文抵达时，沿右侧轮廓放出一串上浮的小泡，避开文字区域。
    for i, color in enumerate(('#23BEB1','#FF9362','#7CDACC','#009D96','#7CDACC')):
        t = (result_age - i*.14)/.82
        if 0 <= t < 1:
            wave = math.sin(t*math.pi)
            x = width + s*(2 + (-1)**i*6*wave + 2*math.sin(t*math.tau))
            y = s*(72-78*t)
            pearl(x, y, (7 if i%2 == 0 else 5)*wave, color, min(1.,wave*2))


def render_card(text, original, status, error, font_px, max_h, dpi, theme=None, family=None,
                side='below', pointer=None, hover=None, age=0., result_age=None, max_width=None):
    """译文、可选原文和工具栏。返回图像、外边距、尺寸与工具图标位置。"""
    s = dpi/96
    theme, family = theme or _theme(), family or _family()
    colors = THEMES[theme]
    pad, gap = round(18*s), round(8*s)
    max_w = round((max_width or APPEARANCE['width'])*s)
    content_w = max_w - 2*pad
    main = get_font(font_px, bold=True, family=family)
    small = get_font(round(font_px*.82), family=family)
    meta = get_font(round(12*s), family=family)
    mm, sm = get_measure(main), get_measure(small)
    line_h, small_h = round(font_px*1.65), round(font_px*1.32)
    btn, btn_h = button_size("原文", dpi, family)
    copied_w = button_size('已复制', dpi, family)[0]
    tools_w = 4*btn + copied_w + 4*round(2*s)
    foot = btn_h + 2*gap
    body = status if error and not text else text
    loading = not text and not error
    if loading:
        body = '正在翻译' if age < 5 else '等待接口响应'
    elif not body:
        body = '翻译失败'
    indent = round(59*s) if loading else 0
    lines = wrap_text(body, mm, content_w-indent) or ['']
    source = wrap_text(original, sm, content_w) if original else []
    available = max_h - foot - pad
    # 窄屏优先给正文留空间，再展示附加原文。
    def limit(rows, count, measure):
        if count <= 0:
            return []
        if len(rows) > count:
            rows = rows[:count]
            rows[-1] = measure.fit(rows[-1] + ' …', content_w)
        return rows
    source = limit(source, min(6, (available - min(3, len(lines))*line_h - gap)//small_h), sm)
    source_h = len(source)*small_h + gap if source else 0
    lines = limit(lines, max(1, (available-source_h)//line_h), mm)
    inner = max([mm.width(t)+indent for t in lines] + [sm.width(t) for t in source]
                + [tools_w + round(95*s)])
    width = min(max_w, int(inner)+1+2*pad)
    height = pad + line_h*len(lines) + source_h + foot
    margin = round(16*s)
    safe = round(36*s)
    tail = min(width-safe, max(safe, pointer if pointer is not None else safe))
    if side == 'above':
        tail = -tail
    img = _card_bg(width, height, margin, dpi, theme, tail).copy()
    d = ImageDraw.Draw(img)
    x, y = margin+pad, margin+pad-gap//2
    for ln in lines:
        d.text((x+indent,y+line_h//2), ln, font=main, anchor='lm',
               fill=colors['error'] if error else colors['text'])
        y += line_h
    if source:
        y += gap
        for ln in source:
            d.text((x,y+small_h//2), ln, font=small, anchor='lm', fill=colors['muted'])
            y += small_h
    bottom = margin + height - gap
    mid = bottom - btn_h//2
    positions = {}
    right = margin + width - round(12*s)
    for key in ('original','copy','copy_original','retry','alt'):
        right -= copied_w if key == 'copy' else btn
        positions[key] = (right, bottom-btn_h)
        right -= round(2*s)
    default = '翻译失败' if error else ('截图识别' if '截图识别' in status else '译文')
    if loading:
        default = '已等待 %d 秒' % int(age) if age >= 1 else '请求中'
    captions = {'copy': '复制译文', 'original': '隐藏原文' if original else '显示原文',
                'retry': '重新翻译', 'alt': '切换模型', 'copy_original': '复制原文',
                'body': default if loading else (status.removesuffix(' · 截图识别') or default)}
    caption = captions.get(hover, default)
    mark = round(16*s)
    img.alpha_composite(logo(mark,theme == 'dark'), (x, mid-mark//2))
    tx = x + mark + round(5*s)
    d.text((tx, mid), get_measure(meta).fit(caption, right-tx), font=meta, anchor='lm',
           fill=colors['accent'] if hover else colors['muted'])
    _pearls(img, width, margin, s, age, result_age, loading)
    return img, margin, (width, height), positions


def render_word_card(word, text, status, error, font_px, max_h, dpi, theme=None, family=None):
    """画单词解释气泡：上面是单词，下面是「音标 / 词性 / 释义 / 句中 / 搭配」几行。

    返回 (图片, 阴影边距, (宽, 高))。
    """
    s = dpi / 96.0
    theme = theme if theme in THEMES else _theme()
    family = family or _family()
    colors = THEMES[theme]
    pad, gap = round(12 * s), round(6 * s)
    max_w = round(MAX_WORD_W * s)
    content_w = max_w - 2 * pad
    f_word = get_font(round(font_px * 1.2), bold=True, family=family)
    f_body = get_font(round(font_px * 0.88), family=family)
    f_label = get_font(round(font_px * 0.78), family=family)
    f_ipa = get_ipa_font(round(font_px * 0.88), family)
    m_word, m_body, m_label = get_measure(f_word), get_measure(f_body), get_measure(f_label)
    line_h = round(font_px * 0.88 * 1.6)
    word_h = round(font_px * 1.2 * 1.3)
    mark = round(18 * s)
    label_gap = round(8 * s)
    badge_w = round(m_label.width("音标")) + round(10 * s)
    indent = badge_w + label_gap

    # 空字符串表示标签下的续行，保持释义左侧对齐。None 表示无标签的整行。
    body = []                      # (标签或 None, 文字, 字体)
    for raw in (text or "").splitlines():
        raw = raw.strip().lstrip("-*#• ").strip()
        if not raw:
            continue
        m = WORD_LABEL.match(raw)
        if m:
            label, content = m.group(1), m.group(2).strip()
            font = f_ipa if m.group(1) == "音标" else f_body
            first = True
            for ln in wrap_text(content, get_measure(font), content_w - indent):
                body.append((label if first else "", ln, font))
                first = False
        else:
            for ln in wrap_text(raw, m_body, content_w):
                body.append((None, ln, f_body))

    # 状态行：查询中 / 出错
    status_lines = []
    if error:
        status_lines = wrap_text(status, m_label, content_w)
    elif not body:
        status_lines = [m_label.fit(status, content_w)]

    room = max_h - 2 * pad - word_h - gap - len(status_lines) * line_h - (gap if status_lines else 0)
    max_lines = max(2, room // line_h)
    if len(body) > max_lines:
        body = body[:max_lines]
        lb, ln, font = body[-1]
        available = content_w - (indent if lb is not None else 0)
        body[-1] = (lb, get_measure(font).fit(ln + " …", available), font)

    word = m_word.fit(word, content_w - mark - label_gap)
    inner = max([m_word.width(word) + mark + label_gap]
                + [get_measure(f).width(ln) + (indent if lb is not None else 0)
                   for lb, ln, f in body]
                + [m_label.width(ln) for ln in status_lines] + [round(110 * s)])
    width = min(max_w, int(inner) + 2 * pad + 1)
    height = (pad + word_h + gap + len(body) * line_h
              + (gap + len(status_lines) * line_h if status_lines else 0) + pad)

    margin = round(12 * s)
    img = _card_bg(width, height, margin, dpi, theme).copy()
    d = ImageDraw.Draw(img)
    x0 = margin + pad
    y = margin + pad
    img.alpha_composite(logo(mark,theme == 'dark'), (margin + width - pad - mark,
                                                          y + (word_h - mark) // 2))
    d.text((x0, y + word_h // 2), word, font=f_word, anchor="lm", fill=colors["text"])
    y += word_h
    d.line((x0, y, margin + width - pad, y), fill=colors["line"], width=max(1, round(s)))
    y += gap
    for lb, ln, font in body:
        x = x0 + (indent if lb is not None else 0)
        mid = y + line_h // 2
        if lb:
            inset = round(2 * s)
            d.rounded_rectangle((x0, y + inset, x0 + badge_w, y + line_h - inset),
                                radius=round(5 * s), fill=colors["tint"])
            d.text((x0 + badge_w // 2, mid), lb, anchor="mm", font=f_label, fill=colors["accent"])
        d.text((x, mid), ln, anchor="lm", font=font, fill=colors["text"])
        y += line_h
    if status_lines:
        y += gap
        for ln in status_lines:
            d.text((x0, y + round(font_px * 0.06)), ln, font=f_label,
                   fill=(colors["error"] if error else colors["muted"]) + (255,))
            y += line_h
    return img, margin, (width, height)


# ---------------------------------------------------------------- 气泡 ----
def _overlap_area(a, b):
    """两个矩形的重叠面积。"""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


class Bubble:
    def __init__(self, root, on_toggle_original, on_copy=None, on_copy_original=None,
                 on_retry=None, on_alt=None):
        self._card = winapi.LayeredWindow(root, click_through=True)
        self._hl = winapi.LayeredWindow(root, click_through=True)
        self._btn = winapi.LayeredWindow(root, click_through=False)
        self._copy = winapi.LayeredWindow(root, click_through=False)
        self._copy_src = winapi.LayeredWindow(root, click_through=False)
        self._retry = winapi.LayeredWindow(root, click_through=False)
        self._alt = winapi.LayeredWindow(root, click_through=False)
        self._dot = winapi.LayeredWindow(root, click_through=True)
        self._word = winapi.LayeredWindow(root, click_through=True)
        self._btn.win.bind("<Button-1>", lambda e: on_toggle_original())
        self._copy.win.bind("<Button-1>", lambda e: on_copy() if on_copy else None)
        self._copy_src.win.bind("<Button-1>", lambda e: on_copy_original() if on_copy_original else None)
        self._retry.win.bind("<Button-1>", lambda e: on_retry() if on_retry else None)
        self._alt.win.bind("<Button-1>", lambda e: on_alt() if on_alt else None)
        self.floating = None
        self._state = None
        self.visible = False
        self._wstate = None
        self.word_visible = False
        self._dot_visible = False
        self._dot_at = None
        self._hl_last = None                 # (图片, x, y)：截图识别后要把高亮原样放回去
        self._dot_last = None
        self._capturing = False
        self._capture_hidden = (False, False)
        self._destroyed = False

    # -- 状态 --
    def show(self, para, cursor, show_original, font_pt):
        left, top, right, bottom, dpi = winapi.monitor_at(*cursor)
        self._state = {
            "rect": tuple(para.rect), "cursor": tuple(cursor), "original": para.text,
            "text": "", "status": "翻译中…", "error": False, "copied": False,
            "show_original": bool(show_original), "font_pt": int(font_pt),
            "mon": (left, top, right, bottom), "dpi": dpi, "side": "below",
        }
        self._state["side"] = self._choose_side()
        self.visible = True
        self._state.update(born=time.monotonic(), hover_at=0, frame_at=0)
        self._render()

    def animate(self, now):
        """使用主循环的时钟，隐藏后无需清理定时器。慢帧直接跳到当前进度。"""
        state = self._state
        if not state or self._destroyed:
            return
        age, result_age = _motion_age(state, now)
        loading = not state['text'] and not state['error']
        moving = age < .49 or (result_age is not None and result_age < 1.45)
        redraw = False
        if now >= state["hover_at"]:
            state["hover_at"] = now + .075
            hover = self._hover_target(*winapi.cursor_pos())
            if hover != state.get("hover"):
                state["hover"] = hover
                redraw = True
        if (moving or loading or state.get("moving")) and now >= state["frame_at"]:
            state["frame_at"] = now + (.025 if moving else .05)
            state["moving"] = moving
            redraw = True
        if redraw:
            self._render(animation=True)

    def update(self, text, status, error=False):
        state = self._state
        if state is None:
            return
        if text and not state["text"] and not error:
            state["ready"] = time.monotonic()
        elif not text and (state["text"] or state["error"]) and not error:
            state.update(born=time.monotonic(), ready=None)
        state.update(text=text, status=status, error=error)
        self._render()

    def update_rect(self, rect):
        if self._state is None:
            return
        self._state["rect"] = tuple(int(v) for v in rect)
        self._render()

    def set_show_original(self, value):
        if self._state is None:
            return
        self._state["show_original"] = bool(value)
        self._render()

    def set_copied(self, value=True):
        """复制成功后把按钮临时显示成"已复制"。"""
        if self._state is None:
            return
        if bool(self._state.get("copied")) == bool(value):
            return
        self._state["copied"] = bool(value)
        self._render()

    def hide(self):
        self.visible = False
        self._state = None
        self._card.hide()
        self._btn.hide()
        self._copy.hide()
        self._copy_src.hide()
        self._retry.hide()
        self._alt.hide()
        self._hl.hide()

    def _hover_target(self, x, y):
        for key, layer in (("original", self._btn), ("copy", self._copy),
                           ("copy_original", self._copy_src), ("retry", self._retry),
                           ("alt", self._alt)):
            if layer.contains(x, y):
                return key
        if self._card.contains(x, y):
            l, t, r, b = self._card.rect
            margin = round(16*(self._state or {}).get("dpi",96)/96)
            if l+margin <= x < r-margin and t+margin <= y < b-margin:
                return "body"
        return None

    def over_own_ui(self, x, y):
        """读译文或移向工具栏时保持气泡，透明阴影仍允许下面的段落触发。"""
        floating = getattr(self, 'floating', None)
        return (floating is not None and floating.contains(x, y)) or self._hover_target(x, y) is not None

    # -- 单词解释气泡 --
    def _word_pos(self, st, w, h, side):
        """单词气泡的左上角：放在鼠标的右下 / 右上 / 左下 / 左上（side 决定）。"""
        left, top, right, bottom = st["mon"]
        s = st["dpi"] / 96.0
        cx, cy = st["cursor"]
        dx, dy = round(24 * s), round(30 * s)
        x = cx + dx if side[0] > 0 else cx - dx - w
        y = cy + dy if side[1] > 0 else cy - dy - h
        x = min(max(x, left + 4), right - w - 4)
        y = min(max(y, top + 4), bottom - h - 4)
        return x, y

    def _pick_word_side(self, st, w, h):
        """选一侧放单词气泡：右下优先，尽量不盖住段落气泡。"""
        avoid = self._card_estimate()
        best, best_area = (1, 1), None
        for side in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            x, y = self._word_pos(st, w, h, side)
            area = _overlap_area((x, y, x + w, y + h), avoid) if avoid else 0
            if area == 0:
                return side
            if best_area is None or area < best_area:
                best, best_area = side, area
        return best

    def _card_estimate(self):
        """段落气泡最终大概占多大范围（它现在还小，译文流出来后会变大）。

        单词气泡按这个范围让位，免得段落气泡长大以后被盖住。
        """
        st = self._state
        if st is None or not self.visible:
            return None
        left, top, right, bottom = st["mon"]
        dpi = st["dpi"]
        s, font_px, content_w = self._metrics(st)
        chars_per_line = max(8.0, content_w / float(font_px))
        est_chars = len(st["original"]) * 0.45
        lines = int(est_chars / chars_per_line) + 1
        h = lines * round(font_px * 1.6) + round(24 * s) + 2 * round(14 * s) + round(8 * s)
        card_w = round(APPEARANCE["width"] * s)
        w = card_w if lines > 1 else min(card_w, int(est_chars * font_px) + 2 * round(14 * s))
        x0, y0, x1, y1 = st["rect"]
        gap = round(10 * s)
        if st["side"] == "below":
            x, y = x0, y1 + gap
        elif st["side"] == "above":
            x, y = x0, y0 - gap - h
        else:
            x, y = st["cursor"][0] + round(18 * s), st["cursor"][1] + round(22 * s)
        x = min(max(x, left + 4), right - w - 4)
        y = min(max(y, top + 4), bottom - h - 4)
        return (x, y, x + w, y + h)

    def show_word(self, word, cursor, font_pt):
        left, top, right, bottom, dpi = winapi.monitor_at(*cursor)
        s = dpi / 96.0
        font_px = round(int(font_pt) * dpi / 72)
        est_h = round(font_px * 1.2 * 1.3) + 6 * round(font_px * 0.88 * 1.6) + 2 * round(12 * s)
        self._wstate = {
            "word": word, "cursor": tuple(cursor), "text": "", "status": "查询中…",
            "error": False, "font_pt": int(font_pt), "mon": (left, top, right, bottom),
            "dpi": dpi, "side": (1, 1),
        }
        self._wstate["side"] = self._pick_word_side(self._wstate, round(MAX_WORD_W * s), est_h)
        self.word_visible = True
        self._render_word()

    def update_word(self, text, status, error=False):
        if self._wstate is None:
            return
        self._wstate.update(text=text, status=status, error=error)
        self._render_word()

    def hide_word(self):
        self.word_visible = False
        self._wstate = None
        self._word.hide()

    def _render_word(self):
        st = self._wstate
        if st is None:
            return
        try:
            left, top, right, bottom = st["mon"]
            dpi = st["dpi"]
            s = dpi / 96.0
            font_px = round(st["font_pt"] * dpi / 72)
            img, margin, (w, h) = render_word_card(
                st["word"], st["text"], st["status"], st["error"], font_px,
                int((bottom - top) * 0.4), dpi)
            cx, cy = st["cursor"]
            x, y = self._word_pos(st, w, h, st["side"])
            self._word.update(img, x - margin, y - margin)
        except Exception:
            log.exception("绘制单词气泡失败")

    # -- 配合截图识别 --
    def begin_capture(self):
        """截图前：把会盖住文字的半透明层（段落高亮、小圆点）暂时藏起来。

        气泡本身不藏（藏了会闪），而是让识别结果丢掉落在气泡范围内的行。
        """
        self._capturing = True
        self._capture_hidden = (self._hl.visible, self._dot.visible)
        self._hl.hide()
        self._dot.hide()

    def end_capture(self):
        hl_was, dot_was = self._capture_hidden
        self._capture_hidden = (False, False)
        self._capturing = False
        if self._destroyed:
            return
        try:
            if hl_was and self._hl_last is not None and self.visible:
                self._hl.update(*self._hl_last)
                # update 会把高亮抬到置顶带最上面；截图结束时卡片/按钮没有重画，
                # 必须把高亮放回卡片正下方，保持 高亮 < 卡片 < 按钮 的叠放。
                self._hl.place_below(self._card.hwnd)
            if dot_was and self._dot_last is not None:
                self._dot.update(*self._dot_last)
                self._dot_visible = True
        except OSError:
            # 退出时主线程正在销毁窗口，capture 线程可能刚好恢复高亮：窗口已不存在就不再报错。
            if not self._destroyed and winapi.is_window(self._hl.hwnd):
                log.exception("恢复高亮失败")
        except Exception:
            log.exception("恢复高亮失败")

    def repair_if_hidden(self):
        """显示中的气泡窗口若被外部隐藏（或 visible 标记与 HWND 不一致），重画一遍。"""
        if self._destroyed or not self.visible or self._state is None:
            return False
        must_show = (self._card, self._btn, self._copy, self._copy_src, self._retry, self._alt)
        if any((not w.visible) or not winapi.is_window_visible(w.hwnd) for w in must_show):
            self._render()
            return True
        if self._hl.visible and not winapi.is_window_visible(self._hl.hwnd):
            self._render()
            return True
        return False

    def capture_excludes(self):
        """截图识别时要忽略的矩形（气泡和按钮所在的位置）。"""
        rects = []
        floating = getattr(self, 'floating', None)
        if floating is not None:
            for layer in (floating.button, floating.hint):
                if layer.visible:
                    rects.append(layer.rect)
        if self.visible:
            for w in (self._card, self._btn, self._copy, self._copy_src, self._retry, self._alt):
                rects.append(w.rect)
        if self.word_visible:
            rects.append(self._word.rect)
        return rects

    def destroy(self):
        self._destroyed = True
        if getattr(self, 'floating', None) is not None:
            self.floating.destroy()
            self.floating = None
        for w in (self._card, self._hl, self._btn, self._copy, self._copy_src, self._retry,
                  self._alt, self._dot, self._word):
            w.destroy()

    # -- 内部 --
    def _metrics(self, st):
        dpi = st["dpi"]
        s = dpi / 96.0
        font_px = round(st["font_pt"] * dpi / 72)
        return s, font_px, round(APPEARANCE["width"] * s) - 2 * round(14 * s)

    def _choose_side(self):
        """按预估的最终高度决定气泡贴在哪：段落下方、上方，还是鼠标旁边。"""
        st = self._state
        if APPEARANCE["side"] != "auto":
            return APPEARANCE["side"]
        left, top, right, bottom = st["mon"]
        s, font_px, content_w = self._metrics(st)
        chars_per_line = max(8.0, content_w / float(font_px))
        lines = int(len(st["original"]) * 0.45 / chars_per_line) + 1
        est = lines * round(font_px * 1.6) + round(24 * s) + 2 * round(14 * s) + round(8 * s)
        gap = round(16 * s)
        x0, y0, x1, y1 = st["rect"]
        if y1 + gap + est <= bottom:
            return "below"
        if y0 - gap - est >= top:
            return "above"
        return "cursor"

    def _render(self, animation=False):
        st = self._state
        if st is None:
            return
        try:
            left, top, right, bottom = st["mon"]
            dpi = st["dpi"]
            s, font_px, _ = self._metrics(st)
            max_h = int((bottom - top) * 0.45)
            hover = st.get("hover")
            age, result_age = _motion_age(st, time.monotonic()) if "born" in st else (1., None)
            x0, y0, x1, y1 = st["rect"]
            # 在段落右端悬停时，短句气泡随鼠标向右移，尾巴仍指向取词点。
            anchor = max(x0, min(x1, st["cursor"][0]))
            pointer = anchor - x0 if st["side"] != "cursor" else 0
            img, margin, (w, h), positions = render_card(
                st["text"], st["original"] if st["show_original"] else "",
                st["status"], st["error"], font_px, max_h, dpi,
                side=st["side"], pointer=pointer, hover=hover, age=age, result_age=result_age)

            gap = round(16 * s)
            if st["side"] == "below":
                x, y = x0, y1 + gap
            elif st["side"] == "above":
                x, y = x0, y0 - gap - h
            else:
                x, y = st["cursor"][0] + round(18 * s), st["cursor"][1] + round(22 * s)
            if st["side"] != "cursor":
                x = max(x, anchor - w + round(36*s))
            x = min(max(x, left + margin), right - w - margin)
            y = min(max(y, top + margin), bottom - h - margin)

            if not animation:
                # 段落高亮（裁到屏幕内）
                hx0, hy0 = max(left, x0 - 4), max(top, y0 - 4)
                hx1, hy1 = min(right, x1 + 4), min(bottom, y1 + 4)
                if hx1 - hx0 > 8 and hy1 - hy0 > 8:
                    himg, hm = render_highlight(hx1 - hx0, hy1 - hy0, dpi)
                    self._hl_last = (himg, hx0 - hm, hy0 - hm)
                    if not self._capturing:
                        self._hl.update(himg, hx0 - hm, hy0 - hm)
                else:
                    self._hl.hide()

            offset = round(_float_offset(age, result_age)*s)
            if hover is None:
                y += -offset if st["side"] == "above" else offset
                y = min(max(y, top + margin), bottom - h - margin)
            if age < .15:
                img.putalpha(img.getchannel("A").point(lambda a: a*(.48+.52*age/.15)))
            win = (x - margin, y - margin)
            # 只改变等待小泡或秒数时，复用已有的工具栏和原文高亮。
            layout = (win, w, h, hover)
            if animation:
                self._card.update(img, *win, preserve_order=True)
                if st.get("layout") == layout:
                    return
            else:
                self._card.update(img, *win)
            st["layout"] = layout
            theme, family = _theme(), _family()
            self._place_button(self._btn, positions["original"],
                               render_button(st["show_original"], dpi, "原文", theme, family, hover == "original"), win)
            self._place_button(self._copy, positions["copy"],
                               render_copy_button(st.get("copied"), dpi, theme, family, hover == "copy"), win)
            self._place_button(self._copy_src, positions["copy_original"],
                               render_button(False, dpi, "复制原文", theme, family, hover == "copy_original"), win)
            self._place_button(self._retry, positions["retry"],
                               render_button(False, dpi, "重试", theme, family, hover == "retry"), win)
            self._place_button(self._alt, positions["alt"],
                               render_button(False, dpi, "换模型", theme, family, hover == "alt"), win)
        except Exception:
            log.exception("绘制气泡失败")

    @staticmethod
    def _place_button(window, pos, rendered, origin):
        img, m = rendered
        window.update(img, origin[0] + pos[0] - m, origin[1] + pos[1] - m)

    # -- 随行小圆点 --
    def set_dot(self, x, y, visible):
        if self._capturing:
            return                           # 正在截图识别：别把小圆点画回去
        if not visible:
            if self._dot_visible:
                self._dot.hide()
                self._dot_visible = False
                self._dot_at = None
            return
        if self._dot_visible and self._dot_at == (x, y):
            return
        try:
            _, _, _, _, dpi = winapi.monitor_at(x, y)
            img, m = render_dot(dpi)
            s = dpi / 96.0
            pos = (x + round(12 * s) - m, y + round(16 * s) - m)
            self._dot.update(img, *pos)
            self._dot_last = (img, pos[0], pos[1])
            self._dot_visible = True
            self._dot_at = (x, y)
        except Exception:
            log.exception("绘制小圆点失败")
