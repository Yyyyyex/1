# -*- coding: utf-8 -*-
"""气泡窗口显示/叠放修复测试。

背景：LayeredWindow 只在创建时置顶一次，hide/show 或截图结束恢复高亮会把同一组
气泡窗口的 z-order 打乱（卡片与按钮/高亮被分开，甚至卡片完全被其它窗口盖住）。
修复后：
- LayeredWindow.update 每次检查 IsWindowVisible 并在 UpdateLayeredWindow 后重新置顶；
- Bubble.end_capture 把恢复显示的高亮插回卡片下方；
- Bubble.repair_if_hidden 由 App._pump 定期调用，恢复被外部隐藏的窗口。
"""
import ctypes
import queue
import time
import types
import unittest
from unittest import mock

from PIL import Image

import bubble
import trans_bubble
import winapi


USER32_FUNCS = ("ShowWindow", "UpdateLayeredWindow", "SetWindowPos", "IsWindow", "IsWindowVisible")


class _User32Patches:
    """统一 patch user32 的窗口相关函数，避免碰真实窗口。"""

    def __init__(self, **overrides):
        self.mocks = {
            "ShowWindow": mock.Mock(return_value=1),
            "UpdateLayeredWindow": mock.Mock(return_value=1),
            "SetWindowPos": mock.Mock(return_value=1),
            "IsWindow": mock.Mock(return_value=1),
            "IsWindowVisible": mock.Mock(return_value=1),
        }
        self.mocks.update(overrides)
        self._stack = None

    def __enter__(self):
        import contextlib
        self._stack = contextlib.ExitStack()
        for name in USER32_FUNCS:
            self._stack.enter_context(mock.patch.object(winapi.user32, name, self.mocks[name]))
        return self.mocks

    def __exit__(self, *exc):
        self._stack.close()
        return False


def _make_layered(visible=False, hwnd=1234):
    """构造一个不创建真实 Tk/GDI 资源的 LayeredWindow。"""
    lw = object.__new__(winapi.LayeredWindow)
    lw.hwnd = hwnd
    lw.visible = visible
    lw.rect = (0, 0, 0, 0)
    lw._dib = None
    lw._dib_size = (0, 0)
    lw._bits = None
    lw._old = None
    lw._hdc_screen = 11
    lw._hdc_mem = 22
    buf = ctypes.create_string_buffer(256)
    lw._buf = buf
    lw._ensure_dib = lambda w, h: setattr(lw, "_bits", ctypes.addressof(buf))
    return lw


def _topmost_args(m):
    args, kwargs = m.call_args
    return args, kwargs


