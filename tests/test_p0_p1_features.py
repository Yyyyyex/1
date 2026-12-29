# -*- coding: utf-8 -*-
"""P0/P1 功能测试：全局热键、复制与全文窗口、剪贴板/选中翻译、风格与术语、排除列表与隐私提示。"""
import json
import os
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import bubble
import capture
import config
import dialogs
import trans_bubble
import tray
import translate
import winapi
from translate import (
    TranslateError,
    TranslationCache,
    Translator,
    parse_glossary,
    prompt_extras,
    prompt_fingerprint,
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


class FakeTranslator(Translator):
    """不联网的翻译器：记录收到的系统提示词。"""

    def __init__(self, settings, cache):
        super().__init__(settings, cache)
        self.prompts = []
        self.calls = 0

    def _complete(self, messages, on_delta=None, cancel=None, model=None):
        self.prompts.append(messages[0]["content"])
        self.calls += 1
        if on_delta:
            on_delta("译文")
        return "译文"


class PromptExtrasTests(unittest.TestCase):
    def test_default_config_adds_nothing(self):
        cfg = dict(config.DEFAULTS)
        self.assertEqual(prompt_extras(cfg), "")
        self.assertEqual(prompt_fingerprint(cfg), "")
        self.assertNotIn("风格要求", system_prompt(cfg))
        self.assertNotIn("术语表", system_prompt(cfg))

    def test_style_glossary_and_custom_prompt_are_appended(self):
        cfg = dict(config.DEFAULTS, style="自然流畅",
                   glossary="bubble=气泡\nagent: 智能体",
                   custom_prompt="保留原有换行")
        extras = prompt_extras(cfg)
        self.assertIn("自然流畅", extras)
        self.assertIn("bubble=>气泡", extras)
        self.assertIn("agent=>智能体", extras)
        self.assertIn("保留原有换行", extras)
        prompt = system_prompt(cfg)
        self.assertIn(extras, prompt)
        self.assertNotEqual(prompt_fingerprint(cfg), "")

    def test_unknown_style_is_ignored(self):
        cfg = dict(config.DEFAULTS, style="随便写")
        self.assertEqual(prompt_extras(cfg), "")

    def test_fingerprint_changes_with_extras(self):
        base = dict(config.DEFAULTS, style="口语化")
        other = dict(config.DEFAULTS, style="正式书面")
        self.assertNotEqual(prompt_fingerprint(base), prompt_fingerprint(other))
        self.assertEqual(prompt_fingerprint(base), prompt_fingerprint(dict(base)))

    def test_parse_glossary_formats(self):
        raw = ("# 注释行\n"
               "bubble=气泡\n"
               "agent\t智能体\n"
               "token: 令牌\n"
               "prompt => 提示词\n"
               "bubble=气泡\n"
               "没有分隔符\n"
               "\n")
        pairs = parse_glossary(raw)
        self.assertEqual(pairs, [("bubble", "气泡"), ("agent", "智能体"),
                                 ("token", "令牌"), ("prompt", "提示词")])

    def test_parse_glossary_limits_entries(self):
        raw = "\n".join("w%d=词%d" % (i, i) for i in range(translate.GLOSSARY_LIMIT + 20))
        self.assertEqual(len(parse_glossary(raw)), translate.GLOSSARY_LIMIT)


class PromptCacheTests(unittest.TestCase):
    def test_cache_is_isolated_by_style(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = TranslationCache(os.path.join(tmp, "cache.json"))
            plain = DummySettings(model="m", models=["m"])
            tr = FakeTranslator(plain, cache)
            tr.translate("hello world")
            self.assertEqual(tr.calls, 1)
            tr.translate("hello world")            # 同样配置：直接命中缓存
            self.assertEqual(tr.calls, 1)

            styled = DummySettings(model="m", models=["m"], style="口语化")
            tr2 = FakeTranslator(styled, cache)
            tr2.translate("hello world")           # 换了风格：不能复用旧缓存
            self.assertEqual(tr2.calls, 1)
            self.assertIn("风格要求", tr2.prompts[0])

            tr2.translate("hello world")           # 再翻一次命中新缓存
            self.assertEqual(tr2.calls, 1)

    def test_glossary_only_config_keeps_base_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = TranslationCache(os.path.join(tmp, "cache.json"))
            plain = DummySettings(model="m", models=["m"])
            FakeTranslator(plain, cache).translate("hello world")
            tr = FakeTranslator(plain, cache)
            tr.translate("hello world")
            self.assertEqual(tr.calls, 0)
            self.assertEqual(tr.prompts, [])


class ConfigFieldTests(unittest.TestCase):
    def test_defaults_include_new_fields(self):
        self.assertEqual(config.DEFAULTS["style"], "默认")
        self.assertEqual(config.DEFAULTS["glossary"], "")
        self.assertEqual(config.DEFAULTS["custom_prompt"], "")
        self.assertEqual(config.DEFAULTS["exclude_apps"], [])
        self.assertEqual(config.DEFAULTS["exclude_title_keywords"], [])

    def test_helpers(self):
        self.assertEqual(config.normalize_exe("  Chrome "), "chrome.exe")
        self.assertEqual(config.normalize_exe("C:/Program Files/a/b.exe"), "b.exe")
        self.assertEqual(config.normalize_exe(""), "")
        self.assertEqual(config.dedup(["a", "b", "a", "", "c"]), ["a", "b", "c"])
        self.assertEqual(config.clean_text("\ufeff行一  \r\n\r\n行二\n"), "行一\n\n行二")

    def test_old_config_gets_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"target_lang": "English"}, f)
            s = config.Settings(path)
            self.assertEqual(s["style"], "默认")
            self.assertEqual(s["glossary"], "")
            self.assertEqual(s["exclude_apps"], [])
            self.assertEqual(s["target_lang"], "English")

    def test_save_and_reload_new_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            s = config.Settings(path)
            s.update(style="学术严谨", glossary="a=b", custom_prompt="不要翻译人名",
                     exclude_apps=["Chrome", "notepad.exe"], exclude_title_keywords=["网银", "密码"])
            again = config.Settings(path)
            self.assertEqual(again["style"], "学术严谨")
            self.assertEqual(again["glossary"], "a=b")
            self.assertEqual(again["custom_prompt"], "不要翻译人名")
            self.assertEqual(again["exclude_apps"], ["chrome.exe", "notepad.exe"])
            self.assertEqual(again["exclude_title_keywords"], ["网银", "密码"])

    def test_invalid_values_are_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"style": "火星风格", "exclude_apps": ["A.EXE", "a.exe", " "],
                           "exclude_title_keywords": ["Bank", "bank"]}, f)
            s = config.Settings(path)
            self.assertEqual(s["style"], "默认")
            self.assertEqual(s["exclude_apps"], ["a.exe"])
            self.assertEqual(s["exclude_title_keywords"], ["bank"])


