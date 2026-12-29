# -*- coding: utf-8 -*-
"""缓存、历史记录与错误提示的回归测试。

覆盖：
- 缓存：空译文不入缓存、加载时按容量裁剪、损坏文件只告警、写盘失败保留改动待重试、
  临时文件清理、缓存键带引擎（同名模型换服务商不串缓存）、命中缓存带 cached/requests 元数据；
- 历史/生词/用量：损坏文件先备份再从空开始、写盘失败记日志并清理临时文件、字段截断；
- 错误提示：底层网络异常翻译成可读文案、HTTP 状态码补充说明、HTML 错误页只留文字、
  密钥（含 URL 编码形式）脱敏、气泡里的错误压成单行并限长。
"""
import io
import json
import os
import socket
import tempfile
import unittest
import urllib.error
from unittest import mock

import history as history_mod
import trans_bubble
import translate
from translate import TranslateError, TranslatedText, TranslationCache, Translator


class _Settings:
    def __init__(self, **kw):
        self.data = {
            "provider": "openai", "api_base": "https://example.test/v1", "api_key": "sk-secret-key",
            "custom_headers": "", "stream": True, "model": "m1", "models": ["m1"],
            "source_lang": "自动识别", "target_lang": "简体中文", "style": "默认",
            "glossary": "", "custom_prompt": "", "proxy": "", "timeout_s": 5,
        }
        self.data.update(kw)

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)


class _TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def path(self, name):
        return os.path.join(self.tmp, name)


class CacheTests(_TempDirCase):
    def test_eviction_removes_only_evicted_model(self):
        cache = TranslationCache(self.path("c.json"), capacity=1)
        cache.put("a", "first", model="m1")
        cache.put("b", "second", model="m2")
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.model_for("a", "fallback"), "fallback")
        self.assertEqual(cache.get("b"), "second")
        self.assertEqual(cache.model_for("b"), "m2")

    def test_overwrite_without_model_clears_previous_model(self):
        cache = TranslationCache(self.path("c.json"))
        cache.put("a", "first", model="m1")
        cache.put("a", "second")
        self.assertEqual(cache.get("a"), "second")
        self.assertEqual(cache.model_for("a", "fallback"), "fallback")

    def test_empty_translation_is_not_cached(self):
        cache = TranslationCache(self.path("c.json"))
        cache.put("k", "")
        self.assertIsNone(cache.get("k"))
        self.assertEqual(len(cache), 0)

    def test_load_enforces_capacity_and_skips_bad_entries(self):
        path = self.path("c.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"a": "1", "b": "", "c": 5, "d": "4", "e": "5"}, f)
        cache = TranslationCache(path, capacity=2, persist=True)
        self.assertEqual(len(cache), 2)
        self.assertEqual(cache.get("d"), "4")       # 只留最新的两条
        self.assertEqual(cache.get("e"), "5")
        self.assertIsNone(cache.get("a"))
        self.assertIsNone(cache.get("b"))

    def test_corrupt_cache_file_only_warns(self):
        path = self.path("c.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{not json")
        with self.assertLogs("transbubble", level="WARNING"):
            cache = TranslationCache(path, persist=True)
        self.assertEqual(len(cache), 0)
        cache.put("k", "v")
        self.assertEqual(cache.get("k"), "v")

    def test_save_failure_keeps_changes_for_next_save(self):
        path = self.path("c.json")
        cache = TranslationCache(path, persist=True)
        cache.put("k", "v")
        with mock.patch.object(translate.os, "replace", side_effect=OSError("disk full")), \
                self.assertLogs("transbubble", level="WARNING"):
            cache.save()
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertEqual(cache._dirty, 1)          # 改动还在
        cache.save()                                # 下次保存重试成功
        self.assertEqual(cache._dirty, 0)
        with open(path, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"k": "v"})

    def test_clear_and_discard_remove_tmp_file(self):
        path = self.path("c.json")
        cache = TranslationCache(path, persist=True)
        cache.put("k", "v")
        cache.save()
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write("partial")
        cache.clear()
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertEqual(len(cache), 0)

    def test_set_persist_writes_then_discards(self):
        path = self.path("c.json")
        cache = TranslationCache(path, persist=False)
        cache.put("k", "v")
        self.assertFalse(os.path.exists(path))
        cache.set_persist(True)
        self.assertTrue(os.path.exists(path))
        cache.set_persist(False)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(cache.get("k"), "v")       # 内存里还在

    def test_cache_key_isolated_by_provider(self):
        cache = TranslationCache(self.path("c.json"))
        calls = []

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(self.settings.data["provider"])
                return "译文-" + self.settings.data["provider"]

        first = Fake(_Settings(provider="openai"), cache).translate("hello")
        second = Fake(_Settings(provider="ollama"), cache).translate("hello")
        self.assertEqual(calls, ["openai", "ollama"])     # 换了引擎：不能复用另一家的缓存
        self.assertEqual(first, "译文-openai")
        self.assertEqual(second, "译文-ollama")
        again = Fake(_Settings(provider="ollama"), cache).translate("hello")
        self.assertEqual(calls, ["openai", "ollama"])     # 同一引擎命中缓存
        self.assertTrue(again.cached)
        self.assertEqual(again.requests, 0)

    def test_word_cache_key_isolated_by_provider(self):
        cache = TranslationCache(self.path("c.json"))
        calls = []

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(self.settings.data["provider"])
                return "释义-" + self.settings.data["provider"]

        a = Fake(_Settings(provider="openai"), cache).explain_word("bank", "The bank.")
        b = Fake(_Settings(provider="ollama"), cache).explain_word("bank", "The bank.")
        self.assertEqual(calls, ["openai", "ollama"])
        self.assertEqual(a, "释义-openai")
        self.assertEqual(b, "释义-ollama")

    def test_fresh_result_reports_requests_and_cached_flag(self):
        cache = TranslationCache(self.path("c.json"))

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                return "译文"

        tr = Fake(_Settings(), cache)
        fresh = tr.translate("hello")
        self.assertIsInstance(fresh, TranslatedText)
        self.assertFalse(fresh.cached)
        self.assertEqual(fresh.requests, 1)
        self.assertEqual(cache.get(cache.make_key("hello", "m1",
                                                 "openai\x00简体中文")), "译文")
        cached = tr.translate("hello")
        self.assertTrue(cached.cached)
        self.assertEqual(cached.requests, 0)

    def test_empty_translation_returns_without_configuration_or_request(self):
        cache = TranslationCache(self.path("c.json"))

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                raise AssertionError("empty input must not make a request")

        result = Fake(_Settings(api_key=""), cache).translate("")
        self.assertEqual(result, "")
        self.assertTrue(result.cached)
        self.assertEqual(result.requests, 0)
        self.assertEqual(len(cache), 0)

    def test_long_text_reports_one_request_per_chunk(self):
        cache = TranslationCache(self.path("c.json"))

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                return "x"

        text = "。".join(["句子" * 200] * 12)        # 超过 3000 字：会被切成多块
        result = Fake(_Settings(), cache).translate(text)
        parts = translate.split_text(text)
        self.assertGreater(len(parts), 1)
        self.assertEqual(result.requests, len(parts))