class LayeredWindowUpdateTests(unittest.TestCase):
    def test_update_hidden_shows_then_raises_topmost(self):
        lw = _make_layered(visible=False)
        order = []
        with _User32Patches(
            ShowWindow=mock.Mock(side_effect=lambda *a: order.append("show") or 1),
            UpdateLayeredWindow=mock.Mock(side_effect=lambda *a: order.append("ulw") or 1),
            SetWindowPos=mock.Mock(side_effect=lambda *a: order.append("pos") or 1),
            IsWindowVisible=mock.Mock(return_value=0),
        ) as m:
            lw.update(Image.new("RGBA", (2, 2), (255, 0, 0, 255)), 10, 20)
        self.assertEqual(order, ["show", "ulw", "pos"])
        self.assertTrue(lw.visible)
        self.assertEqual(lw.rect, (10, 20, 12, 22))
        m["ShowWindow"].assert_called_once_with(1234, winapi.SW_SHOWNOACTIVATE)
        args, _ = _topmost_args(m["SetWindowPos"])
        self.assertEqual(args[0], 1234)
        self.assertIs(args[1], winapi.HWND_TOPMOST)
        self.assertEqual(args[6], winapi.SWP_NOMOVE | winapi.SWP_NOSIZE | winapi.SWP_NOACTIVATE)

    def test_update_flag_true_but_win32_hidden_still_shows(self):
        lw = _make_layered(visible=True)
        with _User32Patches(IsWindowVisible=mock.Mock(return_value=0)) as m:
            lw.update(Image.new("RGBA", (2, 2), (0, 255, 0, 255)), 0, 0)
        m["ShowWindow"].assert_called_once_with(1234, winapi.SW_SHOWNOACTIVATE)
        self.assertTrue(lw.visible)
        m["SetWindowPos"].assert_called_once()

    def test_update_visible_skips_show_but_still_raises(self):
        lw = _make_layered(visible=True)
        with _User32Patches(IsWindowVisible=mock.Mock(return_value=1)) as m:
            lw.update(Image.new("RGBA", (2, 2), (0, 0, 255, 255)), 0, 0)
        m["ShowWindow"].assert_not_called()
        m["UpdateLayeredWindow"].assert_called_once()
        m["SetWindowPos"].assert_called_once()
        self.assertTrue(lw.visible)

    def test_update_ulw_failure_raises_and_does_not_raise_topmost(self):
        lw = _make_layered(visible=True)
        with _User32Patches(
            IsWindowVisible=mock.Mock(return_value=1),
            UpdateLayeredWindow=mock.Mock(return_value=0),
        ) as m:
            with self.assertRaises(OSError):
                lw.update(Image.new("RGBA", (2, 2), (0, 0, 0, 255)), 0, 0)
        m["SetWindowPos"].assert_not_called()

    def test_hide_uses_showwindow_and_clears_flag(self):
        lw = _make_layered(visible=True)
        with _User32Patches() as m:
            lw.hide()
        self.assertFalse(lw.visible)
        m["ShowWindow"].assert_called_once_with(1234, winapi.SW_HIDE)

    def test_raise_topmost_invalid_hwnd_does_not_call_setwindowpos(self):
        lw = _make_layered(visible=True)
        with _User32Patches(IsWindow=mock.Mock(return_value=0)) as m:
            self.assertFalse(lw.raise_topmost())
        m["SetWindowPos"].assert_not_called()

    def test_raise_topmost_valid_hwnd(self):
        lw = _make_layered(visible=True)
        with _User32Patches() as m:
            self.assertTrue(lw.raise_topmost())
        args, _ = _topmost_args(m["SetWindowPos"])
        self.assertEqual(args[0], 1234)
        self.assertIs(args[1], winapi.HWND_TOPMOST)
        self.assertEqual(args[6], winapi.SWP_NOMOVE | winapi.SWP_NOSIZE | winapi.SWP_NOACTIVATE)

    def test_place_below_orders_window_under_other(self):
        lw = _make_layered(visible=True, hwnd=1234)
        with _User32Patches() as m:
            self.assertTrue(lw.place_below(5678))
        args, _ = _topmost_args(m["SetWindowPos"])
        self.assertEqual(args[0], 1234)
        self.assertEqual(args[1], 5678)
        self.assertEqual(args[6], winapi.SWP_NOMOVE | winapi.SWP_NOSIZE | winapi.SWP_NOACTIVATE)

    def test_place_below_invalid_window_returns_false(self):
        lw = _make_layered(visible=True, hwnd=1234)
        with _User32Patches(IsWindow=mock.Mock(side_effect=lambda h: h == 1234)) as m:
            self.assertFalse(lw.place_below(5678))
        m["SetWindowPos"].assert_not_called()


class _FakeWindow:
    def __init__(self, name, hwnd, visible=False):
        self.name = name
        self.hwnd = hwnd
        self.visible = visible
        self.rect = (0, 0, 10, 10)
        self.calls = []

    def update(self, *args):
        self.visible = True
        self.calls.append(("update",) + args)

    def hide(self):
        self.visible = False
        self.calls.append(("hide",))

    def place_below(self, other_hwnd):
        self.calls.append(("place_below", other_hwnd))
        return True

    def raise_topmost(self):
        self.calls.append(("raise_topmost",))
        return True


class _Recorder:
    def __init__(self):
        self.calls = []

    def window(self, name, hwnd, visible=False):
        w = _FakeWindow(name, hwnd, visible)
        orig_update = w.update

        def update(*args):
            self.calls.append(("update", name))
            return orig_update(*args)

        w.update = update
        return w

    def placed(self, win):
        w = win

        def place_below(other):
            self.calls.append(("place_below", w.name, other))
            return True

        w.place_below = place_below
        return w


