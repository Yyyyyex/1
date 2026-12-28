# -*- coding: utf-8 -*-
"""取词：先读控件文字（UI 自动化），读不到再截屏识别（Windows 自带 OCR）。"""
import asyncio
import logging
import os
import re
import statistics
import threading
import time
from collections import namedtuple

import winapi
import ocrlang
from PIL import Image

log = logging.getLogger("transbubble")

STUCK_SECONDS = 3.0          # 取词卡住超过这么久，就换一个线程
MAX_UIA_CHARS = 3500         # 读到的"段落"超过这个长度，说明对方没按段落分，先退到行再改用截图识别
OCR_LOCAL_HALF_W = 640       # 截图识别先截鼠标周围这一块（半宽），放大 2 倍更准也更快
OCR_LOCAL_HALF_H = 320
OCR_LOCAL_SCALE = 2.0

_WORD = re.compile(r"[^\W\d_]{2,}")     # 任意语言的连续字母词，用来数拉丁文字段落至少有几个词
_STOP_WORDS = frozenset("""a an the of to in on at is are was were be been being am and or for with as by
it its this that these those from not but have has had do does did will would can could should
shall may might must he she they we you i me my your his her their our us them him so if than then
when while which who whom whose what where how all any both each few more most other some such no
nor only own same too very s t""".split())


class Paragraph:
    """取到的一段文字。rect 是 (左, 上, 右, 下) 的屏幕坐标。"""

    __slots__ = ("text", "rect", "source", "lines")

    def __init__(self, text, rect, source, lines=()):
        self.text = text
        self.rect = tuple(int(v) for v in rect)
        self.source = source          # "uia" 或 "ocr"
        self.lines = list(lines)      # 截图识别时：这一段由哪些行组成


class Capture:
    """一次取词的结果：鼠标下的段落、单词，以及单词所在的那句话。"""

    __slots__ = ("paragraph", "word", "sentence", "word_rect")

    def __init__(self, paragraph=None, word=None, sentence=None, word_rect=None):
        self.paragraph = paragraph
        self.word = word
        self.sentence = sentence
        self.word_rect = None if word_rect is None else tuple(int(v) for v in word_rect)


def usable_capture(result, x, y, accept=None):
    """这次取词能不能直接用：要有段落、段落范围包含鼠标，并且通过调用方的可翻译校验。

    UIA 在网页上偶尔会读到鼠标旁边甚至整页的隐藏文字；只要拿到的结果不满足这些条件，
    就应继续尝试截图识别，而不是直接放弃。
    """
    para = getattr(result, "paragraph", None)
    if para is None:
        return False
    r = para.rect
    if not (r[0] - 10 <= x <= r[2] + 10 and r[1] - 10 <= y <= r[3] + 10):
        return False
    if accept is not None:
        try:
            if not accept(para):
                return False
        except Exception:
            return False
    return True


def _clipped_by_box(rect, box, screen, pad=4):
    """段落矩形是否贴到了局部截图框的边（贴屏幕边不算，那是没法再扩的边）。"""
    rx0, ry0, rx1, ry1 = rect
    bx0, by0, bx1, by1 = box
    sx0, sy0, sx1, sy1 = screen
    return ((rx0 <= bx0 + pad and bx0 > sx0 + pad)
            or (ry0 <= by0 + pad and by0 > sy0 + pad)
            or (rx1 >= bx1 - pad and bx1 < sx1 - pad)
            or (ry1 >= by1 - pad and by1 < sy1 - pad))


class _Line(namedtuple("_Line", "text x0 y0 x1 y1")):
    @property
    def w(self):
        return self.x1 - self.x0

    @property
    def h(self):
        return self.y1 - self.y0

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2.0


# ------------------------------------------------------------ 文本整理 ----
def _is_cjk(ch):
    """汉字、假名和全角标点：折行拼接时两边不用加空格。

    韩文（谚文）不在此列：韩文单词之间必须有空格，不能按中日文的规则去掉。
    """
    o = ord(ch)
    return (0x2E80 <= o <= 0x303F                  # 中日文标点、部首
            or 0x3040 <= o <= 0x31FF               # 假名、注音、片假名扩展
            or 0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF
            or 0xF900 <= o <= 0xFAFF
            or 0xFF00 <= o <= 0xFFEF              # 全角符号
            or 0x20000 <= o <= 0x2FA1F)


def squeeze_cjk_spaces(text):
    """Windows OCR 会把日文、中文逐字用空格隔开；这些空格不是原文，去掉。

    韩文单词间的空格是原文的一部分，保留。
    """
    out = []
    for i, ch in enumerate(text):
        if ch == " " and out and i + 1 < len(text) \
                and (_is_cjk(out[-1]) or _is_cjk(text[i + 1])):
            continue
        out.append(ch)
    return "".join(out)


def join_lines(parts):
    """把折行拼回一段：英文行之间加空格，行尾连字符去掉，中文之间不加。"""
    out = ""
    for part in parts:
        part = squeeze_cjk_spaces(part.strip())
        if not part:
            continue
        if not out:
            out = part
        elif out.endswith("-") and part[:1].islower():
            out = out[:-1] + part
        elif _is_cjk(out[-1]) or _is_cjk(part[0]):
            out += part
        else:
            out += " " + part
    return out


def clean_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    return join_lines(text.split("\n"))


