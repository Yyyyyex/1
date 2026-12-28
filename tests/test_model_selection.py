# -*- coding: utf-8 -*-
"""多模型选择、模型列表解析和失败自动换模型测试。"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config
from translate import (
    TranslatedText,
    TranslateError,
    TranslationCache,
    Translator,
    _model_ids,
    model_candidates,
)


class DummySettings:
    def __init__(self, **kwargs):
        self.data = dict(config.DEFAULTS)
        self.data.update(kwargs)


def http_error(code, text="blocked"):
    err = TranslateError("接口返回 %d：%s" % (code, text))
    err.http_status = code
    return err


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


class FakeOpener:
    def __init__(self, body):
        self.body = body
        self.requests = []

    def open(self, req, timeout=0):
        self.requests.append(req)
        return FakeResponse(self.body)


class ModelListTests(unittest.TestCase):
    def test_model_candidates(self):
        self.assertEqual(model_candidates({"models": ["a", " b ", "a", ""]}), ["a", "b"])
        self.assertEqual(model_candidates({"models": [], "model": "single"}), ["single"])
        self.assertEqual(model_candidates({"models": None, "model": ""}), ["deepseek-chat"])
        self.assertEqual(model_candidates({"models": ["a"], "model": "old"}), ["a"])

    def test_model_endpoints(self):
        self.assertEqual(Translator.model_endpoints("https://host/v1"),
                         ["https://host/v1/models"])
        self.assertEqual(Translator.model_endpoints("https://host/"),
                         ["https://host/models", "https://host/v1/models"])
        self.assertEqual(Translator.model_endpoints("https://host/v1/chat/completions"),
                         ["https://host/v1/models"])
        with self.assertRaises(TranslateError):
            Translator.model_endpoints("")

    def test_parse_model_ids(self):
        self.assertEqual(
            _model_ids(b'{"object":"list","data":[{"id":"a"},{"id":"b"},{"id":"a"}]}'),
            ["a", "b"])
        self.assertEqual(
            _model_ids(b'{"models":[{"name":"x"},{"model":"y"},"z","x"]}'),
            ["x", "y", "z"])
        self.assertEqual(_model_ids(b'["m1", {"id": "m2"}]'), ["m1", "m2"])
        with self.assertRaises(TranslateError):
            _model_ids(b"not json")
        with self.assertRaises(TranslateError):
            _model_ids(b'{"data":[]}')

    def test_list_models_get_request(self):
        opener = FakeOpener(b'{"data":[{"id":"model-a"},{"id":"model-b"}]}')
        settings = DummySettings(api_base="https://example.test/v1", api_key="sk-test-key")
        tr = Translator(settings, None)
        with mock.patch.object(Translator, "_opener", return_value=opener):
            models = tr.list_models()
        self.assertEqual(models, ["model-a", "model-b"])
        self.assertEqual(len(opener.requests), 1)
        req = opener.requests[0]
        self.assertEqual(req.full_url, "https://example.test/v1/models")
        self.assertEqual(req.get_method(), "GET")
        self.assertIn("Bearer sk-test-key", req.get_header("Authorization"))


class ModelFallbackTests(unittest.TestCase):
    def setUp(self):
        self.cache = TranslationCache(os.path.join(tempfile.gettempdir(), "tb_model_test_cache.json"))

    def test_translate_falls_back_and_caches_actual_model(self):
        calls = []

        class FakeTranslator(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(model)
                if model == "bad":
                    raise http_error(400, "content-blocked")
                if on_delta:
                    on_delta("译文")
                return "译文"

        settings = DummySettings(models=["bad", "good"], model="bad", target_lang="简体中文")
        tr = FakeTranslator(settings, self.cache)
        deltas = []
        result = tr.translate("こんにちは", on_delta=deltas.append)
        self.assertEqual(result, "译文")
        self.assertIsInstance(result, TranslatedText)
        self.assertEqual(result.model, "good")
        self.assertEqual(calls, ["bad", "good"])
        self.assertEqual(deltas, ["译文"])
        # 第二次直接用成功模型的缓存，不再请求失败的模型
        deltas2 = []
        result2 = tr.translate("こんにちは", on_delta=deltas2.append)
        self.assertEqual(calls, ["bad", "good"])
        self.assertEqual(result2.model, "good")
        self.assertEqual(deltas2, ["译文"])

    def test_auth_error_does_not_try_next_model(self):
        calls = []

        class FakeTranslator(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(model)
                raise http_error(401, "unauthorized")

        settings = DummySettings(models=["a", "b"], model="a")
        tr = FakeTranslator(settings, self.cache)
        with self.assertRaises(TranslateError):
            tr.translate("hello")
        self.assertEqual(calls, ["a"])

    def test_partial_output_does_not_fall_back(self):
        calls = []

        class FakeTranslator(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(model)
                if on_delta:
                    on_delta("部分")
                raise http_error(500, "stream broke")

        settings = DummySettings(models=["a", "b"], model="a")
        tr = FakeTranslator(settings, self.cache)
        with self.assertRaises(TranslateError):
            tr.translate("hello", on_delta=lambda piece: None)
        self.assertEqual(calls, ["a"])

    def test_connection_test_falls_back_to_next_model(self):
        calls = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": "你好"}}]}
                ).encode("utf-8")

        class FakeTranslator(Translator):
            def _open(self, messages, stream, model=None):
                calls.append(model)
                if model == "bad":
                    raise http_error(400, "content-blocked")
                return FakeResponse()

        settings = DummySettings(models=["bad", "good"], model="bad")
        tr = FakeTranslator(settings, None)
        self.assertEqual(tr.test(), "你好")
        self.assertEqual(calls, ["bad", "good"])

    def test_explain_word_falls_back(self):
        calls = []

        class FakeTranslator(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(model)
                if model == "bad":
                    raise http_error(400, "content-blocked")
                return "释义：你好"

        settings = DummySettings(models=["bad", "good"], model="bad")
        tr = FakeTranslator(settings, self.cache)
        result = tr.explain_word("hello")
        self.assertEqual(result, "释义：你好")
        self.assertEqual(calls, ["bad", "good"])


class SettingsModelsTests(unittest.TestCase):
    def test_load_save_models_list_and_legacy_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"model": "legacy-model"}, f)
            s = config.Settings(path)
            self.assertEqual(s["models"], [])
            self.assertEqual(model_candidates(s.data), ["legacy-model"])

            s.update(model="m1", models=["m1", "m2"])
            s.save()
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            self.assertEqual(raw["models"], ["m1", "m2"])
            self.assertEqual(raw["model"], "m1")

            s2 = config.Settings(path)
            self.assertEqual(s2["models"], ["m1", "m2"])


if __name__ == "__main__":
    unittest.main()
