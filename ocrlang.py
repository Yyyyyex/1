# -*- coding: utf-8 -*-
"""文字识别语言包：清单、已安装检测、文字属于哪种文字、下载安装（需要管理员权限）。"""
import ctypes
import ctypes.wintypes as wt
import logging
import os
import shutil
import tempfile
from collections import namedtuple
from ctypes import POINTER, byref, c_int, c_void_p

log = logging.getLogger("transbubble")

CAPABILITY = "Language.OCR~~~{0}~0.0.1.0"
SEE_MASK_NOCLOSEPROCESS = 0x00000040
ERROR_CANCELLED = 1223
WAIT_TIMEOUT = 0x102
POLL_MS = 250


class Pack(namedtuple("Pack", "name tags label script")):
    """一个识别语言包。

    name 是系统功能名（Language.OCR~~~name~0.0.1.0），tags 是识别引擎报告的语言标记，
    script 是这种语言用的文字。
    """

    __slots__ = ()


# Windows 10 自带的 35 个文字识别语言包
PACKS = (
    Pack("ar-SA", ("ar-SA",), "阿拉伯语", "arabic"),
    Pack("bg-BG", ("bg-BG",), "保加利亚语", "cyrillic"),
    Pack("bs-LATN-BA", ("bs-Latn-BA",), "波斯尼亚语（拉丁字母）", "latin"),
    Pack("cs-CZ", ("cs-CZ",), "捷克语", "latin"),
    Pack("da-DK", ("da-DK",), "丹麦语", "latin"),
    Pack("de-DE", ("de-DE",), "德语", "latin"),
    Pack("el-GR", ("el-GR",), "希腊语", "greek"),
    Pack("en-GB", ("en-GB",), "英语（英国）", "latin"),
    Pack("en-US", ("en-US",), "英语（美国）", "latin"),
    Pack("es-ES", ("es-ES",), "西班牙语（西班牙）", "latin"),
    Pack("es-MX", ("es-MX",), "西班牙语（墨西哥）", "latin"),
    Pack("fi-FI", ("fi-FI",), "芬兰语", "latin"),
    Pack("fr-CA", ("fr-CA",), "法语（加拿大）", "latin"),
    Pack("fr-FR", ("fr-FR",), "法语（法国）", "latin"),
    Pack("hr-HR", ("hr-HR",), "克罗地亚语", "latin"),
    Pack("hu-HU", ("hu-HU",), "匈牙利语", "latin"),
    Pack("it-IT", ("it-IT",), "意大利语", "latin"),
    Pack("ja-JP", ("ja-JP",), "日语", "kana"),
    Pack("ko-KR", ("ko-KR",), "朝鲜语（韩语）", "hangul"),
    Pack("nb-NO", ("nb-NO",), "挪威语", "latin"),
    Pack("nl-NL", ("nl-NL",), "荷兰语", "latin"),
    Pack("pl-PL", ("pl-PL",), "波兰语", "latin"),
    Pack("pt-BR", ("pt-BR",), "葡萄牙语（巴西）", "latin"),
    Pack("pt-PT", ("pt-PT",), "葡萄牙语（欧洲）", "latin"),
    Pack("ro-RO", ("ro-RO",), "罗马尼亚语", "latin"),
    Pack("ru-RU", ("ru-RU",), "俄语", "cyrillic"),
    Pack("sk-SK", ("sk-SK",), "斯洛伐克语", "latin"),
    Pack("sl-SI", ("sl-SI",), "斯洛文尼亚语", "latin"),
    Pack("sr-CYRL-RS", ("sr-Cyrl-RS",), "塞尔维亚语（西里尔字母）", "cyrillic"),
    Pack("sr-LATN-RS", ("sr-Latn-RS",), "塞尔维亚语（拉丁字母）", "latin"),
    Pack("sv-SE", ("sv-SE",), "瑞典语", "latin"),
    Pack("tr-TR", ("tr-TR",), "土耳其语", "latin"),
    Pack("zh-CN", ("zh-Hans-CN",), "中文（简体）", "han"),
    Pack("zh-HK", ("zh-Hant-HK",), "中文（香港）", "han"),
    Pack("zh-TW", ("zh-Hant-TW",), "中文（繁体）", "han"),
)
PACK_BY_NAME = {p.name: p for p in PACKS}