# 同一种文字里区分具体语言的高频词（如 English / Français 都是拉丁字母）
_LANG_HINTS = {
    "English": set("""a an the and is are was were be been am of to in on at that it for with
        this you your yours he she they we i his her their our us them not but have has had do does
        did will would can could should from as by or if than then when which who what how all any
        there here about into over after before more most very so no yes""".split()),
    "Français": set("""le la les des est et un une du de que pour dans pas sur au aux ce cet cette
        qui avec vous nous il elle ils elles sont ont été être avoir mais ou où plus très comme fait
        par son sa ses leur leurs entre aussi bien sans""".split()),
    "Deutsch": set("""der die das den dem des und ist nicht ein eine einen einem einer mit von zu
        sich auf für werden wird auch als bei aus dass noch wie aber oder wenn kann müssen sein hat
        haben war sind wurde über nach unter zwischen""".split()),
    "Español": set("""el la los las de que y en un una es por para con no se del al lo como más
        pero sus le ya o este esta estos estas son está están fue ser tiene han hay muy también
        cuando donde sobre entre sin""".split()),
    "Português": set("""o a os as de que e do da em um uma para com não por se no na dos das como
        mais mas foi ao ele ela são está estão ser ter têm há muito também quando onde sobre entre
        sem seu sua seus suas""".split()),
    "Italiano": set("""il lo la i gli le di che e un una per con non da in del della dei delle si al
        come più ma sono anche nel nella questo questa quello quella essere avere ha hanno molto
        quando dove tra fra senza""".split()),
    "Nederlands": set("""de het een en van is dat op te in met voor niet zijn er aan ook maar om bij
        uit naar wordt kan hij zij wij ze ik je jij we ons hun dit deze die van was waren heeft
        hebben meer als over tussen zonder""".split()),
    "Polski": set("""i w nie na z do się jest że to jak ale po co tak za od przez dla są ten ta te
        być już czy go jego jej ich mnie ciebie nas was ma mają może bardzo tylko także kiedy gdzie
        przed pośród bez który która które""".split()),
    "Türkçe": set("""ve bir bu da de için ile ne çok daha olan gibi var ama en kadar sonra şey ben
        sen o biz siz değil mi mı mu mü için onun bunun şu her daha önce sonra üzere ancak veya
        olarak olduğu""".split()),
    "Tiếng Việt": set("""và của là có không được trong cho những các một với này đã để khi từ đến
        người thì làm cũng như nhưng ra vào phải về lại đó ở tại bởi vì nếu mà rất nhiều hơn những
        này kia ấy""".split()),
    "Bahasa Indonesia": set("""dan yang di ini itu dengan untuk tidak dari dalam akan pada juga
        saya kami kita ada adalah ke oleh bisa sudah atau karena sebagai lebih sangat telah belum
        harus dapat mereka dia ia nya pun agar supaya""".split()),
    "Русский": set("""и в не на что это с как по но он для из к у за от так же то все она было его
        если или быть при ещё бы мы вы они меня тебя нас вас мне тебе него её их этот эта эти
        который которая которые только уже можно нужно""".split()),
    "Українська": set("""і в не на що це з як по але він для із до у за від так ж то все вона було
        його якщо або бути при ще б ми ви вони мене тебе нас вас мені тобі нього її їх цей ця ці
        який яка які тільки вже можна потрібно""".split()),
}
# 某个语言特有的字母，用来区分西里尔字母里的俄语和乌克兰语
_LANG_CHARS = {"Українська": "іїєґ", "Русский": "ыэъё"}


def _language_scores(text):
    """统计高频词与特征字母得分，返回 (各语言得分, 单词数)。"""
    words = _WORD.findall((text or "").lower())
    scores = {}
    for lang, hints in _LANG_HINTS.items():
        n = sum(1 for w in words if w in hints)
        if n:
            scores[lang] = scores.get(lang, 0) + n
    for lang, chars in _LANG_CHARS.items():
        n = sum(1 for ch in (text or "").lower() if ch in chars)
        if n:
            scores[lang] = scores.get(lang, 0) + n * 2
    return scores, len(words)


def guess_language(text):
    """猜测一段文字是哪种语言（只在同一文字内区分用；猜不出返回 None）。"""
    scores, word_count = _language_scores(text)
    if not scores:
        return None
    best = max(scores, key=lambda k: scores[k])
    other = max([v for k, v in scores.items() if k != best] or [0])
    if scores[best] < 2 and word_count > 3:
        return None
    if other and scores[best] == other:      # 打平没法判断
        return None
    return best


def _preferred_pack_for_text(text, installed):
    """按文字猜语言并选出已安装的拉丁母语包；OCR 丢重音导致平票时只认有包的候选。"""
    guess = guess_language(text)
    preferred = (ocrlang.preferred_pack_for_language(guess, installed)
                 if guess else None)
    if preferred:
        return preferred
    scores, word_count = _language_scores(text)
    eligible = {}
    for lang, score in scores.items():
        if score < 2 and word_count > 3:
            continue
        pack = ocrlang.preferred_pack_for_language(lang, installed)
        if pack:
            eligible[lang] = score
    if not eligible:
        return None
    top = max(eligible.values())
    winners = [lang for lang, score in eligible.items() if score == top]
    if len(winners) != 1:
        return None
    return ocrlang.preferred_pack_for_language(winners[0], installed)


def is_translatable(text, target_lang="简体中文", min_words=4, source_lang=None):
    """值得翻译的段落：够长，不是译文语言本身；指定原文语言时还必须是对应文字。

    拉丁字母语言按"至少几个单词"算；中日韩等文字没有空格分词，按可见字符数算。
    source_lang 为 None/空/"自动识别" 时按文字种类自动判断；拉丁/西里尔文字里
    再按高频词猜具体语言（English 和 Français 都是拉丁字母，不能只看文字）。
    """
    t = (text or "").strip()
    if len(t) < 12:
        return False
    visible = [c for c in t if not c.isspace()]
    if not visible:
        return False
    script = ocrlang.dominant_script(t)
    if script is None:
        return False
    explicit = bool(source_lang and source_lang != "自动识别")
    if explicit:
        wanted = ocrlang.target_script(source_lang)
        if wanted and script != wanted:
            return False
        if source_lang == target_lang:
            return False
    else:
        tgt_script = ocrlang.target_script(target_lang)
        if script == tgt_script:
            if script in ("latin", "cyrillic"):
                guessed = guess_language(t)
                if guessed == target_lang:
                    return False
                if guessed is None:
                    # 猜不出时：拉丁文字默认当作英语（兼容旧行为），俄语/西里尔同理
                    if target_lang in ("English", "Русский"):
                        return False
            else:
                return False
    if script == "latin":
        letters = sum(1 for c in visible if ocrlang.char_script(c) == "latin")
        return letters / len(visible) >= 0.6 and len(_WORD.findall(t)) >= min_words
    return len(visible) >= max(12, min_words * 3)


def is_english(text, min_words=4):
    """旧名字：只判断英文段落（命令行排查和旧测试还在用）。"""
    return is_translatable(text, "简体中文", min_words) and ocrlang.dominant_script(text) == "latin"


