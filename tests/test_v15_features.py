# -*- coding: utf-8 -*-
"""v1.5.0 新功能测试：多语言/多引擎/历史生词用量/框选/主题与配置档案。"""
import io
import json
import os
import tempfile
import tkinter as tk
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from PIL import Image

import bubble
import capture
import config
import dialogs
import history as history_mod
import ocrlang
import trans_bubble
import translate
import tray
import winapi
from config import Settings


class _DummySettings:
    """最小 settings 替身：只实现 []/get。"""

    def __init__(self, **kw):
        self.data = dict(config.DEFAULTS)
        self.data.update(kw)

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, **kw):
        self.data.update(kw)

    def set(self, key, value):
        self.data[key] = value


class _FakeTray:
    def __init__(self):
        self.balloons = []

    def balloon(self, title, text):
        self.balloons.append((title, text))


class ConfigV15Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_20_languages_and_new_defaults(self):
        self.assertEqual(len(config.LANGS), 20)
        for name in ("简体中文", "繁体中文", "English", "日本語",
                     "한국어", "Français", "Deutsch", "Español", "Português", "Italiano",
                     "Nederlands", "Polski", "Русский", "Українська", "Türkçe",
                     "Tiếng Việt", "Bahasa Indonesia", "ไทย", "العربية", "हिन्दी"):
            self.assertIn(name, config.LANGS)
        self.assertEqual(config.SOURCE_LANGS[0], config.AUTO_LANG)
        self.assertEqual(len(config.SOURCE_LANGS), 21)
        d = config.DEFAULTS
        self.assertEqual(d["provider"], "openai")
        self.assertEqual(d["theme"], "light")
        self.assertEqual(d["font_family"], "微软雅黑")
        self.assertEqual(d["bubble_width"], 430)
        self.assertEqual(d["bubble_side"], "auto")
        self.assertTrue(d["history_enabled"])
        self.assertEqual(d["daily_limit_chars"], 0)
        self.assertEqual(d["price_per_million_chars"], 0.0)
        self.assertEqual(set(config.PROVIDERS), {"openai", "deepl", "google", "ollama"})
        self.assertEqual(set(config.PROVIDER_BY_LABEL.values()), set(config.PROVIDERS))

    def test_invalid_values_fallback_and_clamp(self):
        path = os.path.join(self.tmp, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "api_key": "", "provider": "bogus", "theme": "bogus",
                "font_family": "bogus", "bubble_side": "bogus",
                "bubble_width": 100, "daily_limit_chars": -5,
                "price_per_million_chars": -1.0,
            }, f)
        s = Settings(path)
        self.assertEqual(s["provider"], "openai")
        self.assertEqual(s["theme"], "light")
        self.assertEqual(s["font_family"], "微软雅黑")
        self.assertEqual(s["bubble_side"], "auto")
        self.assertEqual(s["bubble_width"], 300)
        self.assertEqual(s["daily_limit_chars"], 0)
        self.assertEqual(s["price_per_million_chars"], 0.0)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"api_key": "", "bubble_width": 9999,
                       "daily_limit_chars": 500, "price_per_million_chars": 2.5}, f)
        s = Settings(path)
        self.assertEqual(s["bubble_width"], 760)
        self.assertEqual(s["daily_limit_chars"], 500)
        self.assertAlmostEqual(s["price_per_million_chars"], 2.5)

    def test_float_save_and_reload(self):
        path = os.path.join(self.tmp, "settings.json")
        s = Settings(path)
        s.update(price_per_million_chars=1.25, provider="ollama",
                 api_key="sk-secret", theme="dark", font_family="黑体",
                 bubble_width=600, bubble_side="above", history_enabled=False,
                 daily_limit_chars=1234)
        s2 = Settings(path)
        self.assertAlmostEqual(s2["price_per_million_chars"], 1.25)
        self.assertEqual(s2["provider"], "ollama")
        self.assertEqual(s2["api_key"], "sk-secret")
        self.assertEqual(s2["theme"], "dark")
        self.assertEqual(s2["font_family"], "黑体")
        self.assertEqual(s2["bubble_width"], 600)
        self.assertEqual(s2["bubble_side"], "above")
        self.assertIs(s2["history_enabled"], False)
        self.assertEqual(s2["daily_limit_chars"], 1234)

    def test_export_import_roundtrip(self):
        path = os.path.join(self.tmp, "settings.json")
        out = os.path.join(self.tmp, "exported.json")
        s = Settings(path)
        s.update(api_key="sk-roundtrip", target_lang="日本語", theme="dark")
        s.export_to(out)
        self.assertTrue(os.path.isfile(out))
        with open(out, "r", encoding="utf-8") as f:
            raw = json.load(f)
        self.assertNotIn("sk-roundtrip", raw.get("api_key", ""))
        other = Settings(os.path.join(self.tmp, "other.json"))
        other.import_from(out)
        self.assertEqual(other["api_key"], "sk-roundtrip")
        self.assertEqual(other["target_lang"], "日本語")
        self.assertEqual(other["theme"], "dark")
        with open(os.path.join(self.tmp, "bad.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        with self.assertRaises(OSError):
            other.import_from(os.path.join(self.tmp, "bad.json"))
        with open(os.path.join(self.tmp, "list.json"), "w", encoding="utf-8") as f:
            f.write("[]")
        with self.assertRaises(OSError):
            other.import_from(os.path.join(self.tmp, "list.json"))
        with self.assertRaises(OSError):
            other.import_from(os.path.join(self.tmp, "missing.json"))

    def test_profiles(self):
        self.assertEqual(config.safe_profile_name(""), "")
        self.assertEqual(config.safe_profile_name("a/b"), "")
        self.assertEqual(config.safe_profile_name(".."), "")
        self.assertEqual(config.safe_profile_name("."), "")
        self.assertEqual(config.safe_profile_name("x" * 61), "")
        self.assertEqual(config.safe_profile_name(" 工作 配置 "), "工作 配置")
        path = os.path.join(self.tmp, "settings.json")
        s = Settings(path)
        s.update(target_lang="日本語", api_key="sk-prof")
        safe = s.save_profile("工作 配置")
        self.assertEqual(safe, "工作 配置")
        self.assertEqual(s.list_profiles(), ["工作 配置"])
        self.assertTrue(os.path.isfile(os.path.join(s.profiles_dir(), "工作 配置.json")))
        s.update(target_lang="English", api_key="sk-other")
        s.load_profile("工作 配置")
        self.assertEqual(s["target_lang"], "日本語")
        self.assertEqual(s["api_key"], "sk-prof")
        with self.assertRaises(ValueError):
            s.save_profile("bad/name")
        with self.assertRaises(OSError):
            s.load_profile("nope")
        self.assertEqual(config.list_profiles(path), ["工作 配置"])


class CaptureV15Tests(unittest.TestCase):
    def test_target_script_covers_20_languages(self):
        for lang in config.LANGS:
            self.assertIsNotNone(ocrlang.target_script(lang), lang)
        self.assertEqual(ocrlang.target_script("ไทย"), "thai")
        self.assertEqual(ocrlang.target_script("हिन्दी"), "devanagari")
        self.assertEqual(ocrlang.target_script("日本語"), "kana")
        self.assertEqual(ocrlang.target_script("한국어"), "hangul")

    def test_guess_language_and_is_translatable(self):
        self.assertEqual(capture.guess_language("This is a simple English sentence for test"), "English")
        self.assertEqual(capture.guess_language("Ceci est une phrase simple en français"), "Français")
        self.assertEqual(capture.guess_language("Esta es una frase sencilla en español"), "Español")
        self.assertTrue(capture.is_translatable("Ceci est une phrase simple en français", "English"))
        self.assertTrue(capture.is_translatable("Ceci est une phrase simple en français", "简体中文"))
        self.assertFalse(capture.is_translatable("Ceci est une phrase simple en français", "Français"))
        self.assertFalse(capture.is_translatable("This is a simple English sentence", "English"))
        self.assertTrue(capture.is_translatable("This is a simple English sentence", "Français"))
        # 显式源语言时按目标语言判断
        self.assertTrue(capture.is_translatable("This is a simple English sentence", "简体中文",
                                               source_lang="English"))
        self.assertFalse(capture.is_translatable("This is a simple English sentence", "English",
                                                source_lang="English"))
        self.assertFalse(capture.is_translatable("This is a simple English sentence", "简体中文",
                                                source_lang="日本語"))
        self.assertFalse(capture.is_translatable("", "简体中文"))

    def _run_region(self, recognized, rect=(10, 20, 210, 120), accept=None, lang="auto"):
        img = Image.new("RGB", (rect[2] - rect[0], rect[3] - rect[1]), "white")
        with mock.patch.object(winapi, "grab_screen", return_value=img) as grab, \
                mock.patch.object(capture.OcrReader, "_recognize_best", return_value=recognized):
            cap = capture.read_region(rect, lang, accept=accept)
        return cap, grab

    def test_read_region_joins_lines_and_scales(self):
        cap, grab = self._run_region([
            ("Hello world", 10, 10, 200, 30, []),
            ("second line", 10, 34, 200, 54, []),
        ])
        grab.assert_called_once_with((10, 20, 210, 120))
        self.assertIsNotNone(cap.paragraph)
        p = cap.paragraph
        self.assertEqual(p.source, "ocr")
        self.assertEqual(p.text, "Hello world second line")
        self.assertEqual(len(p.lines), 2)
        # 缩放 1.5 后坐标除以 scale 再加回选区左上角，仍在选区内
        self.assertGreaterEqual(p.rect[0], 10)
        self.assertGreaterEqual(p.rect[1], 20)
        self.assertLessEqual(p.rect[2], 210)
        self.assertLessEqual(p.rect[3], 120)
        self.assertLess(p.rect[0], 20)

    def test_read_region_splits_paragraph_on_large_gap(self):
        cap, _ = self._run_region([
            ("First paragraph", 10, 10, 200, 30, []),
            ("Second paragraph", 10, 80, 200, 100, []),
        ])
        self.assertEqual(cap.paragraph.text, "First paragraph\nSecond paragraph")

    def test_read_region_empty_and_error_paths(self):
        cap, grab = self._run_region([], )
        self.assertIsNone(cap.paragraph)
        grab.assert_called_once()
        # 选区太小：不截图
        img = Image.new("RGB", (10, 10), "white")
        with mock.patch.object(winapi, "grab_screen", return_value=img) as grab2:
            cap = capture.read_region((0, 0, 2, 2))
        self.assertIsNone(cap.paragraph)
        grab2.assert_not_called()
        # 截图失败
        with mock.patch.object(winapi, "grab_screen", side_effect=OSError("no screen")):
            self.assertIsNone(capture.read_region((0, 0, 100, 100)).paragraph)
        # accept 拒绝
        cap, _ = self._run_region([("Hello", 10, 10, 200, 30, [])],
                                  accept=lambda p: False)
        self.assertIsNone(cap.paragraph)
        # 识别异常
        img = Image.new("RGB", (100, 50), "white")
        with mock.patch.object(winapi, "grab_screen", return_value=img), \
                mock.patch.object(capture.OcrReader, "_recognize_best", side_effect=RuntimeError("x")):
            self.assertIsNone(capture.read_region((0, 0, 100, 50)).paragraph)


class HistoryV15Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_history_store_add_dedup_persist_capacity_clear(self):
        path = os.path.join(self.tmp, "history.json")
        h = history_mod.HistoryStore(path, capacity=3)
        h.add("Hello", "你好", model="m1", src="English", tgt="简体中文")
        h.add("World", "世界", model="m1")
        h.add("Hello", "你好 " + "", model="m1")
        self.assertEqual(len(h), 2)
        self.assertEqual(h.list()[0]["source"], "Hello")
        h.add("One", "一", model="m1")
        h.add("Two", "二", model="m1")
        self.assertEqual(len(h), 3)
        self.assertEqual([e["source"] for e in h.list()], ["Two", "One", "Hello"])
        h2 = history_mod.HistoryStore(path, capacity=3)
        self.assertEqual(len(h2), 3)
        self.assertEqual(h2.list()[0]["source"], "Two")
        self.assertIsNone(h.add("", "x"))
        self.assertIsNone(h.add("x", ""))
        h.clear()
        self.assertEqual(len(h), 0)
        self.assertEqual(len(history_mod.HistoryStore(path)), 0)

    def test_vocab_book_dedup_export_csv_anki(self):
        path = os.path.join(self.tmp, "vocab.json")
        v = history_mod.VocabBook(path, capacity=2)
        v.add("bank", "The bank is near.", "银行\n河岸")
        v.add("Money", "Money talks.", "金钱")
        v.add("BANK", "A river bank.", "河岸")
        self.assertEqual(len(v), 2)
        self.assertEqual(v.list()[0]["word"], "BANK")
        self.assertTrue(v.list()[0]["sentence"])
        self.assertIsNone(v.add("", "x", "y"))
        csv_path = os.path.join(self.tmp, "vocab.csv")
        v.export_csv(csv_path)
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(__import__("csv").reader(f))
        self.assertEqual(rows[0], ["时间", "单词", "句子", "解释"])
        self.assertEqual(rows[1][1], "BANK")
        self.assertEqual(len(rows), 3)
        anki_path = os.path.join(self.tmp, "vocab.tsv")
        v.export_anki(anki_path)
        with open(anki_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(lines[0].split("\t")), 2)
        self.assertIn("<small>A river bank.</small>", lines[0])
        self.assertNotIn("\n", lines[0])
        self.assertEqual(lines[0].split("\t")[1], "河岸")
        v2 = history_mod.VocabBook(path)
        self.assertEqual(len(v2), 2)
        v.clear()
        self.assertEqual(len(history_mod.VocabBook(path)), 0)

    def test_history_export_anki_escapes_newline(self):
        h = history_mod.HistoryStore(os.path.join(self.tmp, "h.json"))
        h.add("line1\nline2", "第一行\n第二行", model="m1")
        p = os.path.join(self.tmp, "h.tsv")
        h.export_anki(p)
        with open(p, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0], "line1<br>line2\t第一行<br>第二行")
        csv_path = os.path.join(self.tmp, "h.csv")
        h.export_csv(csv_path)
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(__import__("csv").reader(f))
        self.assertEqual(rows[0][0], "时间")
        self.assertEqual(len(rows), 2)

    def test_usage_stats(self):
        path = os.path.join(self.tmp, "usage.json")
        u = history_mod.UsageStats(path, keep_days=60)
        u.add(chars_in=10, chars_out=5, requests=1)
        u.add(chars_in=20, requests=2)
        today = u.today()
        self.assertEqual(today, {"requests": 3, "chars_in": 30, "chars_out": 5})
        self.assertEqual(u.total(), {"requests": 3, "chars_in": 30, "chars_out": 5})
        self.assertFalse(u.would_exceed(0, 100000))
        self.assertFalse(u.would_exceed(30, 0))
        self.assertTrue(u.would_exceed(30, 1))
        self.assertTrue(u.would_exceed(20, 0))
        self.assertAlmostEqual(u.estimate_cost(2.0), 35 * 2.0 / 1_000_000.0)
        self.assertEqual(u.estimate_cost(0), 0.0)
        u2 = history_mod.UsageStats(path)
        self.assertEqual(u2.today(), today)
        u2.reset_today()
        self.assertEqual(u2.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        self.assertEqual(u2.total(), {"requests": 0, "chars_in": 0, "chars_out": 0})

    def test_usage_prune_old_days(self):
        path = os.path.join(self.tmp, "usage.json")
        u = history_mod.UsageStats(path, keep_days=3)
        u.data["days"] = {
            "2000-01-01": {"requests": 1, "chars_in": 1, "chars_out": 1},
            "2000-01-02": {"requests": 1, "chars_in": 1, "chars_out": 1},
            "2000-01-03": {"requests": 1, "chars_in": 1, "chars_out": 1},
            "2000-01-04": {"requests": 1, "chars_in": 1, "chars_out": 1},
        }
        u.add(chars_in=1, requests=1)
        self.assertNotIn("2000-01-01", u.data["days"])
        self.assertIn("2000-01-04", u.data["days"])
        self.assertLessEqual(len(u.data["days"]), 3)


class _Resp:
    def __init__(self, body):
        self.body = body
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


class _Opener:
    def __init__(self, payload=None, exc=None):
        self.payload = payload
        self.exc = exc
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append((req, timeout))
        if self.exc is not None:
            raise self.exc
        if callable(self.payload):
            return _Resp(self.payload(req))
        return _Resp(self.payload if self.payload is not None else b"{}")


def _http_error(code, body=b"{}"):
    return urllib.error.HTTPError(
        "https://example.test", code, "err", {"Content-Type": "application/json"}, io.BytesIO(body))


class WebEngineV15Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.cache = translate.TranslationCache(os.path.join(self.tmp, "cache.json"), persist=False)

    def tearDown(self):
        self._tmp.cleanup()

    def _translator(self, **kw):
        st = _DummySettings(**kw)
        return translate.Translator(st, self.cache), st

    def test_api_base_for_and_provider_helpers(self):
        self.assertEqual(translate.api_base_for({"provider": "ollama", "api_base": "https://api.deepseek.com/v1"}),
                         translate.OLLAMA_DEFAULT)
        self.assertEqual(translate.api_base_for({"provider": "ollama", "api_base": ""}),
                         translate.OLLAMA_DEFAULT)
        self.assertEqual(translate.api_base_for({"provider": "ollama", "api_base": "http://myhost:11434/v1"}),
                         "http://myhost:11434/v1")
        self.assertEqual(translate.api_base_for({"provider": "openai", "api_base": "https://x/v1"}),
                         "https://x/v1")
        self.assertEqual(translate.api_base_for({"provider": "deepl", "api_base": "https://api.deepseek.com/v1"}), "")
        self.assertEqual(translate.api_base_for({"provider": "deepl", "api_base": "https://x/v1"}), "https://x/v1")
        self.assertEqual(translate.api_base_for({"provider": "google", "api_base": ""}),
                         translate.GOOGLE_DEFAULT)
        self.assertEqual(translate.api_base_for({"provider": "google", "api_base": "https://x/v1"}), "https://x/v1")

    def test_deepl_request_free_and_pro(self):
        tr, st = self._translator(provider="deepl", api_key="abc:fx", api_base="",
                                  source_lang="自动识别", target_lang="简体中文")
        fake = _Opener(payload='{"translations":[{"text":"你好世界"}]}'.encode("utf-8"))
        with mock.patch.object(translate.Translator, "_opener", return_value=fake):
            out = tr._web_request("deepl", st.data, "Hello world")
        self.assertEqual(out, "你好世界")
        req, _timeout = fake.calls[0]
        self.assertEqual(req.full_url, translate.DEEPL_FREE)
        headers = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers.get("authorization"), "DeepL-Auth-Key abc:fx")
        form = urllib.parse.parse_qs(req.data.decode("utf-8"))
        self.assertEqual(form["text"], ["Hello world"])
        self.assertEqual(form["target_lang"], ["ZH-HANS"])
        self.assertNotIn("source_lang", form)
        # 显式源语言 + 专业版 key + 日语目标
        tr2, st2 = self._translator(provider="deepl", api_key="pro-key", api_base="",
                                    source_lang="English", target_lang="日本語")
        fake2 = _Opener(payload='{"translations":[{"text":"こんにちは"}]}'.encode("utf-8"))
        with mock.patch.object(translate.Translator, "_opener", return_value=fake2):
            out2 = tr2._web_request("deepl", st2.data, "Hello")
        self.assertEqual(out2, "こんにちは")
        req2, _ = fake2.calls[0]
        self.assertEqual(req2.full_url, translate.DEEPL_PRO)
        form2 = urllib.parse.parse_qs(req2.data.decode("utf-8"))
        self.assertEqual(form2["source_lang"], ["EN"])
        self.assertEqual(form2["target_lang"], ["JA"])

    def test_google_request_and_unescape(self):
        tr, st = self._translator(provider="google", api_key="g-key", api_base="",
                                  source_lang="English", target_lang="简体中文")
        fake = _Opener(payload=json.dumps({
            "data": {"translations": [{"translatedText": "A &amp; B"}]}
        }).encode("utf-8"))
        with mock.patch.object(translate.Translator, "_opener", return_value=fake):
            out = tr._web_request("google", st.data, "A & B")
        self.assertEqual(out, "A & B")
        req, _ = fake.calls[0]
        self.assertIn("translation.googleapis.com", req.full_url)
        self.assertIn("key=g-key", req.full_url)
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["q"], "A & B")
        self.assertEqual(body["target"], "zh-CN")
        self.assertEqual(body["format"], "text")
        self.assertEqual(body["source"], "en")
        # 自动源语言时不带 source
        st.data["source_lang"] = "自动识别"
        fake2 = _Opener(payload=json.dumps({
            "data": {"translations": [{"translatedText": "你好"}]}
        }).encode("utf-8"))
        with mock.patch.object(translate.Translator, "_opener", return_value=fake2):
            tr._web_request("google", st.data, "hello")
        body2 = json.loads(fake2.calls[0][0].data.decode("utf-8"))
        self.assertNotIn("source", body2)

    def test_web_errors_and_missing_key(self):
        tr, st = self._translator(provider="deepl", api_key="abc:fx", api_base="")
        err = _http_error(401, b'{"message":"bad key"}')
        fake = _Opener(exc=err)
        with mock.patch.object(translate.Translator, "_opener", return_value=fake):
            with self.assertRaises(translate.TranslateError) as cm:
                tr._web_request("deepl", st.data, "hello")
        self.assertEqual(getattr(cm.exception, "http_status", None), 401)
        self.assertIn("bad key", str(cm.exception))
        # Google 错误 JSON 结构
        trg, stg = self._translator(provider="google", api_key="g-key", api_base="")
        fake_g = _Opener(exc=_http_error(403, b'{"error":{"message":"quota denied"}}'))
        with mock.patch.object(translate.Translator, "_opener", return_value=fake_g):
            with self.assertRaises(translate.TranslateError) as cm2:
                trg._web_request("google", stg.data, "hello")
        self.assertEqual(getattr(cm2.exception, "http_status", None), 403)
        self.assertIn("quota denied", str(cm2.exception))
        # 缺少 key
        tr0, st0 = self._translator(provider="deepl", api_key="", api_base="")
        with self.assertRaises(translate.TranslateError):
            tr0._web_request("deepl", st0.data, "hello")
        trg0, stg0 = self._translator(provider="google", api_key="", api_base="")
        with self.assertRaises(translate.TranslateError):
            trg0._web_request("google", stg0.data, "hello")
        # 未知引擎
        with self.assertRaises(translate.TranslateError):
            tr0._web_request("bogus", st0.data, "hello")

    def test_translate_web_uses_cache_and_force_and_stream(self):
        tr, st = self._translator(provider="deepl", api_key="abc:fx", api_base="",
                                  source_lang="自动识别", target_lang="简体中文")
        calls = []

        def fake_web(provider, cfg, text):
            calls.append((provider, text))
            return "译文:" + text

        pieces = []
        with mock.patch.object(translate.Translator, "_web_request", side_effect=fake_web):
            out1 = tr.translate("hello", on_delta=pieces.append)
            out2 = tr.translate("hello")
            out3 = tr.translate("hello", force=True)
        self.assertEqual(str(out1), "译文:hello")
        self.assertIsInstance(out1, translate.TranslatedText)
        self.assertEqual(str(out2), "译文:hello")
        self.assertEqual(str(out3), "译文:hello")
        self.assertEqual(len(calls), 2)
        self.assertEqual(pieces, ["译文:hello"])
        self.assertEqual(out1.model, translate.PROVIDER_NAMES["deepl"])

    def test_ollama_request_no_key_and_default_model(self):
        tr, st = self._translator(provider="ollama", api_key="", api_base="https://api.deepseek.com/v1",
                                  model="deepseek-chat", stream=False)
        _cfg, _key, _extra, headers = tr._request_context("application/json")
        h0 = {k.lower(): v for k, v in headers.items()}
        self.assertNotIn("authorization", h0)
        fake = _Opener(payload=b'{"choices":[{"message":{"content":"ok"}}]}')
        with mock.patch.object(translate.Translator, "_opener", return_value=fake):
            resp = tr._open([{"role": "user", "content": "hi"}], stream=False)
            self.assertIsNotNone(resp)
        req = fake.calls[0][0]
        self.assertEqual(req.full_url, translate.OLLAMA_DEFAULT.rstrip("/") + "/chat/completions")
        h = {k.lower(): v for k, v in req.header_items()}
        self.assertNotIn("authorization", h)
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["model"], translate.OLLAMA_DEFAULT_MODEL)
        # 自定义模型不被替换
        tr2, _ = self._translator(provider="ollama", api_key="", api_base="", model="llama3:8b", stream=False)
        fake2 = _Opener(payload=b'{"choices":[{"message":{"content":"ok"}}]}')
        with mock.patch.object(translate.Translator, "_opener", return_value=fake2):
            tr2._open([{"role": "user", "content": "hi"}], stream=False)
        self.assertEqual(json.loads(fake2.calls[0][0].data.decode("utf-8"))["model"], "llama3:8b")

    def test_web_providers_unsupported_operations(self):
        tr, st = self._translator(provider="deepl", api_key="abc:fx", api_base="")
        with self.assertRaises(translate.TranslateError):
            tr.list_models()
        with self.assertRaises(translate.TranslateError):
            tr.explain_word("hello", "a sentence")
        tr2, _ = self._translator(provider="google", api_key="g", api_base="")
        with self.assertRaises(translate.TranslateError):
            tr2.list_models()
        with self.assertRaises(translate.TranslateError):
            tr2.explain_word("hello", "a sentence")

    def test_prefer_model_order(self):
        st = _DummySettings(provider="openai", api_base="https://example.test/v1",
                            api_key="sk-test", model="m1", models=["m1", "m2"],
                            stream=False, target_lang="简体中文")
        cache = translate.TranslationCache(os.path.join(self.tmp, "pref.json"), persist=False)
        seen = []

        class Rec(translate.Translator):
            def _complete(self, messages, on_delta, cancel, model):
                seen.append(model)
                return translate.TranslatedText("ok-" + model, model)

        tr = Rec(st, cache)
        out = tr.translate("hello", prefer_model="m2")
        self.assertEqual(seen, ["m2"])
        self.assertEqual(out.model, "m2")
        # 不同 prefer_model 命中不同缓存键
        out2 = tr.translate("hello", prefer_model="m1", force=True)
        self.assertEqual(seen, ["m2", "m1"])
        self.assertEqual(out2.model, "m1")


