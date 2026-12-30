# -*- coding: utf-8 -*-
"""Windows 集成测试：用真实的 Win32 / Tk / DPAPI / 文件系统，不 mock 被测对象。

需要桌面会话（Windows + 交互式登录）。其它平台整文件跳过。

为了不打扰桌面：
- Tk 根窗口 withdraw，分层窗口用 ≤16×16 的图贴在屏幕角落；
- 不移动鼠标、不抢前台、不注入按键；
- 剪贴板测试先保存原内容，tearDown 里还原；
- 所有临时文件都在 tempfile.mkdtemp() 里，绝不碰 dist/ 目录。
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

if sys.platform != "win32":       # 其它平台没有 ctypes.WinDLL / Tk 桌面，直接跳过
    raise unittest.SkipTest("仅 Windows")

import tkinter as tk              # noqa: E402

import bubble                     # noqa: E402
import config                     # noqa: E402
import history as history_mod     # noqa: E402
import trans_bubble               # noqa: E402
import translate                  # noqa: E402
import winapi                     # noqa: E402
from capture import Paragraph     # noqa: E402
from PIL import Image             # noqa: E402

user32 = winapi.user32
GW_HWNDPREV = 2
WS_EX_TOPMOST = 0x00000008       # winapi 里没有这个常量（置顶是 SetWindowPos 的结果）


def _z_order(hwnds):
    """自顶向下枚举顶层窗口，返回 {hwnd: 序号}（序号越小越靠上）。"""
    wanted = set(hwnds)
    out = {}
    hwnd = user32.GetTopWindow(None)
    n = 0
    while hwnd and n < 2000:
        if hwnd in wanted:
            out[hwnd] = n
        hwnd = user32.GetWindow(hwnd, GW_HWNDPREV)
        n += 1
    return out


def _exstyle(hwnd):
    return user32.GetWindowLongW(hwnd, winapi.GWL_EXSTYLE)


class _TempDirMixin(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def path(self, name):
        return os.path.join(self.tmp, name)


class _TkMixin(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:            # 没有桌面会话（服务、CI）
            self.skipTest("Tk 不可用：%s" % e)
        self.root.withdraw()
        self._windows = []

    def tearDown(self):
        for w in reversed(self._windows):
            try:
                w.destroy()
            except Exception:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


class DpapiAndSettingsIntegrationTests(_TempDirMixin):
    def test_dpapi_roundtrip_real(self):
        for text in ("", "sk-abc123", "密钥里有中文和符号 !@#", "x" * 4000):
            blob = config.dpapi_protect(text.encode("utf-8"))
            self.assertNotIn(text.encode("utf-8"), blob) if text else None
            self.assertEqual(config.dpapi_unprotect(blob).decode("utf-8"), text)

    def test_settings_save_load_real_dpapi(self):
        path = self.path("settings.json")
        s = config.Settings(path)
        s.data["api_key"] = "sk-integration"
        s.data["custom_headers"] = "X-Relay-Token: integration-token"
        s.data["target_lang"] = "English"
        s.data["daily_limit_chars"] = 1234
        s.save()
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("sk-integration", text)
        self.assertNotIn("integration-token", text)
        raw = json.loads(text)
        self.assertTrue(raw["api_key"].startswith(config._KEY_PREFIX))
        again = config.Settings(path)
        self.assertEqual(again["api_key"], "sk-integration")
        self.assertEqual(again["custom_headers"], "X-Relay-Token: integration-token")
        self.assertEqual(again["target_lang"], "English")
        self.assertEqual(again["daily_limit_chars"], 1234)
        self.assertFalse(again.key_error)

    def test_settings_profile_and_export_roundtrip(self):
        s = config.Settings(self.path("settings.json"))
        s.data["api_key"] = "sk-profile"
        s.data["model"] = "m-profile"
        name = s.save_profile("集成档案")
        self.assertEqual(name, "集成档案")
        other = config.Settings(self.path("other.json"))
        other.load_profile_on = None
        other.path = s.path                       # 档案目录跟着 settings.json 走
        other.load_profile("集成档案")
        self.assertEqual(other["api_key"], "sk-profile")
        self.assertEqual(other["model"], "m-profile")


class LayeredWindowIntegrationTests(_TkMixin):
    def _window(self, click_through=True):
        w = winapi.LayeredWindow(self.root, click_through=click_through)
        self._windows.append(w)
        return w

    def test_create_update_hide_destroy(self):
        w = self._window()
        self.assertFalse(winapi.is_window_visible(w.hwnd))
        self.assertTrue(winapi.is_window(w.hwnd))
        w.update(Image.new("RGBA", (8, 8), (255, 0, 0, 255)), 0, 0)
        self.assertTrue(winapi.is_window_visible(w.hwnd))
        style = _exstyle(w.hwnd)
        self.assertTrue(style & winapi.WS_EX_LAYERED)
        self.assertTrue(style & WS_EX_TOPMOST)
        self.assertTrue(style & winapi.WS_EX_NOACTIVATE)
        self.assertTrue(style & winapi.WS_EX_TOOLWINDOW)
        self.assertTrue(style & winapi.WS_EX_TRANSPARENT)
        self.assertEqual(w.rect, (0, 0, 8, 8))
        self.assertTrue(w.raise_topmost())
        w.hide()
        self.assertFalse(winapi.is_window_visible(w.hwnd))
        self.assertFalse(w.visible)
        hwnd = w.hwnd
        w.destroy()
        self.assertFalse(winapi.is_window(hwnd))

    def test_update_reshows_window_hidden_externally(self):
        w = self._window()
        w.update(Image.new("RGBA", (8, 8), (0, 255, 0, 255)), 0, 0)
        user32.ShowWindow(w.hwnd, 0)              # 别的程序把窗口藏了
        self.assertFalse(winapi.is_window_visible(w.hwnd))
        self.assertTrue(w.visible)                # Python 标记还以为是显示的
        w.update(Image.new("RGBA", (8, 8), (0, 255, 0, 255)), 0, 0)
        self.assertTrue(winapi.is_window_visible(w.hwnd))

    def test_raise_topmost_and_place_below_real_z_order(self):
        lower = self._window()
        upper = self._window()
        lower.update(Image.new("RGBA", (8, 8), (0, 0, 255, 255)), 0, 0)
        upper.update(Image.new("RGBA", (8, 8), (255, 255, 0, 255)), 0, 0)
        order = _z_order([lower.hwnd, upper.hwnd])
        self.assertLess(order[upper.hwnd], order[lower.hwnd])     # 后更新的在上
        self.assertTrue(lower.raise_topmost())
        order = _z_order([lower.hwnd, upper.hwnd])
        self.assertLess(order[lower.hwnd], order[upper.hwnd])
        self.assertTrue(lower.place_below(upper.hwnd))
        order = _z_order([lower.hwnd, upper.hwnd])
        self.assertLess(order[upper.hwnd], order[lower.hwnd])

    def test_place_below_rejects_dead_window(self):
        w = self._window()
        w.update(Image.new("RGBA", (8, 8), (255, 255, 255, 255)), 0, 0)
        dead = self._window()
        dead.update(Image.new("RGBA", (8, 8), (255, 255, 255, 255)), 0, 0)
        dead_hwnd = dead.hwnd
        dead.destroy()
        self.assertFalse(w.place_below(dead_hwnd))
        self.assertFalse(w.place_below(0))


class BubbleIntegrationTests(_TkMixin):
    def _bubble(self):
        b = bubble.Bubble(self.root, lambda: None, on_copy=lambda: None,
                          on_copy_original=lambda: None, on_retry=lambda: None,
                          on_alt=lambda: None)
        self._windows.extend([b._card, b._hl, b._btn, b._copy, b._copy_src, b._retry,
                              b._alt, b._dot, b._word])
        return b

    def test_show_update_hide_and_z_order(self):
        b = self._bubble()
        para = Paragraph("Hello world, this is a real integration test.",
                         (40, 40, 400, 70), "uia")
        b.show(para, (60, 50), False, 13)
        b.update("你好，世界。", "m1")
        layers = {"hl": b._hl, "card": b._card, "btn": b._btn, "copy": b._copy,
                  "copy_src": b._copy_src, "retry": b._retry, "alt": b._alt}
        for name, w in layers.items():
            self.assertTrue(winapi.is_window_visible(w.hwnd), name)
        order = _z_order([w.hwnd for w in layers.values()])
        rank = {name: order[w.hwnd] for name, w in layers.items()}
        self.assertLess(rank["card"], rank["hl"])                    # 卡片压在高亮上
        for name in ("btn", "copy", "copy_src", "retry", "alt"):
            self.assertLess(rank[name], rank["card"], name)          # 按钮压在卡片上
        self.assertLess(rank["alt"], rank["retry"])
        self.assertLess(rank["retry"], rank["copy_src"])
        self.assertLess(rank["copy_src"], rank["copy"])
        self.assertLess(rank["copy"], rank["btn"])
        rects = b.capture_excludes()
        self.assertEqual(len(rects), 6)
        self.assertTrue(all(r[2] > r[0] and r[3] > r[1] for r in rects))

        b.hide()
        for name, w in layers.items():
            self.assertFalse(winapi.is_window_visible(w.hwnd), name)
        b.show(para, (60, 50), False, 13)
        self.assertTrue(winapi.is_window_visible(b._card.hwnd))
        order = _z_order([b._card.hwnd, b._hl.hwnd, b._alt.hwnd])
        self.assertLess(order[b._alt.hwnd], order[b._card.hwnd])
        self.assertLess(order[b._card.hwnd], order[b._hl.hwnd])

    def test_repair_if_hidden_restores_card(self):
        b = self._bubble()
        para = Paragraph("Hello world, integration.", (40, 40, 400, 70), "uia")
        b.show(para, (60, 50), False, 13)
        self.assertFalse(b.repair_if_hidden())
        user32.ShowWindow(b._card.hwnd, 0)
        self.assertFalse(winapi.is_window_visible(b._card.hwnd))
        self.assertTrue(b.repair_if_hidden())
        self.assertTrue(winapi.is_window_visible(b._card.hwnd))

    def test_capture_hides_and_restores_highlight_below_card(self):
        b = self._bubble()
        para = Paragraph("Hello world, integration.", (40, 40, 400, 70), "uia")
        b.show(para, (60, 50), False, 13)
        b.begin_capture()
        self.assertFalse(winapi.is_window_visible(b._hl.hwnd))
        b.end_capture()
        self.assertTrue(winapi.is_window_visible(b._hl.hwnd))
        order = _z_order([b._card.hwnd, b._hl.hwnd, b._btn.hwnd])
        self.assertLess(order[b._btn.hwnd], order[b._card.hwnd])
        self.assertLess(order[b._card.hwnd], order[b._hl.hwnd])

    def test_word_bubble_and_destroy(self):
        b = self._bubble()
        b.show_word("bank", (60, 50), 13)
        b.update_word("银行；河岸", "", False)
        self.assertTrue(winapi.is_window_visible(b._word.hwnd))
        b.hide_word()
        self.assertFalse(winapi.is_window_visible(b._word.hwnd))
        hwnds = [w.hwnd for w in (b._card, b._hl, b._btn, b._copy, b._copy_src, b._retry,
                                  b._alt, b._dot, b._word)]
        b.destroy()
        for hwnd in hwnds:
            self.assertFalse(winapi.is_window(hwnd), hwnd)
        self.assertTrue(b._destroyed)
        b.end_capture()                      # 销毁后再恢复高亮：安静返回，不抛异常


class ClipboardIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._previous = winapi.get_clipboard_text()

    def tearDown(self):
        if self._previous:
            winapi.set_clipboard_text(self._previous)

    def test_clipboard_roundtrip(self):
        text = "随行翻译气泡 集成测试 %d" % int(time.time())
        if not winapi.set_clipboard_text(text):
            self.skipTest("剪贴板被其它程序占用")
        self.assertEqual(winapi.get_clipboard_text(), text)
        self.assertTrue(winapi.set_clipboard_text(""))
        self.assertEqual(winapi.get_clipboard_text(), "")


class ScreenIntegrationTests(unittest.TestCase):
    def test_monitor_and_grab(self):
        left, top, right, bottom, dpi = winapi.monitor_at(10, 10)
        self.assertLess(left, right)
        self.assertLess(top, bottom)
        self.assertGreaterEqual(dpi, 48)
        img = winapi.grab_screen((left, top, left + 32, top + 32))
        self.assertEqual(img.size, (32, 32))

    def test_region_signature_is_stable_and_position_sensitive(self):
        sig1 = winapi.region_signature(200, 200)
        sig2 = winapi.region_signature(200, 200)
        self.assertEqual(sig1, sig2)
        self.assertEqual(len(sig1), 8)
        left, top, right, bottom, _ = winapi.monitor_at(200, 200)
        if right - left > 400 and bottom - top > 400:
            self.assertNotEqual(winapi.region_signature(left + 300, top + 300), sig1)


class StorageIntegrationTests(_TempDirMixin):
    def test_history_vocab_usage_roundtrip_and_exports(self):
        hist = history_mod.HistoryStore(self.path("history.json"))
        vocab = history_mod.VocabBook(self.path("vocab.json"))
        usage = history_mod.UsageStats(self.path("usage.json"))
        hist.add("Hello world", "你好世界", model="m1", src="English", tgt="简体中文")
        vocab.add("bank", "The bank is near.", "银行；河岸")
        usage.add(chars_in=10, chars_out=5, requests=1)
        self.assertEqual(len(history_mod.HistoryStore(self.path("history.json"))), 1)
        self.assertEqual(len(history_mod.VocabBook(self.path("vocab.json"))), 1)
        self.assertEqual(history_mod.UsageStats(self.path("usage.json")).today(),
                         {"requests": 1, "chars_in": 10, "chars_out": 5})
        self.assertTrue(usage.would_exceed(10, 1))
        self.assertFalse(usage.would_exceed(15, 0))
        self.assertAlmostEqual(usage.estimate_cost(1_000_000), 15.0)
        usage.reset_today()
        self.assertEqual(usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

        csv_path = hist.export_csv(self.path("h.csv"))
        with open(csv_path, "rb") as f:
            self.assertTrue(f.read(3) == b"\xef\xbb\xbf")      # UTF-8-SIG，Excel 能直接开
        anki_path = hist.export_anki(self.path("h.tsv"))
        with open(anki_path, "r", encoding="utf-8") as f:
            row = f.read().rstrip("\n").split("\t")
        self.assertEqual(row, ["Hello world", "你好世界"])

    def test_translation_cache_persist_roundtrip(self):
        path = self.path("cache.json")
        cache = translate.TranslationCache(path, capacity=2, persist=True)
        cache.put("a", "A")
        cache.put("b", "B")
        cache.save()
        again = translate.TranslationCache(path, capacity=2, persist=True)
        self.assertEqual(again.get("a"), "A")
        self.assertEqual(again.get("b"), "B")
        again.put("c", "C")                    # 容量 2：最久没用的 a 被淘汰
        self.assertIsNone(again.get("a"))
        self.assertEqual(again.get("c"), "C")
        again.save()
        self.assertTrue(os.path.exists(path))
        again.set_persist(False)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(again.get("c"), "C")   # 内存里还在


class _TkTempCase(_TempDirMixin, _TkMixin):
    """既要 Tk 根窗口又要临时目录的用例。"""

    def setUp(self):
        _TempDirMixin.setUp(self)
        _TkMixin.setUp(self)

    def tearDown(self):
        try:
            _TkMixin.tearDown(self)
        finally:
            _TempDirMixin.tearDown(self)


class AppSmokeIntegrationTests(_TkTempCase):
    def test_app_starts_backend_and_quits_cleanly(self):
        settings = config.Settings(self.path("settings.json"))     # 不存在 → 默认值
        settings.data.update(history_enabled=False, show_dot=False, cache_to_disk=False,
                             ocr_fallback=False)
        app = trans_bubble.App(self.root, settings, mock=True, selftest=True)
        app.enabled = False                 # 暂停：监视线程不去取词、不画小圆点
        app.start()
        for _ in range(5):
            self.root.update()
            time.sleep(0.02)
        self.assertTrue(app._backend_started)
        self.assertIsNotNone(app._watch_thread)
        self.assertTrue(app._watch_thread.is_alive())
        self.assertTrue(winapi.is_window(app.bubble._card.hwnd))
        self.assertTrue(any(t.name == "capture" for t in threading.enumerate())
                        or app.capture is not None)

        # 在途的翻译线程：退出时要被取消并等它收尾
        done = threading.Event()
        worker = app._spawn(done.wait, (), "integration-worker")
        card_hwnd = app.bubble._card.hwnd
        with mock.patch.object(trans_bubble.threading, "Timer"):
            app.quit()                       # 卡住的工作线程等 0.5 秒就放行，窗口照常销毁
        self.assertTrue(app._closing)
        self.assertTrue(app._stop.is_set())
        self.assertFalse(winapi.is_window(card_hwnd))
        self.assertFalse(app._watch_thread.is_alive())
        self.assertTrue(worker.is_alive())   # 还没放行：登记里留着它
        done.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(app._workers, [])   # 线程结束后自己从登记里摘掉

    def test_app_pump_repairs_hidden_card(self):
        settings = config.Settings(self.path("settings.json"))
        settings.data.update(history_enabled=False, show_dot=False, cache_to_disk=False,
                             ocr_fallback=False)
        app = trans_bubble.App(self.root, settings, mock=True, selftest=True)
        app.enabled = False
        app.start()
        # 暂停时监视线程必须收起自动取词气泡。用允许保留的手动翻译气泡测试窗口修复。
        para = Paragraph("Hello world, integration.", (40, 40, 400, 70), "clip")
        app.cur = para
        app._show_current()
        app.bubble.update("你好", "m1")
        user32.ShowWindow(app.bubble._card.hwnd, 0)
        app._last_bubble_check = 0.0          # 让下一次 _pump 立即检查
        app._pump()
        self.assertTrue(winapi.is_window_visible(app.bubble._card.hwnd))
        with mock.patch.object(trans_bubble.threading, "Timer"):
            app.quit()


if __name__ == "__main__":
    unittest.main()
