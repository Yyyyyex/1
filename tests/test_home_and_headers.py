# -*- coding: utf-8 -*-
"""启动主页、原文语言、自定义请求头模板的单元与 GUI 冒烟测试。"""
import json
import os
import sys
import tempfile
import tkinter as tk
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import capture
import config
import dialogs
import trans_bubble
import translate
import winapi
from translate import (
    TranslateError,
    TranslationCache,
    Translator,
    has_custom_headers,
    parse_headers,
    system_prompt,
)


class DummySettings:
    def __init__(self, **kwargs):
        self.data = dict(config.DEFAULTS)
        self.data.update(kwargs)

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)


class HeaderTemplateTests(unittest.TestCase):
    def test_template_has_no_effective_headers(self):
        headers = parse_headers(dialogs.HEADERS_TEMPLATE)
        self.assertEqual(headers, {})
        self.assertFalse(has_custom_headers(dialogs.HEADERS_TEMPLATE))
        self.assertFalse(has_custom_headers(""))
        self.assertFalse(has_custom_headers("   \n# 只有注释\n"))

    def test_samples_are_valid_when_uncommented(self):
        text = "# 示例：X-Relay-Token: abc123\n# 示例：User-Agent: MyClient/1.0\n"
        self.assertIn("X-Relay-Token: abc123", text)
        parsed = parse_headers("X-Relay-Token: abc123\nUser-Agent: MyClient/1.0\n")
        self.assertEqual(parsed, {"X-Relay-Token": "abc123", "User-Agent": "MyClient/1.0"})
        self.assertTrue(has_custom_headers("X-Relay-Token: abc123"))

    def test_bad_line_is_detected(self):
        with self.assertRaises(TranslateError) as cm:
            parse_headers("这一行没有冒号")
        self.assertIn("第 1 行", str(cm.exception))
        self.assertTrue(has_custom_headers("这一行没有冒号"))


class SourceLanguageConfigTests(unittest.TestCase):
    def test_default_source_and_invalid_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"source_lang": "火星文", "target_lang": "克林贡语"}, f)
            s = config.Settings(path)
            self.assertEqual(s["source_lang"], config.AUTO_LANG)
            self.assertEqual(s["target_lang"], "简体中文")
            self.assertEqual(s.get("source_lang"), config.AUTO_LANG)

    def test_save_and_reload_source_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            s = config.Settings(path)
            s.update(source_lang="English", target_lang="日本語")
            loaded = config.Settings(path)
            self.assertEqual(loaded["source_lang"], "English")
            self.assertEqual(loaded["target_lang"], "日本語")


class SourceFilterTests(unittest.TestCase):
    EN = "This is a test paragraph for English detection."
    ZH = "这是一个用于测试的中文段落内容"
    JP = "東京都立大学の研究論文を翻訳する"

    def test_explicit_source_filters_other_scripts(self):
        self.assertTrue(capture.is_translatable(self.EN, "简体中文", source_lang="English"))
        self.assertFalse(capture.is_translatable(self.EN, "日本語", source_lang="日本語"))
        self.assertTrue(capture.is_translatable(self.JP, "简体中文", source_lang="日本語"))
        self.assertFalse(capture.is_translatable(self.ZH, "日本語", source_lang="English"))

    def test_auto_source_keeps_old_behavior(self):
        self.assertTrue(capture.is_translatable(self.EN, "简体中文"))
        self.assertTrue(capture.is_translatable(self.EN, "简体中文", 4))
        self.assertFalse(capture.is_translatable(self.EN, "简体中文", 50))
        self.assertTrue(capture.is_translatable(self.EN, "简体中文",
                                                source_lang=config.AUTO_LANG))
        self.assertFalse(capture.is_translatable(self.JP, "日本語"))


