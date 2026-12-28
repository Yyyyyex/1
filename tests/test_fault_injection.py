# -*- coding: utf-8 -*-
"""异常/故障注入测试：网络、OCR、剪贴板、热键四类失败路径。

全部用 mock 注入故障，不联网、不碰真实桌面、不读写系统剪贴板、不注入按键、不注册全局热键。
"""
import io
import json
import os
import queue
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

import capture
import ocrlang
import trans_bubble
import translate
import tray
import winapi
from capture import Capture, CaptureService, OcrReader, Paragraph
from translate import Cancelled, TranslateError, TranslatedText, TranslationCache, Translator


class _Settings:
    def __init__(self, **kw):
        self.data = {
            "provider": "openai", "api_base": "https://example.test/v1", "api_key": "sk-test-key",
            "custom_headers": "", "stream": True, "model": "m1", "models": ["m1"],
            "source_lang": "自动识别", "target_lang": "简体中文", "style": "默认",
            "glossary": "", "custom_prompt": "", "proxy": "", "timeout_s": 5,
        }
        self.data.update(kw)

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)


class _Resp:
    """假的 HTTP 响应：headers + 分块/一次性 read。"""

    def __init__(self, body=b"", content_type="application/json", chunks=None):
        self.headers = {"Content-Type": content_type}
        self._body = body
        self._chunks = list(chunks) if chunks is not None else None
        self.closed = False

    def read(self, size=-1):
        if self._chunks is not None:
            return self._chunks.pop(0) if self._chunks else b""
        return self._body

    def __iter__(self):
        return iter(self._body.splitlines(keepends=True))

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code, body=b"{}", url="https://example.test/v1/chat/completions"):
    return urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(body))


def _translator(tmp, **kw):
    return Translator(_Settings(**kw), TranslationCache(os.path.join(tmp, "c.json")))


