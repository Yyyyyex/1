# -*- coding: utf-8 -*-
"""翻译引擎：OpenAI 兼容 /chat/completions（默认 DeepSeek）、DeepL、Google、本地 Ollama，带缓存。"""
import hashlib
import html
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

log = logging.getLogger("transbubble")

SYSTEM_PROMPT = (
    "你是专业翻译。自动识别用户给出的外语段落，把它翻译成{target}，只输出译文，不要解释，"
    "不要加引号或标题。保留原文的换行与语气；专有名词、代码、网址保持原样。"
)


STYLE_PROMPTS = {
    "直译准确": "风格要求：直译、忠实准确，尽量贴近原文结构与用词，不随意增删。",
    "自然流畅": "风格要求：自然流畅，符合目标语言母语者的表达习惯，可适当调整语序。",
    "口语化": "风格要求：口语化、轻松易懂，像日常对话一样表达。",
    "正式书面": "风格要求：正式、书面化，用词严谨得体。",
    "学术严谨": "风格要求：学术、严谨，术语准确，句式规范。",
}
GLOSSARY_LIMIT = 80

DEEPL_FREE = "https://api-free.deepl.com/v2/translate"
DEEPL_PRO = "https://api.deepl.com/v2/translate"
GOOGLE_DEFAULT = "https://translation.googleapis.com/language/translate/v2"
OLLAMA_DEFAULT = "http://127.0.0.1:11434/v1"
OLLAMA_DEFAULT_MODEL = "qwen2.5:7b"
PROVIDER_NAMES = {"openai": "OpenAI 兼容", "deepl": "DeepL", "google": "Google 翻译",
                  "ollama": "本地 Ollama"}

DEEPL_TARGET = {
    "简体中文": "ZH-HANS", "繁体中文": "ZH-HANT", "English": "EN-US", "日本語": "JA",
    "한국어": "KO", "Français": "FR", "Deutsch": "DE", "Español": "ES",
    "Português": "PT-PT", "Italiano": "IT", "Nederlands": "NL", "Polski": "PL",
    "Русский": "RU", "Українська": "UK", "Türkçe": "TR", "Tiếng Việt": "VI",
    "Bahasa Indonesia": "ID", "ไทย": "TH", "العربية": "AR", "हिन्दी": "HI",
}
DEEPL_SOURCE = dict(DEEPL_TARGET)
DEEPL_SOURCE.update({"简体中文": "ZH", "繁体中文": "ZH", "English": "EN", "Português": "PT"})
GOOGLE_CODES = {
    "简体中文": "zh-CN", "繁体中文": "zh-TW", "English": "en", "日本語": "ja",
    "한국어": "ko", "Français": "fr", "Deutsch": "de", "Español": "es",
    "Português": "pt", "Italiano": "it", "Nederlands": "nl", "Polski": "pl",
    "Русский": "ru", "Українська": "uk", "Türkçe": "tr", "Tiếng Việt": "vi",
    "Bahasa Indonesia": "id", "ไทย": "th", "العربية": "ar", "हिन्दी": "hi",
}


def provider_of(cfg):
    p = str((cfg or {}).get("provider") or "openai").strip().lower()
    return p if p in PROVIDER_NAMES else "openai"


def api_base_for(cfg):
    """按引擎给出实际接口地址；Ollama/DeepL/Google 留默认地址时自动修正。"""
    base = str((cfg or {}).get("api_base") or "").strip()
    p = provider_of(cfg)
    if p == "ollama" and (not base or "api.deepseek.com" in base):
        return OLLAMA_DEFAULT
    if p == "deepl" and (not base or "api.deepseek.com" in base or "deepl.com" in base.lower()):
        return ""
    if p == "google" and (not base or "api.deepseek.com" in base or "googleapis.com" in base.lower()):
        return GOOGLE_DEFAULT
    return base


def parse_glossary(raw):
    """把术语表文本解析成 [(原文, 译文)]；支持「原文=译文」和「原文: 译文」两种写法。"""
    out = []
    if not isinstance(raw, str):
        return out
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        src = dst = ""
        for sep in ("\t", "=>", "=", ":", "："):
            if sep in line:
                src, dst = line.split(sep, 1)
                break
        src, dst = src.strip(), dst.strip()
        if not src or not dst:
            continue
        item = (src[:120], dst[:120])
        if item not in out:
            out.append(item)
        if len(out) >= GLOSSARY_LIMIT:
            break
    return out