# 文字名称（界面和搜索里用）
SCRIPT_LABELS = {
    "latin": "拉丁字母", "kana": "日文", "hangul": "韩文", "han": "汉字",
    "cyrillic": "西里尔字母", "greek": "希腊字母", "arabic": "阿拉伯字母",
    "thai": "泰文", "devanagari": "天城文",
}

# 分类只是界面筛选用的，一个包只归一个分类（"常用"除外）
_CATEGORY = {}
for _name in ("ja-JP", "ko-KR", "zh-CN", "zh-HK", "zh-TW"):
    _CATEGORY[_name] = "东亚"
for _name in ("ar-SA", "tr-TR"):
    _CATEGORY[_name] = "中东与其他"
for _name in ("en-GB", "en-US", "de-DE", "fr-FR", "fr-CA", "es-ES", "es-MX",
              "it-IT", "pt-BR", "pt-PT", "nl-NL", "sv-SE", "da-DK", "nb-NO",
              "fi-FI", "pl-PL", "cs-CZ", "sk-SK", "hu-HU", "ro-RO", "hr-HR",
              "sl-SI", "bg-BG", "sr-LATN-RS", "sr-CYRL-RS", "bs-LATN-BA",
              "el-GR", "ru-RU"):
    _CATEGORY[_name] = "欧洲"
CATEGORIES = ("全部", "常用", "东亚", "欧洲", "中东与其他")
COMMON_PACKS = ("ja-JP", "ko-KR", "en-US", "ru-RU", "ar-SA", "fr-FR", "de-DE", "es-ES")

# 语言库顶部的一键勾选预设：用户对哪类语言感兴趣，直接点一下
PRESETS = (
    ("日语", ("ja-JP",)),
    ("韩语", ("ko-KR",)),
    ("俄语", ("ru-RU",)),
    ("阿拉伯语", ("ar-SA",)),
    ("欧洲常用", ("en-US", "fr-FR", "de-DE", "es-ES", "it-IT", "pt-BR")),
)

# 额外的搜索别名：中文习惯叫法、英文名、两字母代码
_ALIASES = {
    "ar-SA": "阿拉伯文 阿拉伯语 arabic",
    "bg-BG": "保加利亚文 保加利亚语 bulgarian",
    "bs-LATN-BA": "波斯尼亚文 波斯尼亚语 bosnian",
    "cs-CZ": "捷克文 捷克语 czech",
    "da-DK": "丹麦文 丹麦语 danish",
    "de-DE": "德文 德语 german",
    "el-GR": "希腊文 希腊语 greek",
    "en-GB": "英文 英语 english britain uk",
    "en-US": "英文 英语 english america usa",
    "es-ES": "西班牙文 西班牙语 spanish spain",
    "es-MX": "西班牙文 西班牙语 spanish mexico",
    "fi-FI": "芬兰文 芬兰语 finnish",
    "fr-CA": "法文 法语 french canada",
    "fr-FR": "法文 法语 french france",
    "hr-HR": "克罗地亚文 克罗地亚语 croatian",
    "hu-HU": "匈牙利文 匈牙利语 hungarian",
    "it-IT": "意大利文 意大利语 italian",
    "ja-JP": "日文 日本語 japanese",
    "ko-KR": "韩文 朝鲜语 한국어 korean",
    "nb-NO": "挪威文 挪威语 norwegian",
    "nl-NL": "荷兰文 荷兰语 dutch",
    "pl-PL": "波兰文 波兰语 polish",
    "pt-BR": "葡萄牙文 葡萄牙语 portuguese brazil",
    "pt-PT": "葡萄牙文 葡萄牙语 portuguese portugal",
    "ro-RO": "罗马尼亚文 罗马尼亚语 romanian",
    "ru-RU": "俄文 俄语 russian",
    "sk-SK": "斯洛伐克文 斯洛伐克语 slovak",
    "sl-SI": "斯洛文尼亚文 斯洛文尼亚语 slovenian",
    "sr-CYRL-RS": "塞尔维亚文 塞尔维亚语 serbian cyrillic",
    "sr-LATN-RS": "塞尔维亚文 塞尔维亚语 serbian latin",
    "sv-SE": "瑞典文 瑞典语 swedish",
    "tr-TR": "土耳其文 土耳其语 turkish",
    "zh-CN": "中文 汉语 简体 简体中文 chinese",
    "zh-HK": "中文 汉语 繁体 香港 繁体中文 chinese",
    "zh-TW": "中文 汉语 繁体 台湾 繁体中文 chinese",
}

