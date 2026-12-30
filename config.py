# -*- coding: utf-8 -*-
"""配置：settings.json 放在程序所在目录；API Key 用 Windows DPAPI 加密保存。"""
import base64
import ctypes
import json
import os
import sys
from ctypes import POINTER, byref, c_void_p, wintypes

APP_NAME = "TransBubble"

AUTO_LANG = "自动识别"
LANGS = [
    "简体中文", "繁体中文", "English", "日本語", "한국어",
    "Français", "Deutsch", "Español", "Português", "Italiano",
    "Nederlands", "Polski", "Русский", "Українська", "Türkçe",
    "Tiếng Việt", "Bahasa Indonesia", "ไทย", "العربية", "हिन्दी",
]
SOURCE_LANGS = [AUTO_LANG] + LANGS
STYLES = ["默认", "直译准确", "自然流畅", "口语化", "正式书面", "学术严谨"]
PROVIDERS = ["openai", "deepl", "google", "ollama"]
PROVIDER_LABELS = {
    "openai": "OpenAI 兼容（DeepSeek 等）",
    "deepl": "DeepL",
    "google": "Google 翻译",
    "ollama": "本地 Ollama（离线）",
}
PROVIDER_BY_LABEL = {v: k for k, v in PROVIDER_LABELS.items()}
THEMES = ["light", "dark"]
BUBBLE_SIDES = ["auto", "below", "above", "cursor"]
FONT_FAMILIES = ["微软雅黑", "黑体", "宋体", "Arial"]

DEFAULTS = {
    "provider": "openai",         # openai / deepl / google / ollama
    "api_base": "https://api.deepseek.com/v1",
    "api_key": "",
    "custom_headers": "",         # 每行一个「名称: 值」；中转站要求额外请求头时用
    "stream": True,               # 流式输出；有的中转站不支持，可以关掉
    "model": "deepseek-chat",
    "models": [],                 # 多选的模型；空列表时退回 model
    "source_lang": AUTO_LANG,     # 原文语言：自动识别，或 LANGS 中的一种
    "target_lang": "简体中文",
    "style": "默认",              # 翻译风格：见 STYLES；"默认" 表示不加额外风格要求
    "glossary": "",               # 术语表：每行「原文=译文」或「原文: 译文」，翻译时作为术语要求
    "custom_prompt": "",          # 额外翻译要求（追加到系统提示词后面，留空表示不加）
    "exclude_apps": [],           # 排除的程序（进程名，如 chrome.exe / notepad.exe），在列表里时不自动翻译
    "exclude_title_keywords": [],  # 排除的窗口标题关键词（包含即跳过，如 银行 / 密码）
    "trigger_mode": "hover",      # hover：悬停即译；hold：按住按键才译
    "hold_key": "lshift",         # lshift / ctrl / alt
    "hover_delay_ms": 350,
    "min_words": 4,
    "show_original": False,
    "show_float": True,          # 悬浮翻译开关，与随行小圆点分别控制
    "float_position": "",        # 用户拖动后的中心点，允许副屏负坐标
    "show_dot": False,           # 随行小圆点：开启后鼠标停在单词上会解释单词（段落翻译照常）
    "cache_to_disk": False,      # 把译文存到硬盘（下次启动直接用）；关掉时只在内存里，并删除已存的文件
    "ocr_fallback": True,
    "ocr_lang": "auto",            # auto：自动判断；或语言包名（ja-JP、ko-KR 等），只能选已安装的
    "font_size": 13,
    "theme": "light",             # light / dark（气泡与按钮配色）
    "font_family": "微软雅黑",     # 气泡字体
    "bubble_width": 430,          # 气泡最大宽度（96 dpi 像素，300-760）
    "bubble_side": "auto",        # auto / below / above / cursor
    "history_enabled": True,      # 记录翻译历史与生词本（保存在程序目录）
    "daily_limit_chars": 0,       # 每日最多翻译多少字符（0 = 不限）
    "price_per_million_chars": 0.0,  # 便于估算费用：元 / 百万字符（0 = 不估算）
    "proxy": "",                  # 留空跟随系统；"direct" 表示不走代理
    "autostart": False,
    "timeout_s": 40,
}

_KEY_PREFIX = "dpapi:"
_ENTROPY = b"TransBubble.api_key.v1"
_SECRET_FIELDS = ("api_key", "custom_headers")   # 这两项加密保存（里面可能有密钥）
_SECRET_LABELS = {"api_key": "API Key", "custom_headers": "自定义请求头"}


def clean_text(value, limit=2000):
    """把多行文本规范化：去 BOM、统一换行、去掉行尾空格与多余空行，限制长度。"""
    if not isinstance(value, str):
        return ""
    text = value.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)[:limit]


def normalize_exe(name):
    """进程名统一成小写、带 .exe 的形式；空串返回 ""。"""
    if not isinstance(name, str):
        return ""
    name = name.strip().strip('"').lower()
    if not name:
        return ""
    if os.path.basename(name) != name:      # 允许用户直接粘贴完整路径
        name = os.path.basename(name)
    if "." not in name:
        name += ".exe"
    return name