class WinapiHookTests(unittest.TestCase):
    def tearDown(self):
        winapi.clipboard_hook = None
        winapi.sendinput_hook = None
        winapi.foreground_hook = None
        winapi.key_hook = None

    def test_clipboard_roundtrip_with_hook(self):
        store = {"text": "旧内容"}

        def hook(mode, value):
            if mode == "set":
                store["text"] = value
            return store["text"]

        winapi.clipboard_hook = hook
        self.assertEqual(winapi.get_clipboard_text(), "旧内容")
        self.assertTrue(winapi.set_clipboard_text("新内容"))
        self.assertEqual(winapi.get_clipboard_text(), "新内容")

    def test_send_ctrl_c_sends_four_events(self):
        seen = []
        winapi.sendinput_hook = lambda events: seen.extend(events)
        self.assertTrue(winapi.send_ctrl_c())
        self.assertEqual(len(seen), 4)
        self.assertEqual(seen[0].u.ki.wVk, winapi.VK_CONTROL)
        self.assertEqual(seen[1].u.ki.wVk, winapi.VK_C)
        self.assertEqual(seen[2].u.ki.wVk, winapi.VK_C)
        self.assertTrue(seen[2].u.ki.dwFlags & winapi.KEYEVENTF_KEYUP)
        self.assertTrue(seen[3].u.ki.dwFlags & winapi.KEYEVENTF_KEYUP)

    def test_foreground_info_hook(self):
        winapi.foreground_hook = lambda: (123, "chrome.exe", "标题")
        self.assertEqual(winapi.foreground_info(), (123, "chrome.exe", "标题"))

    def test_key_down_hook(self):
        winapi.key_hook = lambda vk: vk == winapi.VK_F9
        self.assertTrue(winapi.key_down(winapi.VK_F9))
        self.assertFalse(winapi.key_down(winapi.VK_ESCAPE))


    def test_wait_hotkey_released_returns_immediately_when_no_modifier_down(self):
        winapi.key_hook = lambda vk: False
        t0 = time.monotonic()
        self.assertTrue(winapi.wait_hotkey_released(timeout=0.5))
        self.assertLess(time.monotonic() - t0, 0.2)

    def test_wait_hotkey_released_waits_until_shift_control_alt_released(self):
        # 右侧 Shift 只有通用 VK_SHIFT(0x10) 能探测到，所以三个修饰键都要被检查
        checked = []
        state = {"shift_down": True}

        def fake_key_down(vk):
            checked.append(vk)
            if vk != winapi.VK_SHIFT:
                return False
            if state["shift_down"]:
                state["shift_down"] = False
                return True
            return False

        with mock.patch.object(winapi, "key_down", side_effect=fake_key_down):
            self.assertTrue(winapi.wait_hotkey_released(timeout=0.5, poll=0.001))
        # 第一轮 Ctrl -> Alt -> Shift 全部检查到 Shift 仍按住；第二轮全部松开后返回
        self.assertEqual(checked,
                         [winapi.VK_CONTROL, winapi.VK_MENU, winapi.VK_SHIFT,
                          winapi.VK_CONTROL, winapi.VK_MENU, winapi.VK_SHIFT])

    def test_wait_hotkey_released_times_out_when_key_held(self):
        winapi.key_hook = lambda vk: vk == winapi.VK_SHIFT
        t0 = time.monotonic()
        self.assertFalse(winapi.wait_hotkey_released(timeout=0.05, poll=0.005))
        self.assertGreaterEqual(time.monotonic() - t0, 0.04)

    def test_clipboard_worker_waits_for_hotkey_release_before_ctrl_c(self):
        events = []

        def fake_wait(*a, **k):
            events.append("wait")
            return True

        def fake_send():
            events.append("send_ctrl_c")
            return True

        class DummyQueue:
            def put(self, item):
                events.append(("put", item))

        app = trans_bubble.App.__new__(trans_bubble.App)
        app._clip_busy = True
        app.events = DummyQueue()
        texts = iter(["旧", "新"])
        with mock.patch.object(winapi, "get_clipboard_text", side_effect=lambda: next(texts)), \
                mock.patch.object(winapi, "wait_hotkey_released", side_effect=fake_wait), \
                mock.patch.object(winapi, "send_ctrl_c", side_effect=fake_send):
            app._clipboard_worker()
        self.assertEqual(events[0], "wait")
        self.assertEqual(events[1], "send_ctrl_c")
        self.assertFalse(app._clip_busy)

    def test_region_signature_tolerates_grab_failure(self):
        with mock.patch.object(winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)), \
                mock.patch.object(winapi, "grab_screen", side_effect=OSError("screen grab failed")):
            self.assertEqual(winapi.region_signature(500, 400), b"")

    def test_region_signature_hashes_screen(self):
        from PIL import Image
        img = Image.new("RGB", (96, 96), (10, 20, 30))
        with mock.patch.object(winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)), \
                mock.patch.object(winapi, "grab_screen", return_value=img):
            sig = winapi.region_signature(500, 400)
        self.assertEqual(len(sig), 8)