class PromptAndCacheTests(unittest.TestCase):
    def test_system_prompt_mentions_explicit_source(self):
        explicit = system_prompt({"source_lang": "English", "target_lang": "日本語"})
        self.assertIn("English", explicit)
        self.assertIn("日本語", explicit)
        auto = system_prompt({"source_lang": config.AUTO_LANG, "target_lang": "English"})
        self.assertNotIn("把用户给出", auto)
        self.assertIn("English", auto)

    def test_cache_key_isolated_by_source_language(self):
        calls = []

        class RecordingTranslator(Translator):
            def _complete(self, messages, on_delta=None, cancel=None, model=None):
                calls.append(messages[0]["content"])
                if on_delta:
                    on_delta("译文")
                return "译文"

        with tempfile.TemporaryDirectory() as tmp:
            cache = TranslationCache(os.path.join(tmp, "cache.json"))
            settings = DummySettings(source_lang=config.AUTO_LANG, target_lang="简体中文",
                                     model="m", models=["m"])
            tr = RecordingTranslator(settings, cache)
            self.assertEqual(tr.translate("Hello world"), "译文")
            self.assertEqual(len(calls), 1)
            settings.data["source_lang"] = "English"
            settings.data["target_lang"] = "日本語"
            self.assertEqual(tr.translate("Hello world"), "译文")
            self.assertEqual(len(calls), 2)
            self.assertIn("English", calls[1])
            self.assertIn("日本語", calls[1])
            self.assertEqual(tr.translate("Hello world"), "译文")
            self.assertEqual(len(calls), 2)