def _make_bubble(state=True):
    b = object.__new__(bubble.Bubble)
    rec = _Recorder()
    b._card = rec.window("card", 101)
    b._hl = rec.window("hl", 102)
    b._btn = rec.window("btn", 103)
    b._copy = rec.window("copy", 104)
    b._copy_src = rec.window("copy_src", 105)
    b._retry = rec.window("retry", 106)
    b._alt = rec.window("alt", 107)
    b._dot = rec.window("dot", 108)
    b._word = rec.window("word", 109)
    rec.placed(b._hl)
    b._state = {
        "rect": (100, 100, 300, 140), "cursor": (200, 120), "original": "hello",
        "text": "你好", "status": "翻译中…", "error": False, "copied": False,
        "show_original": False, "font_pt": 12, "mon": (0, 0, 1920, 1080),
        "dpi": 96, "side": "below",
    } if state else None
    b.visible = state
    for w in (b._card, b._hl, b._btn, b._copy, b._copy_src, b._retry, b._alt):
        w.visible = bool(state)
    b._wstate = None
    b.word_visible = False
    b._dot_visible = False
    b._dot_at = None
    b._hl_last = None
    b._dot_last = None
    b._capturing = False
    b._capture_hidden = (False, False)
    b._destroyed = False
    b._rec = rec
    return b


class BubbleLayerOrderTests(unittest.TestCase):
    def _render_mocks(self):
        img = Image.new("RGBA", (4, 4))
        positions = {"original": (1, 1), "copy": (2, 1), "copy_original": (3, 1),
                     "retry": (4, 1), "alt": (5, 1)}
        return (
            mock.patch.object(bubble, "render_card",
                              return_value=(img, 2, (20, 10), positions)),
            mock.patch.object(bubble, "render_highlight", return_value=(img, 1)),
            mock.patch.object(bubble, "render_button", return_value=(img, 0)),
            mock.patch.object(bubble, "render_copy_button", return_value=(img, 0)),
        )

    def test_render_updates_highlight_card_then_buttons(self):
        b = _make_bubble()
        p1, p2, p3, p4 = self._render_mocks()
        with p1, p2, p3, p4:
            b._render()
        names = [c[1] for c in b._rec.calls if c[0] == "update"]
        self.assertEqual(names, ["hl", "card", "btn", "copy", "copy_src", "retry", "alt"])
        self.assertTrue(all(w.visible for w in (b._card, b._btn, b._copy, b._copy_src,
                                               b._retry, b._alt)))

    def test_render_error_does_not_escape(self):
        b = _make_bubble()
        with mock.patch.object(bubble, "render_card", side_effect=RuntimeError("boom")), \
                mock.patch.object(bubble.log, "exception") as log_exc:
            b._render()   # 记录日志但不抛出，不能打断主循环
        log_exc.assert_called_once()
        self.assertEqual([c for c in b._rec.calls if c[0] == "update"], [])

    def test_end_capture_puts_highlight_back_below_card(self):
        b = _make_bubble()
        b._capturing = True
        b._capture_hidden = (True, False)
        b._hl_last = (Image.new("RGBA", (2, 2)), 5, 6)
        b._hl.visible = True
        b.end_capture()
        self.assertEqual(b._rec.calls, [("update", "hl"), ("place_below", "hl", 101)])
        self.assertFalse(b._capturing)
        self.assertEqual(b._capture_hidden, (False, False))

    def test_end_capture_skips_after_destroy(self):
        b = _make_bubble()
        b._destroyed = True
        b._capturing = True
        b._capture_hidden = (True, False)
        b._hl_last = (Image.new("RGBA", (2, 2)), 5, 6)
        b.end_capture()
        self.assertEqual(b._rec.calls, [])
        self.assertFalse(b._capturing)

    def test_end_capture_suppresses_oserror_for_dead_window(self):
        b = _make_bubble()
        b._capturing = True
        b._capture_hidden = (True, False)
        b._hl_last = (Image.new("RGBA", (2, 2)), 5, 6)
        b._hl.update = mock.Mock(side_effect=OSError("无效的窗口句柄"))
        with mock.patch.object(winapi, "is_window", return_value=False), \
                mock.patch.object(bubble.log, "exception") as log_exc:
            b.end_capture()
        log_exc.assert_not_called()