# ====================================================================== 网络 ==
class NetworkFaultTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _sse(self, lines):
        return _Resp(("\n".join(lines) + "\n").encode("utf-8"), "text/event-stream")

    def test_sse_skips_malformed_and_empty_chunks(self):
        lines = [
            "data: {not json",
            ": comment",
            "",
            "data: {\"choices\": []}",
            "data: {\"choices\": [{\"delta\": {\"content\": null}}]}",
            "data: {\"choices\": [{\"delta\": {\"content\": \"你\"}}]}",
            "data: {\"choices\": [{\"delta\": {\"content\": \"好\"}}]}",
            "data: [DONE]",
            "data: {\"choices\": [{\"delta\": {\"content\": \"不该出现\"}}]}",
        ]
        out = list(Translator._iter_sse(self._sse(lines), None, None))
        self.assertEqual(out, ["你", "好"])

    def test_sse_cancel_mid_stream(self):
        cancel = threading.Event()
        seen = []

        def on_delta(piece):
            seen.append(piece)
            cancel.set()

        lines = ["data: {\"choices\": [{\"delta\": {\"content\": \"a\"}}]}"] * 5
        with self.assertRaises(Cancelled):
            list(Translator._iter_sse(self._sse(lines), on_delta, cancel))
        self.assertEqual(seen, ["a"])

    def test_complete_treats_non_sse_response_as_json(self):
        tr = _translator(self.tmp)
        body = json.dumps({"choices": [{"message": {"content": " 你好 "}}]}).encode("utf-8")
        deltas = []
        with mock.patch.object(tr, "_open", return_value=_Resp(body, "application/json")) as opener:
            piece = tr._complete([{"role": "user", "content": "hi"}], deltas.append)
        self.assertEqual(piece, "你好")
        self.assertEqual(deltas, ["你好"])
        self.assertEqual(opener.call_args.kwargs["stream"], True)

    def test_complete_retries_without_stream_when_stream_is_empty(self):
        tr = _translator(self.tmp)
        body = json.dumps({"choices": [{"message": {"content": "非流式结果"}}]}).encode("utf-8")
        responses = [_Resp(b"data: [DONE]\n", "text/event-stream"), _Resp(body, "application/json")]
        with mock.patch.object(tr, "_open", side_effect=responses) as opener:
            piece = tr._complete([{"role": "user", "content": "hi"}])
        self.assertEqual(piece, "非流式结果")
        self.assertEqual([c.kwargs["stream"] for c in opener.call_args_list], [True, False])

    def test_complete_returns_empty_when_both_attempts_are_empty(self):
        tr = _translator(self.tmp)
        empty = json.dumps({"choices": [{"message": {"content": ""}}]}).encode("utf-8")
        responses = [_Resp(b"data: [DONE]\n", "text/event-stream"), _Resp(empty, "application/json")]
        with mock.patch.object(tr, "_open", side_effect=responses):
            self.assertEqual(tr._complete([{"role": "user", "content": "hi"}]), "")

    def test_translate_rejects_empty_translation(self):
        tr = _translator(self.tmp)

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                return "   "

        with self.assertRaises(TranslateError) as ctx:
            Fake(_Settings(), tr.cache).translate("hello")
        self.assertIn("没有返回译文", str(ctx.exception))

    def test_request_context_requires_key_except_ollama(self):
        with self.assertRaises(TranslateError) as ctx:
            _translator(self.tmp, api_key="")._request_context("application/json")
        self.assertIn("API Key", str(ctx.exception))
        # Ollama 不需要 Key
        cfg, key, extra, headers = _translator(self.tmp, provider="ollama", api_key="")._request_context("application/json")
        self.assertEqual(key, "")
        self.assertNotIn("Authorization", headers)

    def test_request_context_rejects_key_that_looks_like_url(self):
        with self.assertRaises(TranslateError) as ctx:
            _translator(self.tmp, api_key="https://example.test/v1")._request_context("application/json")
        self.assertIn("网址", str(ctx.exception))

    def test_request_context_custom_headers_override_defaults(self):
        tr = _translator(self.tmp, custom_headers="Authorization: Bearer custom\nX-Relay-Token: abc123")
        _cfg, key, extra, headers = tr._request_context("application/json", json_body=True)
        self.assertEqual(headers["Authorization"], "Bearer custom")
        self.assertEqual(headers["X-Relay-Token"], "abc123")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(key, "sk-test-key")

    def test_request_context_cleans_bearer_prefix_and_whitespace(self):
        tr = _translator(self.tmp, api_key="  Bearer sk-a b\tc  ")
        _cfg, key, _extra, headers = tr._request_context("application/json")
        self.assertEqual(key, "sk-abc")
        self.assertEqual(headers["Authorization"], "Bearer sk-abc")

    def test_opener_variants(self):
        tr = _translator(self.tmp)
        with mock.patch.object(translate.urllib.request, "build_opener") as build:
            tr._opener("direct")
            handlers = build.call_args[0]
            self.assertEqual(len(handlers), 1)
            self.assertIsInstance(handlers[0], translate.urllib.request.ProxyHandler)
            self.assertEqual(handlers[0].proxies, {})
        with mock.patch.object(translate.urllib.request, "build_opener") as build:
            tr._opener("http://127.0.0.1:7890")
            self.assertEqual(build.call_args[0][0].proxies,
                             {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"})
        with mock.patch.object(translate.urllib.request, "build_opener") as build:
            tr._opener("")
            build.assert_called_once_with()

    def test_fallback_allowed_matrix(self):
        def err(status=None):
            e = TranslateError("x")
            if status is not None:
                e.http_status = status
            return e

        self.assertTrue(translate._fallback_allowed(err(500)))
        self.assertTrue(translate._fallback_allowed(err(429)))
        self.assertFalse(translate._fallback_allowed(err(401)))
        self.assertFalse(translate._fallback_allowed(err(403)))
        self.assertFalse(translate._fallback_allowed(err()))
        self.assertFalse(translate._fallback_allowed(OSError("network")))

    def test_model_fallback_on_server_error(self):
        cache = TranslationCache(os.path.join(self.tmp, "c.json"))
        calls = []

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(model)
                if model == "bad":
                    raise self._server_error()
                return "译文"

            @staticmethod
            def _server_error():
                e = TranslateError("接口返回 500")
                e.http_status = 500
                return e

        tr = Fake(_Settings(models=["bad", "good"], model="bad"), cache)
        result = tr.translate("hello")
        self.assertEqual(result, "译文")
        self.assertEqual(result.model, "good")
        self.assertEqual(calls, ["bad", "good"])

    def test_no_fallback_after_content_was_emitted(self):
        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                if on_delta:
                    on_delta("部分")
                e = TranslateError("接口返回 500")
                e.http_status = 500
                raise e

        tr = Fake(_Settings(models=["m1", "m2"], model="m1"), TranslationCache(os.path.join(self.tmp, "c.json")))
        with self.assertRaises(TranslateError):
            tr.translate("hello")

    def test_all_models_failing_reports_no_model(self):
        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                e = TranslateError("接口返回 500")
                e.http_status = 500
                raise e

        tr = Fake(_Settings(models=["m1", "m2"], model="m1"), TranslationCache(os.path.join(self.tmp, "c.json")))
        with self.assertRaises(TranslateError) as ctx:
            tr.translate("hello")
        self.assertIn("500", str(ctx.exception))

    def test_cancel_between_models(self):
        cancel = threading.Event()
        calls = []

        class Fake(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(model)
                cancel.set()
                e = TranslateError("接口返回 500")
                e.http_status = 500
                raise e

        tr = Fake(_Settings(models=["m1", "m2"], model="m1"), TranslationCache(os.path.join(self.tmp, "c.json")))
        with self.assertRaises(Cancelled):
            tr.translate("hello", cancel=cancel)
        self.assertEqual(calls, ["m1"])

    def test_model_ids_accepts_common_shapes(self):
        def ids(obj):
            return translate._model_ids(json.dumps(obj).encode("utf-8"))

        self.assertEqual(ids({"data": [{"id": "a"}, {"id": "b"}]}), ["a", "b"])
        self.assertEqual(ids({"models": [{"name": "c"}]}), ["c"])
        self.assertEqual(ids(["d", "e"]), ["d", "e"])
        self.assertEqual(ids({"data": ["f"]}), ["f"])
        with self.assertRaises(TranslateError):
            ids({"unexpected": 1})
        with self.assertRaises(TranslateError):
            translate._model_ids(b"<html>not json</html>")

    def test_deepl_malformed_body_and_missing_key(self):
        tr = _translator(self.tmp, provider="deepl")
        opener = mock.Mock()
        opener.open.return_value = _Resp(b"<html>oops</html>")
        with mock.patch.object(tr, "_opener", return_value=opener):
            with self.assertRaises(TranslateError) as ctx:
                tr._web_request("deepl", tr.settings.data, "hello")
        self.assertIn("看不懂", str(ctx.exception))
        with self.assertRaises(TranslateError) as ctx:
            _translator(self.tmp, provider="deepl", api_key="")._web_request("deepl", _Settings(provider="deepl", api_key="").data, "hi")
        self.assertIn("DeepL API Key", str(ctx.exception))

    def test_google_malformed_body_and_missing_key(self):
        tr = _translator(self.tmp, provider="google")
        opener = mock.Mock()
        opener.open.return_value = _Resp(b'{"data": {}}')
        with mock.patch.object(tr, "_opener", return_value=opener):
            with self.assertRaises(TranslateError) as ctx:
                tr._web_request("google", tr.settings.data, "hello")
        self.assertIn("看不懂", str(ctx.exception))
        with self.assertRaises(TranslateError) as ctx:
            _translator(self.tmp, provider="google", api_key="")._web_request(
                "google", _Settings(provider="google", api_key="").data, "hi")
        self.assertIn("Google 翻译 API Key", str(ctx.exception))

    def test_unsupported_web_provider(self):
        tr = _translator(self.tmp)
        with self.assertRaises(TranslateError) as ctx:
            tr._web_request("bing", tr.settings.data, "hello")
        self.assertIn("不支持", str(ctx.exception))

    def test_web_providers_reject_model_list_and_word_explain(self):
        for provider in ("deepl", "google"):
            tr = _translator(self.tmp, provider=provider)
            with self.assertRaises(TranslateError) as ctx:
                tr.list_models()
            self.assertIn("不需要选模型", str(ctx.exception))
            with self.assertRaises(TranslateError) as ctx:
                tr.explain_word("bank")
            self.assertIn("不支持单词解释", str(ctx.exception))

    def test_web_translate_uses_cache_and_reports_metadata(self):
        tr = _translator(self.tmp, provider="deepl")
        opener = mock.Mock()
        opener.open.return_value = _Resp(json.dumps({"translations": [{"text": "你好"}]}).encode("utf-8"))
        with mock.patch.object(tr, "_opener", return_value=opener):
            first = tr.translate("hello")
            second = tr.translate("hello")
        self.assertEqual(first, "你好")
        self.assertFalse(first.cached)
        self.assertEqual(first.requests, 1)
        self.assertTrue(second.cached)
        self.assertEqual(second.requests, 0)
        self.assertEqual(opener.open.call_count, 1)

    def test_connection_test_falls_back_and_stops_on_auth_error(self):
        calls = []

        class Fake(Translator):
            def _open(self, messages, stream, model=None):
                calls.append(model)
                if model == "bad":
                    e = TranslateError("接口返回 500")
                    e.http_status = 500
                    raise e
                return _Resp(json.dumps({"choices": [{"message": {"content": "你好"}}]}).encode("utf-8"))

        tr = Fake(_Settings(models=["bad", "good"], model="bad"), None)
        self.assertEqual(tr.test(), "你好")
        self.assertEqual(calls, ["bad", "good"])

        calls.clear()

        class AuthFail(Fake):
            def _open(self, messages, stream, model=None):
                calls.append(model)
                e = TranslateError("接口返回 401")
                e.http_status = 401
                raise e

        with self.assertRaises(TranslateError):
            AuthFail(_Settings(models=["m1", "m2"], model="m1"), None).test()
        self.assertEqual(calls, ["m1"])


# ======================================================================= OCR ==
class OcrFaultTests(unittest.TestCase):
    def _reader(self, packs, engines, results):
        """packs: _pack_names() 返回值；engines: {包名: 引擎}；results: {包名: 行或异常}。"""
        reader = OcrReader("auto")
        reader._pack_names = lambda: list(packs)
        reader._engine_for = lambda name: engines.get(name)
        reader._recognize = lambda engine, image: self._maybe_raise(results[engine.name])
        reader._recognize_batch = lambda pairs, image: [
            (name, list(self._maybe_raise(results[engine.name]))) for name, engine in pairs
            if not isinstance(results[engine.name], Exception)]
        return reader

    @staticmethod
    def _maybe_raise(value):
        if isinstance(value, Exception):
            raise value
        return value

    @staticmethod
    def _engine(name):
        return type("Engine", (), {"name": name})()

    def _lines(self, text):
        return [(text, 0, 0, 100, 20, [(text, 0, 0, 100, 20)])]

    def test_no_packs_installed_raises(self):
        reader = OcrReader("auto")
        reader._pack_names = lambda: []
        with self.assertRaises(RuntimeError) as ctx:
            reader._recognize_best(Image_new())
        self.assertIn("识别包", str(ctx.exception))

    def test_no_engine_can_be_created_raises(self):
        reader = OcrReader("auto")
        reader._pack_names = lambda: ["en-US", "ja-JP"]
        reader._engine_for = lambda name: None
        with self.assertRaises(RuntimeError):
            reader._recognize_best(Image_new())

    def test_fixed_pack_failure_reports_pack_name(self):
        reader = OcrReader("ja-JP")
        reader.requested = "ja-JP"
        engine = self._engine("ja-JP")
        reader._pack_names = lambda: ["ja-JP"]
        reader._engine_for = lambda name: engine
        reader._recognize = mock.Mock(side_effect=RuntimeError("engine crashed"))
        with mock.patch.object(capture, "ocrlang") as fake_ocrlang, \
                self.assertLogs("transbubble", level="WARNING"):
            fake_ocrlang.installed_names.return_value = {"ja-JP"}
            with self.assertRaises(RuntimeError) as ctx:
                reader._recognize_best(Image_new())
        self.assertIn("ja-JP", str(ctx.exception))
        self.assertIn("engine crashed", str(ctx.exception))

    def test_auto_mode_survives_failing_first_pack(self):
        good = self._engine("ja-JP")
        bad = self._engine("en-US")
        reader = self._reader(["en-US", "ja-JP"], {"en-US": bad, "ja-JP": good},
                              {"en-US": RuntimeError("boom"), "ja-JP": self._lines("こんにちは")})
        with mock.patch.object(capture, "ocrlang") as fake_ocrlang, \
                self.assertLogs("transbubble", level="WARNING"):
            fake_ocrlang.installed_names.return_value = {"en-US", "ja-JP"}
            fake_ocrlang.PACK_BY_NAME = {"en-US": capture.ocrlang.PACK_BY_NAME["en-US"],
                                         "ja-JP": capture.ocrlang.PACK_BY_NAME["ja-JP"]}
            out = reader._recognize_best(Image_new())
        self.assertEqual([row[0] for row in out], ["こんにちは"])

    def test_all_packs_failing_raises(self):
        engines = {"en-US": self._engine("en-US"), "ja-JP": self._engine("ja-JP")}
        reader = self._reader(["en-US", "ja-JP"], engines,
                              {"en-US": RuntimeError("a"), "ja-JP": RuntimeError("b")})
        reader._recognize_batch = lambda pairs, image: []
        with mock.patch.object(capture, "ocrlang") as fake_ocrlang, \
                self.assertLogs("transbubble", level="WARNING"):
            fake_ocrlang.installed_names.return_value = {"en-US", "ja-JP"}
            with self.assertRaises(RuntimeError):
                reader._recognize_best(Image_new())

    def test_read_returns_empty_capture_when_nothing_recognized(self):
        reader = OcrReader("auto")
        reader._read_box = lambda *a, **k: Capture()
        with mock.patch.object(winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)):
            result = reader.read(100, 100)
        self.assertIsNone(result.paragraph)
        self.assertIsNone(result.word)

    def test_read_box_propagates_screen_grab_failure(self):
        reader = OcrReader("auto")
        with mock.patch.object(winapi, "grab_screen", side_effect=OSError("no screen")):
            with self.assertRaises(OSError):
                reader._read_box(10, 10, (), (0, 0, 100, 100), 1.0)

    def test_read_region_failures_return_empty_capture(self):
        with mock.patch.object(winapi, "grab_screen", side_effect=OSError("no screen")), \
                self.assertLogs("transbubble", level="WARNING"):
            self.assertIsNone(capture.read_region((0, 0, 200, 100)).paragraph)
        with mock.patch.object(winapi, "grab_screen", return_value=Image_new(200, 100)), \
                mock.patch.object(OcrReader, "_recognize_best", side_effect=RuntimeError("x")), \
                self.assertLogs("transbubble", level="WARNING"):
            self.assertIsNone(capture.read_region((0, 0, 200, 100)).paragraph)
        self.assertIsNone(capture.read_region((0, 0, 2, 2)).paragraph)     # 选区太小

    def test_read_region_accept_rejection_returns_empty(self):
        lines = [("Hello world", 0, 0, 100, 20, []), ("Second line", 0, 30, 100, 50, [])]
        with mock.patch.object(winapi, "grab_screen", return_value=Image_new(200, 100)), \
                mock.patch.object(OcrReader, "_recognize_best", return_value=lines):
            self.assertIsNone(capture.read_region((0, 0, 200, 100), accept=lambda p: False).paragraph)
            got = capture.read_region((0, 0, 200, 100), accept=lambda p: True)
        self.assertIn("Hello world", got.paragraph.text)

    def test_service_survives_uia_and_ocr_failures(self):
        out = queue.Queue()

        class BadUia:
            def read(self, x, y):
                raise RuntimeError("uia down")

        class BadOcr:
            def __init__(self, lang="auto"):
                pass

            def read(self, x, y, exclude_rects=(), accept=None):
                raise RuntimeError("ocr down")

        with mock.patch.object(capture, "UiaReader", BadUia), \
                mock.patch.object(capture, "OcrReader", BadOcr), \
                self.assertLogs("transbubble", level="WARNING"):
            service = CaptureService(out, lambda: True)
            try:
                self.assertTrue(service.request(1, 10, 10))
                kind, seq, result = out.get(timeout=3)
                self.assertEqual((kind, seq), ("capture", 1))
                self.assertIsNone(result.paragraph)
                self.assertTrue(service.request(2, 20, 20))        # 服务还活着
                kind, seq, result = out.get(timeout=3)
                self.assertEqual(seq, 2)
            finally:
                service.stop()

    def test_service_survives_overlay_errors(self):
        out = queue.Queue()

        class Overlay:
            def begin_capture(self):
                raise RuntimeError("hide failed")

            def end_capture(self):
                raise RuntimeError("restore failed")

            def capture_excludes(self):
                return ()

        class Uia:
            def read(self, x, y):
                return Capture()

        class Ocr:
            def __init__(self, lang="auto"):
                pass

            def read(self, x, y, exclude_rects=(), accept=None):
                return Capture(Paragraph("Hello world", (0, 0, 100, 20), "ocr"))

        with mock.patch.object(capture, "UiaReader", Uia), \
                mock.patch.object(capture, "OcrReader", Ocr), \
                self.assertLogs("transbubble", level="WARNING"):
            service = CaptureService(out, lambda: True, overlay=Overlay())
            try:
                self.assertTrue(service.request(1, 10, 10))
                _kind, _seq, result = out.get(timeout=3)
            finally:
                service.stop()
        self.assertEqual(result.paragraph.text, "Hello world")

    def test_service_skips_request_while_busy(self):
        out = queue.Queue()
        release = threading.Event()
        started = threading.Event()

        class SlowUia:
            def read(self, x, y):
                started.set()
                release.wait(2)
                return Capture()

        with mock.patch.object(capture, "UiaReader", SlowUia):
            service = CaptureService(out, lambda: False)
            try:
                self.assertTrue(service.request(1, 10, 10))
                started.wait(2)
                self.assertFalse(service.request(2, 20, 20))     # 上一个还没做完
            finally:
                release.set()
                service.stop()

    def test_ocrlang_unknown_inputs(self):
        self.assertEqual(ocrlang.pack_names_for_language("火星语"), ())
        self.assertEqual(ocrlang.pack_names_for_language(None), ())
        self.assertEqual(ocrlang.auto_pack_names(tags=[]), [])
        self.assertEqual(ocrlang.installed_names(tags=[]), set())
        self.assertEqual(ocrlang.pack_language("xx-XX"), "")
        self.assertEqual(ocrlang.engine_tags_for_pack("xx-XX"), ())
        self.assertIsNone(ocrlang.pack_for_tag(""))
        self.assertIsNone(ocrlang.preferred_pack_for_language("English", installed=set()))
        self.assertIn("一个识别语言包都没装", ocrlang.installed_summary(tags=[]))

    def test_ocrlang_available_tags_failure_is_swallowed(self):
        with mock.patch.dict("sys.modules", {"winsdk.windows.media.ocr": None}), \
                self.assertLogs("transbubble", level="WARNING"):
            self.assertEqual(ocrlang.available_tags(), [])


# =================================================================== 剪贴板 ==
class ClipboardFaultTests(unittest.TestCase):
    def setUp(self):
        self._hooks = (winapi.clipboard_hook, winapi.sendinput_hook, winapi.key_hook)
        winapi.clipboard_hook = None
        winapi.sendinput_hook = None
        winapi.key_hook = None

    def tearDown(self):
        winapi.clipboard_hook, winapi.sendinput_hook, winapi.key_hook = self._hooks

    def test_get_clipboard_returns_empty_when_open_always_fails(self):
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=0) as opener, \
                mock.patch.object(winapi.time, "sleep") as sleep:
            self.assertEqual(winapi.get_clipboard_text(), "")
        self.assertEqual(opener.call_count, 5)          # 重试 5 次后放弃
        self.assertEqual(sleep.call_count, 5)

    def test_get_clipboard_returns_empty_for_null_handle_or_lock(self):
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=1), \
                mock.patch.object(winapi.user32, "GetClipboardData", return_value=0), \
                mock.patch.object(winapi.user32, "CloseClipboard") as close:
            self.assertEqual(winapi.get_clipboard_text(), "")
        close.assert_called_once()
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=1), \
                mock.patch.object(winapi.user32, "GetClipboardData", return_value=1234), \
                mock.patch.object(winapi.kernel32, "GlobalLock", return_value=0), \
                mock.patch.object(winapi.user32, "CloseClipboard") as close:
            self.assertEqual(winapi.get_clipboard_text(), "")
        close.assert_called_once()

    def test_get_clipboard_hook_returning_none(self):
        winapi.clipboard_hook = lambda mode, value: None
        self.assertEqual(winapi.get_clipboard_text(), "")

    def test_set_clipboard_failure_paths(self):
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=0), \
                mock.patch.object(winapi.time, "sleep"):
            self.assertFalse(winapi.set_clipboard_text("x"))
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=1), \
                mock.patch.object(winapi.user32, "EmptyClipboard"), \
                mock.patch.object(winapi.kernel32, "GlobalAlloc", return_value=0), \
                mock.patch.object(winapi.user32, "CloseClipboard"):
            self.assertFalse(winapi.set_clipboard_text("x"))
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=1), \
                mock.patch.object(winapi.user32, "EmptyClipboard"), \
                mock.patch.object(winapi.kernel32, "GlobalAlloc", return_value=77), \
                mock.patch.object(winapi.kernel32, "GlobalLock", return_value=0), \
                mock.patch.object(winapi.kernel32, "GlobalFree") as free, \
                mock.patch.object(winapi.user32, "CloseClipboard"):
            self.assertFalse(winapi.set_clipboard_text("x"))
        free.assert_called_once_with(77)
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=1), \
                mock.patch.object(winapi.user32, "EmptyClipboard"), \
                mock.patch.object(winapi.kernel32, "GlobalAlloc", return_value=88), \
                mock.patch.object(winapi.kernel32, "GlobalLock", return_value=99), \
                mock.patch.object(winapi.kernel32, "GlobalUnlock"), \
                mock.patch.object(winapi.ctypes, "memmove"), \
                mock.patch.object(winapi.user32, "SetClipboardData", return_value=0), \
                mock.patch.object(winapi.kernel32, "GlobalFree") as free, \
                mock.patch.object(winapi.user32, "CloseClipboard"):
            self.assertFalse(winapi.set_clipboard_text("x"))
        free.assert_called_once_with(88)

    def test_set_clipboard_success_writes_utf16(self):
        written = []
        with mock.patch.object(winapi.user32, "OpenClipboard", return_value=1), \
                mock.patch.object(winapi.user32, "EmptyClipboard"), \
                mock.patch.object(winapi.kernel32, "GlobalAlloc", return_value=5), \
                mock.patch.object(winapi.kernel32, "GlobalLock", return_value=6), \
                mock.patch.object(winapi.kernel32, "GlobalUnlock"), \
                mock.patch.object(winapi.ctypes, "memmove", side_effect=lambda *a: written.append(a[1])), \
                mock.patch.object(winapi.user32, "SetClipboardData", return_value=5), \
                mock.patch.object(winapi.user32, "CloseClipboard"):
            self.assertTrue(winapi.set_clipboard_text("你好"))
        self.assertEqual(written[0], "你好".encode("utf-16-le") + b"\x00\x00")

    def test_wait_hotkey_released_paths(self):
        winapi.key_hook = lambda vk: False
        self.assertTrue(winapi.wait_hotkey_released())
        winapi.key_hook = lambda vk: vk == winapi.VK_CONTROL
        self.assertFalse(winapi.wait_hotkey_released(timeout=0.0))
        self.assertFalse(winapi.wait_hotkey_released(timeout=0.03, poll=0.005))

    def test_send_ctrl_c_reports_failure(self):
        sent = []
        winapi.sendinput_hook = sent.append
        self.assertTrue(winapi.send_ctrl_c())
        self.assertEqual(len(sent[0]), 4)
        winapi.sendinput_hook = None
        with mock.patch.object(winapi.user32, "SendInput", return_value=0):
            self.assertFalse(winapi.send_ctrl_c())
        with mock.patch.object(winapi.user32, "SendInput", return_value=4):
            self.assertTrue(winapi.send_ctrl_c())

    def _app(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app._clip_busy = True
        app.events = queue.Queue()
        return app

    def test_worker_falls_back_when_copy_does_not_change_clipboard(self):
        app = self._app()
        with mock.patch.object(winapi, "get_clipboard_text", return_value="旧内容"), \
                mock.patch.object(winapi, "wait_hotkey_released", return_value=True), \
                mock.patch.object(winapi, "send_ctrl_c", return_value=False), \
                mock.patch.object(winapi.time, "sleep"):
            app._clipboard_worker()
        self.assertEqual(app.events.get_nowait(), ("clipboard", "旧内容", "旧内容"))
        self.assertFalse(app._clip_busy)

    def test_worker_uses_new_selection_when_available(self):
        app = self._app()
        texts = iter(["旧内容", "", "新选中"])
        with mock.patch.object(winapi, "get_clipboard_text", side_effect=lambda: next(texts)), \
                mock.patch.object(winapi, "wait_hotkey_released", return_value=True), \
                mock.patch.object(winapi, "send_ctrl_c", return_value=True), \
                mock.patch.object(winapi.time, "sleep"):
            app._clipboard_worker()
        self.assertEqual(app.events.get_nowait(), ("clipboard", "新选中", "旧内容"))

    def test_worker_survives_clipboard_exception(self):
        app = self._app()
        with mock.patch.object(winapi, "get_clipboard_text", side_effect=OSError("busy")), \
                mock.patch.object(winapi, "wait_hotkey_released", return_value=True), \
                mock.patch.object(winapi, "send_ctrl_c", return_value=True), \
                self.assertLogs("transbubble", level="ERROR"):
            app._clipboard_worker()
        self.assertEqual(app.events.get_nowait(), ("clipboard", "", ""))
        self.assertFalse(app._clip_busy)

    def test_on_clipboard_empty_text_only_notifies(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.tray = mock.Mock()
        app._start = mock.Mock()
        app._on_clipboard("   ", "")
        app._start.assert_not_called()
        app.tray.balloon.assert_called_once()


# ===================================================================== 热键 ==
class HotkeyFaultTests(unittest.TestCase):
    def setUp(self):
        self._hook = tray.register_hook
        self._labels = dict(tray.EFFECTIVE_LABELS)

    def tearDown(self):
        tray.register_hook = self._hook
        tray.EFFECTIVE_LABELS.clear()
        tray.EFFECTIVE_LABELS.update(self._labels)

    def _tray(self, accept):
        fake = tray.Tray.__new__(tray.Tray)
        fake._hwnd = 4321
        fake._hotkeys = []
        fake.hotkey_errors = []
        fake.hotkey_labels = dict(tray.HOTKEY_LABELS)
        tray.register_hook = lambda hwnd, hk_id, mods, vk: accept(hk_id, mods, vk)
        return fake

    def test_every_hotkey_failing_is_reported(self):
        fake = self._tray(lambda *a: False)
        with self.assertLogs("transbubble", level="WARNING"):
            fake._register_hotkeys()
        self.assertEqual(sorted(fake.hotkey_errors),
                         sorted(tray.HOTKEY_LABELS.values()))
        self.assertEqual(fake._hotkeys, [])
        for hk_id in tray.HOTKEYS:
            self.assertEqual(fake.hotkey_labels[hk_id], "")
            self.assertEqual(tray.hotkey_text(hk_id), "（热键被占用，未生效）")
        self.assertEqual(tray.hotkey_text(99), "（热键被占用，未生效）")

    def test_fallback_also_failing_is_reported(self):
        def accept(hk_id, mods, vk):
            return hk_id in (2, 3)                     # 1、4 的主组合和备用组合都被占用

        fake = self._tray(accept)
        with self.assertLogs("transbubble", level="WARNING"):
            fake._register_hotkeys()
        self.assertEqual(sorted(fake.hotkey_errors), ["Ctrl+Alt+P", "Ctrl+Alt+R"])
        self.assertEqual(sorted(fake._hotkeys), [2, 3])
        self.assertEqual(fake.hotkey_labels[1], "")
        self.assertEqual(fake.hotkey_labels[4], "")

    def test_unregister_hotkeys_is_safe(self):
        fake = self._tray(lambda *a: True)
        fake._register_hotkeys()
        with mock.patch.object(tray.user32, "UnregisterHotKey") as unregister:
            fake._unregister_hotkeys()
            fake._unregister_hotkeys()                 # 再调一次不应报错
        self.assertEqual(unregister.call_count, 4)
        self.assertEqual(fake._hotkeys, [])

    def test_stop_without_start_is_safe(self):
        fake = tray.Tray.__new__(tray.Tray)
        fake._hwnd = None
        fake.stop()                                    # 不抛异常
        fake._hwnd = 777
        with mock.patch.object(tray.user32, "PostMessageW") as post:
            fake.stop()
        post.assert_called_once_with(777, tray.WM_CLOSE, 0, 0)

    def test_unknown_messages_and_lifecycle_messages(self):
        seen = []
        fake = tray.Tray.__new__(tray.Tray)
        fake._on_event = seen.append
        fake._hwnd = 1
        fake._hotkeys = [1]
        fake._taskbar_created = 0x1234
        fake._hicon = 1                # 已有图标：不真的去加载
        fake._icon_path = None
        fake._tip = "随行翻译气泡"
        with mock.patch.object(tray.user32, "DefWindowProcW", return_value=42) as default, \
                mock.patch.object(tray.user32, "DestroyWindow") as destroy, \
                mock.patch.object(tray.user32, "PostQuitMessage") as quit_msg, \
                mock.patch.object(tray.user32, "UnregisterHotKey") as unregister, \
                mock.patch.object(tray, "shell32"):
            self.assertEqual(fake._on_message(1, 0x0099, 0, 0), 42)      # 未知消息交给系统
            default.assert_called_once()
            self.assertEqual(fake._on_message(1, tray.WM_CLOSE, 0, 0), 0)
            destroy.assert_called_once_with(1)
            unregister.assert_called_once_with(1, 1)
            self.assertEqual(fake._hotkeys, [])
            self.assertEqual(fake._on_message(1, 0x0002, 0, 0), 0)       # WM_DESTROY
            quit_msg.assert_called_once_with(0)
            with mock.patch.object(fake, "_add_icon") as add_icon:
                self.assertEqual(fake._on_message(1, 0x1234, 0, 0), 0)   # 资源管理器重启
            add_icon.assert_called_once()
        self.assertEqual(seen, [])

    def test_tray_click_messages(self):
        seen = []
        fake = tray.Tray.__new__(tray.Tray)
        fake._on_event = seen.append
        fake._taskbar_created = 0
        with mock.patch.object(fake, "_show_menu") as menu:
            fake._on_message(1, tray.TRAY_MSG, 0, tray.WM_LBUTTONUP)
            fake._on_message(1, tray.TRAY_MSG, 0, tray.WM_RBUTTONUP)
            fake._on_message(1, tray.TRAY_MSG, 0, 0x0099)                # 其它鼠标消息：忽略
        self.assertEqual(seen, [tray.CMD_TOGGLE])
        menu.assert_called_once()

    def test_menu_state_provider_failure_is_survivable(self):
        fake = tray.Tray.__new__(tray.Tray)
        fake._get_state = mock.Mock(side_effect=RuntimeError("boom"))
        fake._on_event = mock.Mock()
        fake._hwnd = 1
        fake.hotkey_labels = dict(tray.HOTKEY_LABELS)
        with mock.patch.object(tray.user32, "CreatePopupMenu", return_value=0), \
                mock.patch.object(tray.user32, "AppendMenuW"), \
                mock.patch.object(tray.user32, "SetMenuDefaultItem"), \
                mock.patch.object(tray.user32, "GetCursorPos"), \
                mock.patch.object(tray.user32, "TrackPopupMenu", return_value=0), \
                mock.patch.object(tray.user32, "DestroyMenu"), \
                mock.patch.object(tray.user32, "PostMessageW"), \
                mock.patch.object(tray.user32, "SetForegroundWindow"):
            fake._show_menu()                            # 状态读取失败：菜单照常弹，不抛异常
        fake._on_event.assert_not_called()

    def test_app_ignores_unknown_tray_command(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app._tray_mod = tray
        app.settings = mock.Mock()
        app._refresh_menu_state = mock.Mock()
        app._on_tray(987654)
        app._refresh_menu_state.assert_called_once()

    def test_app_notifies_when_hotkeys_fail_to_register(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app._tray_mod = tray
        app.selftest = False
        app.tray = mock.Mock()
        app.tray.hotkey_errors = ["Ctrl+Alt+P"]
        app.tray.hotkey_labels = dict(tray.HOTKEY_LABELS)
        jobs = []
        app.root = mock.Mock()
        app.root.after.side_effect = lambda _ms, fn: jobs.append(fn)
        app._notify_hotkey_fallback()
        jobs[0]()
        _title, message = app.tray.balloon.call_args[0]
        self.assertIn("Ctrl+Alt+P", message)
        self.assertIn("注册失败", message)

    def test_app_key_down_handles_missing_hook(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        with mock.patch.object(winapi, "key_down", return_value=True):
            self.assertTrue(app._key_down(winapi.VK_F9))
        with mock.patch.object(winapi, "key_down", side_effect=OSError("hook error")):
            with self.assertRaises(OSError):
                app._key_down(winapi.VK_F9)


def Image_new(w=8, h=8):
    from PIL import Image
    return Image.new("RGB", (w, h), "white")


if __name__ == "__main__":
    unittest.main()