class ConfiguredAndHomeGuiTests(unittest.TestCase):
    def test_configured_ignores_comment_template(self):
        fake = type("FakeApp", (), {"settings": DummySettings(
            api_key="", custom_headers=dialogs.HEADERS_TEMPLATE)})()
        self.assertFalse(trans_bubble.App._configured(fake))
        fake.settings.data["custom_headers"] = "X-Relay-Token: abc123"
        self.assertTrue(trans_bubble.App._configured(fake))
        fake.settings.data["custom_headers"] = ""
        fake.settings.data["api_key"] = "sk-test"
        self.assertTrue(trans_bubble.App._configured(fake))

    def test_model_primary_selection_gui(self):
        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("无图形界面：%s" % e)
        root.withdraw()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "settings.json")
                settings = config.Settings(path)
                settings.data.update(api_base="https://example.test/v1",
                                     api_key="sk-test-key", model="m-old",
                                     models=["m-old"])
                settings.save()
                with mock.patch.object(winapi, "get_autostart", return_value=False), \
                        mock.patch.object(winapi, "set_autostart"), \
                        mock.patch.object(dialogs.SettingsDialog, "_describe_ocr"):
                    dlg = dialogs.SettingsDialog(
                        root, settings, on_save=lambda: None, main_script="trans_bubble.py")
                    root.update()
                    self.assertEqual(dlg.v_primary_model.get(), "m-old")
                    self.assertEqual(dlg._selected_models(), ["m-old"])

                    # 获取列表后保留原主用模型，不自动把旧模型当备用
                    dlg._apply_fetched_models(["m1", "m2", "m-old"])
                    root.update()
                    self.assertEqual(dlg.v_primary_model.get(), "m-old")
                    self.assertEqual(dlg._selected_models(), ["m-old"])
                    self.assertIn("主用：m-old", dlg.l_model_hint.cget("text"))

                    # 点选另一个模型为主用：只用它干活，不自动拉旧模型做备用
                    def find_radio(widget, value):
                        for child in widget.winfo_children():
                            if isinstance(child, tk.Radiobutton) and str(child.cget("value")) == value:
                                return child
                            found = find_radio(child, value)
                            if found is not None:
                                return found
                        return None

                    radio = find_radio(dlg._model_frame, "m2")
                    self.assertIsNotNone(radio)
                    radio.invoke()
                    root.update()
                    self.assertEqual(dlg._selected_models(), ["m2"])
                    self.assertEqual(dlg._values()["model"], "m2")
                    self.assertEqual(dlg._values()["models"], ["m2"])
                    self.assertIn("未选备用", dlg.l_model_hint.cget("text"))

                    # 手动勾选备用后，主用仍在第一位，失败时才按顺序尝试备用
                    dlg._model_vars["m1"].set(True)
                    dlg._update_model_hint()
                    self.assertEqual(dlg._selected_models(), ["m2", "m1"])
                    self.assertEqual(dlg._values()["model"], "m2")
                    self.assertEqual(dlg._values()["models"], ["m2", "m1"])
                    self.assertIn("备用 1 个", dlg.l_model_hint.cget("text"))

                    # 重新获取列表仍保留主用和备用
                    dlg._apply_fetched_models(["m3", "m1"])
                    root.update()
                    self.assertEqual(dlg.v_primary_model.get(), "m2")
                    self.assertEqual(dlg._selected_models(), ["m2", "m1"])

                    # 「全选」启用全部模型（当前主用 + 其余备用）
                    def find_button(widget, text):
                        for child in widget.winfo_children():
                            if isinstance(child, tk.Button) and child.cget("text") == text:
                                return child
                            found = find_button(child, text)
                            if found is not None:
                                return found
                        return None

                    btn_all = find_button(dlg.win, "全选")
                    self.assertIsNotNone(btn_all)
                    btn_all.invoke()
                    root.update()
                    self.assertEqual(dlg.v_primary_model.get(), "m2")
                    self.assertEqual(dlg._selected_models(), ["m2", "m3", "m1"])
                    self.assertIn("备用 2 个", dlg.l_model_hint.cget("text"))

                    # 「清空」取消所有选中，但保留模型列表行
                    btn_clear = find_button(dlg.win, "清空")
                    self.assertIsNotNone(btn_clear)
                    btn_clear.invoke()
                    root.update()
                    self.assertEqual(dlg._model_order, ["m3", "m1", "m2"])
                    self.assertTrue(all(not v.get() for v in dlg._model_vars.values()))
                    self.assertEqual(dlg.v_primary_model.get(), "")
                    self.assertEqual(dlg._selected_models(), [])
                    self.assertIn("未选择模型", dlg.l_model_hint.cget("text"))
                    self.assertIsNotNone(find_radio(dlg._model_frame, "m3"))

                    # 清空后点「全选」：无主用时列表第一项自动为主用，其余全勾备用
                    btn_all.invoke()
                    root.update()
                    self.assertEqual(dlg.v_primary_model.get(), "m3")
                    self.assertEqual(dlg._selected_models(), ["m3", "m1", "m2"])
                    self.assertIn("备用 2 个", dlg.l_model_hint.cget("text"))

                    # 再清空仍保留列表行，可直接点圆点重新选主用
                    btn_clear.invoke()
                    root.update()
                    self.assertEqual(dlg._model_order, ["m3", "m1", "m2"])
                    self.assertEqual(dlg.v_primary_model.get(), "")
                    self.assertEqual(dlg._selected_models(), [])
                    radio = find_radio(dlg._model_frame, "m3")
                    self.assertIsNotNone(radio)
                    radio.invoke()
                    root.update()
                    self.assertEqual(dlg._selected_models(), ["m3"])

                    def find_delete_button(widget, value):
                        radio = find_radio(widget, value)
                        if radio is None:
                            return None
                        for child in radio.master.winfo_children():
                            if isinstance(child, tk.Button) and child.cget("text") == "删除":
                                return child
                        return None

                    # 手动添加的自定义模型名可以逐个删除
                    dlg.v_manual_model.set("custom-x")
                    dlg.add_manual_model()
                    root.update()
                    self.assertEqual(dlg.v_primary_model.get(), "custom-x")
                    self.assertEqual(dlg._selected_models(), ["custom-x"])

                    btn = find_delete_button(dlg._model_frame, "m1")
                    self.assertIsNotNone(btn)
                    btn.invoke()
                    root.update()
                    self.assertNotIn("m1", dlg._model_order)
                    self.assertEqual(dlg.v_primary_model.get(), "custom-x")
                    self.assertEqual(dlg._selected_models(), ["custom-x"])

                    # 删除当前主用后，自动由剩余列表第一项接任
                    btn = find_delete_button(dlg._model_frame, "custom-x")
                    self.assertIsNotNone(btn)
                    btn.invoke()
                    root.update()
                    self.assertNotIn("custom-x", dlg._model_order)
                    self.assertEqual(dlg.v_primary_model.get(), "m3")
                    self.assertEqual(dlg._selected_models(), ["m3"])

                    # 删除全部模型后列表为空，可重新手动添加
                    for name in ["m3", "m2"]:
                        btn = find_delete_button(dlg._model_frame, name)
                        self.assertIsNotNone(btn)
                        btn.invoke()
                        root.update()
                    self.assertEqual(dlg._model_order, [])
                    self.assertEqual(dlg.v_primary_model.get(), "")
                    self.assertEqual(dlg._selected_models(), [])
                    self.assertIn("未选择模型", dlg.l_model_hint.cget("text"))
                    dlg.v_manual_model.set("custom-final")
                    dlg.add_manual_model()
                    root.update()
                    self.assertEqual(dlg._selected_models(), ["custom-final"])

                    dlg.save()
                    root.update()
                    self.assertEqual(settings["model"], "custom-final")
                    self.assertEqual(settings["models"], ["custom-final"])
                    self.assertFalse(dlg.win.winfo_exists())
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_home_and_settings_gui_smoke_with_temp_config(self):
        try:
            root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("无图形界面：%s" % e)
        root.withdraw()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "settings.json")
                settings = config.Settings(path)
                settings.data.update(api_base="https://example.test/v1",
                                     api_key="sk-test-key", model="test-model",
                                     models=["test-model"])
                settings.save()

                started = []
                home = dialogs.HomeDialog(
                    root, settings,
                    on_start=lambda src, tgt: started.append((src, tgt)),
                    startup=True)
                root.update()
                self.assertEqual(home.v_source.get(), config.AUTO_LANG)
                self.assertEqual(home.v_target.get(), "简体中文")
                self.assertEqual(str(home.b_start.cget("state")), "normal")
                home.v_source.set("English")
                home.v_target.set("English")
                root.update()
                self.assertIn("不能相同", home.l_error.cget("text"))
                self.assertEqual(str(home.b_start.cget("state")), "disabled")
                home._start()
                self.assertEqual(started, [])
                home.v_target.set("日本語")
                root.update()
                self.assertEqual(home.l_error.cget("text"), "")
                home._start()
                root.update()
                self.assertEqual(started, [("English", "日本語")])

                # 设置窗口：空配置显示模板，不改模板保存为空；真实头保留
                with mock.patch.object(winapi, "get_autostart", return_value=False), \
                        mock.patch.object(winapi, "set_autostart"), \
                        mock.patch.object(dialogs.SettingsDialog, "_describe_ocr"), \
                        mock.patch.object(dialogs.messagebox, "showwarning") as warn:
                    dlg = dialogs.SettingsDialog(
                        root, settings, on_save=lambda: None, main_script="trans_bubble.py")
                    root.update()
                    text = dlg.t_headers.get("1.0", "end").strip()
                    self.assertEqual(text, dialogs.HEADERS_TEMPLATE.strip())
                    self.assertEqual(dlg._headers_text(), "")
                    self.assertEqual(dlg._values()["custom_headers"], "")

                    # 相同语言被拦截
                    dlg.v_source.set("English")
                    dlg.v_lang.set("English")
                    root.update()
                    self.assertIn("不能相同", dlg.l_lang_error.cget("text"))
                    dlg.save()
                    self.assertEqual(warn.call_count, 1)
                    self.assertTrue(dlg.win.winfo_exists())

                    # 非法头格式被拦截
                    dlg.v_lang.set("日本語")
                    dlg.t_headers.delete("1.0", "end")
                    dlg.t_headers.insert("1.0", "没有冒号")
                    dlg.save()
                    self.assertEqual(warn.call_count, 2)
                    self.assertIn("示例", warn.call_args[0][1])
                    self.assertTrue(dlg.win.winfo_exists())

                    # 合法保存：保留真实头
                    dlg.t_headers.delete("1.0", "end")
                    dlg.t_headers.insert("1.0", "X-Relay-Token: abc123")
                    dlg.save()
                    root.update()
                    self.assertEqual(settings["custom_headers"], "X-Relay-Token: abc123")
                    self.assertEqual(settings["source_lang"], "English")
                    self.assertEqual(settings["target_lang"], "日本語")
                    self.assertFalse(dlg.win.winfo_exists())

                    # 不改模板保存为空
                    settings.data.update(custom_headers="", source_lang=config.AUTO_LANG,
                                         target_lang="简体中文")
                    dlg2 = dialogs.SettingsDialog(
                        root, settings, on_save=lambda: None, main_script="trans_bubble.py")
                    root.update()
                    self.assertEqual(dlg2._headers_text(), "")
                    dlg2.v_lang.set("English")
                    dlg2.save()
                    root.update()
                    self.assertEqual(settings["custom_headers"], "")
                    self.assertFalse(dlg2.win.winfo_exists())

                # App 启动主页流程：未确认前不启动后端，确认后写入语言并启动
                app = trans_bubble.App(root, settings, mock=True)
                backend_calls = []

                def fake_begin(show_first_run=True):
                    backend_calls.append(show_first_run)

                app._begin_backend = fake_begin
                app.start()
                root.update()
                self.assertIsNotNone(app._home_dialog)
                self.assertFalse(backend_calls)
                app_home = app._home_dialog
                app_home.v_source.set("English")
                app_home.v_target.set("日本語")
                app_home._start()
                root.update()
                self.assertEqual(backend_calls, [True])
                self.assertEqual(settings["source_lang"], "English")
                self.assertEqual(settings["target_lang"], "日本語")
                self.assertEqual(app._langs, ("English", "日本語"))
                with mock.patch.object(trans_bubble.threading, "Timer"):
                    app.quit()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    unittest.main()