class BubbleRepairTests(unittest.TestCase):
    @staticmethod
    def _hidden_check(b, hidden_names):
        def side_effect(hwnd):
            for name in hidden_names:
                if getattr(b, "_" + name).hwnd == hwnd:
                    return 0
            return 1
        return side_effect

    def test_repair_noop_when_all_windows_visible(self):
        b = _make_bubble()
        b._render = mock.Mock()
        with mock.patch.object(winapi, "is_window_visible", return_value=1):
            self.assertFalse(b.repair_if_hidden())
        b._render.assert_not_called()

    def test_repair_rerenders_when_card_hidden_by_os(self):
        b = _make_bubble()
        b._card.visible = True
        b._render = mock.Mock()
        with mock.patch.object(winapi, "is_window_visible",
                               side_effect=self._hidden_check(b, ("card",))):
            self.assertTrue(b.repair_if_hidden())
        b._render.assert_called_once()

    def test_repair_rerenders_when_button_flag_false(self):
        b = _make_bubble()
        b._btn.visible = False
        b._render = mock.Mock()
        with mock.patch.object(winapi, "is_window_visible", return_value=1):
            self.assertTrue(b.repair_if_hidden())
        b._render.assert_called_once()

    def test_repair_rerenders_when_highlight_visible_but_hidden(self):
        b = _make_bubble()
        b._hl.visible = True
        b._render = mock.Mock()
        with mock.patch.object(winapi, "is_window_visible",
                               side_effect=self._hidden_check(b, ("hl",))):
            self.assertTrue(b.repair_if_hidden())
        b._render.assert_called_once()

    def test_repair_ignores_hidden_highlight(self):
        b = _make_bubble()
        b._hl.visible = False   # 截图期间或没有高亮时可见标记为 False，属于正常状态
        b._render = mock.Mock()
        with mock.patch.object(winapi, "is_window_visible",
                               side_effect=self._hidden_check(b, ("hl",))):
            self.assertFalse(b.repair_if_hidden())
        b._render.assert_not_called()

    def test_repair_noop_when_bubble_not_visible(self):
        for visible, state in ((False, True), (True, False)):
            b = _make_bubble(state=state)
            b.visible = visible
            b._render = mock.Mock()
            self.assertFalse(b.repair_if_hidden())
            b._render.assert_not_called()

    def test_destroy_marks_destroyed(self):
        b = _make_bubble()
        for w in (b._card, b._hl, b._btn, b._copy, b._copy_src, b._retry, b._alt,
                  b._dot, b._word):
            w.destroy = mock.Mock()
        b.destroy()
        self.assertTrue(b._destroyed)


class AppPumpRepairTests(unittest.TestCase):
    def _fake_app(self, bubble_visible=True, last_check=None):
        calls = []
        fake_bubble = types.SimpleNamespace(
            visible=bubble_visible, animate=mock.Mock(),
            repair_if_hidden=mock.Mock(side_effect=lambda: calls.append("repair")))
        after_calls = []

        class FakeRoot:
            def after(self, ms, fn):
                after_calls.append((ms, fn))

        app = types.SimpleNamespace(
            events=queue.Queue(),
            bubble=fake_bubble,
            _last_bubble_check=(time.monotonic() if last_check is None else last_check),
            root=FakeRoot(),
            _handle=lambda event: None,
            _pump=None,
        )
        app._pump = lambda: None
        return app, calls, after_calls

    def test_pump_calls_repair_after_interval(self):
        app, calls, after_calls = self._fake_app(bubble_visible=True, last_check=0.0)
        trans_bubble.App._pump(app)
        self.assertEqual(calls, ["repair"])
        app.bubble.animate.assert_called_once()
        self.assertEqual(len(after_calls), 1)
        self.assertEqual(after_calls[0][0], 15)

    def test_pump_skips_repair_before_interval_or_when_hidden(self):
        app, calls, _ = self._fake_app(bubble_visible=True, last_check=time.monotonic())
        trans_bubble.App._pump(app)
        self.assertEqual(calls, [])

        app, calls, _ = self._fake_app(bubble_visible=False, last_check=0.0)
        trans_bubble.App._pump(app)
        self.assertEqual(calls, [])

    def test_pump_survives_repair_exception(self):
        app, _, after_calls = self._fake_app(bubble_visible=True, last_check=0.0)
        app.bubble.repair_if_hidden = mock.Mock(side_effect=RuntimeError("boom"))
        with mock.patch.object(trans_bubble.LOG, "exception") as log_exc:
            trans_bubble.App._pump(app)
        log_exc.assert_called_once()
        self.assertEqual(len(after_calls), 1)

    def test_pump_skips_repair_when_no_bubble_check_needed(self):
        # 事件处理完仍照常重新调度
        app, _, after_calls = self._fake_app(bubble_visible=False, last_check=0.0)
        trans_bubble.App._pump(app)
        self.assertEqual(len(after_calls), 1)


if __name__ == "__main__":
    unittest.main()