class BubbleAppearanceV15Tests(unittest.TestCase):
    def tearDown(self):
        bubble.configure(theme="light", font_family="微软雅黑", width=430, side="auto")

    def test_configure_and_clamp(self):
        bubble.configure(theme="dark", font_family="黑体", width=600, side="above")
        self.assertEqual(bubble.APPEARANCE["theme"], "dark")
        self.assertEqual(bubble.APPEARANCE["font_family"], "黑体")
        self.assertEqual(bubble.APPEARANCE["width"], 600)
        self.assertEqual(bubble.APPEARANCE["side"], "above")
        bubble.configure(width=100)
        self.assertEqual(bubble.APPEARANCE["width"], 300)
        bubble.configure(width=9999)
        self.assertEqual(bubble.APPEARANCE["width"], 760)
        bubble.configure(theme="bogus", font_family="bogus", side="bogus")
        self.assertEqual(bubble.APPEARANCE["theme"], "dark")
        self.assertEqual(bubble.APPEARANCE["font_family"], "黑体")
        self.assertEqual(bubble.APPEARANCE["side"], "above")

    def test_render_card_dark_vs_light_and_positions(self):
        bubble.configure(theme="light", font_family="微软雅黑", width=430, side="auto")
        light = bubble.render_card("Translated text " * 8, "Hello world " * 8, "", False, 16, 400, 96)
        bubble.configure(theme="dark", font_family="黑体", width=430, side="auto")
        dark = bubble.render_card("Translated text " * 8, "Hello world " * 8, "", False, 16, 400, 96)
        self.assertEqual(len(light), 4)
        self.assertEqual(len(dark), 4)
        img_l, margin_l, size_l, pos_l = light
        img_d, margin_d, size_d, pos_d = dark
        self.assertTrue(set(["original", "copy", "copy_original", "retry", "alt"]).issubset(pos_l))
        self.assertTrue(set(["original", "copy", "copy_original", "retry", "alt"]).issubset(pos_d))
        self.assertNotEqual(img_l.tobytes(), img_d.tobytes())
        self.assertIsInstance(margin_l, int)
        self.assertEqual(len(size_l), 2)
        self.assertEqual(len(size_d), 2)

    def test_button_theme_and_font(self):
        bubble.configure(theme="light", font_family="微软雅黑", width=430, side="auto")
        a = bubble.render_button(False, 96, "重试", bubble.APPEARANCE["theme"], bubble.APPEARANCE["font_family"])
        sz_a = bubble.button_size("重试", 96, bubble.APPEARANCE["font_family"])
        bubble.configure(theme="dark", font_family="黑体")
        b = bubble.render_button(False, 96, "重试", bubble.APPEARANCE["theme"], bubble.APPEARANCE["font_family"])
        sz_b = bubble.button_size("重试", 96, bubble.APPEARANCE["font_family"])
        self.assertEqual(len(sz_a), 2)
        self.assertEqual(len(sz_b), 2)
        self.assertNotEqual(a[0].tobytes(), b[0].tobytes())

    def test_choose_side_configured_values(self):
        state = {"mon": (0, 0, 1000, 800), "dpi": 96, "rect": (100, 100, 300, 140),
                 "original": "hello world", "cursor": (150, 120)}
        for side in ("above", "below", "cursor"):
            bubble.configure(side=side)
            b = bubble.Bubble.__new__(bubble.Bubble)
            b._state = dict(state)
            self.assertEqual(b._choose_side(), side)