# ------------------------------------------------------------ 单词整理 ----
def normalize_word(text):
    """把识别到的词整理成干净的单词；不是单词（标点、数字、虚词、中文等）就返回 None。"""
    if not text:
        return None
    w = text.strip().strip("\"'“”‘’.,;:!?()[]{}<>«»…—–-").replace("’", "'")
    if not 2 <= len(w) <= 40 or not w[0].isalpha():
        return None
    if not all(c.isalpha() or c in "'-" for c in w):
        return None
    if sum(1 for c in w if c.isascii() and c.isalpha()) < len(w) * 0.5:
        return None                          # 至少一半得是英文字母（排除中文）
    if w.lower() in _STOP_WORDS:
        return None
    return w


def sentence_at(text, offset, max_len=320):
    """取 text 里 offset 位置所在的那句话。"""
    if not text:
        return None
    offset = max(0, min(len(text), offset))
    start = 0
    for mark in (". ", "! ", "? "):
        i = text.rfind(mark, 0, offset)
        if i >= 0 and i + 2 > start:
            start = i + 2
    end = len(text)
    for mark in (". ", "! ", "? "):
        i = text.find(mark, offset)
        if 0 <= i < end:
            end = i + 1
    s = text[start:end].strip()
    return s[:max_len] if s else None


def find_word_offset(text, word, line_index=0, line_count=1, line_text=None):
    """估计 word 在段落 text 里的位置。

    优先用所在行的开头在段落里定位；不行就按行号比例估一个位置，取离它最近的一次出现。
    """
    if line_text:
        for n in (24, 16, 10):
            key = line_text[:n].strip()
            if len(key) < 4:
                break
            pos = text.find(key)
            if pos >= 0:
                j = line_text.find(word)
                return pos + (j if j >= 0 else 0)
    guess = int(len(text) * line_index / max(1, line_count))
    low, low_text = word.lower(), text.lower()
    best, best_d, start = None, None, 0
    while True:
        i = low_text.find(low, start)
        if i < 0:
            break
        d = abs(i - guess)
        if best_d is None or d < best_d:
            best, best_d = i, d
        start = i + 1
    return best if best is not None else guess


_HYPHENS = "-‐‑"                 # 连字符（不算破折号 – —）
_EDGE_PUNCT = "\"'“”‘’.,;:!?()[]{}<>«»…—–- \t"


def _bare(text):
    """去掉词两边沾着的标点和空白。"""
    return (text or "").strip().strip(_EDGE_PUNCT).replace("’", "'")


def extend_compound(text, word, offset):
    """word 在 text 的 offset 处；如果它是带连字符的复合词的一部分，就取整个复合词。

    读控件文字时 "rabbit-hole" 会被拆成 "rabbit" 和 "hole" 两个词。
    返回 (复合词, 前面多出来的字符数, 后面多出来的字符数)。
    """
    if offset is None or not word:
        return word, 0, 0
    end0 = offset + len(word)
    if text[offset:end0].lower() != word.lower():
        return word, 0, 0
    start, end = offset, end0
    while start >= 2 and text[start - 1] in _HYPHENS and text[start - 2].isalpha():
        i = start - 2
        while i > 0 and (text[i - 1].isalpha() or text[i - 1] == "'"):
            i -= 1
        start = i
    while end + 1 < len(text) and text[end] in _HYPHENS and text[end + 1].isalpha():
        j = end + 1
        while j < len(text) and (text[j].isalpha() or text[j] == "'"):
            j += 1
        end = j
    return text[start:end], offset - start, end - end0


def compound_word(text, raw, offset, rect):
    """整理鼠标下的词：虚词、标点、数字不算词；带连字符的复合词并成一个。

    返回 (单词或 None, 单词范围或 None)。
    """
    word = normalize_word(raw)
    compound, before, after = extend_compound(text, raw, offset)
    if compound != raw:
        full = normalize_word(compound)
        if full:
            if rect is not None and (before or after):
                avg = (rect[2] - rect[0]) / max(1, len(raw))     # 按平均字宽放宽范围
                rect = (rect[0] - before * avg, rect[1], rect[2] + after * avg, rect[3])
            return full, rect
    return word, (rect if word else None)


def _rects_from(floats):
    """UIA 的 GetBoundingRectangles 返回一串浮点数，每 4 个是一个矩形。"""
    floats = floats or ()
    rects = [(floats[i], floats[i + 1], floats[i] + floats[i + 2], floats[i + 1] + floats[i + 3])
             for i in range(0, len(floats) - 3, 4)]
    return [r for r in rects if r[2] - r[0] > 2 and r[3] - r[1] > 2]


def _line_index(rects, y):
    """y 落在第几行矩形里（按中心高度最近的那一行）。"""
    best, best_d = 0, None
    for i, r in enumerate(rects):
        d = abs((r[1] + r[3]) / 2.0 - y)
        if best_d is None or d < best_d:
            best, best_d = i, d
    return best