# 每种文字里，哪些字符类别算"这种语言自己的字"；别的文字折半算
_WEIGHTS = {
    "latin": {"latin": 1.0},
    "cyrillic": {"cyrillic": 1.0},
    "greek": {"greek": 1.0},
    "arabic": {"arabic": 1.0},
    "thai": {"thai": 1.0},
    "devanagari": {"devanagari": 1.0},
    "han": {"han": 1.0},
    # 日文、韩文里也会夹汉字；假名/谚文更能说明是哪一种，权重给足
    "kana": {"kana": 2.0, "han": 1.0},
    "hangul": {"hangul": 2.0, "han": 1.0},
}

_PS_SCRIPT = """$ErrorActionPreference = 'Stop'
$resultPath = '%(result)s'
Set-Content -Encoding UTF8 -LiteralPath $resultPath -Value ''
foreach ($n in @(%(names)s)) {
    try {
        $r = Add-WindowsCapability -Online -Name ('Language.OCR~~~{0}~0.0.1.0' -f $n)
        $line = ('{0}|OK|{1}' -f $n, $r.RestartNeeded)
    } catch {
        $line = ('{0}|FAIL|{1}' -f $n, ($_.Exception.Message -replace '\\r?\\n', ' '))
    }
    Add-Content -Encoding UTF8 -LiteralPath $resultPath -Value $line
}
"""


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND),
                ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
                ("lpDirectory", wt.LPCWSTR), ("nShow", c_int), ("hInstApp", wt.HINSTANCE),
                ("lpIDList", c_void_p), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY),
                ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE)]