class AppV15LogicTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.usage = history_mod.UsageStats(os.path.join(self.tmp, "usage.json"))
        self.history = history_mod.HistoryStore(os.path.join(self.tmp, "history.json"))
        self.vocab = history_mod.VocabBook(os.path.join(self.tmp, "vocab.json"))

    def tearDown(self):
        self._tmp.cleanup()

    def _app(self, **kw):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.settings = _DummySettings(**kw)
        app.usage = self.usage
        app.history = self.history
        app.vocab = self.vocab
        app.tray = _FakeTray()
        app._limit_notified = ""
        app._last_model = ""
        app._prefer_model = None
        app.shown = False
        app.text = ""
        app.status = ""
        app.error = False
        app.cur = None
        return app

    def test_over_limit_and_notify_once_per_day(self):
        app = self._app(daily_limit_chars=100)
        self.assertFalse(app._over_limit("x" * 50))
        self.assertFalse(app._over_limit("x" * 100))
        self.usage.add(chars_in=80)
        self.assertTrue(app._over_limit("x" * 21))
        self.assertFalse(app._over_limit("x" * 20))
        app._notify_limit()
        app._notify_limit()
        self.assertEqual(len(app.tray.balloons), 1)
        self.assertIn("上限", app.tray.balloons[0][1])
        # 限额为 0 时永不超限
        app.settings.data["daily_limit_chars"] = 0
        self.assertFalse(app._over_limit("x" * 100000))

    def test_copy_original(self):
        app = self._app()
        app.cur = capture.Paragraph("Hello world", (0, 0, 100, 20), "uia")
        with mock.patch.object(winapi, "set_clipboard_text", return_value=True) as setc:
            app.copy_original()
        setc.assert_called_once_with("Hello world")
        self.assertIn("已复制原文", app.tray.balloons[-1][1])
        with mock.patch.object(winapi, "set_clipboard_text", return_value=False):
            app.copy_original()
        self.assertIn("复制失败", app.tray.balloons[-1][1])
        app.cur = capture.Paragraph("", (0, 0, 0, 0), "uia")
        with mock.patch.object(winapi, "set_clipboard_text") as setc2:
            app.copy_original()
        setc2.assert_not_called()
        self.assertIn("没有可复制的原文", app.tray.balloons[-1][1])

    def test_retry_and_alternate_model(self):
        app = self._app(models=["m1", "m2"], model="m1", daily_limit_chars=0)
        calls = []
        app._restart_translation = lambda prefer_model=None: calls.append(prefer_model)
        app.retry_translation()
        self.assertIn("没有可重试", app.tray.balloons[-1][1])
        app.cur = capture.Paragraph("Hello", (0, 0, 50, 20), "uia")
        app.retry_translation()
        self.assertEqual(calls, [None])
        app._last_model = "m1"
        app.alternate_model()
        app._last_model = "m2"
        app.alternate_model()
        self.assertEqual(calls, [None, "m2", "m1"])
        # 超限时阻止重试与换模型
        app.usage.add(chars_in=50)
        app.settings.data["daily_limit_chars"] = 10
        app.retry_translation()
        app.alternate_model()
        self.assertEqual(calls, [None, "m2", "m1"])
        self.assertEqual(sum(1 for _t, b in app.tray.balloons if "上限" in b), 1)
        # 单模型：没有备用模型
        app2 = self._app(models=["m1"], model="m1", daily_limit_chars=0)
        app2.cur = capture.Paragraph("Hello", (0, 0, 50, 20), "uia")
        app2._restart_translation = lambda prefer_model=None: calls.append("BAD")
        app2._last_model = "m1"
        app2.alternate_model()
        self.assertIn("换模型", app2.tray.balloons[-1][1])
        self.assertEqual(calls, [None, "m2", "m1"])

    def test_on_region_and_done_recording(self):
        app = self._app(model="m1", history_enabled=True,
                        source_lang="English", target_lang="简体中文")
        started = []
        app._start = lambda para: started.append(para)
        app._on_region(capture.Capture())
        self.assertIn("没有识别到文字", app.tray.balloons[-1][1])
        self.assertEqual(started, [])
        para = capture.Paragraph("Hello world", (10, 10, 100, 30), "ocr")
        app._on_region(capture.Capture(para))
        self.assertEqual(started, [para])
        # _on_done 记录用量与历史
        app.ts = 7
        app.cur = para
        app._refresh_fulltext = lambda: None
        app._on_done(7, translate.TranslatedText("你好世界", "m1"))
        self.assertEqual(app.text, "你好世界")
        self.assertIn("m1", app.status)
        self.assertEqual(app.usage.today()["chars_out"], 4)
        self.assertEqual(len(self.history), 1)
        self.assertEqual(self.history.list()[0]["source"], "Hello world")
        self.assertEqual(self.history.list()[0]["model"], "m1")
        # history_enabled=False 时不记历史
        app.settings.data["history_enabled"] = False
        app._on_done(7, translate.TranslatedText("另一个译文", "m1"))
        self.assertEqual(len(self.history), 1)
        self.assertEqual(app.usage.today()["chars_out"], 4 + 5)
        # _on_wdone 记录生词与用量
        app.settings.data["history_enabled"] = True
        app.word_ts = 3
        app.word = "bank"
        app.word_sentence = "The bank is near."
        app.bubble = mock.Mock()
        app._on_wdone(3, "银行；河岸")
        self.assertEqual(len(self.vocab), 1)
        self.assertEqual(self.vocab.list()[0]["word"], "bank")
        self.assertEqual(app.usage.today()["requests"], 1)
        app.bubble.update_word.assert_called_once()

    def test_handle_and_tray_dispatch(self):
        app = self._app()
        calls = []
        app._on_region = lambda result: calls.append(("region", result))
        app.tray = mock.Mock()
        app._handle(("region", "RESULT"))
        self.assertEqual(calls, [("region", "RESULT")])
        app._handle(("region_error", "x" * 500))
        app.tray.balloon.assert_called_once()
        self.assertLessEqual(len(app.tray.balloon.call_args[0][1]), 200)
        app._start_region = lambda: calls.append(("start_region",))
        app.open_history = lambda: calls.append(("history",))
        app._tray_mod = tray
        app._on_tray(tray.CMD_CAPTURE_REGION)
        app._on_tray(tray.CMD_HISTORY)
        self.assertEqual(calls[-2:], [("start_region",), ("history",)])


