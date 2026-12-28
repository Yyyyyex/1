# -*- coding: utf-8 -*-
"""线程取消 / 退出流程 与 每日用量统计/限额 的回归测试。

覆盖：
- App.quit()：取消在途的翻译和单词解释、停止取词/托盘、保存缓存、等后台线程收尾后再销毁窗口，只执行一次；
- 取消信号：翻译线程开跑前/流式读取中途被取消都不再发请求，并通知主线程退回预扣用量；
- 取词服务：停止后不再接任务、不再投递过期结果；
- 用量：发出请求时预扣，取消 / 失败 / 命中缓存时退回；分块或模型回退多出的请求补记；
  单词解释同样受每日限额约束；重置今日用量后重新提示。
"""
import os
import queue
import tempfile
import threading
import time
import unittest
from unittest import mock

import capture
import history as history_mod
import trans_bubble
import translate
import winapi
from capture import CaptureService, Paragraph


class _Settings:
    def __init__(self, **kw):
        self.data = {
            "provider": "openai", "api_base": "https://example.test/v1", "api_key": "sk-test",
            "custom_headers": "", "stream": True, "model": "m1", "models": ["m1"],
            "source_lang": "自动识别", "target_lang": "简体中文", "style": "默认",
            "glossary": "", "custom_prompt": "", "proxy": "", "timeout_s": 5,
            "daily_limit_chars": 0, "history_enabled": True, "font_size": 13,
            "show_original": False,
        }
        self.data.update(kw)

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)


def _make_app(tmp, **settings_kw):
    """不经过 Tk 的 App 替身：只带翻译/用量/线程相关的字段。"""
    app = trans_bubble.App.__new__(trans_bubble.App)
    app.settings = _Settings(**settings_kw)
    app.usage = history_mod.UsageStats(os.path.join(tmp, "usage.json"))
    app.history = history_mod.HistoryStore(os.path.join(tmp, "history.json"))
    app.vocab = history_mod.VocabBook(os.path.join(tmp, "vocab.json"))
    app.events = queue.Queue()
    app.tray = mock.Mock()
    app.bubble = mock.Mock()
    app.translator = mock.Mock()
    app.mock = False
    app.ts = 0
    app.cur = None
    app.shown = False
    app.text = ""
    app.status = ""
    app.error = False
    app.cancel = None
    app.word = None
    app.word_sentence = None
    app.word_rect = None
    app.word_ts = 0
    app.word_text = ""
    app.word_status = ""
    app.word_error = False
    app.word_cancel = None
    app._limit_notified = ""
    app._last_model = ""
    app._prefer_model = None
    app._closing = False
    app._workers = []
    app._workers_lock = threading.Lock()
    app._watch_thread = None
    app._charge = None
    app._wcharge = None
    app._stop = threading.Event()
    app._refresh_fulltext = lambda: None
    app._spawn = mock.Mock()          # 默认不真起线程，事件由测试手动投递
    return app


class QuitAndThreadsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _app_for_quit(self, order=None):
        app = _make_app(self.tmp)
        app._spawn = trans_bubble.App._spawn.__get__(app)   # 退出流程要用真实的线程登记
        app.capture = mock.Mock()
        app.cache = mock.Mock()
        app.root = mock.Mock()
        app.cancel = threading.Event()
        app.word_cancel = threading.Event()
        app._charge = (1, (5, 1))
        app._wcharge = (1, (3, 1))
        if order is not None:
            app.capture.stop.side_effect = lambda: order.append("capture")
            app.tray.stop.side_effect = lambda: order.append("tray")
            app.cache.save.side_effect = lambda: order.append("cache")
            app.bubble.destroy.side_effect = lambda: order.append("bubble")
            app.root.destroy.side_effect = lambda: order.append("root")
        return app

    def test_quit_cancels_stops_saves_and_destroys_once(self):
        app = self._app_for_quit()
        cancel, word_cancel = app.cancel, app.word_cancel
        with mock.patch.object(trans_bubble.threading, "Timer"):
            app.quit()
            app.quit()                      # 第二次（托盘 + 主页）不再重复执行
        self.assertTrue(cancel.is_set())
        self.assertTrue(word_cancel.is_set())
        self.assertIsNone(app.cancel)
        self.assertIsNone(app.word_cancel)
        self.assertTrue(app._stop.is_set())
        self.assertTrue(app._closing)
        app.capture.stop.assert_called_once()
        app.tray.stop.assert_called_once()
        app.cache.save.assert_called_once()
        app.bubble.destroy.assert_called_once()
        app.root.destroy.assert_called_once()
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

    def test_quit_waits_for_workers_before_destroying_windows(self):
        order = []
        app = self._app_for_quit(order=order)

        def slow_worker():
            time.sleep(0.15)
            order.append("worker")

        self.assertIsNotNone(app._spawn(slow_worker, (), "slow"))
        with mock.patch.object(trans_bubble.threading, "Timer"):
            app.quit()
        self.assertEqual(order, ["capture", "tray", "cache", "worker", "bubble", "root"])
        self.assertEqual(app._workers, [])

    def test_quit_does_not_hang_on_stuck_worker(self):
        app = self._app_for_quit()
        release = threading.Event()
        app._spawn(release.wait, (), "stuck")
        t0 = time.monotonic()
        with mock.patch.object(trans_bubble.threading, "Timer"):
            app.quit()
        self.assertLess(time.monotonic() - t0, 2.0)     # 等不到就交给看门狗
        release.set()

    def test_hard_exit_flushes_logging(self):
        with mock.patch.object(trans_bubble.logging, "shutdown") as shutdown, \
                mock.patch.object(trans_bubble.os, "_exit") as os_exit:
            trans_bubble._hard_exit()
        shutdown.assert_called_once()
        os_exit.assert_called_once_with(0)

    def test_post_and_spawn_are_noops_while_closing(self):
        app = _make_app(self.tmp)
        app._spawn = trans_bubble.App._spawn.__get__(app)
        app._post(("delta", 1, "x"))
        self.assertEqual(app.events.get_nowait(), ("delta", 1, "x"))
        app._closing = True
        app._post(("delta", 2, "x"))
        self.assertTrue(app.events.empty())
        self.assertIsNone(app._spawn(lambda: None, (), "x"))
        self.assertEqual(app._workers, [])

    def test_join_workers_respects_timeout(self):
        app = _make_app(self.tmp)
        app._spawn(lambda: time.sleep(5), (), "long")
        t0 = time.monotonic()
        app._join_workers(0.1)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_translate_worker_reports_cancelled_before_start(self):
        app = _make_app(self.tmp)
        cancel = threading.Event()
        cancel.set()
        app._translate_worker("hello", 1, cancel)
        self.assertEqual(app.events.get_nowait(), ("cancelled", 1))
        app.translator.translate.assert_not_called()

    def test_translate_worker_reports_cancelled_from_translator(self):
        app = _make_app(self.tmp)
        app.translator.translate.side_effect = translate.Cancelled()
        app._translate_worker("hello", 2, threading.Event())
        self.assertEqual(app.events.get_nowait(), ("cancelled", 2))

    def test_translate_worker_posts_error_and_done(self):
        app = _make_app(self.tmp)
        app.translator.translate.side_effect = translate.TranslateError("接口返回 500：boom")
        app._translate_worker("hello", 3, threading.Event())
        self.assertEqual(app.events.get_nowait(), ("error", 3, "接口返回 500：boom"))

        app.translator.translate.side_effect = None
        app.translator.translate.return_value = translate.TranslatedText("译文", "m1")
        app._translate_worker("hello", 4, threading.Event())
        self.assertEqual(app.events.get_nowait(), ("done", 4, "译文"))

    def test_word_worker_reports_cancelled(self):
        app = _make_app(self.tmp)
        cancel = threading.Event()
        cancel.set()
        app._word_worker("bank", "The bank.", 5, cancel)
        self.assertEqual(app.events.get_nowait(), ("wcancelled", 5))
        app.translator.explain_word.assert_not_called()

    def test_watch_thread_exits_when_stopped(self):
        app = _make_app(self.tmp)
        app.enabled = False
        app.cur = None
        app.word = None
        app.bubble = mock.Mock()
        app.bubble.word_visible = False
        app._is_excluded = lambda: False
        app._key_down = lambda vk: False
        app._fulltext_open_flag = lambda: False
        app._f9_was_down = False
        app._region_selector = None
        app.settings.data["show_dot"] = False
        thread = threading.Thread(target=app._watch, daemon=True)
        thread.start()
        time.sleep(0.05)
        app._stop.set()
        thread.join(1.0)
        self.assertFalse(thread.is_alive())       # 用 _stop.wait 轮询，停止后立刻退出