def prompt_extras(cfg):
    """风格、术语表、额外要求拼出来的补充提示词；都没配置时返回空串。"""
    parts = []
    style = str(cfg.get("style") or "").strip()
    if style and style != "默认" and style in STYLE_PROMPTS:
        parts.append(STYLE_PROMPTS[style])
    glossary = parse_glossary(cfg.get("glossary") or "")
    if glossary:
        lines = ["术语表（原文=>译文，原文出现时必须按此翻译）："]
        lines += ["%s=>%s" % (a, b) for a, b in glossary]
        parts.append("\n".join(lines))
    custom = str(cfg.get("custom_prompt") or "").strip()
    if custom:
        parts.append("额外要求：" + custom[:1000])
    return "\n\n".join(parts)


def prompt_fingerprint(cfg):
    """只受风格/术语/额外要求影响的短指纹，用来隔离缓存。"""
    extras = prompt_extras(cfg)
    if not extras:
        return ""
    return hashlib.sha1(extras.encode("utf-8")).hexdigest()[:12]


def system_prompt(cfg):
    """按配置生成系统提示词；指定原文语言时明确告诉模型从哪种语言翻译。"""
    target = cfg.get("target_lang") or "简体中文"
    source = cfg.get("source_lang") or "自动识别"
    if source != "自动识别":
        base = ("你是专业翻译。把用户给出的%s段落翻译成%s，只输出译文，不要解释，"
                "不要加引号或标题。保留原文的换行与语气；专有名词、代码、网址保持原样。"
                % (source, target))
    else:
        base = SYSTEM_PROMPT.format(target=target)
    extras = prompt_extras(cfg)
    if extras:
        base = base + "\n\n" + extras
    return base

WORD_PROMPT = (
    "你是英汉词典。用户在读英文文章时把鼠标停在一个单词上。请解释这个单词，只输出下面几行，"
    "每行以标签开头、用中文冒号分隔；信息不确定就省略那一行，不要写别的内容：\n"
    "音标：<国际音标>\n"
    "词性：<如 n. / v. / adj.>\n"
    "释义：<主要的中文意思，一行写完>\n"
    "句中：<这个词在给定句子里的意思；没有句子就省略>\n"
    "搭配：<最常见的一两个搭配或同义词，一行写完>"
)


def model_candidates(cfg):
    """要尝试的模型列表：优先多选的 models，没有就退回单个 model。"""
    out = []
    raw = cfg.get("models")
    if isinstance(raw, (list, tuple)):
        for m in raw:
            if isinstance(m, str):
                m = m.strip()
                if m and m not in out:
                    out.append(m)
    if not out:
        single = str(cfg.get("model") or "").strip()
        out = [single or "deepseek-chat"]
    return out


class TranslatedText(str):
    """带实际模型名的译文；仍可当普通字符串使用，气泡据此显示模型。

    cached=True 表示直接来自缓存（没有发请求）；requests 是这次实际发出的请求数
    （长段落按块拆开、模型回退都会让请求数大于 1）。用量统计按这两个值记账。
    """

    def __new__(cls, text, model, cached=False, requests=1):
        obj = str.__new__(cls, text)
        obj.model = model or ""
        obj.cached = bool(cached)
        obj.requests = int(requests)
        return obj


def _fallback_allowed(err):
    """模型失败后是否值得换下一个：仅服务端明确返回且非鉴权错误时。"""
    status = getattr(err, "http_status", None)
    return status is not None and status not in (401, 403)


class TranslateError(Exception):
    """翻译失败，消息会直接显示在气泡里。"""


class Cancelled(Exception):
    """鼠标已经移走，这次翻译不需要了。"""


def clean_key(key):
    """去掉密钥里误粘的空白和开头的 Bearer（很多人连 Bearer 一起复制了）。"""
    key = (key or "").strip()
    if key[:7].lower() == "bearer ":
        key = key[7:]
    return "".join(key.split())


def _cjk(ch):
    return bool(ch) and ("\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff"
                        or "\uac00" <= ch <= "\ud7af")


def split_text(text, limit=3000):
    """把很长的段落按句子切成若干块，每块不超过 limit 个字符。"""
    if len(text) <= limit:
        return [text]
    # 英文句号后要有空格才断（避免把 3.14 切开）；中日韩的句号、问号、叹号直接断
    sentences = [s.strip() for s in re.split(r"(?<=[。！？])|(?<=[.!?])\s+", text) if s.strip()]
    chunks, cur = [], ""
    for s in sentences:
        if not cur:
            cur = s
        elif len(cur) + len(s) <= limit:
            cur += ("" if _cjk(cur[-1]) or _cjk(s[0]) else " ") + s
        else:
            chunks.append(cur)
            cur = s
        while len(cur) > limit:            # 极长的单句：硬切
            chunks.append(cur[:limit])
            cur = cur[limit:]
    if cur:
        chunks.append(cur)
    return chunks