class HistoryStorageTests(_TempDirCase):
    def test_corrupt_history_is_backed_up_not_overwritten(self):
        path = self.path("history.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[{broken")
        with self.assertLogs("transbubble", level="WARNING"):
            store = history_mod.HistoryStore(path)
        self.assertEqual(len(store), 0)
        backups = [n for n in os.listdir(self.tmp) if n.startswith("history.json.corrupt-")]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(self.tmp, backups[0]), "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), "[{broken")      # 原始内容还在
        store.add("hello", "你好")
        self.assertEqual(len(history_mod.HistoryStore(path)), 1)

    def test_corrupt_vocab_is_backed_up(self):
        path = self.path("vocab.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{}")                              # 类型不对：按损坏处理
        with self.assertLogs("transbubble", level="WARNING"):
            book = history_mod.VocabBook(path)
        self.assertEqual(len(book), 0)
        self.assertTrue(any(n.startswith("vocab.json.corrupt-") for n in os.listdir(self.tmp)))

    def test_entries_dict_shape_is_loaded_without_backup(self):
        path = self.path("history.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"entries": [{"source": "hello", "translation": "你好"}]}, f,
                      ensure_ascii=False)
        with mock.patch.object(history_mod.log, "warning") as warn:
            store = history_mod.HistoryStore(path)
        self.assertEqual(len(store), 1)
        self.assertEqual(store.list()[0]["translation"], "你好")
        warn.assert_not_called()
        self.assertEqual(os.listdir(self.tmp), ["history.json"])

    def test_usage_file_without_days_is_quarantined(self):
        path = self.path("usage.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"requests": 3}, f)
        with self.assertLogs("transbubble", level="WARNING"):
            usage = history_mod.UsageStats(path)
        self.assertEqual(usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        self.assertTrue(any(n.startswith("usage.json.corrupt-") for n in os.listdir(self.tmp)))

    def test_missing_file_is_not_treated_as_corrupt(self):
        with mock.patch.object(history_mod.log, "warning") as warn:
            store = history_mod.HistoryStore(self.path("none.json"))
        self.assertEqual(len(store), 0)
        warn.assert_not_called()
        self.assertEqual(os.listdir(self.tmp), [])

    def test_write_failure_logs_and_cleans_tmp(self):
        path = self.path("history.json")
        store = history_mod.HistoryStore(path)
        with mock.patch.object(history_mod.os, "replace", side_effect=OSError("locked")), \
                self.assertLogs("transbubble", level="WARNING"):
            entry = store.add("hello", "你好")          # 不抛异常
        self.assertIsNotNone(entry)
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertEqual(len(store), 1)                # 内存里还在，下次保存再试

    def test_entries_are_truncated_and_deduped(self):
        store = history_mod.HistoryStore(self.path("history.json"))
        store.add("s" * 5000, "t" * 9000, model="m1")
        entry = store.list()[0]
        self.assertEqual(len(entry["source"]), 2000)
        self.assertEqual(len(entry["translation"]), 4000)
        store.add("same", "same-t", model="m1")
        store.add("same", "same-t", model="m1")
        self.assertEqual(len(store), 2)

    def test_capacity_keeps_newest(self):
        store = history_mod.HistoryStore(self.path("history.json"), capacity=2)
        for i in range(4):
            store.add("src%d" % i, "dst%d" % i)
        self.assertEqual([e["source"] for e in store.list()], ["src3", "src2"])


class ErrorMessageTests(_TempDirCase):
    def _translator(self, **kw):
        return Translator(_Settings(**kw), TranslationCache(self.path("c.json")))

    def test_net_error_text_maps_common_failures(self):
        dns = translate._net_error_text(urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")))
        self.assertIn("无法解析服务器地址", dns)
        refused = translate._net_error_text(urllib.error.URLError(ConnectionRefusedError("refused")))
        self.assertIn("连接被拒绝", refused)
        ssl = translate._net_error_text(urllib.error.URLError("certificate verify failed"))
        self.assertIn("证书校验失败", ssl)
        proxy = translate._net_error_text(urllib.error.URLError("Tunnel connection failed: proxy"))
        self.assertIn("代理", proxy)
        reset = translate._net_error_text(urllib.error.URLError("Connection reset by peer"))
        self.assertIn("重置", reset)
        self.assertIn("超时", translate._net_error_text(TimeoutError("timed out")))
        self.assertEqual(translate._net_error_text(urllib.error.URLError("weird")), "weird")

    def test_http_hints_cover_common_status_codes(self):
        self.assertIn("API Key", translate._http_hint(401))
        self.assertIn("余额", translate._http_hint(402))
        self.assertIn("拒绝访问", translate._http_hint(403))
        self.assertIn("地址或模型名", translate._http_hint(404))
        self.assertIn("超时", translate._http_hint(408))
        self.assertIn("太频繁", translate._http_hint(429))
        self.assertIn("服务端", translate._http_hint(500))
        self.assertIn("服务端", translate._http_hint(503))
        self.assertEqual(translate._http_hint(418), "")

    def _http_error(self, code, body):
        return urllib.error.HTTPError("https://example.test/v1/chat/completions", code, "err",
                                      {}, io.BytesIO(body))

    def test_http_error_text_extracts_json_message(self):
        self.assertEqual(translate._http_error_text(
            self._http_error(400, b'{"error": {"message": "bad request"}}')), "bad request")
        self.assertEqual(translate._http_error_text(
            self._http_error(400, b'{"error": {"msg": "alt field"}}')), "alt field")
        self.assertEqual(translate._http_error_text(
            self._http_error(400, b'{"error": "plain string"}')), "plain string")

    def test_http_error_text_strips_html_gateway_pages(self):
        err = self._http_error(502, b"<html><head><title>502 Bad Gateway</title></head>"
                                    b"<body><h1>502</h1>\n<p>nginx</p></body></html>")
        text = translate._http_error_text(err)
        self.assertNotIn("<", text)
        self.assertIn("502 Bad Gateway", text)
        self.assertIn("nginx", text)
        self.assertLessEqual(len(text), 200)

    def test_http_error_text_survives_unreadable_body(self):
        class Broken:
            reason = "Internal Server Error"

            def read(self, *a, **k):
                raise OSError("closed")

        self.assertEqual(translate._http_error_text(Broken()), "Internal Server Error")

    def test_redact_covers_url_encoded_secrets(self):
        secret = "sk-a b+c/d"
        text = "key=%s quoted=%s plain=%s" % (urllib.parse.quote(secret, safe=""),
                                              urllib.parse.quote_plus(secret), secret)
        cleaned = translate._redact(text, [secret, ""])
        self.assertNotIn(secret, cleaned)
        self.assertNotIn(urllib.parse.quote(secret, safe=""), cleaned)
        self.assertNotIn(urllib.parse.quote_plus(secret), cleaned)
        self.assertEqual(cleaned.count("***"), 3)

    def _opener_raising(self, err):
        opener = mock.Mock()
        opener.open.side_effect = err
        return opener

    def test_open_http_error_message_has_hint_and_redacts_key(self):
        tr = self._translator()
        err = self._http_error(429, b'{"error": {"message": "key sk-secret-key rate limited"}}')
        with mock.patch.object(tr, "_opener", return_value=self._opener_raising(err)), \
                self.assertLogs("transbubble", level="WARNING") as logs:
            with self.assertRaises(TranslateError) as ctx:
                tr._open([{"role": "user", "content": "hi"}], stream=False)
        message = str(ctx.exception)
        self.assertIn("429", message)
        self.assertIn("太频繁", message)
        self.assertNotIn("sk-secret-key", message)
        self.assertEqual(ctx.exception.http_status, 429)
        joined = "\n".join(logs.output)
        self.assertNotIn("sk-secret-key", joined)

    def test_open_tries_v1_fallback_on_401_then_404(self):
        tr = self._translator(api_base="https://example.test")
        opener = mock.Mock()
        opener.open.side_effect = [self._http_error(401, b"{}"), self._http_error(404, b"{}")]
        with mock.patch.object(tr, "_opener", return_value=opener), \
                self.assertLogs("transbubble", level="WARNING"):
            with self.assertRaises(TranslateError) as ctx:
                tr._open([{"role": "user", "content": "hi"}], stream=False)
        self.assertEqual(opener.open.call_count, 2)
        self.assertIn("/v1/chat/completions", opener.open.call_args_list[1][0][0].full_url)
        self.assertEqual(ctx.exception.http_status, 404)
        self.assertIn("地址或模型名", str(ctx.exception))

    def test_open_network_errors_are_readable(self):
        tr = self._translator()
        for err, needle in ((urllib.error.URLError(socket.gaierror(11001, "dns")),
                             "无法解析服务器地址"),
                            (socket.timeout("timed out"), "连接超时"),
                            (OSError("boom"), "boom")):
            with mock.patch.object(tr, "_opener", return_value=self._opener_raising(err)):
                with self.assertRaises(TranslateError) as ctx:
                    tr._open([{"role": "user", "content": "hi"}], stream=False)
            self.assertIn(needle, str(ctx.exception))

    def test_list_models_errors_are_readable(self):
        tr = self._translator()
        with mock.patch.object(tr, "_opener",
                               return_value=self._opener_raising(self._http_error(403, b"{}"))), \
                self.assertLogs("transbubble", level="WARNING"):
            with self.assertRaises(TranslateError) as ctx:
                tr.list_models()
        self.assertIn("获取模型列表失败", str(ctx.exception))
        self.assertIn("拒绝访问", str(ctx.exception))

    def test_message_content_reports_unreadable_body(self):
        with self.assertRaises(TranslateError) as ctx:
            translate._message_content(b"<html>nope</html>")
        self.assertIn("看不懂", str(ctx.exception))

    def test_app_error_text_is_cleaned(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.ts = 1
        app.cur = mock.Mock()
        app.cur.source = "uia"
        app.shown = True
        app.bubble = mock.Mock()
        app._refresh_fulltext = lambda: None
        app._charge = None
        app._on_error(1, "接口返回 500：<html>\n  <b>oops</b>\n</html>" + "x" * 400)
        self.assertNotIn("\n", app.status)
        self.assertLessEqual(len(app.status), 200)
        self.assertTrue(app.error)
        app.bubble.update.assert_called_once_with("", app.status, True)

    def test_region_error_balloon_is_cleaned(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.tray = mock.Mock()
        app._handle(("region_error", "boom\n" + "y" * 500))
        text = app.tray.balloon.call_args[0][1]
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 200)


if __name__ == "__main__":
    unittest.main()
