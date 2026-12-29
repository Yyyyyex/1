"""快捷键处理回归。按键、剪贴板、鼠标均由替身提供，不操作桌面。"""
import queue
import unittest
from unittest.mock import Mock, patch

import config
import trans_bubble
import winapi


class _Settings(dict):
    @property
    def data(self):
        return self


class HotkeyBehaviorTests(unittest.TestCase):
    def setUp(self):
        app = self.app = trans_bubble.App.__new__(trans_bubble.App)
        app.settings = _Settings(config.DEFAULTS, trigger_mode="hold", hold_key="ctrl")
        app.events = queue.Queue()
        app._clip_busy = False
        app._closing = False
        app._manual_origin = None
        app.enabled = True
        app._f9_was_down = False
        app._fulltext_open = False
        app._region_selector = None
        app.cur = app.word = app.word_rect = None
        app.text = ""
        app.seq = 0
        app.shown = False
        app.bubble = Mock(word_visible=False)
        app.bubble.over_own_ui.return_value = False
        app.root = Mock()
        app.tray = Mock()
        app.capture = Mock()
        app._start = Mock()
        self.enterContext(patch.object(winapi, "cursor_pos", return_value=(80, 60)))
        self.enterContext(patch.object(winapi, "foreground_info", return_value=(1, "demo.exe", "test")))
        self.enterContext(patch.object(winapi, "region_signature", return_value=b"static"))
        self.enterContext(patch.object(winapi, "key_hook", lambda vk: False))

    def _watch(self, *frames):
        self.app._stop = Mock()
        self.app._stop.is_set.side_effect = [False] * len(frames) + [True]
        def down(vk):
            return vk in frames[self.app._stop.is_set.call_count - 1]
        with patch.object(winapi, "key_hook", down), \
                patch.object(trans_bubble.LOG, "exception", side_effect=AssertionError):
            self.app._watch()

    def test_ctrl_alt_shortcut_does_not_also_capture_a_paragraph(self):
        for key in ("ctrl", "alt"):
            with self.subTest(key=key):
                self.app.settings["hold_key"] = key
                self._watch({winapi.VK_MENU, winapi.VK_CONTROL, ord("T")},
                            {winapi.HOLD_KEYS[key]}, set())
                self.app.capture.request.assert_not_called()

    def test_short_fallbacks_do_not_trigger_hold_translation(self):
        for function_key in (winapi.VK_F7, winapi.VK_F8):
            self._watch({winapi.VK_CONTROL, function_key}, {winapi.VK_CONTROL}, set())
            self.app.capture.request.assert_not_called()

    def test_modified_f9_does_not_toggle_full_text(self):
        self.app.cur = Mock(text="example", rect=(40, 30, 90, 70), source="uia")
        self.app.shown = True
        self._watch({winapi.VK_F9, winapi.VK_SHIFT}, {winapi.VK_F9}, set())
        self.assertTrue(self.app.events.empty())

    def test_unmodified_f9_toggles_only_once_while_held(self):
        self.app.cur = Mock(text="example", rect=(40, 30, 90, 70), source="uia")
        self.app.shown = True
        self._watch({winapi.VK_F9}, {winapi.VK_F9}, set())
        self.assertEqual(self.app.events.get_nowait(), ("fulltext",))
        self.assertTrue(self.app.events.empty())

    def test_copy_not_injected_while_modifiers_remain_down(self):
        self.app._clip_busy = True
        with patch.object(winapi, "get_clipboard_text", side_effect=["old", "selected"]), \
                patch.object(winapi, "wait_hotkey_released", return_value=False), \
                patch.object(winapi, "send_ctrl_c", return_value=True) as send:
            self.app._clipboard_worker()
        send.assert_not_called()
        self.assertFalse(self.app._clip_busy)

    def test_foreground_change_cancels_copy_before_reading(self):
        self.app._clip_busy = True
        with patch.object(winapi, "get_clipboard_text", return_value="old") as read, \
                patch.object(winapi, "wait_hotkey_released", return_value=True), \
                patch.object(winapi, "send_ctrl_c", return_value=False) as send:
            self.app._clipboard_worker(2)  # 触发后窗口从 2 变为 1
        read.assert_not_called()
        send.assert_not_called()
        self.assertFalse(self.app._clip_busy)
        self.assertEqual(self.app.events.get_nowait()[0], "clipboard_notice")

    def test_restore_does_not_overwrite_new_user_copy(self):
        with patch.object(winapi, "get_clipboard_text", return_value="user copy"), \
                patch.object(winapi, "set_clipboard_text") as write:
            self.app._on_clipboard("selected", "before")
            for callback in self.app.root.after.call_args_list:
                callback.args[1](*callback.args[2:])
        self.app._start.assert_called_once()
        write.assert_not_called()

    def test_settings_shortcut_restores_minimized_window(self):
        self.app._dialog = Mock()
        win = self.app._dialog.win
        win.state.return_value = "iconic"
        win.winfo_viewable.return_value = False
        self.app.open_settings()
        win.deiconify.assert_called_once()
        win.lift.assert_called_once()


class ApplicationHotkeyTests(unittest.TestCase):
    def test_default_app_registers_and_routes_all_four_shortcuts(self):
        import tempfile
        from pathlib import Path
        import tray

        folder = self.enterContext(tempfile.TemporaryDirectory())
        settings = config.Settings(str(Path(folder) / "settings.json"))
        self.enterContext(patch("capture.CaptureService"))
        self.enterContext(patch("bubble.Bubble"))
        self.enterContext(patch("bubble.configure"))
        self.enterContext(patch.object(winapi, "get_autostart", return_value=False))
        self.enterContext(patch.dict(tray.EFFECTIVE_LABELS))
        self.enterContext(patch.object(tray, "register_hook", lambda *_: True))
        self.enterContext(patch.object(tray.user32, "RegisterHotKey", return_value=True))
        app = trans_bubble.App(Mock(), settings)
        self.assertTrue(app.tray.hotkeys_enabled)
        app.tray._register_hotkeys()
        app.open_settings = Mock()
        app._translate_clipboard = Mock()
        app._start_region = Mock()
        app._update_tip = Mock()
        for hotkey_id in (1, 2, 3, 4):
            app.tray._on_message(None, tray.WM_HOTKEY, hotkey_id, 0)
            app._handle(app.events.get_nowait())
        self.assertFalse(app.enabled)
        app.open_settings.assert_called_once()
        app._translate_clipboard.assert_called_once()
        app._start_region.assert_called_once()
        self.assertTrue(app.events.empty())