class TranslationCache:
    """按"模型 + 目标语言 + 原文"缓存译文，重复扫到同一段时直接显示。

    缓存平时只在内存里（同一段只请求一次）。persist=True 时才写进 path 指向的文件，
    下次启动还能直接用；persist=False 时完全不碰硬盘，并会删掉以前留下的文件。
    """

    def __init__(self, path, capacity=500, persist=False):
        self.path = path
        self.capacity = capacity
        self.persist = bool(persist)
        self._items = OrderedDict()
        self._models = {}
        self._dirty = 0
        self._lock = threading.RLock()
        if self.persist:
            self._load()
        else:
            self._discard_file()

    def set_persist(self, enable):
        """开关存盘。打开时立刻把内存里的译文写下去；关掉时删掉文件。"""
        enable = bool(enable)
        with self._lock:
            if enable == self.persist:
                return
            self.persist = enable
        if enable:
            self.save()
        else:
            self._discard_file()

    @staticmethod
    def make_key(text, model, target):
        raw = "\x00".join((model, target, text)).encode("utf-8")
        return hashlib.sha1(raw).hexdigest()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            if os.path.exists(self.path):
                log.warning("缓存文件 %s 读不出来（%r），已忽略", self.path, e)
            return
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, str) and v:
                    self._items[k] = v
            while len(self._items) > self.capacity:     # 超出容量的旧条目直接丢掉
                self._items.popitem(last=False)

    def _discard_file(self):
        for path in (self.path, self.path + ".tmp"):
            try:
                os.remove(path)
            except OSError:
                pass

    def get(self, key):
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def model_for(self, key, default=""):
        with self._lock:
            return self._models.get(key) or default

    def put(self, key, value, model=None):
        if not value:
            return                              # 空译文不缓存，下次还会重新请求
        with self._lock:
            self._items[key] = value
            if model:
                self._models[key] = str(model)
            else:
                self._models.pop(key, None)
            self._items.move_to_end(key)
            while len(self._items) > self.capacity:
                evicted_key, _ = self._items.popitem(last=False)
                self._models.pop(evicted_key, None)
            self._dirty += 1
            due = self.persist and self._dirty >= 20
        if due:                              # 攒够一批再落盘（不能抱着锁去写文件）
            self.save()

    def __len__(self):
        with self._lock:
            return len(self._items)

    def clear(self):
        """清空内存缓存；存盘模式下同时删除缓存文件。"""
        with self._lock:
            self._items.clear()
            self._models.clear()
            self._dirty = 0
        self._discard_file()

    def save(self):
        with self._lock:
            if not self.persist:             # 不存盘：什么都不写
                return
            if not self._dirty and os.path.exists(self.path):
                return
            items = dict(self._items)
            dirty = self._dirty
            self._dirty = 0
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("缓存写入失败：%r", e)
            with self._lock:
                self._dirty += dirty         # 写失败：改动留着，下次保存再试
            try:
                os.remove(tmp)
            except OSError:
                pass