class GuiV15Tests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError as e:
            self.skipTest("Tk 不可用: %s" % e)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        self._tmp.cleanup()

    def test_history_dialog(self):
        h = history_mod.HistoryStore(os.path.join(self.tmp, "h.json"))
        v = history_mod.VocabBook(os.path.join(self.tmp, "v.json"))
        h.add("Hello world", "你好世界", model="m1")
        h.add("Second", "第二")
        v.add("bank", "The bank is near.", "银行")
        dlg = dialogs.HistoryDialog(self.root, h, v)
        self.root.update()
        self.assertTrue(dlg.alive())
        self.assertEqual(dlg.lb_history.size(), 2)
        self.assertEqual(dlg.lb_vocab.size(), 1)
        dlg._refresh_history()
        self.assertIn("2", dlg.l_status.cget("text"))
        dlg._refresh_vocab()
        self.assertIn("1", dlg.l_status.cget("text"))
        dlg.lb_history.selection_set(0)
        with mock.patch.object(winapi, "set_clipboard_text", return_value=True) as setc:
            dlg._copy_history()
        self.assertTrue(setc.called)
        dlg.lb_vocab.selection_set(0)
        with mock.patch.object(winapi, "set_clipboard_text", return_value=True) as setc2:
            dlg._copy_vocab()
        self.assertTrue(setc2.called)
        with mock.patch.object(dialogs.messagebox, "askyesno", return_value=True):
            dlg._clear_history()
            dlg._clear_vocab()
        self.assertEqual(len(h), 0)
        self.assertEqual(len(v), 0)
        self.assertEqual(dlg.lb_history.size(), 0)
        self.assertEqual(dlg.lb_vocab.size(), 0)
        dlg.close()
        self.root.update()
        self.assertFalse(dlg.alive())

    def test_region_selector(self):
        done, cancelled = [], []
        with mock.patch.object(dialogs.winapi, "virtual_screen", return_value=(0, 0, 400, 300)):
            sel = dialogs.RegionSelector(self.root, done.append, on_cancel=lambda: cancelled.append(1))
        self.root.update()
        self.assertTrue(sel.alive())

        class Ev:
            def __init__(self, x, y):
                self.x_root = x
                self.y_root = y

        with mock.patch.object(self.root, "after", side_effect=lambda ms, fn=None, *a: (fn() if fn else None)):
            sel._on_press(Ev(100, 100))
            sel._on_drag(Ev(200, 180))
            sel._on_release(Ev(300, 250))
        self.root.update()
        self.assertEqual(done, [(100, 100, 300, 250)])
        self.assertFalse(sel.alive())
        # 太小的选区按取消处理
        with mock.patch.object(dialogs.winapi, "virtual_screen", return_value=(0, 0, 400, 300)):
            sel2 = dialogs.RegionSelector(self.root, done.append, on_cancel=lambda: cancelled.append(2))
        self.root.update()
        with mock.patch.object(self.root, "after", side_effect=lambda ms, fn=None, *a: (fn() if fn else None)):
            sel2._on_press(Ev(50, 50))
            sel2._on_release(Ev(52, 52))
        self.root.update()
        self.assertEqual(cancelled, [2])
        self.assertEqual(len(done), 1)
        self.assertFalse(sel2.alive())
        # Esc 取消
        with mock.patch.object(dialogs.winapi, "virtual_screen", return_value=(0, 0, 400, 300)):
            sel3 = dialogs.RegionSelector(self.root, done.append, on_cancel=lambda: cancelled.append(3))
        self.root.update()
        sel3._cancel()
        self.root.update()
        self.assertEqual(cancelled, [2, 3])
        self.assertFalse(sel3.alive())

    def test_settings_dialog_v15_controls(self):
        path = os.path.join(self.tmp, "settings.json")
        settings = Settings(path)
        settings.data.update(api_base="https://api.deepseek.com/v1", api_key="sk-test-key",
                             model="m1", models=["m1", "m2"])
        settings.save()
        cache = translate.TranslationCache(os.path.join(self.tmp, "cache.json"), persist=False)
        cache.put("k", "v")
        usage = history_mod.UsageStats(os.path.join(self.tmp, "usage.json"))
        usage.add(chars_in=10, chars_out=5, requests=1)
        calls = []

        def clear_cache():
            calls.append("cache")
            cache.clear()

        def reset_usage():
            calls.append("usage")
            usage.reset_today()

        def noop(*a, **k):
            pass

        with mock.patch.object(winapi, "get_autostart", return_value=False), \
                mock.patch.object(winapi, "set_autostart", side_effect=noop), \
                mock.patch.object(dialogs.SettingsDialog, "_describe_ocr", side_effect=noop), \
                mock.patch.object(dialogs.messagebox, "showerror", side_effect=noop):
            dlg = dialogs.SettingsDialog(
                self.root, settings, on_save=lambda: calls.append("saved"),
                main_script=os.path.join(self.tmp, "TransBubble.py"),
                cache=cache, usage=usage, on_cache_clear=clear_cache, on_usage_reset=reset_usage)
        self.root.update()
        self.assertIn("1 条", dlg.l_cache_count.cget("text"))
        txt = dlg.l_usage.cget("text")
        self.assertIn("1 次请求", txt)
        self.assertIn("¥", txt)
        # 引擎切换自动带出默认接口地址
        dlg.v_provider.set(config.PROVIDER_LABELS["ollama"])
        self.root.update()
        self.assertEqual(dlg.v_base.get(), "http://127.0.0.1:11434/v1")
        self.assertIn("本地离线", dlg.l_provider_hint.cget("text"))
        dlg.v_provider.set(config.PROVIDER_LABELS["deepl"])
        self.root.update()
        self.assertEqual(dlg.v_base.get(), "")
        self.assertIn("DeepL", dlg.l_provider_hint.cget("text"))
        dlg.v_provider.set(config.PROVIDER_LABELS["openai"])
        self.root.update()
        self.assertEqual(dlg.v_base.get(), "https://api.deepseek.com/v1")
        # 缓存与用量按钮
        dlg._clear_cache_clicked()
        dlg._reset_usage_clicked()
        self.assertEqual(calls, ["cache", "usage"])
        self.assertIn("0 条", dlg.l_cache_count.cget("text"))
        self.assertIn("0 次请求", dlg.l_usage.cget("text"))
        # 新显示/历史/限额控件
        dlg.v_theme.set("深色")
        dlg.v_font_family.set("黑体")
        dlg.v_bubble_width.set(600)
        dlg.v_bubble_side.set("上方")
        dlg.v_history.set(False)
        dlg.v_daily_limit.set(500)
        dlg.v_price.set("2.5")
        self.root.update()
        self.assertIn("¥", dlg.l_usage.cget("text"))
        dlg.save()
        self.root.update()
        saved = Settings(path)
        self.assertEqual(saved["provider"], "openai")
        self.assertEqual(saved["theme"], "dark")
        self.assertEqual(saved["font_family"], "黑体")
        self.assertEqual(saved["bubble_width"], 600)
        self.assertEqual(saved["bubble_side"], "above")
        self.assertIs(saved["history_enabled"], False)
        self.assertEqual(saved["daily_limit_chars"], 500)
        self.assertAlmostEqual(saved["price_per_million_chars"], 2.5)
        self.assertEqual(saved["api_base"], "https://api.deepseek.com/v1")
        self.assertEqual(saved["model"], "m1")
        self.assertIn("saved", calls)
        try:
            alive = bool(dlg.win.winfo_exists())
        except tk.TclError:
            alive = False
        self.assertFalse(alive)


if __name__ == "__main__":
    unittest.main()