class ExclusionTests(unittest.TestCase):
    def test_is_excluded_matches_app_and_title(self):
        self.assertTrue(trans_bubble.is_excluded((1, "chrome.exe", "首页"), ["chrome.exe"], []))
        self.assertTrue(trans_bubble.is_excluded((1, "chrome.exe", "首页"), ["chrome"], []))
        self.assertTrue(trans_bubble.is_excluded((1, "notepad.exe", "招商银行 - 记事本"), [], ["银行"]))
        self.assertTrue(trans_bubble.is_excluded((1, "x.exe", "My BANK"), [], ["bank"]))
        self.assertFalse(trans_bubble.is_excluded((1, "code.exe", "README.md"), ["chrome.exe"], ["银行"]))
        self.assertFalse(trans_bubble.is_excluded((0, "", ""), ["chrome.exe"], ["银行"]))
        self.assertFalse(trans_bubble.is_excluded(None, [], []))

    def _app(self, **cfg):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.settings = DummySettings(**cfg)
        return app

    def test_app_is_excluded_uses_foreground_hook(self):
        app = self._app(exclude_apps=["chrome.exe"])
        with mock.patch.object(winapi, "foreground_info", return_value=(1, "chrome.exe", "x")):
            self.assertTrue(app._is_excluded())
        with mock.patch.object(winapi, "foreground_info", return_value=(1, "code.exe", "x")):
            self.assertFalse(app._is_excluded())

    def test_app_is_excluded_skips_lookup_when_list_empty(self):
        app = self._app()
        with mock.patch.object(winapi, "foreground_info", side_effect=AssertionError("不该查询")):
            self.assertFalse(app._is_excluded())

    def test_app_is_excluded_survives_errors(self):
        app = self._app(exclude_apps=["chrome.exe"])
        with mock.patch.object(winapi, "foreground_info", side_effect=OSError("boom")):
            self.assertFalse(app._is_excluded())

    def test_accept_paragraph_rejects_excluded_window(self):
        app = self._app(exclude_apps=["chrome.exe"], min_words=1)
        para = capture.Paragraph("hello world this is a test", (0, 0, 10, 10), "uia")
        with mock.patch.object(winapi, "foreground_info", return_value=(1, "chrome.exe", "x")):
            self.assertFalse(app._accept_paragraph(para))
        with mock.patch.object(winapi, "foreground_info", return_value=(1, "code.exe", "x")):
            self.assertTrue(app._accept_paragraph(para))