# ------------------------------------------------------- 读控件文字 --------
class UiaReader:
    """UI 自动化取词。必须在工作线程里创建和使用（COM 单元线程）。"""

    def __init__(self):
        import comtypes

        import uia_defs as U
        comtypes.CoInitializeEx()
        self._comtypes = comtypes
        self._U = U
        self._uia = comtypes.CoCreateInstance(
            U.CLSID_CUIAutomation, interface=U.IUIAutomation,
            clsctx=comtypes.CLSCTX_INPROC_SERVER)
        self._walker = self._uia.RawViewWalker
        self._pid = os.getpid()

    def _find_pattern(self, element):
        U = self._U
        cur = element
        for _ in range(8):
            if not cur:
                return None
            try:
                unk = cur.GetCurrentPattern(U.UIA_TextPatternId)
            except self._comtypes.COMError:
                unk = None
            if unk:
                return unk.QueryInterface(U.IUIAutomationTextPattern)
            cur = self._walker.GetParentElement(cur)
        return None

    def _read_word(self, pattern, x, y):
        """鼠标下的单词、它的范围，以及所在那一行的文字（用来在段落里定位）。"""
        U = self._U
        word = word_rect = line_text = None
        try:
            wr = pattern.RangeFromPoint(_point(x, y))
            if wr:
                wr.ExpandToEnclosingUnit(U.TextUnit_Word)
                word = _bare(wr.GetText(-1))      # 先不整理：带连字符的词要在段落里并回来
                rects = _rects_from(wr.GetBoundingRectangles())
                if word and rects:
                    word_rect = _union(rects)
                else:
                    word = None
        except Exception:
            word = None
        try:
            lr = pattern.RangeFromPoint(_point(x, y))
            if lr:
                lr.ExpandToEnclosingUnit(U.TextUnit_Line)
                line_text = (lr.GetText(-1) or "").strip()
        except Exception:
            line_text = None
        return word, word_rect, line_text

    def read(self, x, y):
        """返回鼠标位置下的段落、单词和单词所在的句子；读不到就是空结果。"""
        U = self._U
        element = self._uia.ElementFromPoint(_point(x, y))
        if not element:
            return Capture()
        if element.CurrentProcessId == self._pid:
            return Capture()                  # 自己的窗口
        if element.CurrentControlType == U.UIA_ImageControlTypeId:
            return Capture()                  # 图片里的字只能靠截图识别
        pattern = self._find_pattern(element)
        if pattern is None:
            return Capture()
        return self.read_pattern(pattern, x, y)

    def read_pattern(self, pattern, x, y):
        """已经拿到"文本模式"时：取 (x, y) 处的段落、单词和单词所在的句子。"""
        U = self._U
        rng = pattern.RangeFromPoint(_point(x, y))
        if not rng:
            return Capture()

        word, word_rect, line_text = self._read_word(pattern, x, y)

        rng.ExpandToEnclosingUnit(U.TextUnit_Paragraph)
        text = rng.GetText(-1)
        rects = _rects_from(rng.GetBoundingRectangles())
        if not text or len(text) > MAX_UIA_CHARS or not rects:
            # 网页把整章塞进一个“段落”或没有段落矩形时，退回鼠标所在的这一行
            rng = pattern.RangeFromPoint(_point(x, y))
            if rng:
                rng.ExpandToEnclosingUnit(U.TextUnit_Line)
                text = rng.GetText(-1)
                rects = _rects_from(rng.GetBoundingRectangles())
                line_text = (text or "").strip()
        if not text or len(text) > MAX_UIA_CHARS or not rects:
            return Capture()
        para = Paragraph(clean_text(text), _union(rects), "uia")
        sentence = None
        if word:
            cy = (word_rect[1] + word_rect[3]) / 2.0 if word_rect else y
            offset = find_word_offset(para.text, word, _line_index(rects, cy), len(rects), line_text)
            sentence = sentence_at(para.text, offset)
            word, word_rect = compound_word(para.text, word, offset, word_rect)
        return Capture(para, word, sentence, word_rect)


def _point(x, y):
    from ctypes.wintypes import tagPOINT
    return tagPOINT(int(x), int(y))


def _union(rects):
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


# --------------------------------------------------------- 截图识别 --------
def _ocr_result_score(pack_name, text):
    """给某个识别包的结果打分：文字匹配、该语言的重音字母、繁简用字都算进去。

    原来的 script_score 只认文字种类：希腊语/乌克兰语被英语包转写成拉丁乱码时，
    字符数反而更多，分数会压过正确结果；法语/西班牙语等同为拉丁字母也区分不出。
    """
    score = ocrlang.script_score(pack_name, text)
    if not text or not text.strip():
        return 0.0
    pack = ocrlang.PACK_BY_NAME.get(pack_name)
    if pack is None:
        return score
    dom = ocrlang.dominant_script(text)
    if pack.script != "latin" and dom == pack.script:
        # 非拉丁文字的结果就是它自己的文字：必须压过英语包的拉丁转写乱码
        score *= 2.0
    if pack.script == "latin":
        lang = ocrlang.pack_language(pack_name)
        specials = ocrlang.LANG_SPECIAL.get(lang, "")
        if specials:
            for ch in text:
                if ocrlang.char_script(ch) == "latin" and ord(ch) > 127:
                    if ch in specials or ch.lower() in specials:
                        score += 1.0
                    else:
                        score -= 0.8       # 混入别家重音字母（如西语里的 ä）
        if lang and guess_language(text) == lang:
            score += 0.5
    elif pack.script == "han":
        if pack_name in ("zh-TW", "zh-HK"):
            score += sum(1 for ch in text if ch in ocrlang.HAN_TRADITIONAL) * 0.5
            score -= sum(1 for ch in text if ch in ocrlang.HAN_SIMPLIFIED) * 0.5
        elif pack_name == "zh-CN":
            score += sum(1 for ch in text if ch in ocrlang.HAN_SIMPLIFIED) * 0.5
            score -= sum(1 for ch in text if ch in ocrlang.HAN_TRADITIONAL) * 0.5
    return score


def _native_ratio(script, text):
    """结果里属于该语言包自己文字（日文含汉字）的字母比例。

    只用 dominant_script 判断早停不够：俄语包读希腊语时也会吐出占多数的西里尔乱码，
    所以还要求几乎没有混入别的文字。
    """
    letters = native = 0
    for ch in text or "":
        s = ocrlang.char_script(ch)
        if s is None and not ch.isalpha():
            continue
        letters += 1
        if script == "kana":
            if s in ("kana", "han"):
                native += 1
        elif s == script:
            native += 1
    return native / letters if letters else 0.0


def _latin_plausible(text):
    """拉丁文字结果像不像正常句子：非拉丁文字的拉丁转写常混入数字、括号、词中大写。"""
    tokens = []
    for raw in (text or "").split():
        tok = raw.strip("\"'“”‘’.,;:!?()[]{}<>«»…—–-")
        if tok:
            tokens.append(tok)
    if len(tokens) < 3:
        return False
    bad = 0
    for tok in tokens:
        core = tok.replace("'", "").replace("’", "").replace("-", "")
        if not core or any(ch.isdigit() for ch in core):
            bad += 1
            continue
        if not all(ch.isalpha() for ch in core):
            bad += 1
            continue
        rest = core[1:]
        if rest and not rest.islower() and not (core.isupper() and len(core) <= 4):
            bad += 1
    return bad <= int(len(tokens) * 0.15)


def _result_text(lines):
    """把 OCR 的各行拼成一段文字；换行分隔，避免相邻行的词粘在一起影响语言判断。"""
    return "\n".join((item[0] or "") for item in lines)