class Translator:
    def __init__(self, settings, cache):
        self.settings = settings
        self.cache = cache

    # ------------------------------------------------------------ 基础 ----
    @staticmethod
    def endpoints(base):
        """要尝试的接口地址。

        地址里没带 /v1 时，把带 /v1 的也当作备选：中转站两种写法都有，
        路径不对时对方常常返回 401 或 404。
        """
        base = (base or "").strip().rstrip("/")
        if not base:
            raise TranslateError("还没有填写接口地址（右键托盘图标 → 设置）")
        if base.endswith("/chat/completions"):
            return [base]
        urls = [base + "/chat/completions"]
        if not base.lower().endswith("/v1"):
            urls.append(base + "/v1/chat/completions")
        return urls

    @staticmethod
    def endpoint(base):
        return Translator.endpoints(base)[0]

    @staticmethod
    def model_endpoints(base):
        """OpenAI 兼容的模型列表地址；接口地址漏 /v1 时也试一下。"""
        base = (base or "").strip().rstrip("/")
        if not base:
            raise TranslateError("还没有填写接口地址（右键托盘图标 → 设置）")
        if base.endswith("/chat/completions"):
            base = base[:-len("/chat/completions")]
        urls = [base + "/models"]
        if not base.lower().endswith("/v1"):
            urls.append(base + "/v1/models")
        return urls

    def _request_context(self, accept, json_body=False):
        cfg = self.settings.data
        key = clean_key(cfg.get("api_key"))
        extra = parse_headers(cfg.get("custom_headers"))
        if not key and not extra and provider_of(cfg) != "ollama":
            raise TranslateError("还没有填写 API Key（右键托盘图标 → 设置）")
        if "://" in key:
            raise TranslateError("API Key 里填的像是网址（https://…），这里应该填中转站给的密钥")
        headers = {"Accept": accept, "User-Agent": "TransBubble/1.0"}
        if json_body:
            headers["Content-Type"] = "application/json"
        if key:
            headers["Authorization"] = "Bearer " + key
        headers.update(extra)                  # 自定义请求头可以顶掉上面的默认值
        return cfg, key, extra, headers

    def list_models(self):
        """查询接口提供的模型列表（GET /models）。"""
        provider = provider_of(self.settings.data)
        if provider in ("deepl", "google"):
            raise TranslateError("%s 不需要选模型，翻译时自动使用" % PROVIDER_NAMES[provider])
        cfg, key, extra, headers = self._request_context("application/json")
        opener = self._opener(cfg.get("proxy"))
        timeout = max(5, int(cfg.get("timeout_s") or 40))
        secrets = [v for v in ([key] if key else []) + list(extra.values()) if len(v) >= 6]
        urls = self.model_endpoints(api_base_for(cfg))
        for n, url in enumerate(urls):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with opener.open(req, timeout=timeout) as resp:
                    raw = resp.read()
            except urllib.error.HTTPError as e:
                detail = _redact(_http_error_text(e), secrets)
                log.warning("获取模型列表失败：%s %s → %s",
                            e.code, url, detail[:300])
                if e.code in (401, 404) and n < len(urls) - 1:
                    continue
                raise TranslateError("获取模型列表失败：接口返回 %s：%s%s"
                                     % (e.code, detail[:200], _http_hint(e.code))) from e
            except urllib.error.URLError as e:
                raise TranslateError("网络错误：%s" % _net_error_text(e)) from e
            except (socket.timeout, TimeoutError):
                raise TranslateError("连接超时（可在设置里调大超时时间）") from None
            except OSError as e:
                raise TranslateError("网络错误：%s" % _net_error_text(e)) from e
            return _model_ids(raw)
        raise TranslateError("获取模型列表失败")

    @staticmethod
    def _opener(proxy):
        proxy = (proxy or "").strip()
        if proxy == "direct":
            return urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if proxy:
            return urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        return urllib.request.build_opener()      # 默认跟随系统代理

    def _open(self, messages, stream, model=None):
        cfg, key, extra, headers = self._request_context(
            "text/event-stream" if stream else "application/json", json_body=True)
        provider = provider_of(cfg)
        model_name = model or cfg.get("model") or "deepseek-chat"
        if provider == "ollama" and model_name == "deepseek-chat":
            model_name = OLLAMA_DEFAULT_MODEL
        body = {
            "model": model_name,
            "messages": messages,
            "stream": bool(stream),
            "temperature": 0.2,
        }
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        opener = self._opener(cfg.get("proxy"))
        timeout = max(5, int(cfg.get("timeout_s") or 40))
        secrets = [v for v in ([key] if key else []) + list(extra.values()) if len(v) >= 6]
        urls = self.endpoints(api_base_for(cfg))
        for n, url in enumerate(urls):
            req = urllib.request.Request(url, data=data, method="POST", headers=headers)
            try:
                return opener.open(req, timeout=timeout)
            except urllib.error.HTTPError as e:
                detail = _redact(_http_error_text(e), secrets)
                log.warning("接口请求失败：%s %s（模型 %s，请求头 %s，密钥长度 %d）→ %s",
                            e.code, url, body["model"], sorted(headers), len(key), detail[:300])
                if e.code in (401, 404) and n < len(urls) - 1:
                    continue                    # 可能是地址少了 /v1：换下一个再试
                err = TranslateError("接口返回 %s：%s%s"
                                     % (e.code, detail[:200], _http_hint(e.code)))
                err.http_status = e.code
                raise err from e
            except urllib.error.URLError as e:
                raise TranslateError("网络错误：%s" % _net_error_text(e)) from e
            except (socket.timeout, TimeoutError):
                raise TranslateError("连接超时（可在设置里调大超时时间）") from None
            except OSError as e:
                raise TranslateError("网络错误：%s" % _net_error_text(e)) from e
        raise TranslateError("接口请求失败")

    # ------------------------------------------------------------ 翻译 ----
    @staticmethod
    def _read_all(resp, cancel=None):
        """读完整响应体；分块读取，让取消信号能在读取过程中生效。

        不支持分块读取的替身（测试里的假响应）自动退回一次性读取。
        """
        if cancel is None:
            return resp.read()
        parts = []
        while True:
            if cancel.is_set():
                raise Cancelled()
            try:
                block = resp.read(65536)
            except TypeError:
                return resp.read()
            if not block:
                break
            parts.append(block)
        return b"".join(parts)

    def _complete(self, messages, on_delta=None, cancel=None, model=None):
        """发一次请求，返回完整文本。流式没有内容时改用非流式再要一次。"""
        if cancel is not None and cancel.is_set():
            raise Cancelled()                 # 还没发请求就取消了
        use_stream = bool(self.settings.data.get("stream", True))
        resp = self._open(messages, stream=use_stream, model=model)
        if cancel is not None and cancel.is_set():
            resp.close()                      # 连上了但已经不需要了
            raise Cancelled()
        with resp:
            if use_stream and "text/event-stream" in (resp.headers.get("Content-Type") or ""):
                piece = "".join(self._iter_sse(resp, on_delta, cancel))
            else:                       # 服务端没按流式返回：当作普通 JSON
                piece = _message_content(self._read_all(resp, cancel))
                if on_delta:
                    on_delta(piece)
        if use_stream and not piece.strip():
            # 有的中转站流式只回一个 [DONE]：改用非流式再要一次
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            log.info("流式没有返回内容，改用非流式重试")
            resp = self._open(messages, stream=False, model=model)
            with resp:
                piece = _message_content(self._read_all(resp, cancel))
            if on_delta:
                on_delta(piece)
        return piece

    def _translate_web(self, provider, text, on_delta, cancel, force=False):
        """DeepL / Google 翻译：整段请求，不支持流式。"""
        cfg = self.settings.data
        target = cfg.get("target_lang") or "简体中文"
        source = cfg.get("source_lang") or "自动识别"
        cache_target = target if source == "自动识别" else "%s→%s" % (source, target)
        cache_model = "engine:" + provider
        key = self.cache.make_key(text, cache_model, cache_target)
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if not force:
            cached = self.cache.get(key)
            if cached is not None:
                if on_delta:
                    on_delta(cached)
                return TranslatedText(cached, PROVIDER_NAMES.get(provider, provider),
                                      cached=True, requests=0)
        parts = split_text(text)
        out = []
        for i, part in enumerate(parts):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if i and on_delta:
                on_delta("\n")
            piece = self._web_request(provider, cfg, part)
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if on_delta:
                on_delta(piece)
            out.append(piece)
        full = "\n".join(out).strip()
        if not full:
            raise TranslateError("接口没有返回译文")
        self.cache.put(key, full)
        return TranslatedText(full, PROVIDER_NAMES.get(provider, provider),
                              cached=False, requests=len(parts))

    def _web_request(self, provider, cfg, text):
        """向 DeepL / Google 翻译发一次请求，返回译文文本。"""
        key = clean_key(cfg.get("api_key"))
        extra = parse_headers(cfg.get("custom_headers"))
        opener = self._opener(cfg.get("proxy"))
        timeout = max(5, int(cfg.get("timeout_s") or 40))
        secrets = [v for v in ([key] if key else []) + list(extra.values()) if len(v) >= 6]
        target = cfg.get("target_lang") or "简体中文"
        source = cfg.get("source_lang") or "自动识别"
        name = PROVIDER_NAMES.get(provider, provider)
        if provider == "deepl":
            if not key:
                raise TranslateError("还没有填写 DeepL API Key（右键托盘图标 → 设置）")
            url = api_base_for(cfg) or (DEEPL_FREE if key.endswith(":fx") else DEEPL_PRO)
            form = {"text": text, "target_lang": DEEPL_TARGET.get(target, "EN-US")}
            if source != "自动识别" and source != target:
                src_code = DEEPL_SOURCE.get(source)
                if src_code:
                    form["source_lang"] = src_code
            data = urllib.parse.urlencode(form).encode("utf-8")
            headers = {"Authorization": "DeepL-Auth-Key " + key, "Accept": "application/json",
                       "Content-Type": "application/x-www-form-urlencoded",
                       "User-Agent": "TransBubble/1.0"}
            headers.update(extra)
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            raw = self._web_open(opener, req, timeout, secrets, name)
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
                return str(obj["translations"][0]["text"]).strip()
            except (ValueError, KeyError, IndexError, TypeError):
                raise TranslateError("%s 返回的内容看不懂：%s" % (name, raw[:120].decode("utf-8", "replace")))
        if provider == "google":
            if not key:
                raise TranslateError("还没有填写 Google 翻译 API Key（右键托盘图标 → 设置）")
            base = api_base_for(cfg) or GOOGLE_DEFAULT
            sep = "&" if "?" in base else "?"
            url = base if "key=" in base else base + sep + urllib.parse.urlencode({"key": key})
            body = {"q": text, "target": GOOGLE_CODES.get(target, "zh-CN"), "format": "text"}
            if source != "自动识别" and source != target:
                code = GOOGLE_CODES.get(source)
                if code:
                    body["source"] = code
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers = {"Accept": "application/json", "Content-Type": "application/json",
                       "User-Agent": "TransBubble/1.0"}
            headers.update(extra)
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            raw = self._web_open(opener, req, timeout, secrets, name)
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
                return html.unescape(str(obj["data"]["translations"][0]["translatedText"])).strip()
            except (ValueError, KeyError, IndexError, TypeError):
                raise TranslateError("%s 返回的内容看不懂：%s" % (name, raw[:120].decode("utf-8", "replace")))
        raise TranslateError("不支持的翻译引擎：%s" % provider)

    @staticmethod
    def _web_open(opener, req, timeout, secrets, name):
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            detail = _redact(_http_error_text(e), secrets)
            log.warning("%s 请求失败：%s → %s", name, e.code, detail[:300])
            err = TranslateError("%s 接口返回 %s：%s%s"
                                 % (name, e.code, detail[:200], _http_hint(e.code)))
            err.http_status = e.code
            raise err from e
        except urllib.error.URLError as e:
            raise TranslateError("网络错误：%s" % _net_error_text(e)) from e
        except (socket.timeout, TimeoutError):
            raise TranslateError("连接超时（可在设置里调大超时时间）") from None
        except OSError as e:
            raise TranslateError("网络错误：%s" % _net_error_text(e)) from e

    def translate(self, text, on_delta=None, cancel=None, force=False, prefer_model=None):
        """翻译一段文字。多选模型时按列表顺序尝试，失败自动换下一个。

        force=True  跳过缓存读取（气泡上的「重试」用）。
        prefer_model 指定优先使用的模型（气泡上的「换模型」用）。
        """
        if text == "":
            return TranslatedText("", "", cached=True, requests=0)
        if cancel is not None and cancel.is_set():
            raise Cancelled()                     # 还没开始就取消了
        cfg = self.settings.data
        provider = provider_of(cfg)
        if provider in ("deepl", "google"):
            return self._translate_web(provider, text, on_delta, cancel, force=force)
        target = cfg.get("target_lang") or "简体中文"
        source = cfg.get("source_lang") or "自动识别"
        cache_target = target if source == "自动识别" else "%s→%s" % (source, target)
        fp = prompt_fingerprint(cfg)
        if fp:                               # 风格/术语/额外要求变了，不能复用旧缓存
            cache_target += "\x00p" + fp
        cache_target = provider + "\x00" + cache_target   # 同名模型换服务商/换本地引擎不串缓存
        prompt = system_prompt(cfg)
        models = model_candidates(cfg)
        if prefer_model:
            models = [prefer_model] + [m for m in models if m != prefer_model]
        if not force:
            for model in models:             # 先看任一已选模型是否已有缓存
                key = self.cache.make_key(text, model, cache_target)
                cached = self.cache.get(key)
                if cached is not None:
                    if on_delta:
                        on_delta(cached)
                    return TranslatedText(cached, self.cache.model_for(key, model), cached=True, requests=0)
        calls = 0                           # 实际发出的请求数（含失败的模型和分块）
        for idx, model in enumerate(models):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            key = self.cache.make_key(text, model, cache_target)

            emitted = False

            def emit(piece):
                nonlocal emitted
                if piece:
                    emitted = True
                if on_delta:
                    on_delta(piece)

            try:
                parts = split_text(text)
                out = []
                for i, part in enumerate(parts):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    if i:
                        emit("\n")
                    messages = [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": part},
                    ]
                    calls += 1
                    out.append(self._complete(messages, emit, cancel, model=model))
                full = "\n".join(out).strip()
                if not full:
                    raise TranslateError("接口没有返回译文")
                self.cache.put(key, str(full), model=model)
                return TranslatedText(full, model, cached=False, requests=max(1, calls))
            except Cancelled:
                raise
            except TranslateError as e:
                if idx < len(models) - 1 and not emitted and _fallback_allowed(e):
                    log.info("模型 %s 失败，改用下一个模型：%s", model, e)
                    continue
                raise
        raise TranslateError("没有可用的模型")

    def explain_word(self, word, sentence=None, on_delta=None, cancel=None):
        """解释一个单词：音标、词性、释义、在句子里的意思、常见搭配。"""
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        cfg = self.settings.data
        provider = provider_of(cfg)
        if provider in ("deepl", "google"):
            raise TranslateError("%s 不支持单词解释，请改用 OpenAI 兼容接口或本地 Ollama"
                                 % PROVIDER_NAMES[provider])
        models = model_candidates(cfg)

        def cache_key(m):
            return self.cache.make_key(
                "word\x00" + word.lower() + "\x00" + (sentence or ""), m, provider)

        for model in models:
            cached = self.cache.get(cache_key(model))
            if cached is not None:
                if on_delta:
                    on_delta(cached)
                return TranslatedText(cached, self.cache.model_for(key, model), cached=True, requests=0)
        calls = 0
        for idx, model in enumerate(models):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            key = cache_key(model)

            emitted = False

            def emit(piece):
                nonlocal emitted
                if piece:
                    emitted = True
                if on_delta:
                    on_delta(piece)

            content = "单词：" + word
            if sentence:
                content += "\n句子：" + sentence
            messages = [{"role": "system", "content": WORD_PROMPT},
                        {"role": "user", "content": content}]
            try:
                calls += 1
                full = self._complete(messages, emit, cancel, model=model).strip()
                if not full:
                    raise TranslateError("接口没有返回解释")
                self.cache.put(key, str(full), model=model)
                return TranslatedText(full, model, cached=False, requests=max(1, calls))
            except Cancelled:
                raise
            except TranslateError as e:
                if idx < len(models) - 1 and not emitted and _fallback_allowed(e):
                    log.info("模型 %s 失败，改用下一个模型：%s", model, e)
                    continue
                raise
        raise TranslateError("没有可用的模型")

    @staticmethod
    def _iter_sse(resp, on_delta, cancel):
        for raw in resp:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                obj = json.loads(payload)
            except ValueError:
                continue
            choices = obj.get("choices") or []
            if not choices:
                continue
            piece = (choices[0].get("delta") or {}).get("content")
            if piece:
                if on_delta:
                    on_delta(piece)
                yield piece

    def test(self):
        """设置窗口里的"测试连接"：用选中的模型依次试一句很短的话。"""
        cfg = self.settings.data
        provider = provider_of(cfg)
        if provider in ("deepl", "google"):
            return self._web_request(provider, cfg, "Hello, nice to meet you.")
        models = model_candidates(cfg)
        messages = [
            {"role": "system", "content": system_prompt(cfg)},
            {"role": "user", "content": "Hello, nice to meet you."},
        ]
        for idx, model in enumerate(models):
            try:
                resp = self._open(messages, stream=False, model=model)
                with resp:
                    return _message_content(resp.read())
            except TranslateError as e:
                if idx < len(models) - 1 and _fallback_allowed(e):
                    continue
                raise
        raise TranslateError("没有可用的模型")