class CaptureServiceStopTests(unittest.TestCase):
    def test_request_after_stop_returns_false_and_thread_ends(self):
        out = queue.Queue()
        service = CaptureService(out, lambda: False)
        service.stop()
        self.assertFalse(service.request(1, 10, 10))
        time.sleep(0.1)
        self.assertFalse(any(t.is_alive() for t in service._threads))
        self.assertTrue(out.empty())

    def test_late_result_is_dropped_after_stop(self):
        out = queue.Queue()
        started = threading.Event()
        release = threading.Event()

        class SlowUia:
            def read(self, x, y):
                started.set()
                release.wait(2)
                return capture.Capture(Paragraph("Hello world", (0, 0, 10, 10), "uia"))

        with mock.patch.object(capture, "UiaReader", SlowUia):
            service = CaptureService(out, lambda: False)
            self.assertTrue(service.request(1, 10, 10))
            started.wait(2)
            service.stop()
            release.set()
            time.sleep(0.3)
        self.assertTrue(out.empty())              # 退出过程中没人处理结果，直接丢弃


class TranslatorCancelTests(unittest.TestCase):
    def _translator(self, cache):
        return translate.Translator(_Settings(), cache)

    def test_translate_raises_before_any_request_when_cancelled(self):
        tr = self._translator(translate.TranslationCache(os.path.join(tempfile.gettempdir(),
                                                                     "tb_cancel_cache.json")))
        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(tr, "_open") as opener:
            with self.assertRaises(translate.Cancelled):
                tr.translate("hello", cancel=cancel)
        opener.assert_not_called()

    def test_explain_word_raises_before_any_request_when_cancelled(self):
        tr = self._translator(translate.TranslationCache(os.path.join(tempfile.gettempdir(),
                                                                     "tb_cancel_cache2.json")))
        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(tr, "_open") as opener:
            with self.assertRaises(translate.Cancelled):
                tr.explain_word("bank", cancel=cancel)
        opener.assert_not_called()

    def test_complete_closes_response_when_cancelled_after_connect(self):
        tr = self._translator(None)

        class Resp:
            closed = False
            headers = {"Content-Type": "text/event-stream"}

            def close(self):
                Resp.closed = True

        cancel = threading.Event()

        def fake_open(messages, stream, model=None):
            cancel.set()                 # 连上之后才取消
            return Resp()

        with mock.patch.object(tr, "_open", side_effect=fake_open):
            with self.assertRaises(translate.Cancelled):
                tr._complete([{"role": "user", "content": "hi"}], cancel=cancel)
        self.assertTrue(Resp.closed)

    def test_read_all_stops_when_cancelled_mid_body(self):
        cancel = threading.Event()

        class Resp:
            def __init__(self):
                self.n = 0

            def read(self, size=-1):
                self.n += 1
                if self.n == 1:
                    return b"x" * 10
                cancel.set()
                return b"y" * 10

        with self.assertRaises(translate.Cancelled):
            translate.Translator._read_all(Resp(), cancel)

    def test_read_all_without_cancel_reads_once(self):
        class Resp:
            def read(self):
                return b"body"

        self.assertEqual(translate.Translator._read_all(Resp()), b"body")

    def test_read_all_falls_back_for_fakes_without_chunked_read(self):
        class Resp:
            def read(self):               # 测试替身：不接受长度参数
                return b"body"

        self.assertEqual(translate.Translator._read_all(Resp(), threading.Event()), b"body")


class UsageAccountingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _started(self, text="Hello world", **kw):
        app = _make_app(self.tmp, **kw)
        para = Paragraph(text, (0, 0, 100, 20), "uia")
        app._start(para)
        return app, para

    def test_start_reserves_usage_before_request(self):
        app, para = self._started()
        self.assertEqual(app.usage.today(), {"requests": 1, "chars_in": len(para.text),
                                             "chars_out": 0})
        self.assertEqual(app._charge[0], app.ts)
        app._spawn.assert_called_once()

    def test_done_settles_output_and_extra_requests(self):
        app, para = self._started()
        full = translate.TranslatedText("你好世界", "m1", cached=False, requests=3)
        app._on_done(app.ts, full)
        today = app.usage.today()
        self.assertEqual(today["chars_in"], len(para.text))
        self.assertEqual(today["chars_out"], 4)
        self.assertEqual(today["requests"], 3)          # 分块/回退多出的 2 次补记
        self.assertIsNone(app._charge)

    def test_cached_result_refunds_reservation(self):
        app, para = self._started()
        app._on_done(app.ts, translate.TranslatedText("你好", "m1", cached=True, requests=0))
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

    def test_cancel_refunds_and_stale_done_does_not_double_refund(self):
        app, para = self._started()
        old_ts = app.ts
        app._cancel_translation()
        self.assertEqual(app.usage.today()["chars_in"], 0)
        self.assertIsNone(app._charge)
        self.assertNotEqual(app.ts, old_ts)                 # 取消后旧结果一律作废
        app._on_done(old_ts, translate.TranslatedText("你好", "m1"))   # 过期结果
        app._on_cancelled(old_ts)
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        self.assertEqual(app.text, "")

    def test_error_refunds_reservation(self):
        app, para = self._started()
        app._on_error(app.ts, "接口返回 500：boom")
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        self.assertTrue(app.error)
        self.assertIn("500", app.status)

    def test_cancelled_event_refunds_reservation(self):
        app, para = self._started()
        app._on_cancelled(app.ts)
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

    def test_new_paragraph_refunds_previous_reservation(self):
        app, first = self._started("Hello world")
        app._start(Paragraph("Second paragraph", (0, 30, 100, 50), "uia"))
        self.assertEqual(app.usage.today()["chars_in"], len("Second paragraph"))
        self.assertEqual(app.usage.today()["requests"], 1)

    def test_retry_reserves_again_and_respects_limit(self):
        app, para = self._started()
        app._restart_translation(None)
        self.assertEqual(app.usage.today()["requests"], 1)   # 第一次的预扣已退回
        app.settings.data["daily_limit_chars"] = 5
        app.retry_translation()
        self.assertIn("上限", app.status)
        self.assertTrue(app.error)
        self.assertEqual(app.usage.today()["requests"], 1)   # 超限的这次没有预扣

    def test_word_explanation_respects_daily_limit(self):
        app = _make_app(self.tmp, daily_limit_chars=10)
        app.usage.add(chars_in=8)
        with mock.patch.object(winapi, "cursor_pos", return_value=(10, 10)):
            app._on_word("bank", "The bank is near.", (0, 0, 10, 10))
        self.assertTrue(app.word_error)
        self.assertIn("上限", app.word_status)
        app.bubble.update_word.assert_called_once()
        app._spawn.assert_not_called()
        self.assertEqual(len(app.tray.balloon.call_args_list), 1)

    def test_word_explanation_reserves_and_settles(self):
        app = _make_app(self.tmp)
        with mock.patch.object(winapi, "cursor_pos", return_value=(10, 10)):
            app._on_word("bank", "The bank.", (0, 0, 10, 10))
        self.assertEqual(app.usage.today(), {"requests": 1, "chars_in": 13, "chars_out": 0})
        app._on_wdone(app.word_ts, translate.TranslatedText("银行", "m1", cached=False, requests=1))
        self.assertEqual(app.usage.today(), {"requests": 1, "chars_in": 13, "chars_out": 2})
        self.assertEqual(len(app.vocab), 1)

    def test_word_cached_and_error_and_cancel_refund(self):
        app = _make_app(self.tmp)
        with mock.patch.object(winapi, "cursor_pos", return_value=(10, 10)):
            app._on_word("bank", "The bank.", (0, 0, 10, 10))
        ts = app.word_ts
        app._on_wdone(ts, translate.TranslatedText("银行", "m1", cached=True, requests=0))
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

        with mock.patch.object(winapi, "cursor_pos", return_value=(10, 10)):
            app._on_word("river", "A river.", (0, 0, 10, 10))
        app._on_werror(app.word_ts, "网络错误")
        self.assertEqual(app.usage.today()["chars_in"], 0)

        with mock.patch.object(winapi, "cursor_pos", return_value=(10, 10)):
            app._on_word("tree", "A tree.", (0, 0, 10, 10))
        app._on_wcancelled(app.word_ts)
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

        with mock.patch.object(winapi, "cursor_pos", return_value=(10, 10)):
            app._on_word("leaf", "A leaf.", (0, 0, 10, 10))
        app._cancel_word()
        self.assertEqual(app.usage.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

    def test_over_limit_counts_reserved_in_flight_chars(self):
        app = _make_app(self.tmp, daily_limit_chars=10)
        self.assertFalse(app._over_limit("x" * 10))
        self.assertTrue(app._over_limit("x" * 11))
        app._start(Paragraph("12345678", (0, 0, 10, 10), "uia"))     # 预扣 8
        self.assertTrue(app._over_limit("xxx"))                       # 8 + 3 > 10
        self.assertFalse(app._over_limit("xx"))                       # 8 + 2 = 10 不超

    def test_reset_usage_allows_new_notice(self):
        app = _make_app(self.tmp, daily_limit_chars=1)
        app._notify_limit()
        self.assertEqual(len(app.tray.balloon.call_args_list), 1)
        app._notify_limit()
        self.assertEqual(len(app.tray.balloon.call_args_list), 1)
        app._reset_usage()                       # 自身也会弹一条"已重置"
        self.assertEqual(len(app.tray.balloon.call_args_list), 2)
        app._notify_limit()
        self.assertEqual(len(app.tray.balloon.call_args_list), 3)

    def test_clean_error_is_single_line_and_capped(self):
        self.assertEqual(trans_bubble.App._clean_error(""), "翻译失败")
        self.assertEqual(trans_bubble.App._clean_error("a\n  b\tc"), "a b c")
        self.assertLessEqual(len(trans_bubble.App._clean_error("x" * 500)), 200)


class UsageStatsStorageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_negative_deltas_refund_without_going_below_zero(self):
        path = os.path.join(self.tmp, "usage.json")
        u = history_mod.UsageStats(path)
        u.add(chars_in=10, requests=1)
        u.add(chars_in=-10, requests=-1)
        self.assertEqual(u.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        u.add(chars_in=-50, requests=-5)
        self.assertEqual(u.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        again = history_mod.UsageStats(path)
        self.assertEqual(again.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})

    def test_corrupt_usage_file_is_backed_up(self):
        path = os.path.join(self.tmp, "usage.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{broken")
        with mock.patch.object(history_mod.log, "warning") as warn:
            u = history_mod.UsageStats(path)
        self.assertEqual(u.today(), {"requests": 0, "chars_in": 0, "chars_out": 0})
        warn.assert_called()
        backups = [n for n in os.listdir(self.tmp) if n.startswith("usage.json.corrupt-")]
        self.assertEqual(len(backups), 1)

    def test_write_failure_logs_and_removes_tmp(self):
        path = os.path.join(self.tmp, "usage.json")
        u = history_mod.UsageStats(path)
        with mock.patch.object(history_mod.os, "replace", side_effect=OSError("disk full")), \
                mock.patch.object(history_mod.log, "warning") as warn:
            u.add(chars_in=1, requests=1)                 # 不抛异常
        warn.assert_called()
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertEqual(u.today()["chars_in"], 1)        # 内存里的统计还在

    def test_translated_text_metadata_defaults(self):
        t = translate.TranslatedText("译文", "m1")
        self.assertFalse(t.cached)
        self.assertEqual(t.requests, 1)
        self.assertEqual(t.model, "m1")
        self.assertEqual(t, "译文")


if __name__ == "__main__":
    unittest.main()