def _pack_result_credible(pack_name, text):
    """某个语言包的结果是否像它自己的文字，可信到可以直接结束自动选包。"""
    if not text or not text.strip():
        return False
    pack = ocrlang.PACK_BY_NAME.get(pack_name)
    if pack is None:
        return False
    script = pack.script
    if script == "latin":
        return _latin_plausible(text)
    if ocrlang.dominant_script(text) != script:
        return False
    if _native_ratio(script, text) < 0.9:
        return False
    if script == "kana":
        # 韩文被日语包误读时，可能吐出少量假名+大量汉字/片假名（native_ratio 仍可到 0.77+）；
        # 真正日文段落通常有足够比例的平假名（助词/词尾）。
        letters = sum(1 for ch in text
                      if ocrlang.char_script(ch) is not None or ch.isalpha())
        hira = sum(1 for ch in text if 0x3040 <= ord(ch) <= 0x309F)
        if letters and hira / letters < 0.05:
            return False
    return True


class OcrReader:
    """Windows 自带 OCR（WinRT）。

    lang="auto" 时自动判断：每种文字挑一个已安装的识别包各读一遍，选结果最像自己
    那种文字的；也可以传语言包名（例如 "ja-JP"）固定使用某一个。
    """

    def __init__(self, lang="auto"):
        self.requested = lang or "auto"
        self.engine = None
        self.lang = ""
        self._engines = {}
        self._loop = None
        self._last_pack = None       # 上次成功识别用的包：同语言再次悬停只跑一个引擎

    def _engine_for(self, pack_name):
        """取某个语言包的识别引擎（第一次用到时才创建）。"""
        if pack_name in self._engines:
            return self._engines[pack_name]
        from winsdk.windows.globalization import Language
        from winsdk.windows.media.ocr import OcrEngine
        engine = None
        for tag in ocrlang.engine_tags_for_pack(pack_name):
            try:
                if OcrEngine.is_language_supported(Language(tag)):
                    engine = OcrEngine.try_create_from_language(Language(tag))
                    if engine:
                        break
            except Exception:
                continue
        if engine is not None:
            self._engines[pack_name] = engine
        return engine

    def _pack_names(self):
        if self.requested != "auto" and self.requested in ocrlang.installed_names():
            # 固定包能创建出引擎就只用它；装是装上了但引擎建不出来时，退回自动候选
            if self._engine_for(self.requested) is not None:
                return [self.requested]
        return ocrlang.auto_pack_names()

    def _get_engine(self):
        """兼容旧调用：返回当前要用的第一个引擎。"""
        if self.engine is None:
            for name in self._pack_names():
                engine = self._engine_for(name)
                if engine:
                    self.engine, self.lang = engine, name
                    break
        if self.engine is None:
            raise RuntimeError("系统没有可用的 OCR 识别包")
        return self.engine

    def describe(self):
        """给设置窗口看的：当前怎么识别、装了哪些识别包。"""
        try:
            tags = ocrlang.available_tags()
            installed = ocrlang.installed_names(tags)
            if not installed:
                return "不可用（系统没有安装 OCR 识别包）"
            summary = ocrlang.installed_summary(tags)
            if self.requested != "auto" and self.requested in installed:
                pack = ocrlang.PACK_BY_NAME[self.requested]
                return "固定使用 %s；%s" % (pack.label, summary)
            return "自动判断；%s" % summary
        except Exception as e:
            return "不可用（%s）" % e

    def read(self, x, y, exclude_rects=(), accept=None):
        """取鼠标下的段落、单词和句子。先识别鼠标周围一块并放大，失败再识别整块屏幕。

        exclude_rects 里的矩形（自己的气泡）不算；accept(para) 用来判断结果是否值得翻译。
        """
        left, top, right, bottom, _ = winapi.monitor_at(x, y)
        local_box = (max(left, x - OCR_LOCAL_HALF_W), max(top, y - OCR_LOCAL_HALF_H),
                     min(right, x + OCR_LOCAL_HALF_W), min(bottom, y + OCR_LOCAL_HALF_H))
        local = self._read_box(x, y, exclude_rects, local_box, OCR_LOCAL_SCALE)
        if usable_capture(local, x, y, accept):
            return local
        # 局部已经找到包含鼠标且没被局部框裁断的段落；若只是 accept 不要
        # （译文语言/字数不够），整屏 OCR 通常还是同一段，徒增一轮耗时，直接返回。
        if local.paragraph is not None \
                and usable_capture(Capture(local.paragraph), x, y, None) \
                and not _clipped_by_box(local.paragraph.rect, local_box,
                                        (left, top, right, bottom)):
            return local
        full = self._read_box(x, y, exclude_rects, (left, top, right, bottom),
                              ocr_scale(right - left))
        if usable_capture(full, x, y, accept):
            return full
        if full.paragraph is not None and local.paragraph is None:
            return full
        return local if local.paragraph is not None else full

    def _read_box(self, x, y, exclude_rects, box, scale):
        left, top, right, bottom = box
        image = winapi.grab_screen(box)
        if scale > 1.0:                         # 小屏幕上的字太小：放大一点再识别，准得多
            image = image.resize((max(1, int(image.width * scale)),
                                  max(1, int(image.height * scale))), Image.LANCZOS)
        recognized = self._recognize_best(image)
        lines, words = [], []
        for text, x0, y0, x1, y1, raw_words in recognized:
            line = _Line(text, left + x0 / scale, top + y0 / scale,
                         left + x1 / scale, top + y1 / scale)
            if _inside_any(exclude_rects, line):
                continue
            lines.append(line)
            for wt, wx0, wy0, wx1, wy1 in raw_words:
                words.append((wt, left + wx0 / scale, top + wy0 / scale,
                              left + wx1 / scale, top + wy1 / scale))
        para = group_paragraph(lines, x, y)
        word, word_rect, sentence = _word_at(words, x, y, para)
        return Capture(para, word, sentence, word_rect)

    def _pick_best(self, best, name, engine, lines):
        text = _result_text(lines)
        score = _ocr_result_score(name, text)
        if best is None or score > best[0] + 1e-9:
            return (score, name, engine, lines)
        if abs(score - best[0]) <= 1e-9:
            # 同分时优先语言包对应的语种（比如意大利语包把 Il 认对，英语包认成 II）
            lang = ocrlang.pack_language(name)
            old_lang = ocrlang.pack_language(best[1])
            if lang and old_lang != lang and guess_language(text) == lang:
                return (score, name, engine, lines)
        return best

    def _finish(self, best):
        _, name, engine, recognized = best
        self.engine, self.lang = engine, name
        self._last_pack = name
        return recognized

    def _retry_latin_preferred(self, best, tried, installed, image):
        """并发批次里若拉丁包（通常是 en-US）胜出，按猜测语言补试其母语包。"""
        if best is None:
            return best
        _, name, engine, current = best
        pack = ocrlang.PACK_BY_NAME.get(name)
        if pack is None or pack.script != "latin":
            return best
        text = _result_text(current)
        preferred = _preferred_pack_for_text(text, installed)
        if not preferred or preferred == name or preferred in tried:
            return best
        pengine = self._engine_for(preferred)
        if pengine is None:
            return best
        tried.add(preferred)
        pcurrent = list(self._recognize(pengine, image))
        ptext = _result_text(pcurrent)
        p_ok = _pack_result_credible(preferred, ptext)
        first_ok = _pack_result_credible(name, text)
        if p_ok and first_ok:
            return self._pick_best(best, preferred, pengine, pcurrent)
        if p_ok:
            return self._pick_best(None, preferred, pengine, pcurrent)
        return best

    def _retry_traditional(self, best, tried, installed, image):
        """zh-CN 结果里出现繁体字时，补试繁体包并取分数更高的结果。"""
        if best is None or best[1] != "zh-CN":
            return best
        text = _result_text(best[3])
        if not any(ch in ocrlang.HAN_TRADITIONAL for ch in text):
            return best
        tw = ocrlang.preferred_pack_for_language("繁体中文", installed)
        if not tw or tw in tried:
            return best
        engine = self._engine_for(tw)
        if engine is None:
            return best
        tried.add(tw)
        current = list(self._recognize(engine, image))
        return self._pick_best(best, tw, engine, current)

    def _recognize_best(self, image):
        names = self._pack_names()
        if not names:
            raise RuntimeError("系统没有可用的 OCR 识别包")
        fixed = (self.requested != "auto" and len(names) == 1
                 and names[0] == self.requested)
        auto = not fixed
        installed = set(ocrlang.installed_names())
        names = list(dict.fromkeys(names))
        if auto and self._last_pack \
                and self._last_pack in installed \
                and self._engine_for(self._last_pack) is not None:
            # 刚翻译过同语言：把上次成功的包放第一，命中就单引擎返回
            names = [self._last_pack] + [n for n in names if n != self._last_pack]

        tried = set()
        best = None
        first = None
        rest_names = []
        for idx, name in enumerate(names):
            engine = self._engine_for(name)
            if engine is None:
                continue
            tried.add(name)
            first = (name, engine)
            rest_names = names[:idx] + names[idx + 1:]
            break
        if first is None:
            raise RuntimeError("系统没有可用的 OCR 识别包")

        name, engine = first
        try:
            current = list(self._recognize(engine, image))
        except Exception as e:
            # 单个语言包识别失败不该让整次取词失败：固定包没有别的候选，直接报错；
            # 自动模式继续让其余语言包并发识别，全部失败时下面会统一报错。
            log.warning("OCR 语言包 %s 识别失败：%r", name, e)
            if not auto:
                raise RuntimeError("OCR 识别失败（%s）：%r" % (name, e)) from e
            current = []
        if current:
            best = self._pick_best(best, name, engine, current)
        if not auto:
            return self._finish(best)

        text = _result_text(current)
        pack = ocrlang.PACK_BY_NAME.get(name)
        if current and pack is not None:
            if pack.script == "latin":
                preferred = _preferred_pack_for_text(text, installed)
                first_ok = _pack_result_credible(name, text)
                if preferred and preferred != name and preferred not in tried:
                    pengine = self._engine_for(preferred)
                    if pengine is not None:
                        tried.add(preferred)
                        pcurrent = list(self._recognize(pengine, image))
                        ptext = _result_text(pcurrent)
                        p_ok = _pack_result_credible(preferred, ptext)
                        if p_ok and first_ok:
                            best = self._pick_best(best, preferred, pengine, pcurrent)
                            return self._finish(best)
                        if p_ok:
                            # 首个结果不像正常句子（乱码），以可信的目标语言包为准
                            best = self._pick_best(None, preferred, pengine, pcurrent)
                            return self._finish(best)
                        best = self._pick_best(best, preferred, pengine, pcurrent)
                if first_ok:
                    # 猜测不可用/目标包也不可信时，可信的拉丁结果仍可直接返回
                    return self._finish((best[0], name, engine, current))
                # 拉丁转写乱码（原文是希腊语/西里尔字母/韩文等）：继续并发试别的文字
            else:
                if _pack_result_credible(name, text):
                    best = self._retry_traditional(best, tried, installed, image)
                    return self._finish(best)

        # 首选不可信：其余语言包并发识别（WinRT OCR 在后台线程同一事件循环里可并行），
        # 全部按分数选最高，避免串行排队和单一早停条件误判。
        remaining = []
        engines = {}
        for n in rest_names:
            if n in tried:
                continue
            e = self._engine_for(n)
            if e is None:
                continue
            tried.add(n)
            engines[n] = e
            remaining.append((n, e))
        if remaining:
            for n, lines in self._recognize_batch(remaining, image):
                e = engines.get(n)
                if e is None:
                    continue
                best = self._pick_best(best, n, e, lines)
        best = self._retry_latin_preferred(best, tried, installed, image)
        best = self._retry_traditional(best, tried, installed, image)
        if best is None:
            raise RuntimeError("系统没有可用的 OCR 识别包")
        return self._finish(best)

    def _recognize_batch(self, pairs, image):
        """并发识别多个语言包；单个包失败只跳过它，不影响其余结果。"""
        if not pairs:
            return []
        if len(pairs) == 1:
            name, engine = pairs[0]
            try:
                return [(name, list(self._recognize(engine, image)))]
            except Exception as e:
                log.warning("OCR 语言包 %s 识别失败：%r", name, e)
                return []
        if self._loop is None:
            self._loop = asyncio.new_event_loop()

        async def run_all():
            return await asyncio.gather(
                *(self._recognize_async(engine, image) for _, engine in pairs),
                return_exceptions=True)

        try:
            results = self._loop.run_until_complete(run_all())
        except Exception as e:
            log.warning("并行 OCR 失败，改为逐个识别：%r", e)
            results = []
            for name, engine in pairs:
                try:
                    results.append(list(self._recognize(engine, image)))
                except Exception as err:
                    results.append(err)
        out = []
        for (name, _engine), res in zip(pairs, results):
            if isinstance(res, BaseException):
                log.warning("OCR 语言包 %s 识别失败：%r", name, res)
                continue
            out.append((name, list(res)))
        return out

    def _recognize(self, engine, image):
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
        return self._loop.run_until_complete(self._recognize_async(engine, image))

    @staticmethod
    async def _recognize_async(engine, image):
        from PIL import Image
        from winsdk.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winsdk.windows.security.cryptography import CryptographicBuffer

        rgba = image.convert("RGBA")
        r, g, b, a = rgba.split()
        data = Image.merge("RGBA", (b, g, r, a)).tobytes()
        buffer = CryptographicBuffer.create_from_byte_array(data)
        # 最后一个参数（行跨距）传 0：由系统按宽度计算
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buffer, BitmapPixelFormat.BGRA8, image.width, image.height, 0)
        result = await engine.recognize_async(bitmap)
        out = []
        for line in result.lines:
            words = list(line.words)
            if not words:
                continue
            rects = [w.bounding_rect for w in words]
            x0 = min(r.x for r in rects)
            y0 = min(r.y for r in rects)
            x1 = max(r.x + r.width for r in rects)
            y1 = max(r.y + r.height for r in rects)
            text = (line.text or "").strip()
            if text:
                raw_words = [(w.text or "", r.x, r.y, r.x + r.width, r.y + r.height)
                             for w, r in zip(words, rects)]
                out.append((text, x0, y0, x1, y1, raw_words))
        return out