def _model_ids(raw):
    """从 /models 的返回里取出模型名，兼容 data/models 和字符串数组。"""
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise TranslateError("获取模型列表失败：返回内容不是 JSON：%s"
                             % raw[:120].decode("utf-8", "replace"))
    items = obj
    if isinstance(obj, dict):
        items = obj.get("data")
        if items is None:
            items = obj.get("models")
    if not isinstance(items, list):
        raise TranslateError("获取模型列表失败：返回里没有 data 列表")
    out = []
    for item in items:
        if isinstance(item, str):
            mid = item
        elif isinstance(item, dict):
            mid = item.get("id") or item.get("model") or item.get("name")
        else:
            continue
        if isinstance(mid, str):
            mid = mid.strip()
            if mid and mid not in out:
                out.append(mid)
    if not out:
        raise TranslateError("接口没有返回可用的模型")
    return out


def parse_headers(text):
    """把"每行一个 名称: 值"的自定义请求头解析成字典。

    文档里常写成 `[名称]: 值]`，方括号会被自动去掉。
    """
    out = {}
    for n, line in enumerate((text or "").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if name.startswith("["):
            # 文档里常写成 [名称]: 值、[名称]: 值] 或 [名称: 值]，方括号都去掉
            name = name[1:].strip()
            if name.endswith("]"):
                name = name[:-1].strip()
            if value.endswith("]"):
                value = value[:-1].strip()
        name = name.strip("\"'`")
        if not sep or not name:
            raise TranslateError("自定义请求头第 %d 行格式不对，应该写成「名称: 值」" % n)
        out[name] = value
    return out


def has_custom_headers(text):
    """是否至少有一行有效的「名称: 值」；纯注释/模板行不算。

    格式错误的非空行按"有填写"处理，让后续请求给出具体的行号错误。
    """
    try:
        return bool(parse_headers(text))
    except TranslateError:
        return bool((text or "").strip())


def _message_content(data):
    try:
        obj = json.loads(data.decode("utf-8", "replace"))
        return (obj["choices"][0]["message"]["content"] or "").strip()
    except (ValueError, KeyError, IndexError, TypeError):
        raise TranslateError("接口返回的内容看不懂：%s" % data[:120].decode("utf-8", "replace"))


def _redact(text, secrets):
    """把报错信息里可能回显的密钥换成 ***（日志和气泡里都不该出现密钥）。"""
    for s in secrets:
        if not s:
            continue
        for form in (s, urllib.parse.quote(s, safe=""), urllib.parse.quote_plus(s)):
            if form:
                text = text.replace(form, "***")
    return text


def _net_error_text(err):
    """把 urllib/socket 的底层异常翻译成能看懂的提示。"""
    reason = getattr(err, "reason", err)
    if isinstance(reason, socket.gaierror):
        return "无法解析服务器地址（检查网络、接口地址或代理）"
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return "连接超时（可在设置里调大超时时间）"
    text = str(reason) or str(err) or "未知网络错误"
    low = text.lower()
    if "certificate" in low or "ssl" in low:
        return "证书校验失败（检查代理、证书或系统时间）：%s" % text
    if "refused" in low:
        return "连接被拒绝（检查接口地址或代理）：%s" % text
    if "proxy" in low:
        return "代理连接失败（检查设置里的代理地址）：%s" % text
    if "reset by peer" in low or "connection reset" in low:
        return "连接被对方重置（网络不稳或被中间设备拦截）：%s" % text
    return text


def _http_hint(code):
    """常见 HTTP 状态码的补充说明。"""
    if code == 401:
        return "（检查 API Key 和自定义请求头；中转站的密钥也可能已失效）"
    if code == 402:
        return "（账户余额不足）"
    if code == 403:
        return "（接口拒绝访问：检查 API Key、额度或服务商权限）"
    if code == 404:
        return "（接口地址或模型名不对）"
    if code == 408:
        return "（服务端等待超时，稍后再试）"
    if code == 429:
        return "（请求太频繁或额度用尽，稍后再试）"
    if code >= 500:
        return "（服务端出错，稍后再试）"
    return ""


def _http_error_text(err):
    try:
        raw = err.read().decode("utf-8", "replace")
    except Exception:
        return str(err.reason or "")
    try:
        obj = json.loads(raw)
        msg = obj.get("error", {})
        if isinstance(msg, dict):
            text = msg.get("message") or msg.get("msg") or ""
        else:
            text = str(msg)
        if text:
            return str(text)[:200]
    except ValueError:
        pass
    text = " ".join(re.sub(r"<[^>]+>", " ", raw).split())   # 网关返回的 HTML 错误页：只留文字
    return text[:200] or str(err.reason or "")


def mock_translate(text, on_delta=None, cancel=None):
    """--mock 模式：不联网，按字符流式吐出一段假译文，方便调试界面。"""
    pieces = ["【模拟译文】", text[:60], "……"]
    for p in pieces:
        for ch in p:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if on_delta:
                on_delta(ch)
            time.sleep(0.02)
    return "".join(pieces)


def mock_explain_word(word, sentence=None, on_delta=None, cancel=None):
    """--mock 模式：假的单词解释。"""
    lines = ["音标：/ˈmɒk/", "词性：n.", "释义：模拟释义（%s）" % word,
             "搭配：mock test、fake sample"]
    if sentence:
        lines.insert(3, "句中：模拟句中义（%s）" % word)
    text = "\n".join(lines)
    for ch in text:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if on_delta:
            on_delta(ch)
        time.sleep(0.01)
    return text