# ------------------------------------------------------------ 已安装检测 ----
def available_tags():
    """系统里已安装的识别包标记（不需要管理员权限）。"""
    try:
        from winsdk.windows.media.ocr import OcrEngine
        return [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
    except Exception as e:
        log.warning("读取已安装的识别包失败：%r", e)
        return []


def _key(tag):
    """把语言标记拆成 (语言, 文字, 地区)，统一小写；没有的部分留空。"""
    parts = (tag or "").replace("_", "-").split("-")
    lang = parts[0].lower() if parts else ""
    script = region = ""
    for p in parts[1:]:
        if len(p) == 4 and p.isalpha():
            script = p.lower()
        elif (len(p) == 2 and p.isalpha()) or (len(p) == 3 and p.isdigit()):
            region = p.lower()
    return lang, script, region


def installed_names(tags=None):
    """已安装的语言包名（清单里的 name）。"""
    tags = available_tags() if tags is None else tags
    return {p.name for p in PACKS if any(pack_for_tag(t) is p for t in tags)}


def installed_summary(tags=None):
    """给界面看的一句话：装了哪些识别语言包。"""
    names = installed_names(tags)
    labels = sorted(p.label for p in PACKS if p.name in names)
    if not labels:
        return "一个识别语言包都没装"
    return "已安装 %d 个：%s" % (len(labels), "、".join(labels))


# 语言包 -> 程序里的语言名；自动模式用它判断识别结果像不像该语言包对应的语言
PACK_LANGUAGE = {
    "en-US": "English", "en-GB": "English",
    "fr-FR": "Français", "fr-CA": "Français",
    "de-DE": "Deutsch",
    "es-ES": "Español", "es-MX": "Español",
    "pt-BR": "Português", "pt-PT": "Português",
    "it-IT": "Italiano", "nl-NL": "Nederlands", "pl-PL": "Polski",
    "tr-TR": "Türkçe", "ru-RU": "Русский",
    "ja-JP": "日本語", "ko-KR": "한국어",
    "zh-CN": "简体中文", "zh-TW": "繁体中文", "zh-HK": "繁体中文",
    "ar-SA": "العربية",
}

# 程序语言 -> 优先使用的语言包（同一语言多个地区包时按顺序取已安装的）
_LANG_PACKS = {
    "English": ("en-US", "en-GB"),
    "Français": ("fr-FR", "fr-CA"),
    "Deutsch": ("de-DE",),
    "Español": ("es-ES", "es-MX"),
    "Português": ("pt-BR", "pt-PT"),
    "Italiano": ("it-IT",),
    "Nederlands": ("nl-NL",),
    "Polski": ("pl-PL",),
    "Türkçe": ("tr-TR",),
    "Русский": ("ru-RU",),
    "Українська": ("ru-RU",),      # Windows 没有 uk-UA 包，用同为西里尔字母的俄语包
    "日本語": ("ja-JP",),
    "한국어": ("ko-KR",),
    "简体中文": ("zh-CN",),
    "繁体中文": ("zh-TW", "zh-HK"),
    "العربية": ("ar-SA",),
}

# 各语言特有的重音/变音字母：识别结果里越多越像该语言，混入别家重音则扣分
LANG_SPECIAL = {
    "Français": "àâæçéèêëîïôœùûüÿ",
    "Deutsch": "äöüß",
    "Español": "áéíóúüñ¿¡",
    "Português": "áâãàçéêíóôõúü",
    "Italiano": "àèéìíîòóùú",
    "Nederlands": "áéëïóöü",
    "Polski": "ąćęłńóśźż",
    "Türkçe": "çğıİöşüÇĞÖŞÜ",
    "Tiếng Việt": "ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ",
}

# 繁/简中文各自常用且互不相同的字：用来给中文引擎的识别结果打分
HAN_TRADITIONAL = set("這說個國學體會來時為與對開關門間問題點樣認識譯測試圖書車東馬長風飛魚鳥們麼還進運遠連過達選遺愛實寫讀語詞話讓給臺灣萬專業樂園區簡單據報紙筆經際隊員機構標準確頁項總結論")
HAN_SIMPLIFIED = set("这说明个国学体会来时为与对开关门间问题点样认识译测试图书车东马长风飞鱼鸟们么还进运远连过达选遗爱实写读语词话让给台湾万专业乐园区简单据报纸笔经际队员机构标准确页项总结论")


def pack_names_for_language(lang):
    """程序语言对应的语言包候选，按优先顺序。"""
    return _LANG_PACKS.get((lang or "").strip(), ())


def preferred_pack_for_language(lang, installed=None):
    """给一个程序语言挑已安装的首选识别包；没有就返回 None（交给自动模式）。"""
    installed = installed_names() if installed is None else set(installed)
    for name in pack_names_for_language(lang):
        if name in installed and name in PACK_BY_NAME:
            return name
    return None


def pack_language(pack_name):
    """识别包对应的程序语言名；没有对应项返回空字符串。"""
    return PACK_LANGUAGE.get(pack_name, "")


def pack_for_tag(tag):
    """某个语言标记属于哪个语言包；认不出返回 None。"""
    if not tag:
        return None
    low = tag.lower()
    for pack in PACKS:                       # 先按完整标记比
        if any(t.lower() == low for t in pack.tags):
            return pack
    lang, script, region = _key(tag)
    for pack in PACKS:                       # 再按"语言 + 地区"比（zh-TW 装上后报的是 zh-Hant-TW）
        plang, pscript, pregion = _key(pack.name)
        if plang == lang and pregion == region and (not pscript or pscript == script):
            return pack
    if not region:                            # 系统有时只报语言名，例如日语包报 "ja"
        matches = [p for p in PACKS if _key(p.name)[0] == lang]
        if len(matches) == 1:
            return matches[0]
    return None


def label_for_tag(tag):
    pack = pack_for_tag(tag)
    return pack.label if pack else tag


def pack_category(name):
    """某个包在语言库里的分类；"常用"分类包含多个地区，单独在 packs_in_category 处理。"""
    return _CATEGORY.get(name, "中东与其他")


def _matches(pack, query):
    if not query:
        return True
    hay = " ".join((pack.label, pack.name, " ".join(pack.tags),
                    SCRIPT_LABELS.get(pack.script, pack.script),
                    _ALIASES.get(pack.name, ""))).lower()
    return all(part in hay for part in query.lower().split())


def packs_in_category(category="全部", query=""):
    """按分类和关键词筛语言包；"全部"保持清单顺序。"""
    category = category if category in CATEGORIES else "全部"
    out = []
    for pack in PACKS:
        if category == "常用":
            if pack.name not in COMMON_PACKS:
                continue
        elif category != "全部" and pack_category(pack.name) != category:
            continue
        if _matches(pack, query):
            out.append(pack)
    return out


def preset_packs(label):
    """预设按钮对应的包名；认不出返回空元组。"""
    for name, names in PRESETS:
        if name == label:
            return tuple(names)
    return ()


def preset_missing(label, installed=None):
    """预设里还没装的包（按预设顺序）。"""
    installed = installed_names() if installed is None else set(installed)
    return tuple(n for n in preset_packs(label) if n in PACK_BY_NAME and n not in installed)


def engine_tags_for_pack(name):
    """创建某个包的识别引擎时依次尝试的语言标记。"""
    pack = PACK_BY_NAME.get(name)
    if pack is None:
        return ()
    tags = list(pack.tags)
    for tag in (pack.name, pack.name.split("-")[0]):
        if tag not in tags:
            tags.append(tag)
    return tuple(tags)


def auto_pack_names(tags=None):
    """自动判断时先拿来试的包：每种文字只挑一个常用地区包，按常见程度排序。

    拉丁文字只先试英语包：如果读出来像别的拉丁语言（法语/德语等），OcrReader 会
    再补试对应语言的包。西里尔文字首选俄语包（原来按清单顺序会先选保加利亚语）。
    """
    installed = installed_names(tags)
    order = (
        ("latin", ("en-US", "en-GB")),
        ("kana", ("ja-JP",)),
        ("han", ("zh-CN", "zh-TW", "zh-HK")),
        ("hangul", ("ko-KR",)),
        ("cyrillic", ("ru-RU",)),
        ("arabic", ("ar-SA",)),
        ("greek", ("el-GR",)),
    )
    chosen = []
    for script, prefs in order:
        pick = next((n for n in prefs if n in installed), None)
        if pick is None:
            pick = next((p.name for p in PACKS
                         if p.script == script and p.name in installed), None)
        if pick is not None:
            chosen.append(pick)
    return chosen


# ------------------------------------------------------------ 文字判断 ----
def char_script(ch):
    """一个字符属于哪种文字（kana / hangul / cyrillic / greek / arabic / han / latin）。"""
    o = ord(ch)
    if 0x3040 <= o <= 0x30FF:
        return "kana"
    if 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF or 0x3130 <= o <= 0x318F:
        return "hangul"
    if 0x0400 <= o <= 0x04FF:
        return "cyrillic"
    if 0x0370 <= o <= 0x03FF:
        return "greek"
    if 0x0600 <= o <= 0x06FF:
        return "arabic"
    if 0x0E00 <= o <= 0x0E7F:
        return "thai"
    if 0x0900 <= o <= 0x097F:
        return "devanagari"
    if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF:
        return "han"
    if ch.isalpha() and (o <= 0x024F or 0x1E00 <= o <= 0x1EFF):
        return "latin"
    return None


def dominant_script(text):
    """这段文字主要是哪种文字；认不出返回 None。

    日文、韩文会夹汉字，不能简单按字符数取最大：只要假名/谚文占到一定比例，
    就按日文/韩文算。中文里偶尔被 OCR 认错的一两个假名，比例很低，不会带偏。
    """
    counts = {}
    for ch in text or "":
        s = char_script(ch)
        if s:
            counts[s] = counts.get(s, 0) + 1
    kana, han, hangul = counts.get("kana", 0), counts.get("han", 0), counts.get("hangul", 0)
    cjk = kana + han
    total = sum(counts.values()) or 1
    if cjk and kana / cjk >= 0.08 and kana / total >= 0.08:
        if kana >= 2 or (kana == 1 and cjk <= 6):
            return "kana"
    if hangul >= 2 and hangul / total >= 0.15:
        return "hangul"
    needs = {"kana": 2, "hangul": 2, "cyrillic": 3, "greek": 3,
             "arabic": 3, "thai": 3, "devanagari": 3, "han": 3, "latin": 3}
    candidates = [(counts[s], -i, s) for i, s in enumerate(needs) if counts.get(s, 0) >= needs[s]]
    return max(candidates)[2] if candidates else None


def script_score(tag, text):
    """用某个识别包识别出来的文字里，有多少字符属于它擅长的那种文字。

    用来挑识别引擎：读对了语言，结果几乎全是它自己的文字；读错了，多半是别的文字。
    假名/谚文额外加分：日文或韩文里夹汉字时，带假名/谚文的识别结果才会胜出。
    """
    pack = pack_for_tag(tag)
    script = pack.script if pack else "latin"
    weights = _WEIGHTS.get(script, _WEIGHTS["latin"])
    text = text or ""
    score = sum(weights.get(char_script(ch), 0.0) for ch in text)
    if dominant_script(text) == script:
        score += max(1, sum(1 for ch in text if not ch.isspace())) * 0.25
    if script in ("kana", "hangul"):
        score += sum(1 for ch in text if char_script(ch) == script) * 0.5
    return score


# 各语言使用的文字；同一种文字里区分具体语言靠 capture.guess_language
_LANG_SCRIPTS = {
    "简体中文": "han", "繁体中文": "han", "日本語": "kana", "한국어": "hangul",
    "Русский": "cyrillic", "Українська": "cyrillic",
    "العربية": "arabic", "ไทย": "thai", "हिन्दी": "devanagari",
    "English": "latin", "Français": "latin", "Deutsch": "latin", "Español": "latin",
    "Português": "latin", "Italiano": "latin", "Nederlands": "latin", "Polski": "latin",
    "Türkçe": "latin", "Tiếng Việt": "latin", "Bahasa Indonesia": "latin",
}


def target_script(lang):
    """译文语言用的是哪种文字（用来跳过"已经是目标语言"的段落）。"""
    return _LANG_SCRIPTS.get((lang or "").strip())


# ---------------------------------------------------------------- 安装 ----
def _parse_result_lines(lines):
    """把安装脚本写出的 "包名|OK/FAIL|说明" 行解析成结果列表。"""
    results = []
    for ln in lines:
        name, sep, rest = ln.partition("|")
        ok, sep2, note = rest.partition("|")
        if not sep or not sep2 or ok not in ("OK", "FAIL") or name not in PACK_BY_NAME:
            continue
        results.append((name, ok == "OK", note))
    return results


def _read_result_lines(path):
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return []                        # 还在写、被占用或尚未创建


def install_packs(names, on_progress=None):
    """用管理员权限安装若干语言包（会弹出授权窗口）。

    返回 (结果列表, 整体错误)。结果列表里每项是 (包名, 是否成功, 说明)；
    整体错误非空表示一个都没装上（比如用户取消了授权）。
    on_progress(results) 会在每装完一个包后被调用（结果是从开始到现在的累计列表）。
    """
    names = [n for n in names if n in PACK_BY_NAME]
    if not names:
        return [], "没有选择语言包"
    folder = tempfile.mkdtemp(prefix="transbubble_ocr_")
    script = os.path.join(folder, "install.ps1")
    result = os.path.join(folder, "result.txt")
    try:
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(_PS_SCRIPT % {"names": ", ".join("'%s'" % n for n in names),
                                  "result": result.replace("'", "''")})
        code, error, results = _run_elevated(script, result, on_progress)
        if error:
            return [], error
        if not results:
            return [], "安装程序没有返回结果（退出码 %s）" % code
        return results, ""
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _run_elevated(script, result_path=None, on_progress=None):
    """以管理员身份运行 PowerShell 脚本并等它结束。

    返回 (退出码, 错误说明, 已解析的结果列表)；运行期间会轮询结果文件，
    每完成一个包就调用一次 on_progress(累计结果)。
    """
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wt.BOOL
    kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel32.WaitForSingleObject.restype = wt.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, POINTER(wt.DWORD)]
    kernel32.GetExitCodeProcess.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = "powershell.exe"
    info.lpParameters = '-NoProfile -ExecutionPolicy Bypass -File "%s"' % script
    info.nShow = 0                                   # 不弹黑窗口
    if not shell32.ShellExecuteExW(byref(info)):
        code = ctypes.get_last_error()
        if code == ERROR_CANCELLED:
            return None, "已取消授权（安装语言包需要管理员权限）", []
        return None, "无法启动安装程序（错误 %d）" % code, []
    if not info.hProcess:
        return None, "无法启动安装程序", []
    seen = 0
    results = []
    try:
        while True:
            wait = kernel32.WaitForSingleObject(info.hProcess, POLL_MS)
            if result_path is not None:
                parsed = _parse_result_lines(_read_result_lines(result_path))
                if len(parsed) > seen:
                    seen = len(parsed)
                    results = parsed
                    if on_progress is not None:
                        try:
                            on_progress(list(results))
                        except Exception:
                            log.exception("语言包安装进度回调出错")
            if wait != WAIT_TIMEOUT:
                break
        code = wt.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, byref(code))
        return code.value, "", results
    finally:
        kernel32.CloseHandle(info.hProcess)