def read_region(rect, ocr_lang="auto", accept=None):
    """框选截图翻译：截取屏幕矩形并识别其中的文字，返回 Capture。

    和 OcrReader.read 不同，这里不找鼠标下的段落，而是把整个选区里识别出的行
    按从上到下、从左到右排序后拼起来；行距明显变大的地方当作换段。
    """
    x0, y0, x1, y1 = (int(v) for v in rect)
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return Capture()
    try:
        image = winapi.grab_screen((x0, y0, x1, y1))
    except OSError as e:
        log.warning("框选截图失败：%r", e)
        return Capture()
    scale = ocr_scale(x1 - x0)
    if scale > 1.0:
        image = image.resize((max(1, int(image.width * scale)),
                              max(1, int(image.height * scale))), Image.LANCZOS)
    reader = OcrReader(ocr_lang)
    try:
        recognized = reader._recognize_best(image)
    except Exception as e:
        log.warning("框选截图识别失败：%r", e)
        return Capture()
    lines = []
    for text, lx0, ly0, lx1, ly1, _words in recognized:
        text = (text or "").strip()
        if not text:
            continue
        lines.append(_Line(text, x0 + lx0 / scale, y0 + ly0 / scale,
                           x0 + lx1 / scale, y0 + ly1 / scale))
    if not lines:
        return Capture()
    lines.sort(key=lambda ln: (ln.cy, ln.x0))
    heights = sorted(ln.h for ln in lines)
    lh = heights[len(heights) // 2] or 1.0
    paragraphs, cur, last_y = [], [], None
    for ln in lines:
        if cur and last_y is not None and ln.cy - last_y > lh * 1.9:
            paragraphs.append(join_lines([c.text for c in cur]))
            cur = []
        cur.append(ln)
        last_y = ln.cy
    if cur:
        paragraphs.append(join_lines([c.text for c in cur]))
    text = "\n".join(p for p in paragraphs if p).strip()
    if not text:
        return Capture()
    para = Paragraph(text, _union([(ln.x0, ln.y0, ln.x1, ln.y1) for ln in lines]), "ocr", lines)
    if accept is not None and not accept(para):
        return Capture()
    return Capture(para)


def ocr_scale(screen_width):
    """识别前把截图放大几倍。

    Windows OCR 对 20 像素以上的字最准。普通屏幕上正文只有 14–18 像素，放大 1.5 倍后
    错字明显变少，代价是识别慢一倍左右；2K 以上的屏幕字本来就大，不用放大。
    """
    return 1.5 if screen_width <= 2560 else 1.0


def _inside_any(rects, line):
    """这一行的中心是否落在某个矩形里。"""
    cx, cy = (line.x0 + line.x1) / 2.0, (line.y0 + line.y1) / 2.0
    return any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rects)