def dedup(items):
    out = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out

crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", POINTER(ctypes.c_ubyte))]


crypt32.CryptProtectData.argtypes = [
    POINTER(_DATA_BLOB), wintypes.LPCWSTR, POINTER(_DATA_BLOB), c_void_p, c_void_p,
    wintypes.DWORD, POINTER(_DATA_BLOB)]
crypt32.CryptProtectData.restype = wintypes.BOOL
crypt32.CryptUnprotectData.argtypes = [
    POINTER(_DATA_BLOB), POINTER(wintypes.LPWSTR), POINTER(_DATA_BLOB), c_void_p, c_void_p,
    wintypes.DWORD, POINTER(_DATA_BLOB)]
crypt32.CryptUnprotectData.restype = wintypes.BOOL
kernel32.LocalFree.argtypes = [c_void_p]
kernel32.LocalFree.restype = c_void_p


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, POINTER(ctypes.c_ubyte))), buf


def dpapi_protect(data):
    """用当前 Windows 用户的密钥加密（换用户、换电脑都解不开）。"""
    in_blob, _keep1 = _blob(data)
    ent_blob, _keep2 = _blob(_ENTROPY)
    out = _DATA_BLOB()
    if not crypt32.CryptProtectData(byref(in_blob), APP_NAME, byref(ent_blob), None, None,
                                    0x1, byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def dpapi_unprotect(data):
    in_blob, _keep1 = _blob(data)
    ent_blob, _keep2 = _blob(_ENTROPY)
    out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(byref(in_blob), None, byref(ent_blob), None, None,
                                      0x1, byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def app_dir():
    """EXE 或脚本所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


class Settings:
    def __init__(self, path=None):
        self.path = path or os.path.join(app_dir(), "settings.json")
        self.data = {k: (list(v) if isinstance(v, list) else v)
                     for k, v in DEFAULTS.items()}
        self.key_error = ""          # API Key 解密失败时的提示
        self.secret_error = ""       # 密钥加密保存失败时的提示（只在本次运行里有效）
        self.plaintext_secrets = set()   # 磁盘上仍是明文的密钥字段（旧版本或手工编辑留下）
        self.load()

    # ------------------------------------------------------------ 读写 ----
    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for k, default in DEFAULTS.items():
            if k not in raw or k in _SECRET_FIELDS:
                continue
            v = raw[k]
            if isinstance(default, bool):
                self.data[k] = bool(v)
            elif isinstance(default, int):
                try:
                    self.data[k] = int(v)
                except (TypeError, ValueError):
                    pass
            elif isinstance(default, list):
                if isinstance(v, list):
                    cleaned = []
                    for item in v:
                        if isinstance(item, str):
                            item = item.strip()
                            if item and item not in cleaned:
                                cleaned.append(item)
                    self.data[k] = cleaned
            elif isinstance(default, float):
                try:
                    self.data[k] = float(v)
                except (TypeError, ValueError):
                    pass
            elif isinstance(v, str):
                self.data[k] = v
        self.key_error = False
        self.plaintext_secrets = set()
        for k in _SECRET_FIELDS:
            raw_value = raw.get(k, "")
            self.data[k] = self._decode_key(raw_value)
            if not isinstance(raw_value, str) or not raw_value:
                continue
            if raw_value.startswith(_KEY_PREFIX):
                if not self.data[k]:
                    self.key_error = True
            elif self.data[k]:
                self.plaintext_secrets.add(k)      # 明文密钥：下次保存时重新加密
        self.data["hover_delay_ms"] = min(2000, max(100, self.data["hover_delay_ms"]))
        self.data["font_size"] = min(24, max(9, self.data["font_size"]))
        self.data["min_words"] = min(20, max(1, self.data["min_words"]))
        if self.data["trigger_mode"] not in ("hover", "hold"):
            self.data["trigger_mode"] = "hover"
        if self.data["hold_key"] not in ("lshift", "ctrl", "alt"):
            self.data["hold_key"] = "lshift"
        if self.data["source_lang"] not in SOURCE_LANGS:
            self.data["source_lang"] = AUTO_LANG
        if self.data["target_lang"] not in LANGS:
            self.data["target_lang"] = "简体中文"
        if self.data["style"] not in STYLES:
            self.data["style"] = "默认"
        if self.data["provider"] not in PROVIDERS:
            self.data["provider"] = "openai"
        if self.data["theme"] not in THEMES:
            self.data["theme"] = "light"
        if self.data["font_family"] not in FONT_FAMILIES:
            self.data["font_family"] = "微软雅黑"
        if self.data["bubble_side"] not in BUBBLE_SIDES:
            self.data["bubble_side"] = "auto"
        self.data["bubble_width"] = min(760, max(300, self.data["bubble_width"]))
        self.data["daily_limit_chars"] = max(0, self.data["daily_limit_chars"])
        self.data["price_per_million_chars"] = max(0.0, self.data["price_per_million_chars"])
        self.data["glossary"] = clean_text(self.data.get("glossary"), 4000)
        self.data["custom_prompt"] = clean_text(self.data.get("custom_prompt"), 2000)
        self.data["exclude_apps"] = [normalize_exe(v) for v in self.data.get("exclude_apps") or []]
        self.data["exclude_apps"] = [v for v in self.data["exclude_apps"] if v]
        self.data["exclude_apps"] = dedup(self.data["exclude_apps"])
        self.data["exclude_title_keywords"] = dedup(
            [v.strip().lower() for v in self.data.get("exclude_title_keywords") or [] if v.strip()])

    def save(self):
        out = dict(self.data)
        stored = self._stored_secrets()
        self.secret_error = ""
        for k in _SECRET_FIELDS:
            encoded = self._encode_key(self.data.get(k, ""))
            if encoded is None:
                # DPAPI 加密失败：绝不把明文写进磁盘。保留磁盘上原有的密文（没有就留空），
                # 新值只在本次运行的内存里有效，界面会提示需要重新填写。
                label = _SECRET_LABELS.get(k, k)
                self.secret_error = (self.secret_error + "；" if self.secret_error else "") + \
                    "%s 无法加密保存，本次只在内存里有效（重启后要重新填写）" % label
                out[k] = stored.get(k, "")
            else:
                out[k] = encoded
        self.plaintext_secrets = {k for k in _SECRET_FIELDS
                                  if isinstance(out.get(k), str) and out[k]
                                  and not out[k].startswith(_KEY_PREFIX)}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def _stored_secrets(self):
        """磁盘上现有的密钥字段（加密失败时保留原值，避免把还能用的密钥弄丢）。"""
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {k: raw[k] for k in _SECRET_FIELDS if isinstance(raw.get(k), str)}

    @staticmethod
    def _encode_key(key):
        """加密后的字符串；加密失败返回 None——调用方不得把明文写进磁盘。"""
        if not key:
            return ""
        try:
            blob = dpapi_protect(key.encode("utf-8"))
            return _KEY_PREFIX + base64.b64encode(blob).decode("ascii")
        except Exception:
            return None

    @staticmethod
    def _decode_key(value):
        if not isinstance(value, str) or not value:
            return ""
        if not value.startswith(_KEY_PREFIX):
            return value                  # 手工填的明文
        try:
            blob = base64.b64decode(value[len(_KEY_PREFIX):])
            return dpapi_unprotect(blob).decode("utf-8")
        except Exception:
            return ""

    # ------------------------------------------------------------ 访问 ----
    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, **kw):
        self.data.update(kw)
        self.save()

    def set(self, key, value):
        self.update(**{key: value})

    # ------------------------------------------------------------ 导入导出 ----
    def export_to(self, path):
        """把当前配置导出到 path（密钥仍然用 DPAPI 加密，只有当前 Windows 用户能导入）。"""
        self.save()
        with open(self.path, "rb") as src, open(path, "wb") as dst:
            dst.write(src.read())

    def import_from(self, path):
        """从 path 导入配置（缺少的项用默认值，非法值自动回退）。"""
        if not os.path.isfile(path):
            raise OSError("找不到配置文件：%s" % path)
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except ValueError as e:
            raise OSError("配置文件不是有效的 JSON：%s" % e) from e
        if not isinstance(raw, dict):
            raise OSError("配置文件内容格式不对")
        other = Settings(path)
        self.data = other.data
        self.key_error = other.key_error
        self.save()          # 重新加密一遍；导入文件里的明文密钥不会留在磁盘上

    # ------------------------------------------------------------ 档案 ----
    def profiles_dir(self):
        return profiles_dir(self.path)

    def list_profiles(self):
        return list_profiles(self.path)

    def save_profile(self, name):
        """把当前配置另存为档案（保存在程序目录的 profiles/ 下）。"""
        safe = safe_profile_name(name)
        if not safe:
            raise ValueError("档案名不能为空，也不能包含 \\ / : * ? \" < > | 等字符")
        folder = self.profiles_dir()
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, safe + ".json")
        self.export_to(path)
        return safe

    def load_profile(self, name):
        safe = safe_profile_name(name)
        path = os.path.join(self.profiles_dir(), safe + ".json")
        if not safe or not os.path.isfile(path):
            raise OSError("找不到档案：%s" % name)
        self.import_from(path)


def profiles_dir(settings_path):
    return os.path.join(os.path.dirname(os.path.abspath(settings_path)), "profiles")


def safe_profile_name(name):
    name = (name or "").strip()
    for ch in '\\/:*?"<>|':
        if ch in name:
            return ""
    if name in (".", "..") or len(name) > 60:
        return ""
    return name


def list_profiles(settings_path):
    folder = profiles_dir(settings_path)
    try:
        names = [os.path.splitext(f)[0] for f in os.listdir(folder) if f.lower().endswith(".json")]
    except OSError:
        return []
    return sorted(names, key=lambda v: v.lower())
