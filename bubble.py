# -*- coding: utf-8 -*-
"""气泡、段落高亮、原文按钮、随行小圆点、单词解释气泡：全部是用位图绘制的置顶小窗口。"""
import logging
import re
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import winapi

log = logging.getLogger("transbubble")

MINT = (88, 101, 242)             # 主强调色，和主页保持一致
INK = (31, 38, 51)
GRAY = (102, 112, 133)
LIGHT = (228, 231, 240)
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
        "line": LIGHT, "error": RED,
        "btn_fill": (246, 248, 250, 255), "btn_outline": LIGHT, "btn_text": GRAY,
        "source_fill": (248, 250, 252, 255), "translation_fill": (244, 245, 255, 255),
    },
    "dark": {
        "card": (32, 36, 42, 253), "border": (62, 70, 80), "text": (228, 232, 237),
        "muted": (160, 170, 180), "line": (62, 70, 80), "error": (248, 113, 113),
        "btn_fill": (48, 54, 62, 255), "btn_outline": (80, 88, 98),
        "btn_text": (200, 208, 216),
        "source_fill": (39, 45, 54, 255), "translation_fill": (43, 50, 83, 255),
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
def _card_bg(width, height, margin, dpi, theme=None):
    theme = theme if theme in THEMES else _theme()
    colors = THEMES[theme]
    radius = max(4, round(12 * dpi / 96))
    size = (width + 2 * margin, height + 2 * margin)

    def draw_shadow(d, k):
        m, w, h = margin * k, width * k, height * k
        d.rounded_rectangle((m, m + 2 * k, m + w, m + h + 2 * k), radius=radius * k,
                            fill=(0, 0, 0, 64))

    def draw_card(d, k):
        m, w, h = margin * k, width * k, height * k
        d.rounded_rectangle((m, m, m + w - k, m + h - k), radius=radius * k,
                            fill=colors["card"], outline=colors["border"] + (255,), width=k)

    shadow = _supersampled(size, 3, draw_shadow)
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(1.0, 5 * dpi / 96)))
    return Image.alpha_composite(shadow, _supersampled(size, 3, draw_card))


@lru_cache(maxsize=128)
def render_button(active, dpi, label="原文", theme=None, family=None):
    """气泡上的小按钮（"原文" / "复制" / "复制原文" / "重试" / "换模型"）。active=True 表示激活态。"""
    s = dpi / 96.0
    theme = theme if theme in THEMES else _theme()
    colors = THEMES[theme]
    w, h, m = button_size(label, dpi, family) + (2,)
    font = get_font(round(11 * dpi / 72), family=family)
    if active:
        fill, outline, color = MINT + (255,), MINT + (255,), (255, 255, 255, 255)
    else:
        fill = colors["btn_fill"]
        outline = colors["btn_outline"] + (255,)
        color = colors["btn_text"] + (255,)

    def draw(d, k):
        d.rounded_rectangle((m * k, m * k, (m + w) * k - k, (m + h) * k - k),
                            radius=round(11 * s) * k, fill=fill, outline=outline, width=k)

    img = _supersampled((w + 2 * m, h + 2 * m), 3, draw)
    d = ImageDraw.Draw(img)
    d.text((m + w / 2, m + h / 2), label, font=font, fill=color, anchor="mm")
    return img, m


def button_size(label, dpi, family=None):
    """按钮的 (宽, 高)：文字长的按钮自动加宽。"""
    s = dpi / 96.0
    h = round(24 * s)
    font = get_font(round(11 * dpi / 72), family=family)
    text_w = int(get_measure(font).width(label))
    return max(round(50 * s), text_w + round(18 * s)), h


def render_copy_button(active, dpi, theme=None, family=None):
    """气泡上的"复制"按钮；刚复制完显示"已复制"（active=True）。"""
    return render_button(bool(active), dpi, "已复制" if active else "复制", theme, family)


@lru_cache(maxsize=6)
def render_highlight(w, h, dpi):
    s = dpi / 96.0
    m = 2

    def draw(d, k):
        d.rounded_rectangle((m * k, m * k, (m + w) * k - k, (m + h) * k - k),
                            radius=max(2, round(6 * s)) * k, fill=MINT + (34,),
                            outline=MINT + (120,), width=k)

    return _supersampled((w + 2 * m, h + 2 * m), 2, draw), m