def group_paragraph(lines, px, py, max_lines=25, max_chars=2500):
    """在 OCR 出来的行里，找到鼠标所在的那一行，再把同一段的相邻行并起来。"""
    if not lines:
        return None
    heights = sorted(ln.h for ln in lines)
    lh = heights[len(heights) // 2] or 1.0

    # 1. 种子行：鼠标所在（或最近）的一行
    best, seed = None, None
    for ln in lines:
        dx = 0 if ln.x0 <= px <= ln.x1 else min(abs(px - ln.x0), abs(px - ln.x1))
        dy = 0 if ln.y0 <= py <= ln.y1 else min(abs(py - ln.y0), abs(py - ln.y1))
        d = dy + 0.08 * dx
        if best is None or d < best:
            best, seed = d, ln
    if best > 2.5 * lh:
        return None                          # 鼠标离最近的文字太远

    # 2. 同一栏：左右重叠够多的行
    def overlap(a, b):
        w = min(a.w, b.w)
        return max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0)) / max(1.0, w)

    column = [ln for ln in lines if overlap(ln, seed) >= 0.5]
    column.sort(key=lambda ln: ln.cy)
    i = column.index(seed)
    near = column[max(0, i - 6): i + 7]
    full_w = max(ln.w for ln in near)

    # 3. 这一栏的正常行距
    gaps = [column[j + 1].cy - column[j].cy for j in range(len(column) - 1)]
    gaps = [g for g in gaps if 0 < g < 3 * lh]
    pitch = max(statistics.median(gaps) if gaps else 1.6 * lh, 1.05 * lh)

    # 4. 上下扩展，直到遇到段落间隔
    def same_paragraph(upper, lower):
        dy = lower.cy - upper.cy
        if dy > 1.6 * pitch:
            return False                     # 空得太多：是另一段
        if dy > 1.25 * pitch and upper.w < 0.8 * full_w:
            return False                     # 上一行是段落末行（明显短），又隔得偏开
        if lower.x0 - upper.x0 > 1.5 * lh and dy > 1.1 * pitch:
            return False                     # 下一行有首行缩进
        return True

    up = dn = i
    while up > 0 and same_paragraph(column[up - 1], column[up]) and i - up < max_lines:
        up -= 1
    while dn < len(column) - 1 and same_paragraph(column[dn], column[dn + 1]) \
            and dn - up < max_lines:
        dn += 1
    chosen = column[up: dn + 1]

    text = join_lines(ln.text for ln in chosen)
    if len(text) > max_chars:
        cut = text.rfind(" ", 0, max_chars)
        text = text[:cut if cut > max_chars // 2 else max_chars] + "…"
    return Paragraph(text, _union([(ln.x0, ln.y0, ln.x1, ln.y1) for ln in chosen]), "ocr", chosen)


def _word_at(words, x, y, para):
    """识别出来的词里，鼠标压着的是哪一个（旁边 8 像素内最近的也算）。

    返回 (单词, 单词范围, 单词所在的句子)；没有就都是 None。
    """
    best, best_d = None, None
    for item in words:
        _, x0, y0, x1, y1 = item
        dx = 0 if x0 <= x <= x1 else min(abs(x - x0), abs(x - x1))
        dy = 0 if y0 <= y <= y1 else min(abs(y - y0), abs(y - y1))
        d = dx + dy
        if d <= 8 and (best_d is None or d < best_d):
            best, best_d = item, d
    if best is None:
        return None, None, None
    raw = _bare(best[0])
    if not raw:
        return None, None, None
    rect = (best[1] - 2, best[2] - 2, best[3] + 2, best[4] + 2)
    if para is None or not para.lines:
        word = normalize_word(raw)
        return (word, rect, None) if word else (None, None, None)
    cy = (best[2] + best[4]) / 2.0
    line_index, line_text = 0, None
    for i, ln in enumerate(para.lines):
        if ln.y0 - 2 <= cy <= ln.y1 + 2:
            line_index, line_text = i, ln.text
            break
    offset = find_word_offset(para.text, raw, line_index, len(para.lines), line_text)
    sentence = sentence_at(para.text, offset)
    word, rect = compound_word(para.text, raw, offset, rect)
    return word, rect, sentence


# ------------------------------------------------------------ 服务 --------
class CaptureService:
    """后台线程里串行取词。同一时刻只有一个任务；卡住太久就换一个线程。

    overlay（可选）是气泡对象：截图识别时用它暂时藏起高亮、忽略气泡所在的区域。
    """

    def __init__(self, out_queue, ocr_enabled, overlay=None, ocr_lang=None, accept=None):
        self._out = out_queue
        self._ocr_enabled = ocr_enabled
        self._ocr_lang = ocr_lang or (lambda: "auto")
        self._overlay = overlay
        self._accept = accept          # accept(para) -> 这段是否值得翻译；不满足就继续走 OCR
        self._ocr_generation = 0
        self._lock = threading.RLock()
        self._event = threading.Event()
        self._pending = None
        self._busy = False
        self._busy_since = 0.0
        self._generation = 0
        self._stop = False
        self._threads = []
        self._spawn()

    def request(self, seq, x, y):
        """请求取词。上一任务还没做完时返回 False（跳过这一次）。"""
        with self._lock:
            if self._stop:                      # 已经停止：不再接新任务
                return False
            if self._busy:
                if time.monotonic() - self._busy_since < STUCK_SECONDS:
                    return False
                self._generation += 1          # 旧线程卡住了：换一个
                self._busy = False
                self._spawn()
            self._pending = (seq, int(x), int(y))
        self._event.set()
        return True

    def invalidate_ocr(self):
        """识别语言或已安装的语言包变了：下一次取词重新创建识别器。"""
        self._ocr_generation += 1

    def stop(self):
        """停止取词线程。线程多数时间在等事件，立刻就能退出；卡在识别里就交给调用方的看门狗。"""
        with self._lock:
            self._stop = True
            threads = [t for t in self._threads if t is not threading.current_thread()]
        self._event.set()
        for t in threads:
            t.join(0.2)

    def _spawn(self):
        gen = self._generation
        thread = threading.Thread(target=self._run, args=(gen,), daemon=True, name="capture")
        with self._lock:                        # 可重入锁：request() 里也持有它
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()

    def _run(self, gen):
        uia = None
        ocr = None
        ocr_generation = None
        while True:
            self._event.wait(0.5)
            with self._lock:
                if self._stop or gen != self._generation:
                    return
                job, self._pending = self._pending, None
                self._event.clear()
                if job is None:
                    continue
                self._busy = True
                self._busy_since = time.monotonic()
            seq, x, y = job
            result = Capture()
            try:
                try:
                    if uia is None:
                        uia = UiaReader()
                    result = uia.read(x, y)
                except Exception as e:
                    if not self._stop:            # 退出过程中的报错不用记
                        log.warning("读控件文字失败：%r", e)
                    uia = None
                if not usable_capture(result, x, y, self._accept) and self._ocr_enabled():
                    # UIA 没读到、读到的是整章/旁边控件、或者不包含鼠标时，都继续用截图识别兜底
                    if result.paragraph is not None:
                        log.debug("控件文字不可用（范围或语言不符），改用截图识别")
                    overlay = self._overlay
                    if overlay is not None:
                        try:
                            overlay.begin_capture()
                        except Exception as hide_err:
                            log.warning("隐藏高亮失败：%r", hide_err)
                    try:
                        generation = self._ocr_generation
                        if ocr is None or generation != ocr_generation:
                            ocr = OcrReader(self._ocr_lang())
                            ocr_generation = generation
                        exclude = overlay.capture_excludes() if overlay is not None else ()
                        ocr_result = ocr.read(x, y, exclude, accept=self._accept)
                        if ocr_result.paragraph is not None or result.paragraph is None:
                            result = ocr_result
                    except Exception as e:
                        if not self._stop:
                            log.warning("截图识别失败：%r", e)
                        ocr = None
                    finally:
                        if overlay is not None:
                            try:
                                overlay.end_capture()
                            except Exception as end_err:
                                log.warning("恢复高亮失败：%r", end_err)
            finally:
                with self._lock:
                    self._busy = False
            with self._lock:
                if self._stop:                  # 退出过程中：结果没人处理，直接丢弃
                    return
            self._out.put(("capture", seq, result))