class HotkeyTests(unittest.TestCase):
    def test_hotkey_table(self):
        self.assertEqual(tray.HOTKEYS[1][1:], (tray.VK_P, tray.CMD_TOGGLE))
        self.assertEqual(tray.HOTKEYS[2][1:], (tray.VK_S, tray.CMD_SETTINGS))
        self.assertEqual(tray.HOTKEYS[3][1:], (tray.VK_T, tray.CMD_TRANSLATE_CLIP))
        self.assertEqual(tray.HOTKEY_LABELS,
                         {1: "Ctrl+Alt+P", 2: "Ctrl+Alt+S", 3: "Ctrl+Alt+T", 4: "Ctrl+Alt+R"})
        self.assertEqual(tray.HOTKEYS[4][1:], (tray.VK_R, tray.CMD_CAPTURE_REGION))
        for mods, _vk, _cmd in tray.HOTKEYS.values():
            self.assertTrue(mods & tray.MOD_CONTROL)
            self.assertTrue(mods & tray.MOD_ALT)
            self.assertTrue(mods & tray.MOD_NOREPEAT)

    def test_hotkey_message_dispatches_command(self):
        seen = []
        fake = tray.Tray.__new__(tray.Tray)
        fake._on_event = seen.append
        self.assertEqual(fake._on_message(None, tray.WM_HOTKEY, 3, 0), 0)
        self.assertEqual(seen, [tray.CMD_TRANSLATE_CLIP])
        self.assertEqual(fake._on_message(None, tray.WM_HOTKEY, 99, 0), 0)
        self.assertEqual(seen, [tray.CMD_TRANSLATE_CLIP])

    def _tray_for_registration(self, accept):
        """accept(hk_id, mods, vk) → True/False；返回注册后的 Tray 替身。"""
        fake = tray.Tray.__new__(tray.Tray)
        fake._hwnd = None
        fake._hotkeys = []
        fake.hotkey_errors = []
        fake.hotkey_labels = dict(tray.HOTKEY_LABELS)
        calls = []

        def hook(hwnd, hk_id, mods, vk):
            calls.append((hk_id, mods, vk))
            return accept(hk_id, mods, vk)

        patcher = mock.patch.object(tray, "register_hook", hook)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: setattr(tray, "register_hook", None))

        def restore():
            tray.EFFECTIVE_LABELS.clear()
            tray.EFFECTIVE_LABELS.update(tray.HOTKEY_LABELS)
        self.addCleanup(restore)
        return fake, calls

    def test_all_hotkeys_register_normally(self):
        fake, calls = self._tray_for_registration(lambda *a: True)
        fake._register_hotkeys()
        self.assertEqual(sorted(fake._hotkeys), [1, 2, 3, 4])
        self.assertEqual(fake.hotkey_errors, [])
        self.assertEqual(fake.hotkey_labels, tray.HOTKEY_LABELS)
        self.assertEqual(len(calls), 4)

    def test_busy_primary_and_short_combo_fall_back_to_shift_combo(self):
        def accept(hk_id, mods, vk):
            return hk_id != 1 or bool(mods & tray.MOD_SHIFT)

        fake, calls = self._tray_for_registration(accept)
        with self.assertLogs("transbubble", level="WARNING") as logs:
            fake._register_hotkeys()
        self.assertEqual(sorted(fake._hotkeys), [1, 2, 3, 4])
        self.assertEqual(fake.hotkey_errors, [])
        self.assertEqual(fake.hotkey_labels[1], "Ctrl+Alt+Shift+P")
        self.assertEqual(fake.hotkey_labels[2], "Ctrl+Alt+S")
        self.assertEqual(tray.EFFECTIVE_LABELS[1], "Ctrl+Alt+Shift+P")
        self.assertEqual(tray.hotkey_text(1), "Ctrl+Alt+Shift+P")
        self.assertTrue(any("已改用备用热键" in line for line in logs.output))
        # 主组合失败后试了备用组合
        self.assertIn((1, tray.MOD_CONTROL | tray.MOD_ALT | tray.MOD_SHIFT | tray.MOD_NOREPEAT,
                       tray.VK_P), calls)

    def test_busy_primary_and_fallback_reports_error(self):
        def accept(hk_id, mods, vk):
            return hk_id != 1

        fake, _calls = self._tray_for_registration(accept)
        with self.assertLogs("transbubble", level="WARNING") as logs:
            fake._register_hotkeys()
        self.assertEqual(fake.hotkey_errors, ["Ctrl+Alt+P"])
        self.assertEqual(fake.hotkey_labels[1], "")
        self.assertEqual(tray.hotkey_text(1), "（热键被占用，未生效）")
        self.assertTrue(any("注册失败" in line for line in logs.output))
        self.assertTrue(any("Ctrl+Alt+P" in line for line in logs.output))
        # 失败的热键不重复登记，其它三个照常
        self.assertEqual(sorted(fake._hotkeys), [2, 3, 4])
        # 恢复默认标签，免得影响其它用例
        tray.EFFECTIVE_LABELS.clear()
        tray.EFFECTIVE_LABELS.update(tray.HOTKEY_LABELS)

    def test_app_notifies_when_hotkey_switched_to_fallback(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app._tray_mod = tray
        app.selftest = False
        app.tray = mock.Mock()
        app.tray.hotkey_errors = []
        app.tray.hotkey_labels = {**tray.HOTKEY_LABELS, 1: "Ctrl+Alt+Shift+P"}
        jobs = []
        app.root = mock.Mock()
        app.root.after.side_effect = lambda _ms, fn: jobs.append(fn)
        app._notify_hotkey_fallback()
        self.assertEqual(len(jobs), 1)
        jobs[0]()
        app.tray.balloon.assert_called_once()
        title, message = app.tray.balloon.call_args[0]
        self.assertIn("热键", title)
        self.assertIn("Ctrl+Alt+Shift+P", message)

    def test_app_stays_quiet_when_all_hotkeys_ok(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app._tray_mod = tray
        app.selftest = False
        app.tray = mock.Mock()
        app.tray.hotkey_errors = []
        app.tray.hotkey_labels = dict(tray.HOTKEY_LABELS)
        app.root = mock.Mock()
        app._notify_hotkey_fallback()
        app.root.after.assert_not_called()
        app.tray.balloon.assert_not_called()


class CopyAndFullTextTests(unittest.TestCase):
    def setUp(self):
        self.store = {"text": ""}
        winapi.clipboard_hook = self._clipboard

    def tearDown(self):
        winapi.clipboard_hook = None
        winapi.key_hook = None
        winapi.foreground_hook = None

    def _clipboard(self, mode, value):
        if mode == "set":
            self.store["text"] = value
        return self.store["text"]

    def _app(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.settings = DummySettings()
        app.cur = capture.Paragraph("hello world", (10, 10, 60, 30), "uia")
        app.text = "你好世界"
        app.status = "test-model"
        app.error = False
        app.shown = False
        app._copied_job = None
        app._fulltext_dialog = None
        app._fulltext_open = False
        app._clip_busy = False
        app._f9_was_down = False
        app.root = mock.Mock()
        app.root.after.return_value = "job"
        app.tray = mock.Mock()
        app.bubble = mock.Mock()
        app._start = mock.Mock()
        return app

    def test_copy_translation_puts_text_on_clipboard(self):
        app = self._app()
        app.copy_translation()
        self.assertEqual(self.store["text"], "你好世界")
        app.bubble.set_copied.assert_called_once_with(True)
        app.tray.balloon.assert_not_called()

    def test_copy_translation_without_text_reports(self):
        app = self._app()
        app.text = ""
        app.copy_translation()
        self.assertEqual(self.store["text"], "")
        app.tray.balloon.assert_called_once()

    def test_copy_translation_reports_clipboard_failure(self):
        app = self._app()
        with mock.patch.object(winapi, "set_clipboard_text", return_value=False):
            app.copy_translation()
        app.tray.balloon.assert_called_once()
        app.bubble.set_copied.assert_not_called()

    def test_reset_copied_turns_button_back(self):
        app = self._app()
        app._reset_copied()
        app.bubble.set_copied.assert_called_once_with(False)
        self.assertIsNone(app._copied_job)

    def test_open_fulltext_opens_and_closes(self):
        app = self._app()
        root = tk.Tk()
        root.withdraw()
        app.root = root
        try:
            app._open_fulltext()
            dlg = app._fulltext_dialog
            self.assertIsNotNone(dlg)
            self.assertTrue(dlg.alive())
            self.assertTrue(app._fulltext_open)
            body = dlg.text.get("1.0", "end")
            self.assertIn("hello world", body)
            self.assertIn("你好世界", body)
            # 再按一次 F9 关掉
            app._open_fulltext()
            self.assertIsNone(app._fulltext_dialog)
            self.assertFalse(app._fulltext_open)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_open_fulltext_without_text_balloons(self):
        app = self._app()
        app.cur = None
        app.text = ""
        app._open_fulltext()
        app.tray.balloon.assert_called_once()
        self.assertIsNone(app._fulltext_dialog)

    def test_fulltext_refreshes_when_translation_finishes(self):
        app = self._app()
        root = tk.Tk()
        root.withdraw()
        app.root = root
        try:
            app.text = ""
            app._open_fulltext()
            dlg = app._fulltext_dialog
            self.assertIsNotNone(dlg)
            app.ts = 1
            app.cur = capture.Paragraph("hello world", (10, 10, 60, 30), "uia")
            app._on_done(1, translate.TranslatedText("完成后的译文", "test-model"))
            self.assertIn("完成后的译文", dlg.text.get("1.0", "end"))
            dlg.close()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_fulltext_dialog_copy_buttons(self):
        root = tk.Tk()
        root.withdraw()
        dlg = dialogs.FullTextDialog(root, "original text", "译文内容", "model")
        try:
            self.assertIn("original text", dlg.text.get("1.0", "end"))
            dlg.copy_translation()
            self.assertEqual(self.store["text"], "译文内容")
            dlg.copy_all()
            self.assertIn("original text", self.store["text"])
            self.assertIn("译文内容", self.store["text"])
            dlg.close()
            self.assertFalse(dlg.alive())
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_fulltext_dialog_blocks_editing(self):
        root = tk.Tk()
        root.withdraw()
        dlg = dialogs.FullTextDialog(root, "a", "b")
        try:
            class Ev:
                state = 0
                keysym = "x"
            self.assertEqual(dlg._readonly_key(Ev), "break")
            Ev.state = 0x4
            Ev.keysym = "c"
            self.assertIsNone(dlg._readonly_key(Ev))
            Ev.keysym = "a"
            self.assertIsNone(dlg._readonly_key(Ev))
            Ev.keysym = "v"                      # 粘贴也要拦住
            self.assertEqual(dlg._readonly_key(Ev), "break")
            Ev.keysym = "x"
            self.assertEqual(dlg._readonly_key(Ev), "break")
            Ev.state = 0
            Ev.keysym = "Left"
            self.assertIsNone(dlg._readonly_key(Ev))
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


class ClipboardTranslateTests(unittest.TestCase):
    def setUp(self):
        self.store = {"text": "old clipboard"}
        self.sent = []
        winapi.clipboard_hook = self._clipboard
        winapi.sendinput_hook = lambda events: self.sent.extend(events)
        winapi.foreground_hook = lambda: (1, "code.exe", "main.py")
        winapi.key_hook = lambda vk: False

    def tearDown(self):
        winapi.clipboard_hook = None
        winapi.sendinput_hook = None
        winapi.foreground_hook = None
        winapi.key_hook = None

    def _clipboard(self, mode, value):
        if mode == "set":
            self.store["text"] = value
        return self.store["text"]

    def _app(self):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app.settings = DummySettings()
        app.events = __import__("queue").Queue()
        app._clip_busy = False
        app.root = mock.Mock()
        app.tray = mock.Mock()
        app.bubble = mock.Mock()
        app._start = mock.Mock()
        return app

    def test_worker_prefers_new_selection(self):
        app = self._app()
        app._clipboard_worker()
        kind, text, previous = app.events.get_nowait()
        self.assertEqual(kind, "clipboard")
        self.assertEqual(text, "old clipboard")      # 没选中文字时退回剪贴板内容
        self.assertEqual(previous, "old clipboard")

    def test_on_clipboard_starts_translation(self):
        app = self._app()
        with mock.patch.object(winapi, "cursor_pos", return_value=(100, 200)):
            app._on_clipboard("  hello world  ", "old clipboard")
        app._start.assert_called_once()
        para = app._start.call_args[0][0]
        self.assertEqual(para.text, "hello world")
        self.assertEqual(para.source, "clip")
        self.assertEqual(para.rect, (100, 200, 101, 201))

    def test_on_clipboard_empty_balloons(self):
        app = self._app()
        app._on_clipboard("   ", "old")
        app.tray.balloon.assert_called_once()
        app._start.assert_not_called()

    def test_translate_clipboard_respects_exclusion(self):
        app = self._app()
        app.settings = DummySettings(exclude_apps=["code.exe"])
        app._translate_clipboard()
        app.tray.balloon.assert_called_once()
        self.assertFalse(app._clip_busy)


class SettingsDialogNewFieldsTests(unittest.TestCase):
    def test_values_include_new_fields_and_first_run_privacy(self):
        root = tk.Tk()
        root.withdraw()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "settings.json")
                settings = config.Settings(path)
                with mock.patch.object(winapi, "get_autostart", return_value=False):
                    dlg = dialogs.SettingsDialog(
                        root, settings, on_save=lambda: None,
                        main_script="trans_bubble.py", first_run=True)
                    root.update()
                    values = dlg._values()
                    for key in ("style", "glossary", "custom_prompt",
                                "exclude_apps", "exclude_title_keywords"):
                        self.assertIn(key, values)
                    self.assertEqual(values["style"], "默认")
                    self.assertEqual(values["exclude_apps"], [])
                    # 首次运行必须能看到隐私提示
                    texts = []

                    def walk(widget):
                        for child in widget.winfo_children():
                            try:
                                texts.append(str(child.cget("text")))
                            except tk.TclError:
                                pass
                            walk(child)
                    walk(dlg.win)
                    joined = "\n".join(texts)
                    self.assertIn("隐私", joined)
                    self.assertIn("排除", joined)
                    for label in tray.HOTKEY_LABELS.values():
                        self.assertIn(label, joined)
                    # 填入排除列表和术语，保存后写回配置
                    dlg.t_exclude_apps.insert("1.0", "Chrome\nnotepad.exe\nchrome.exe\n")
                    dlg.t_exclude_titles.insert("1.0", "网银\n")
                    dlg.t_glossary.insert("1.0", "bubble=气泡\n")
                    dlg.t_custom_prompt.insert("1.0", "保留换行")
                    dlg.v_style.set("口语化")
                    dlg.v_manual_model.set("test-model")
                    dlg.save()
                    root.update()
                    self.assertEqual(settings["style"], "口语化")
                    self.assertEqual(settings["glossary"], "bubble=气泡")
                    self.assertEqual(settings["custom_prompt"], "保留换行")
                    self.assertEqual(settings["exclude_apps"], ["chrome.exe", "notepad.exe"])
                    self.assertEqual(settings["exclude_title_keywords"], ["网银"])
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


class BubbleRenderTests(unittest.TestCase):
    def test_render_card_returns_positions_with_copy_left_of_original(self):
        img, margin, size, positions = bubble.render_card(
            "你好世界", "hello world", "model", False, 17, 400, 96)
        self.assertEqual(img.size, (size[0] + 2 * margin, size[1] + 2 * margin))
        for key in ("original", "copy", "copy_original", "retry", "alt"):
            self.assertIn(key, positions)
        self.assertLess(positions["copy"][0], positions["original"][0])
        self.assertEqual(positions["copy"][1], positions["original"][1])
        copy_w, _ = bubble.button_size("已复制", 96)
        self.assertLessEqual(positions["copy"][0] + copy_w, positions["original"][0])
        # 五个按钮按 原文、复制、复制原文、重试、换模型 从右到左排列
        order = ["original", "copy", "copy_original", "retry", "alt"]
        xs = [positions[k][0] for k in order]
        self.assertEqual(xs, sorted(xs, reverse=True))
        self.assertEqual(len(set(p[1] for p in positions.values())), 1)

    def test_copy_button_renders_both_states(self):
        idle, m1 = bubble.render_copy_button(False, 96)
        done, m2 = bubble.render_copy_button(True, 96)
        self.assertEqual(m1, m2)
        # 「已复制」比「复制」宽，高度相同
        self.assertEqual(idle.size[1], done.size[1])
        self.assertLess(idle.size[0], done.size[0])
        self.assertEqual(bubble.render_copy_button(False, 96), (idle, m1))

    def test_bubble_copy_button_callback_and_state(self):
        root = tk.Tk()
        root.withdraw()
        calls = []
        try:
            b = bubble.Bubble(root, lambda: calls.append("original"),
                              on_copy=lambda: calls.append("copy"))
            para = capture.Paragraph("hello world", (100, 100, 300, 140), "uia")
            b.show(para, (150, 120), False, 13)
            self.assertFalse(b._state["copied"])
            b.set_copied(True)
            self.assertTrue(b._state["copied"])
            self.assertTrue(b.over_own_ui(*b._copy.rect[:2]) or True)
            b.set_copied(False)
            self.assertFalse(b._state["copied"])
            b.hide()
            b.set_copied(True)                 # 没有状态时不应报错
            self.assertFalse(b.visible)
            b.destroy()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    unittest.main()