@lru_cache(maxsize=4)
def render_dot(dpi):
    s = dpi / 96.0
    r, m = max(3, round(5 * s)), 2

    def draw(d, k):
        d.ellipse((m * k, m * k, (m + 2 * r) * k, (m + 2 * r) * k), fill=MINT + (200,),
                  outline=(255, 255, 255, 230), width=k)

    return _supersampled((2 * r + 2 * m, 2 * r + 2 * m), 4, draw), m


def render_card(text, original, status, error, font_px, max_h, dpi, theme=None, family=None):
    """画气泡。返回 (图片, 阴影边距, (宽, 高), 按钮位置字典)。

    按钮位置：{"original", "copy", "copy_original", "retry", "alt"}，坐标相对图片左上角。
    """
    s = dpi / 96.0
    theme = theme if theme in THEMES else _theme()
    family = family or _family()
    colors = THEMES[theme]
    pad, gap = round(14 * s), round(8 * s)
    max_w = round(APPEARANCE["width"] * s)
    content_w = max_w - 2 * pad
    f_main = get_font(font_px, family=family)
    f_small = get_font(round(font_px * 0.82), family=family)
    m_main, m_small = get_measure(f_main), get_measure(f_small)
    line_h = round(font_px * 1.6)
    small_h = round(font_px * 0.82 * 1.55)
    btn_gap = round(6 * s)
    btn_w, btn_h = button_size("原文", dpi, family)
    copy_w, _ = button_size("已复制", dpi, family)
    copy_src_w, _ = button_size("复制原文", dpi, family)
    retry_w, _ = button_size("重试", dpi, family)
    alt_w, _ = button_size("换模型", dpi, family)
    buttons_w = btn_w + copy_w + copy_src_w + retry_w + alt_w + btn_gap * 4
    header_h = small_h + round(4 * s) + btn_h

    o_lines = wrap_text(original, m_small, content_w) if original else []
    if len(o_lines) > 6:
        o_lines = o_lines[:6]
        o_lines[-1] = m_small.fit(o_lines[-1] + " …", content_w)
    orig_h = len(o_lines) * small_h + gap + 1 + gap if o_lines else 0

    if not text and not error:
        text = "…"                               # 译文还没到：占个位
    t_lines = wrap_text(text, m_main, content_w)
    room = max_h - 2 * pad - header_h - gap - orig_h
    max_lines = max(3, room // line_h)
    if len(t_lines) > max_lines:
        t_lines = t_lines[:max_lines]
        t_lines[-1] = m_main.fit(t_lines[-1] + " …", content_w)

    status = m_small.fit(status, content_w)
    inner = max([m_main.width(ln) for ln in t_lines] + [m_small.width(ln) for ln in o_lines]
                + [m_small.width(status), buttons_w, round(170 * s)])
    width = min(max_w, max(int(inner) + 2 * pad + 1, buttons_w + 2 * pad + 1))
    height = pad + header_h + gap + orig_h + len(t_lines) * line_h + pad

    margin = round(12 * s)
    img = _card_bg(width, height, margin, dpi, theme).copy()
    d = ImageDraw.Draw(img)
    x0 = margin + pad
    y = margin + pad
    d.text((x0, y), status, font=f_small,
           fill=(colors["error"] if error else colors["muted"]) + (255,))
    btn_y = y + small_h + round(4 * s)
    y = btn_y + btn_h + gap
    content_right = margin + width - pad
    if o_lines:
        d.rounded_rectangle((x0 - round(6 * s), y - round(5 * s),
                             content_right + round(6 * s),
                             y + len(o_lines) * small_h + round(5 * s)),
                            radius=round(7 * s), fill=colors["source_fill"])
    for ln in o_lines:
        d.text((x0, y), ln, font=f_small, fill=colors["muted"] + (255,))
        y += small_h
    if o_lines:
        d.line((x0, y, margin + width - pad, y), fill=colors["line"] + (255,))
        y += 1 + gap
    if t_lines:
        d.rounded_rectangle((x0 - round(6 * s), y - round(5 * s),
                             content_right + round(6 * s),
                             y + len(t_lines) * line_h + round(5 * s)),
                            radius=round(7 * s),
                            fill=(colors["source_fill"] if error else colors["translation_fill"]))
    for ln in t_lines:
        d.text((x0, y), ln, font=f_main, fill=colors["text"] + (255,))
        y += line_h

    right = margin + width - round(8 * s)
    btn_pos = (right - btn_w, btn_y)
    copy_pos = (btn_pos[0] - btn_gap - copy_w, btn_y)
    copy_src_pos = (copy_pos[0] - btn_gap - copy_src_w, btn_y)
    retry_pos = (copy_src_pos[0] - btn_gap - retry_w, btn_y)
    alt_pos = (retry_pos[0] - btn_gap - alt_w, btn_y)
    positions = {
        "original": btn_pos, "copy": copy_pos, "copy_original": copy_src_pos,
        "retry": retry_pos, "alt": alt_pos,
    }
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
    label_gap = round(4 * s)

    # 拆成一行行：带标签的行，标签单独画成灰色；音标用能显示音标符号的字体
    body = []                      # (标签或 None, 文字, 字体)
    for raw in (text or "").splitlines():
        raw = raw.strip().lstrip("-*#• ").strip()
        if not raw:
            continue
        m = WORD_LABEL.match(raw)
        if m:
            label, content = m.group(1) + "：", m.group(2).strip()
            font = f_ipa if m.group(1) == "音标" else f_body
            first = True
            for ln in wrap_text(content, get_measure(font),
                                content_w - m_label.width(label) - label_gap):
                body.append((label if first else None, ln, font))
                first = False
        else:
            for ln in wrap_text(raw, m_body, content_w):
                body.append((None, ln, f_body))

    # 状态行：查询中 / 出错
    status_lines = []
    if error:
        status_lines = wrap_text(status, m_label, content_w)
    elif not body:
        status_lines = [status]

    room = max_h - 2 * pad - word_h - gap - len(status_lines) * line_h - (gap if status_lines else 0)
    max_lines = max(2, room // line_h)
    if len(body) > max_lines:
        body = body[:max_lines]
        body[-1] = (body[-1][0], get_measure(body[-1][2]).fit(body[-1][1] + " …", content_w),
                    body[-1][2])

    inner = max([m_word.width(word)]
                + [get_measure(f).width(ln) + (m_label.width(lb) + label_gap if lb else 0)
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
    d.text((x0, y), word, font=f_word, fill=colors["text"] + (255,))
    y += word_h
    d.line((x0, y, x0 + m_word.width(word), y), fill=MINT + (255,), width=max(1, round(2 * s)))
    y += gap
    for lb, ln, font in body:
        x = x0
        if lb:
            d.text((x, y + round(font_px * 0.1)), lb, font=f_label, fill=colors["muted"] + (255,))
            x += m_label.width(lb) + label_gap
        d.text((x, y), ln, font=font, fill=colors["text"] + (255,))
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
        self._render()

    def update(self, text, status, error=False):
        if self._state is None:
            return
        self._state.update(text=text, status=status, error=error)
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

    def over_own_ui(self, x, y):
        """鼠标是否在气泡按钮上（只有这些窗口接收点击）。"""
        return (self._btn.contains(x, y) or self._copy.contains(x, y)
                or self._copy_src.contains(x, y) or self._retry.contains(x, y)
                or self._alt.contains(x, y))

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
        if self.visible:
            for w in (self._card, self._btn, self._copy, self._copy_src, self._retry, self._alt):
                rects.append(w.rect)
        if self.word_visible:
            rects.append(self._word.rect)
        return rects

    def destroy(self):
        self._destroyed = True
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
        gap = round(10 * s)
        x0, y0, x1, y1 = st["rect"]
        if y1 + gap + est <= bottom:
            return "below"
        if y0 - gap - est >= top:
            return "above"
        return "cursor"

    def _render(self):
        st = self._state
        if st is None:
            return
        try:
            left, top, right, bottom = st["mon"]
            dpi = st["dpi"]
            s, font_px, _ = self._metrics(st)
            max_h = int((bottom - top) * 0.45)
            img, margin, (w, h), positions = render_card(
                st["text"], st["original"] if st["show_original"] else "",
                st["status"], st["error"], font_px, max_h, dpi)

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

            self._card.update(img, x - margin, y - margin)
            theme, family = _theme(), _family()
            win = (x - margin, y - margin)
            self._place_button(self._btn, positions["original"],
                               render_button(st["show_original"], dpi, "原文", theme, family), win)
            self._place_button(self._copy, positions["copy"],
                               render_copy_button(st.get("copied"), dpi, theme, family), win)
            self._place_button(self._copy_src, positions["copy_original"],
                               render_button(False, dpi, "复制原文", theme, family), win)
            self._place_button(self._retry, positions["retry"],
                               render_button(False, dpi, "重试", theme, family), win)
            self._place_button(self._alt, positions["alt"],
                               render_button(False, dpi, "换模型", theme, family), win)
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
