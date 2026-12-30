# -*- coding: utf-8 -*-
"""随行翻译气泡：鼠标停在哪段英文上，哪段就被翻译成中文。

用法：
    python trans_bubble.py                    启动（常驻托盘）
    python trans_bubble.py --mock             不联网，用假译文调试界面
    python trans_bubble.py --probe 500 400    只在屏幕这个点取一次词并打印
    python trans_bubble.py --config other.json   换一个配置文件
"""
import argparse
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
from logging.handlers import RotatingFileHandler
from tkinter import messagebox

import winapi

VERSION = "1.7.0"
LOG = logging.getLogger("transbubble")

TICK = 0.08            # 监视线程的轮询间隔（秒）
MOVE_EPS = 18          # 悬停静止判定容差：手抖/轻微移动不重置悬停计时
PROBE_EPS = 4          # 距离上次取词超过这么多像素才算"换地方了"
PROBE_GAP = 0.4        # 鼠标不动时，至少隔这么久才重新取词（内容变了才取）
HOLD_GAP = 0.10        # 按住按键扫过时，两次取词的最小间隔
LEAVE_GRACE = 0.15     # 鼠标离开段落后多久收起气泡
RENDER_GAP_MS = 50     # 流式输出时，气泡最快多久重画一次
LIMIT_TEXT = "今日翻译用量已达上限（可在设置里调整）"


def _hard_exit():
    """看门狗：正常退出流程卡住时强制结束进程（先把日志刷盘）。"""
    try:
        logging.shutdown()
    except Exception:
        pass
    os._exit(0)


def resource_path(name):
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


def _inside(rect, x, y, margin=0):
    return (rect[0] - margin <= x <= rect[2] + margin
            and rect[1] - margin <= y <= rect[3] + margin)


def is_excluded(foreground, apps, keywords):
    """前台窗口是否在排除列表里。

    foreground: (hwnd, exe, title)；apps 是进程名列表（如 chrome.exe），
    keywords 是窗口标题关键词列表。都不区分大小写。
    """
    _hwnd, exe, title = foreground or (0, "", "")
    exe = (exe or "").strip().lower()
    title = (title or "").lower()
    for app in apps or []:
        name = str(app or "").strip().lower()
        if not name:
            continue
        if exe == name or (exe and exe == name + ".exe"):
            return True
    for word in keywords or []:
        key = str(word or "").strip().lower()
        if key and key in title:
            return True
    return False


def effective_ocr_lang(settings, installed=None):
    """悬停/框选 OCR 实际用哪个语言包。

    手动指定了 OCR 语言包就固定用它；自动模式下如果原文语言已明确（不是"自动识别"），
    直接选该语言对应的已安装包，只跑一个引擎，又快又准；否则才走自动判断。
    """
    data = settings or {}
    lang = data.get("ocr_lang", "auto") or "auto"
    if lang != "auto":
        return lang
    source = (data.get("source_lang") or "自动识别").strip()
    if source and source != "自动识别":
        import ocrlang
        pack = ocrlang.preferred_pack_for_language(source, installed)
        if pack:
            return pack
    return "auto"


class App:
    def __init__(self, root, settings, mock=False, selftest=False):
        self.root = root
        self.settings = settings
        self.mock = mock
        self.selftest = selftest
        self.events = queue.Queue()
        self.enabled = True
        self.seq = 0                    # 最近一次取词请求的序号
        self.ts = 0                     # 最近一次翻译任务的序号
        self.cur = None                 # 当前段落（capture.Paragraph）
        self.shown = False
        self.text = ""
        self.status = ""
        self.error = False
        self.cancel = None
        self._render_pending = False
        self._last_bubble_check = 0.0
        self._pump_job = None
        self._closing = False             # 正在退出：不再收事件、不再起线程
        self._workers = []                # 后台线程（翻译/单词/框选/剪贴板/监视），退出时统一取消并等待
        self._workers_lock = threading.Lock()
        self._watch_thread = None
        self._charge = None               # 当前翻译已预扣的用量 (ts, (chars_in, requests))
        self._wcharge = None              # 当前单词解释已预扣的用量 (ts, (chars_in, requests))
        # 单词解释（小圆点开启时）
        self.word = None
        self.word_sentence = None
        self.word_rect = None
        self.word_text = ""
        self.word_status = ""
        self.word_error = False
        self.word_ts = 0
        self.word_cancel = None
        self._word_render_pending = False
        self._stop = threading.Event()
        self._dialog = None
        self._lang_dialog = None
        self._home_dialog = None
        self._fulltext_dialog = None
        self._f9_was_down = False
        self._paused_fulltext = None
        self._copied_job = None
        self._clip_busy = False
        self._manual_origin = None
        self._fulltext_open = False
        self._backend_started = False
        self._limit_notified = ""
        self._last_model = ""
        self._prefer_model = None
        self._region_pending = False
        self._region_selector = None
        self._history_dialog = None
        self._langs = (settings.get("source_lang", "自动识别"),
                       settings.get("target_lang", "简体中文"))

        from capture import CaptureService
        from bubble import Bubble
        from translate import TranslationCache, Translator
        from history import HistoryStore, VocabBook, UsageStats
        import bubble as bubble_mod
        import tray

        self._tray_mod = tray
        base_dir = os.path.dirname(settings.path)
        self.cache = TranslationCache(os.path.join(base_dir, "cache.json"),
                                      persist=bool(settings["cache_to_disk"]))
        self.translator = Translator(settings, self.cache)
        self.history = HistoryStore(os.path.join(base_dir, "history.json"))
        self.vocab = VocabBook(os.path.join(base_dir, "vocab.json"))
        self.usage = UsageStats(os.path.join(base_dir, "usage.json"))
        bubble_mod.configure(theme=settings.get("theme", "light"),
                             font_family=settings.get("font_family", "微软雅黑"),
                             width=settings.get("bubble_width", 430),
                             side=settings.get("bubble_side", "auto"))
        self.bubble = Bubble(root, self.toggle_original, on_copy=self.copy_translation,
                             on_copy_original=self.copy_original,
                             on_retry=self.retry_translation,
                             on_alt=self.alternate_model)
        self.capture = CaptureService(self.events, lambda: bool(self.settings["ocr_fallback"]),
                                     overlay=self.bubble,
                                     ocr_lang=lambda: effective_ocr_lang(self.settings),
                                     accept=self._accept_paragraph)
        self.menu_state = {}
        self._refresh_menu_state()
        self.tray = tray.Tray(resource_path("bubble.ico"), lambda: self.menu_state,
                              lambda cmd: self.events.put(("tray", cmd)), hotkeys_enabled=not self.selftest)

    # ------------------------------------------------------------ 启动 ----
    def start(self):
        self._pump_job = self.root.after(15, self._pump)
        if self.selftest:
            self._begin_backend(show_first_run=False)
            return
        self.open_home(startup=True)

    def _begin_backend(self, show_first_run=True):
        """确认语言后真正启动托盘、监视线程和欢迎提示（只启动一次）。"""
        if self._backend_started:
            return
        self._backend_started = True
        self.tray.start()
        self._sync_floating()
        self._watch_thread = self._spawn(self._watch, name="watch")
        self._update_tip()
        self._notify_hotkey_fallback()
        if self._dialog is not None and self._dialog.win.winfo_exists():
            self._dialog.refresh_hotkeys(self.tray.hotkey_labels)
        if show_first_run and not self._configured() and not self.mock:
            self.root.after(800, self._open_first_run_settings)
        elif not self.selftest and show_first_run and self.enabled:
            self.root.after(1200, self._welcome)

    def _sync_floating(self):
        if self.selftest or not self._backend_started:
            return
        floating = self.bubble.floating
        if not self.settings.get("show_float", True):
            if floating is not None:
                self.bubble.floating = None
                floating.destroy()
            return
        if floating is None:
            from floating import FloatingSwitch
            self.bubble.floating = FloatingSwitch(
                self.root, lambda: self._on_tray(self._tray_mod.CMD_TOGGLE),
                lambda xy: self.settings.set("float_position", xy),
                self.settings.get("float_position", ""))

    def _open_first_run_settings(self):
        if not self._configured() and not self.mock:
            self.open_settings(first_run=True)

    def _notify_hotkey_fallback(self):
        """热键被占用时提示一下：改用备用组合，或者彻底没注册上。"""
        if not getattr(self.tray, "hotkeys_enabled", True):
            return
        t = self._tray_mod
        errors = list(getattr(self.tray, "hotkey_errors", ()) or ())
        labels = dict(getattr(self.tray, "hotkey_labels", {}) or {})
        changed = [(labels.get(i, ""), t.HOTKEY_LABELS.get(i, ""))
                   for i in labels
                   if labels.get(i) and labels.get(i) != t.HOTKEY_LABELS.get(i)]
        if not errors and not changed:
            return
        parts = []
        for now, old in changed:
            parts.append("%s 不可用，改用 %s" % (old, now))
        for name in errors:
            parts.append("%s 注册失败，可从托盘使用" % name)
        message = "；".join(parts) + "。其余功能不受影响。"
        LOG.info("热键提示：%s", message)
        if not self.selftest:
            self.root.after(2600, lambda: self.tray.balloon("随行翻译气泡 · 热键", message))

    def _configured(self):
        """有没有配好翻译接口（API Key，或者自定义请求头里带了密钥）。"""
        from translate import has_custom_headers
        return bool(self.settings.get("provider") == "ollama" or self.settings["api_key"]
                    or has_custom_headers(self.settings["custom_headers"]))

    def _welcome(self):
        if self.mock:
            self.tray.balloon("随行翻译气泡（模拟模式）", "鼠标停在英文段落上试试。右键托盘图标可以设置。")
        elif not self._configured():
            return
        else:
            self.tray.balloon("随行翻译气泡已在运行", "鼠标停在英文段落上即可翻译。右键托盘图标可以设置。")

    # ------------------------------------------------------------ 线程 ----
    def _spawn(self, target, args=(), name="worker"):
        """起一个后台线程并登记；退出时统一取消、等待。正在退出就不再起。"""
        if getattr(self, "_closing", False):
            return None
        holder = {}

        def run():
            try:
                target(*args)
            finally:
                with self._workers_lock:
                    if holder["thread"] in self._workers:
                        self._workers.remove(holder["thread"])

        thread = threading.Thread(target=run, daemon=True, name=name)
        holder["thread"] = thread
        with self._workers_lock:
            self._workers.append(thread)
        thread.start()
        return thread

    def _post(self, event):
        """往主循环丢事件；正在退出（主循环已经没了）就不再丢。"""
        if not getattr(self, "_closing", False):
            self.events.put(event)

    def _join_workers(self, timeout=0.5):
        """等后台线程收尾（总时长有上限，卡住的交给看门狗）。"""
        deadline = time.monotonic() + timeout
        with self._workers_lock:
            threads = list(self._workers)
        for thread in threads:
            if thread is threading.current_thread():
                continue
            left = deadline - time.monotonic()
            if left <= 0:
                break
            thread.join(left)

    def quit(self):
        if getattr(self, "_closing", False):
            return                          # 托盘和主页都可能触发退出：只执行一次
        self._closing = True
        self._stop.set()
        if getattr(self, '_pump_job', None) is not None:
            self.root.after_cancel(self._pump_job)
            self._pump_job = None
        self._cancel_translation()          # 正在进行的翻译/单词解释立刻取消（并退回预扣的用量）
        self._cancel_word()
        watchdog = threading.Timer(3.0, _hard_exit)   # 保险：哪里卡住都一定退出
        watchdog.daemon = True
        watchdog.start()
        for step in (self.capture.stop, self.tray.stop, self.cache.save):
            try:
                step()
            except Exception:
                LOG.exception("退出时出错")
        self._join_workers(0.5)              # 线程都停手后再销毁窗口，避免对着已销毁的 HWND 画图
        try:
            self.bubble.destroy()
            self.root.destroy()
        except Exception:
            LOG.exception("销毁窗口时出错")

    # ------------------------------------------------------------ 主循环 ----
    def _pump(self):
        self._pump_job = None
        try:
            while True:
                if getattr(self, '_closing', False):
                    return
                event = self.events.get_nowait()
                try:
                    self._handle(event)
                except Exception:
                    LOG.exception("处理事件出错：%s", event[0])
        except queue.Empty:
            pass
        try:
            if getattr(self, "_backend_started", False) and not self.selftest:
                self._update_tip()
                floating = self.bubble.floating
                if floating is not None and self._region_selector is None and not self._region_pending:
                    floating.tick(self.enabled)
            # 兜底：气泡显示期间若某个分层窗口被系统/其它程序隐藏，定期用 Win32 状态查一次并重画。
            if self.bubble.visible:
                now = time.monotonic()
                if now - self._last_bubble_check >= 0.5:
                    self._last_bubble_check = now
                    self.bubble.repair_if_hidden()
                self.bubble.animate(now)
        except Exception:
            LOG.exception("检查气泡显示失败")
        try:
            self._pump_job = self.root.after(15, self._pump)
        except tk.TclError:
            pass                          # 窗口已经销毁（正在退出）

    def _handle(self, event):
        kind = event[0]
        if kind == "capture":
            self._on_capture(event[1], event[2])
        elif kind == "delta":
            self._on_delta(event[1], event[2])
        elif kind == "done":
            self._on_done(event[1], event[2])
        elif kind == "error":
            self._on_error(event[1], event[2])
        elif kind == "cancelled":
            self._on_cancelled(event[1])
        elif kind == "hide":
            self._on_hide(clear=event[1])
        elif kind == "reshow":
            self._on_reshow()
        elif kind == "wdelta":
            self._on_wdelta(event[1], event[2])
        elif kind == "wdone":
            self._on_wdone(event[1], event[2])
        elif kind == "werror":
            self._on_werror(event[1], event[2])
        elif kind == "wcancelled":
            self._on_wcancelled(event[1])
        elif kind == "whide":
            self._hide_word()
        elif kind == "tray":
            self._on_tray(event[1])
        elif kind == "fulltext":
            self._open_fulltext()
        elif kind == "clipboard_notice":
            self.tray.balloon("选中文字翻译", event[1])
        elif kind == "clipboard":
            self._on_clipboard(event[1], event[2])
        elif kind == "region":
            self._region_pending = False
            self._on_region(event[1])
        elif kind == "region_error":
            self._region_pending = False
            self.tray.balloon("框选截图翻译失败", self._clean_error(event[1]))

    # ------------------------------------------------------------ 监视 ----
    def _watch(self):
        """盯着鼠标：什么时候该取词、什么时候该收起气泡。"""
        still_x = still_y = None
        still_since = time.monotonic()
        probe_x = probe_y = None
        last_probe = 0.0
        last_sig = None
        last_sig_check = 0.0
        key_was_down = False
        chord_held = False
        outside_since = None
        word_outside_since = None
        while not self._stop.is_set():
            try:
                now = time.monotonic()
                x, y = winapi.cursor_pos()
                if still_x is None or abs(x - still_x) > MOVE_EPS or abs(y - still_y) > MOVE_EPS:
                    still_x, still_y, still_since = x, y, now
                    last_sig = None           # 指纹锚点换了，重新建立基准，别误判成画面变了
                own = self.bubble.over_own_ui(x, y)
                self.bubble.set_dot(x, y, self.enabled and not own and self.settings["show_dot"])

                # F9：打开 / 关闭全文窗口（暂停时也能看）
                f9_down = self._key_down(winapi.VK_F9)
                if (f9_down and not self._f9_was_down and not any(
                        self._key_down(vk) for vk in (winapi.VK_CONTROL, winapi.VK_MENU,
                                                      winapi.VK_SHIFT, 0x5B, 0x5C))):
                    self._post(("fulltext",))
                self._f9_was_down = f9_down

                # 点击操作后的鼠标还在原处，不能让下方窗口的自动取词覆盖手动结果。
                origin = getattr(self, "_manual_origin", None)
                if origin is not None and self.cur is not None and (
                        not self.enabled or own or
                        (abs(x - origin[0]) <= MOVE_EPS and abs(y - origin[1]) <= MOVE_EPS)):
                    if winapi.key_down(winapi.VK_ESCAPE) and not self._fulltext_open_flag():
                        self._post(("hide", True))
                    self._stop.wait(TICK)
                    continue

                if not self.enabled:
                    if self.cur is not None:
                        # 暂停自动取词时仍允许手动翻译。
                        if self.cur.source == "clip":
                            if winapi.key_down(winapi.VK_ESCAPE):
                                self._post(("hide", True))
                        else:
                            self._post(("hide", True))
                    if self.word is not None or self.bubble.word_visible:
                        self._post(("whide",))
                    key_was_down = False
                    self._stop.wait(TICK)
                    continue

                if self._is_excluded():
                    if self.cur is not None:
                        self._post(("hide", True))
                    if self.word is not None or self.bubble.word_visible:
                        self._post(("whide",))
                    key_was_down = False
                    self._stop.wait(TICK)
                    continue

                cfg = self.settings.data
                mode = cfg["trigger_mode"]
                word_mode = bool(cfg["show_dot"])     # 小圆点开着：鼠标下的单词也要解释
                key_down = mode == "hold" and winapi.hold_key_down(cfg["hold_key"])
                # 全局组合键与按住翻译共用修饰键，松开一半时也不能再触发取词。
                if not key_down:
                    chord_held = False
                elif self._key_down(winapi.VK_CONTROL) and any(
                        self._key_down(vk) for vk in (winapi.VK_MENU, winapi.VK_F7, winapi.VK_F8)):
                    chord_held = True
                key_down = key_down and not chord_held and not getattr(self, "_clip_busy", False)
                key_pressed = key_down and not key_was_down
                key_was_down = key_down
                moved = probe_x is None or abs(x - probe_x) > PROBE_EPS or abs(y - probe_y) > PROBE_EPS

                if own:                          # 鼠标在"原文"按钮上：什么都不做
                    outside_since = None
                    self._stop.wait(TICK)
                    continue

                if self._region_selector is not None:   # 正在框选截图：暂停取词
                    key_was_down = False
                    self._stop.wait(TICK)
                    continue

                want = False
                inside = self.cur is not None and _inside(self.cur.rect, x, y, 10)
                if mode == "hold" and key_down:
                    # 在当前段落里移动时不必反复取词（除非开着单词解释）；按下按键那一刻总是取一次
                    want = (key_pressed or (moved and (not inside or word_mode))) \
                        and now - last_probe >= HOLD_GAP
                    if not want and now - last_probe >= PROBE_GAP \
                            and now - last_sig_check >= PROBE_GAP:
                        last_sig_check = now
                        sig = winapi.region_signature(still_x, still_y)
                        if last_sig is None:
                            last_sig = sig
                        elif sig != last_sig:
                            want = True
                elif mode == "hover":
                    if now - still_since >= cfg["hover_delay_ms"] / 1000.0 \
                            and now - last_probe >= PROBE_GAP:
                        same_para = inside and self.cur is not None and self.cur.source != "clip"
                        far_from_probe = probe_x is None or abs(x - probe_x) > MOVE_EPS \
                            or abs(y - probe_y) > MOVE_EPS
                        if moved and (not same_para or (word_mode and far_from_probe)):
                            want = True
                        elif now - last_sig_check >= PROBE_GAP:
                            # 鼠标没动（或在当前段内轻移）：只有画面变了（滚动等）才重新取；
                            # 用静止锚点截指纹，微抖导致坐标变一点也不会误判
                            last_sig_check = now
                            sig = winapi.region_signature(still_x, still_y)
                            if last_sig is None:
                                last_sig = sig
                            elif sig != last_sig:
                                want = True
                if want:
                    seq = self.seq + 1
                    if self.capture.request(seq, x, y):
                        self.seq = seq
                        probe_x, probe_y, last_probe = x, y, now
                        last_sig = None           # 下次静止时重新取基准，避免重复请求

                # 鼠标离开了当前段落 → 收起气泡；又回来 → 直接显示
                # （剪贴板/选中文字翻译没有段落范围，气泡一直留到按 Esc 或翻下一段）
                if self.cur is not None:
                    if self.cur.source == "clip":
                        outside_since = None
                        if not self.shown:
                            self._post(("reshow",))
                    elif inside:
                        outside_since = None
                        if not self.shown:
                            self._post(("reshow",))
                    elif outside_since is None:
                        outside_since = now
                    elif now - outside_since > LEAVE_GRACE:
                        self._post(("hide", False))
                        outside_since = None
                    if winapi.key_down(winapi.VK_ESCAPE) and not self._fulltext_open_flag():
                        self._post(("hide", True))
                        self._post(("whide",))
                # 鼠标离开了当前单词 → 收起单词气泡
                if self.word_rect is not None:
                    if _inside(self.word_rect, x, y, 8):
                        word_outside_since = None
                    elif word_outside_since is None:
                        word_outside_since = now
                    elif now - word_outside_since > 0.12:
                        self._post(("whide",))
                        word_outside_since = None
            except Exception:
                LOG.exception("监视线程出错")
            self._stop.wait(TICK)

    # ------------------------------------------------------------ 取词 ----
    def _accept_paragraph(self, para):
        """这段文字是否值得翻译（用于决定 UIA 结果能不能用、要不要继续走 OCR）。"""
        from capture import is_translatable
        if self._is_excluded():
            return False
        return is_translatable(para.text, self.settings["target_lang"],
                               self.settings["min_words"],
                               source_lang=self.settings.get("source_lang", "自动识别"))

    def _on_capture(self, seq, result):
        if seq != self.seq:                       # 鼠标已经去别处了
            return
        if self._manual_origin is not None:
            x, y = winapi.cursor_pos()
            ox, oy = self._manual_origin
            if not self.enabled or (abs(x - ox) <= MOVE_EPS and abs(y - oy) <= MOVE_EPS):
                return
            self._manual_origin = None
        if self._is_excluded():
            LOG.debug("取词 seq=%s：当前窗口在排除列表里", seq)
            self._on_hide(clear=True)
            return
        from capture import is_translatable
        para = result.paragraph
        cx, cy = winapi.cursor_pos()
        if (para is None or not is_translatable(para.text, self.settings["target_lang"],
                                                self.settings["min_words"],
                                                source_lang=self.settings.get("source_lang", "自动识别"))
                or not _inside(para.rect, cx, cy, 10)):
            # 没有文字、已经是译文语言，或者鼠标其实不在这段的范围里
            LOG.debug("取词 seq=%s：没有可翻译的段落", seq)
            self._on_hide(clear=True)
        else:
            LOG.debug("取词 seq=%s：%s，%d 字", seq, para.source, len(para.text))
            if self.cur is not None and self.cur.text == para.text:
                if para.rect != self.cur.rect:        # 页面滚动了：高亮跟着走
                    self.cur.rect = para.rect
                    if self.shown:
                        self.bubble.update_rect(para.rect)
                if not self.shown and _inside(para.rect, cx, cy, 4):
                    self._show_current()              # 鼠标又回到这一段：直接显示
            else:
                self._start(para)
        # 单词解释：只看小圆点有没有开
        if self.settings["show_dot"]:
            self._on_word(result.word, result.sentence, result.word_rect)
        elif self.word is not None or self.bubble.word_visible:
            self._hide_word()

    def _over_limit(self, text):
        return self._over_limit_chars(len(text or ""))

    def _over_limit_chars(self, chars):
        """再翻译 chars 个字符会不会超过今日上限（已预扣、尚未结算的请求也算在内）。"""
        try:
            limit = int(self.settings.get("daily_limit_chars", 0) or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit <= 0:
            return False
        try:
            return bool(self.usage.would_exceed(limit, int(chars or 0)))
        except Exception:
            LOG.debug("检查每日限额失败", exc_info=True)
            return False

    # ------------------------------------------------------------ 用量 ----
    def _reserve_usage(self, chars_in, requests=1):
        """发出请求前先记账（预扣），取消/失败/命中缓存时再退回。返回预扣量。"""
        try:
            self.usage.add(chars_in=int(chars_in), requests=int(requests))
        except Exception:
            LOG.debug("记录用量失败", exc_info=True)
            return None
        return (int(chars_in), int(requests))

    def _refund_usage(self, charge):
        """退回预扣的用量（请求没有真正产生费用：取消、失败、命中缓存）。"""
        if not charge:
            return
        chars_in, requests = charge
        try:
            self.usage.add(chars_in=-int(chars_in), requests=-int(requests))
        except Exception:
            LOG.debug("退回用量失败", exc_info=True)

    def _take_charge(self, ts):
        charge = getattr(self, "_charge", None)
        if charge is not None and charge[0] == ts:
            self._charge = None
            return charge[1]
        return None

    def _take_wcharge(self, ts):
        charge = getattr(self, "_wcharge", None)
        if charge is not None and charge[0] == ts:
            self._wcharge = None
            return charge[1]
        return None

    def _settle_usage(self, charge, full, out):
        """按实际发生的请求结算：命中缓存全额退回；分块/回退多出来的请求补记差额；记输出字符。"""
        try:
            if charge and getattr(full, "cached", False):
                self._refund_usage(charge)          # 缓存命中：没有发请求
                return
            actual = getattr(full, "requests", None)
            if charge and isinstance(actual, int) and actual > charge[1]:
                self.usage.add(requests=actual - charge[1])
            self.usage.add(chars_out=len(out), requests=0)
        except Exception:
            LOG.debug("记录用量失败", exc_info=True)

    @staticmethod
    def _clean_error(msg):
        """气泡里的错误提示：压掉换行、限制长度，别把整段 HTML/堆栈塞进气泡。"""
        text = " ".join(str(msg or "").split())
        if not text:
            return "翻译失败"
        return text[:199] + "…" if len(text) > 200 else text     # 含省略号不超过 200 字

    def _notify_limit(self):
        today = time.strftime("%Y-%m-%d")
        if self._limit_notified != today:
            self._limit_notified = today
            try:
                self.tray.balloon("随行翻译气泡", "今日翻译用量已达上限（可在设置里调整）")
            except Exception:
                LOG.debug("托盘提示失败", exc_info=True)

    def _start(self, para):
        self._cancel_translation()
        self._prefer_model = None
        self.cur = para
        self.ts += 1
        if self._over_limit(para.text):
            self.text, self.status, self.error = "", LIMIT_TEXT, True
            self._show_current()
            self._notify_limit()
            return
        self.text, self.status, self.error = "", "翻译中…", False
        self._show_current()
        cancel = threading.Event()
        self.cancel = cancel
        self._charge = (self.ts, self._reserve_usage(len(para.text or ""), 1))
        self._spawn(self._translate_worker, (para.text, self.ts, cancel, None, False), "translate")

    def _show_current(self):
        self.shown = True
        self.bubble.show(self.cur, winapi.cursor_pos(), self.settings["show_original"],
                         self.settings["font_size"])
        self.bubble.update(self.text, self.status, self.error)

    def _on_reshow(self):
        """鼠标回到了刚才那段：不用重新取词，直接把气泡再亮出来。"""
        if self.cur is not None and not self.shown:
            self._show_current()

    def _on_hide(self, clear):
        if self.cur is None:
            return
        if clear:
            self._manual_origin = None
            self._cancel_translation()
            self.cur = None
            self.text, self.status, self.error = "", "", False
        if self.shown:
            self.shown = False
            self.bubble.hide()

    # ------------------------------------------------------------ 翻译 ----
    def _cancel_translation(self):
        if self.cancel is not None:
            self.cancel.set()
            self.cancel = None
        charge = getattr(self, "_charge", None)
        if charge is not None:
            self._charge = None
            self._refund_usage(charge[1])
        self.ts += 1                          # 已经在路上的结果一律作废（气泡不会突然冒出旧译文）

    def _translate_worker(self, text, ts, cancel, prefer_model=None, force=False):
        def on_delta(piece):
            self._post(("delta", ts, piece))
        try:
            if cancel is not None and cancel.is_set():
                from translate import Cancelled
                raise Cancelled()                 # 还没发请求就被取消了
            if self.mock:
                from translate import mock_translate
                full = mock_translate(text, on_delta, cancel)
            else:
                full = self.translator.translate(text, on_delta=on_delta, cancel=cancel,
                                                 prefer_model=prefer_model, force=force)
            self._post(("done", ts, full))
        except Exception as e:
            from translate import Cancelled, TranslateError
            if isinstance(e, Cancelled):
                self._post(("cancelled", ts))     # 通知主线程退回预扣的用量
                return
            if isinstance(e, TranslateError):
                msg = str(e)
            else:
                LOG.exception("翻译出错")
                msg = "内部错误：%s" % e
            self._post(("error", ts, msg))

    def _on_delta(self, ts, piece):
        if ts != self.ts or self.cur is None:
            return
        self.text += piece
        if self.shown and not self._render_pending:
            self._render_pending = True
            self.root.after(RENDER_GAP_MS, self._render_now)

    def _render_now(self):
        self._render_pending = False
        if self.shown and self.cur is not None:
            self.bubble.update(self.text, self.status, self.error)

    def _on_done(self, ts, full):
        charge = self._take_charge(ts)        # 过期结果对应的预扣已经在取消时退回了
        if ts != self.ts or self.cur is None:
            return
        self.text = full
        self._paused_fulltext = None
        self.error = False
        self.status = getattr(full, "model", "") or self.settings["model"]
        self._last_model = getattr(full, "model", "") or self.settings["model"]
        if self.cur.source == "ocr":
            self.status += " · 截图识别"
        out = str(full or "")
        self._settle_usage(charge, full, out)
        if self.settings.get("history_enabled", True) and out.strip():
            try:
                self.history.add(self.cur.text, out, model=self._last_model,
                                 src=self.settings.get("source_lang", "自动识别"),
                                 tgt=self.settings.get("target_lang", "简体中文"))
            except Exception:
                LOG.debug("记录翻译历史失败", exc_info=True)
        if self.shown:
            self.bubble.update(self.text, self.status, False)
        self._refresh_fulltext()

    def _on_error(self, ts, msg):
        charge = self._take_charge(ts)
        if charge:
            self._refund_usage(charge)         # 失败的请求没有产出，不计入用量
        if ts != self.ts or self.cur is None:
            return
        msg = self._clean_error(msg)
        self.text, self.status, self.error = "", msg, True
        if self.shown:
            self.bubble.update("", msg, True)
        self._refresh_fulltext()

    def _on_cancelled(self, ts):
        """翻译线程被取消（鼠标移走/换段落/退出）：退回预扣的用量。"""
        charge = self._take_charge(ts)
        if charge:
            self._refund_usage(charge)

    # ------------------------------------------------------------ 单词 ----
    def _on_word(self, word, sentence, rect):
        """鼠标下的单词变了：解释新单词。"""
        if not word:
            self._hide_word()
            return
        if word == self.word and sentence == self.word_sentence:
            self.word_rect = rect
            return
        self._cancel_word()
        self.word, self.word_sentence, self.word_rect = word, sentence, rect
        self.word_ts += 1
        chars = len(word or "") + len(sentence or "")
        if self._over_limit_chars(chars):     # 单词解释同样受每日限额约束
            self.word_text, self.word_status, self.word_error = "", LIMIT_TEXT, True
            self.bubble.show_word(word, winapi.cursor_pos(), self.settings["font_size"])
            self.bubble.update_word("", LIMIT_TEXT, True)
            self._notify_limit()
            return
        self.word_text, self.word_status, self.word_error = "", "查询中…", False
        self.bubble.show_word(word, winapi.cursor_pos(), self.settings["font_size"])
        cancel = threading.Event()
        self.word_cancel = cancel
        self._wcharge = (self.word_ts, self._reserve_usage(chars, 1))
        self._spawn(self._word_worker, (word, sentence, self.word_ts, cancel), "word")

    def _cancel_word(self):
        if self.word_cancel is not None:
            self.word_cancel.set()
            self.word_cancel = None
        charge = getattr(self, "_wcharge", None)
        if charge is not None:
            self._wcharge = None
            self._refund_usage(charge[1])

    def _hide_word(self):
        if self.word is None and not self.bubble.word_visible:
            return
        self._cancel_word()
        self.word = self.word_sentence = self.word_rect = None
        self.word_text, self.word_status, self.word_error = "", "", False
        self.bubble.hide_word()

    def _word_worker(self, word, sentence, ts, cancel):
        def on_delta(piece):
            self._post(("wdelta", ts, piece))
        try:
            if cancel is not None and cancel.is_set():
                from translate import Cancelled
                raise Cancelled()
            if self.mock:
                from translate import mock_explain_word
                full = mock_explain_word(word, sentence, on_delta, cancel)
            else:
                full = self.translator.explain_word(word, sentence, on_delta=on_delta,
                                                    cancel=cancel)
            self._post(("wdone", ts, full))
        except Exception as e:
            from translate import Cancelled, TranslateError
            if isinstance(e, Cancelled):
                self._post(("wcancelled", ts))
                return
            if isinstance(e, TranslateError):
                msg = str(e)
            else:
                LOG.exception("单词解释出错")
                msg = "内部错误：%s" % e
            self._post(("werror", ts, msg))

    def _on_wdelta(self, ts, piece):
        if ts != self.word_ts or self.word is None:
            return
        self.word_text += piece
        if not self._word_render_pending:
            self._word_render_pending = True
            self.root.after(RENDER_GAP_MS, self._render_word_now)

    def _render_word_now(self):
        self._word_render_pending = False
        if self.word is not None:
            self.bubble.update_word(self.word_text, self.word_status, self.word_error)

    def _on_wdone(self, ts, full):
        charge = self._take_wcharge(ts)
        if ts != self.word_ts or self.word is None:
            return
        self.word_text, self.word_status, self.word_error = full, "", False
        self.bubble.update_word(full, "", False)
        out = str(full or "")
        if charge is None:
            # 没有预扣记录（直接调用）：按一次请求记账
            try:
                self.usage.add(chars_in=len(self.word or "") + len(self.word_sentence or ""),
                               chars_out=len(out), requests=1)
            except Exception:
                LOG.debug("记录用量失败", exc_info=True)
        else:
            self._settle_usage(charge, full, out)
        if self.settings.get("history_enabled", True) and out.strip():
            try:
                self.vocab.add(self.word, self.word_sentence or "", out)
            except Exception:
                LOG.debug("记录生词失败", exc_info=True)

    def _on_werror(self, ts, msg):
        charge = self._take_wcharge(ts)
        if charge:
            self._refund_usage(charge)
        if ts != self.word_ts or self.word is None:
            return
        msg = self._clean_error(msg)
        self.word_text, self.word_status, self.word_error = "", msg, True
        self.bubble.update_word("", msg, True)

    def _on_wcancelled(self, ts):
        charge = self._take_wcharge(ts)
        if charge:
            self._refund_usage(charge)

    # ------------------------------------------------------------ 托盘 ----
    def _refresh_menu_state(self):
        s = self.settings.data
        self.menu_state = {
            "paused": not self.enabled, "show_float": s.get("show_float", True),
            "trigger_mode": s["trigger_mode"], "hold_key": s["hold_key"],
            "show_original": s["show_original"], "show_dot": s["show_dot"],
            "ocr_fallback": s["ocr_fallback"], "cache_to_disk": s["cache_to_disk"],
            "autostart": winapi.get_autostart(),
        }

    def _update_tip(self):
        # 手动翻译在暂停状态下也可运行，结束后回到暂停图标。
        if self._charge is not None or self._wcharge is not None:
            state = "busy"
        elif (self.shown and self.error) or (self.bubble.word_visible and self.word_error):
            state = "error"
        else:
            state = "idle" if self.enabled else "paused"
        self.tray.set_status(state)

    def _on_tray(self, cmd):
        LOG.info("托盘命令 %s", cmd)
        t = self._tray_mod
        s = self.settings
        if cmd == t.CMD_TOGGLE:
            self.enabled = not self.enabled
            # 暂停会清理悬停气泡。保留这次已完成的译文，供暂停期间用 F9 查看。
            self._paused_fulltext = None
            if not self.enabled and self.cur is not None and self.text and not self.error:
                self._paused_fulltext = (self.cur.text, self.text, self.status)
            self._update_tip()
            if self._home_dialog is not None:
                self._home_dialog.set_enabled(self.enabled)
        elif cmd == t.CMD_MODE_HOVER:
            s.update(trigger_mode="hover")
        elif cmd in (t.CMD_MODE_HOLD_LSHIFT, t.CMD_MODE_HOLD_CTRL, t.CMD_MODE_HOLD_ALT):
            key = {t.CMD_MODE_HOLD_LSHIFT: "lshift", t.CMD_MODE_HOLD_CTRL: "ctrl",
                   t.CMD_MODE_HOLD_ALT: "alt"}[cmd]
            s.update(trigger_mode="hold", hold_key=key)
        elif cmd == t.CMD_SHOW_ORIGINAL:
            self.toggle_original()
        elif cmd == t.CMD_FLOAT:
            s.set("show_float", not s.get("show_float", True))
            if self._dialog is not None and self._dialog.win.winfo_exists():
                self._dialog.v_float.set(s.get("show_float", True))
            self._sync_floating()
        elif cmd == t.CMD_DOT:
            s.set("show_dot", not s["show_dot"])
            if not s["show_dot"]:
                self._hide_word()
        elif cmd == t.CMD_OCR:
            s.set("ocr_fallback", not s["ocr_fallback"])
        elif cmd == t.CMD_CACHE:
            self.set_cache_to_disk(not s["cache_to_disk"])
        elif cmd == t.CMD_LANG:
            self.open_language_packs()
            return
        elif cmd == t.CMD_SETTINGS:
            self.open_settings()
        elif cmd == t.CMD_HOME:
            self.open_home()
            return
        elif cmd == getattr(t, "CMD_TRANSLATE_CLIP", -1):
            self._translate_clipboard()
            return
        elif cmd == getattr(t, "CMD_CAPTURE_REGION", -1):
            self._start_region()
            return
        elif cmd == getattr(t, "CMD_HISTORY", -1):
            self.open_history()
            return
        elif cmd == t.CMD_AUTOSTART:
            try:
                enable = not winapi.get_autostart()
                winapi.set_autostart(enable, os.path.abspath(__file__))
                s.set("autostart", enable)
            except OSError as e:
                LOG.warning("设置开机自启失败：%r", e)
        elif cmd == t.CMD_QUIT:
            self.quit()
            return
        self._refresh_menu_state()

    def toggle_original(self):
        """气泡右上角的"原文"按钮（也在托盘菜单里）。选择会被记住。"""
        value = not self.settings["show_original"]
        self.settings.set("show_original", value)
        self._refresh_menu_state()
        if self.cur is not None:
            self.bubble.set_show_original(value)

    def copy_translation(self):
        """气泡上的「复制」按钮：把当前译文放进剪贴板。"""
        text = self.text
        if not text:
            self.tray.balloon("随行翻译气泡", "当前没有可复制的译文。")
            return
        ok = winapi.set_clipboard_text(text)
        if not ok:
            self.tray.balloon("随行翻译气泡", "复制失败：剪贴板被其它程序占用，请再点一次。")
            return
        self.bubble.set_copied(True)
        if self._copied_job is not None:
            try:
                self.root.after_cancel(self._copied_job)
            except tk.TclError:
                pass
        try:
            self._copied_job = self.root.after(1500, self._reset_copied)
        except tk.TclError:
            self._copied_job = None

    def _reset_copied(self):
        self._copied_job = None
        self.bubble.set_copied(False)

    def copy_original(self):
        """气泡上的「复制原文」按钮。"""
        text = self.cur.text if self.cur is not None else ""
        if not text:
            self.tray.balloon("随行翻译气泡", "当前没有可复制的原文。")
            return
        if not winapi.set_clipboard_text(text):
            self.tray.balloon("随行翻译气泡", "复制失败：剪贴板被其它程序占用，请再点一次。")
            return
        self.tray.balloon("随行翻译气泡", "已复制原文：" + str(text)[:40].replace("\n", " "))

    def _restart_translation(self, prefer_model=None):
        para = self.cur
        if para is None:
            return
        self._cancel_translation()
        self.ts += 1
        ts = self.ts
        self._prefer_model = prefer_model
        self.text, self.error = "", False
        self.status = ("翻译中…（%s）" % prefer_model) if prefer_model else "翻译中…"
        if self.shown:
            self.bubble.update(self.text, self.status, self.error)
        cancel = threading.Event()
        self.cancel = cancel
        self._charge = (ts, self._reserve_usage(len(para.text or ""), 1))
        self._spawn(self._translate_worker, (para.text, ts, cancel, prefer_model, True), "translate")

    def retry_translation(self):
        """气泡上的「重试」按钮：跳过缓存重新翻译当前段落。"""
        if self.cur is None:
            self.tray.balloon("随行翻译气泡", "当前没有可重试的段落。")
            return
        if self._over_limit(self.cur.text):
            self.text, self.status, self.error = "", LIMIT_TEXT, True
            if self.shown:
                self.bubble.update("", self.status, True)
            self._notify_limit()
            return
        self._restart_translation(self._prefer_model)

    def alternate_model(self):
        """气泡上的「换模型」按钮：在已配置的模型之间轮换重译。"""
        para = self.cur
        if para is None:
            self.tray.balloon("随行翻译气泡", "当前没有可换模型的段落。")
            return
        if self._over_limit(para.text):
            self.text, self.status, self.error = "", LIMIT_TEXT, True
            if self.shown:
                self.bubble.update("", self.status, True)
            self._notify_limit()
            return
        from translate import model_candidates
        models = model_candidates(self.settings.data)
        if len(models) < 2:
            self.tray.balloon("没有备用模型", "在设置里勾选或添加多个模型后，才能用「换模型」。")
            return
        current = self._last_model or self.settings.get("model", "")
        idx = models.index(current) + 1 if current in models else 0
        if idx >= len(models):
            idx = 0
        nxt = models[idx]
        if nxt == current:
            nxt = models[(idx + 1) % len(models)]
        self._restart_translation(nxt)

    def _start_region(self):
        """从主页或托盘框选一块区域截图识别并翻译。"""
        if self._is_excluded():
            self.tray.balloon("随行翻译气泡", "当前窗口在排除列表里，不翻译。")
            return
        if self._region_selector is not None:
            try:
                if self._region_selector.alive():
                    self._region_selector.close()
                    self._region_selector = None
                    return
            except Exception:
                pass
            self._region_selector = None
        if getattr(self, "_region_pending", False):
            return
        from dialogs import RegionSelector
        if getattr(self.bubble, "floating", None) is not None:
            self.bubble.floating.hide()
        try:
            self._region_selector = RegionSelector(self.root, self._on_region_selected,
                                                   on_cancel=self._on_region_cancel)
        except Exception as e:
            LOG.exception("打开框选截图失败")
            self._region_selector = None
            self.tray.balloon("框选截图翻译失败", str(e)[:200])

    def _on_region_cancel(self):
        self._region_selector = None

    def _on_region_selected(self, rect):
        self._region_pending = True
        self._region_selector = None
        LOG.info("框选区域 %s，开始识别", rect)
        self._spawn(self._region_worker, (rect,), "region")

    def _region_worker(self, rect):
        try:
            from capture import read_region
            result = read_region(rect, effective_ocr_lang(self.settings), accept=None)
            self._post(("region", result))
        except Exception as e:
            LOG.exception("框选截图识别失败")
            self._post(("region_error", str(e)))

    def _on_region(self, result):
        para = getattr(result, "paragraph", None)
        if para is None or len((para.text or "").strip()) < 2:
            self.tray.balloon("随行翻译气泡", "框选区域里没有识别到文字。")
            return
        self._manual_origin = winapi.cursor_pos()
        self._start(para)

    def open_history(self):
        from dialogs import HistoryDialog
        if self._history_dialog is not None:
            try:
                if self._history_dialog.alive():
                    self._history_dialog.lift()
                    return
            except Exception:
                pass
            self._history_dialog = None
        try:
            self._history_dialog = HistoryDialog(self.root, self.history, self.vocab)
        except Exception:
            LOG.exception("打开翻译历史窗口失败")

    def _clear_cache(self):
        try:
            self.cache.clear()
        except Exception:
            LOG.exception("清空缓存失败")
            return
        self.tray.balloon("随行翻译气泡", "缓存已清空")

    def _reset_usage(self):
        try:
            self.usage.reset_today()
        except Exception:
            LOG.exception("重置今日用量失败")
            return
        self._limit_notified = ""           # 重置后再次超限要重新提示
        self.tray.balloon("随行翻译气泡", "今日用量统计已重置")

    def _fulltext_alive(self):
        dlg = self._fulltext_dialog
        if dlg is None:
            return False
        if dlg.alive():
            return True
        self._fulltext_dialog = None
        self._fulltext_open = False
        return False

    def _fulltext_open_flag(self):
        """给监视线程用：不碰 Tk，只读一个布尔量。"""
        return bool(getattr(self, "_fulltext_open", False))

    def _open_fulltext(self):
        """F9：开关全文窗口。已经开着就关掉，没开就用最近一次翻译打开。"""
        if self._fulltext_alive():
            self._fulltext_dialog.close()
            self._fulltext_dialog = None
            self._fulltext_open = False
            return
        original = self.cur.text if self.cur is not None else ""
        translation = self.text
        model = self.status
        if not original and not translation and getattr(self, '_paused_fulltext', None):
            original, translation, model = self._paused_fulltext
        if not original and not translation:
            self.tray.balloon("随行翻译气泡", "当前没有可查看的译文。")
            return
        status = "模型：%s" % model if model else ""
        from dialogs import FullTextDialog
        self._fulltext_open = True
        self._fulltext_dialog = FullTextDialog(self.root, original, translation, status,
                                               on_close=self._on_fulltext_closed)

    def _on_fulltext_closed(self):
        self._fulltext_dialog = None
        self._fulltext_open = False

    def _refresh_fulltext(self):
        """全文窗口开着的时候，译文更新了就顺手刷新它。"""
        if not self._fulltext_alive():
            return
        original = self.cur.text if self.cur is not None else ""
        status = "模型：%s" % self.status if self.status else ""
        try:
            self._fulltext_dialog.update_text(original, self.text, status)
        except tk.TclError:
            self._fulltext_dialog = None
            self._fulltext_open = False

    def _key_down(self, vk):
        fn = getattr(winapi, "key_down", None)
        if fn is None:
            return False
        return bool(fn(vk))

    def _is_excluded(self):
        """当前前台窗口是否在排除列表里（按进程名或窗口标题关键词）。"""
        apps = self.settings.data.get("exclude_apps") or []
        words = self.settings.data.get("exclude_title_keywords") or []
        if not apps and not words:
            return False
        try:
            info = winapi.foreground_info()
        except Exception:
            LOG.debug("查询前台窗口失败", exc_info=True)
            return False
        return is_excluded(info, apps, words)

    def _translate_clipboard(self):
        """从托盘翻译选中文字，没有选中就用剪贴板内容。"""
        if self._is_excluded():
            self.tray.balloon("随行翻译气泡", "当前窗口在排除列表里，不翻译。")
            return
        if self._clip_busy:
            return
        foreground = winapi.foreground_info()[0]
        self._clip_busy = True
        self._spawn(self._clipboard_worker, (foreground,), "clipboard")

    def _clipboard_worker(self, foreground=None):
        """后台线程：模拟 Ctrl+C，读剪贴板，把结果丢回主线程。"""
        previous = ""
        text = ""
        try:
            # 不能带着 Ctrl/Alt/Shift 注入复制，也不能向切换后的窗口发按键。
            if not winapi.wait_hotkey_released(timeout=1.5):
                self._post(("clipboard_notice", "请松开快捷键后重试。"))
                return
            if getattr(self, "_closing", False):
                return
            if foreground is not None and (
                    not foreground or winapi.foreground_info()[0] != foreground or self._is_excluded()):
                self._post(("clipboard_notice", "前台窗口已变化或被排除，本次未取词。"))
                return
            previous = winapi.get_clipboard_text() or ""
            sent = winapi.send_ctrl_c()
            deadline = time.monotonic() + (0.45 if sent else 0)
            while time.monotonic() < deadline:
                time.sleep(0.015)
                current = winapi.get_clipboard_text() or ""
                if current and current != previous:
                    text = current
                    break
            if not text:
                text = previous
        except Exception:
            LOG.exception("读取剪贴板/选中文字失败")
        finally:
            self._clip_busy = False
        self._post(("clipboard", text, previous))

    def _on_clipboard(self, text, previous=""):
        copied = text or ""
        text = copied.strip()
        if not text:
            self.tray.balloon("随行翻译气泡", "剪贴板里没有文字，也没有选中的文字。")
            return
        from capture import Paragraph
        x, y = winapi.cursor_pos()
        self._manual_origin = (x, y)
        para = Paragraph(text, (x, y, x + 1, y + 1), "clip")
        LOG.info("翻译剪贴板/选中文字：%d 字", len(text))
        self._start(para)
        if previous and previous != copied:
            # 模拟 Ctrl+C 覆盖了剪贴板：稍后把用户原来的内容还回去
            def restore():
                if winapi.get_clipboard_text() == copied:
                    winapi.set_clipboard_text(previous)
            try:
                self.root.after(600, restore)
            except tk.TclError:
                pass

    def set_cache_to_disk(self, enable):
        """开关"译文存到硬盘"。关掉时删除已存的文件。"""
        self.settings.set("cache_to_disk", enable)
        self.cache.set_persist(enable)
        self._refresh_menu_state()

    def open_language_packs(self):
        from dialogs import LanguagePackDialog
        if self._lang_dialog is not None:
            try:
                if self._lang_dialog.win.winfo_exists():
                    self._lang_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._lang_dialog = LanguagePackDialog(self.root, self.settings,
                                              self.capture.invalidate_ocr)

    def open_home(self, startup=False):
        from dialogs import HomeDialog
        if self._home_dialog is not None:
            try:
                if self._home_dialog.win.winfo_exists():
                    self._home_dialog.win.deiconify()
                    self._home_dialog.win.lift()
                    self._home_dialog.win.focus_force()
                    return
            except tk.TclError:
                pass
        self._home_dialog = HomeDialog(
            self.root, self.settings, self._on_home_start,
            on_settings=lambda: self.open_settings(first_run=not self._configured()),
            on_exit=self.quit, startup=startup, enabled=self.enabled,
            on_toggle=lambda: self._on_tray(self._tray_mod.CMD_TOGGLE),
            on_translate=self._home_translate,
            on_shortcuts=lambda: self.open_settings(category='actions'),
            hotkey_labels=self._hotkey_snapshot())

    def _home_translate(self, action, source, target):
        """主页直接翻译已复制文字或截图，成功时由主页关闭窗口。"""
        if not self.mock and not self._configured():
            self.open_settings(first_run=True)
            return "请先配置翻译服务。"
        if self._is_excluded():
            return "当前窗口在排除列表里，不翻译。"
        if action == "clipboard":
            text = winapi.get_clipboard_text()
            if not text or not text.strip():
                return "剪贴板里没有可读取的文字，请先复制文字再试。"
        elif action != "region":
            raise ValueError(action)
        self._apply_languages(source, target)
        self._begin_backend(show_first_run=False)

        def run():
            if self._closing:
                return
            if action == "region":
                self._start_region()
            elif self._is_excluded():
                self.tray.balloon("随行翻译气泡", "当前窗口在排除列表里，不翻译。")
            else:
                self._on_clipboard(text)

        # 等主页退场，避免截到主页，也让排除检查作用于恢复的前台窗口。
        self.root.after(150, run)

    def _on_home_start(self, source, target):
        self._apply_languages(source, target)
        if not self._backend_started:
            self._begin_backend(show_first_run=True)

    def _apply_languages(self, source, target):
        new_langs = (source, target)
        if new_langs == self._langs:
            return
        self._langs = new_langs
        self.settings.update(source_lang=source, target_lang=target)
        cap = getattr(self, "capture", None)
        if cap is not None:
            cap.invalidate_ocr()
        self._on_hide(clear=True)
        self._hide_word()
        self._refresh_menu_state()
        if self._backend_started:
            self._update_tip()

    def _hotkey_snapshot(self):
        """None 表示尚未进入托盘；空的按键标签表示注册失败。"""
        if not getattr(self, "_backend_started", False):
            return None
        return dict(self.tray.hotkey_labels)

    def open_settings(self, first_run=False, category=None):
        from dialogs import SettingsDialog
        if self._dialog is not None:
            try:
                if self._dialog.win.winfo_exists():
                    if category:
                        self._dialog._scroll_to_setting(category)
                    if self._dialog.win.state() == 'iconic':
                        self._dialog.win.deiconify()
                    self._dialog.win.lift()
                    self._dialog.win.focus_force()
                    return
            except tk.TclError:
                pass
        self._dialog = SettingsDialog(self.root, self.settings, self._on_settings_saved,
                                      os.path.abspath(__file__), first_run=first_run,
                                      on_ocr_changed=self.capture.invalidate_ocr,
                                      cache=self.cache, usage=self.usage,
                                      on_cache_clear=self._clear_cache,
                                      on_usage_reset=self._reset_usage,
                                      hotkey_labels=self._hotkey_snapshot(),
                                      category=category or 'provider')

    def _on_settings_saved(self):
        import bubble as bubble_mod
        bubble_mod.configure(theme=self.settings.get("theme", "light"),
                             font_family=self.settings.get("font_family", "微软雅黑"),
                             width=self.settings.get("bubble_width", 430),
                             side=self.settings.get("bubble_side", "auto"))
        self._apply_languages(self.settings.get("source_lang", "自动识别"),
                              self.settings.get("target_lang", "简体中文"))
        if self._home_dialog is not None:
            try:
                if self._home_dialog.win.winfo_exists():
                    self._home_dialog.refresh_from_settings()
            except tk.TclError:
                pass
        self._sync_floating()
        self.cache.set_persist(bool(self.settings["cache_to_disk"]))
        self.capture.invalidate_ocr()
        self._refresh_menu_state()
        self._update_tip()


# ---------------------------------------------------------------- 入口 ----
def setup_logging(path, verbose):
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger("transbubble")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(handler)


def probe(x, y):
    """命令行取词：打印鼠标位置下的段落和单词，方便排查"为什么没反应"。"""
    from capture import Capture, OcrReader, UiaReader, is_translatable, usable_capture
    accept = lambda para: is_translatable(para.text)
    result = Capture()
    try:
        result = UiaReader().read(x, y)
        up = result.paragraph
        print("读控件文字：", ("取到了（值得翻译：%s）" % is_translatable(up.text))
              if up is not None else "没读到")
    except Exception as e:
        print("读控件文字失败：", e)
    if not usable_capture(result, x, y, accept):
        try:
            ocr_result = OcrReader().read(x, y, accept=accept)
            print("截图识别：", "取到了" if ocr_result.paragraph else "没取到")
            if ocr_result.paragraph is not None or result.paragraph is None:
                result = ocr_result
        except Exception as e:
            print("截图识别失败：", e)
    para = result.paragraph
    if para is None:
        print("这个位置没有可翻译的文字。")
    else:
        print("来源：%s  范围：%s  值得翻译：%s" % (
            para.source, para.rect, is_translatable(para.text)))
        print("-" * 60)
        print(para.text)
        print("-" * 60)
    if result.word:
        print("单词：%s   范围：%s" % (result.word, result.word_rect))
        print("句子：%s" % (result.sentence or "（没找到）"))
    else:
        print("单词：没有")


def selftest(app):
    """--selftest：把界面、托盘、取词、识别都过一遍，结果写进日志后退出。"""
    ok = True
    try:
        import ocrlang
        from capture import OcrReader, UiaReader
        x, y = winapi.cursor_pos()
        result = UiaReader().read(x, y)
        LOG.info("自检：读控件文字 %s", "取到了" if result.paragraph else "没读到（当前鼠标位置没有文字）")
        LOG.info("自检：识别引擎 %s", OcrReader().describe())
        try:
            installed = ocrlang.installed_names()
            summary = ocrlang.installed_summary()
        except Exception as e:
            installed, summary = set(), "检测失败（%s）" % e
        LOG.info("自检：识别语言库 %d 个包，已安装 %d 个（%s），搜索日文 %d 项",
                 len(ocrlang.PACKS), len(installed), summary,
                 len(ocrlang.packs_in_category("全部", "日文")))
        if len(ocrlang.PACKS) != 35 or not ocrlang.packs_in_category("全部", "日文"):
            ok = False
            LOG.error("自检：语言库清单或搜索异常")
        from sea_salt import logo
        for dark in (False, True):
            logo(16, dark)
            logo(44, dark)
        if app.mock:
            frames = app.tray.loaded_icons()
            expected = {"idle", "paused", "error"} | {
                f"busy-{i:02d}" for i in range(app._tray_mod.FRAME_COUNT)}
            LOG.info("自检：托盘有效图标 %d/%d", len(frames), len(expected))
            if expected - frames:
                ok = False
                LOG.error("托盘图标未加载：%s", sorted(expected - frames))
        LOG.info("自检：气泡 %s，缓存 %d 条", "正常" if app.bubble is not None else "异常",
                 len(app.cache._items))
        LOG.info("自检：历史 %d 条，生词 %d 条，今日用量 %s",
                 len(app.history), len(app.vocab), app.usage.today())
    except Exception:
        ok = False
        LOG.exception("自检失败")
    result = "SELFTEST OK" if ok else "SELFTEST FAILED"
    LOG.info(result)
    print(result)
    app.quit()


def main():
    ap = argparse.ArgumentParser(description="随行翻译气泡")
    ap.add_argument("--config", help="配置文件路径（默认是程序旁边的 settings.json）")
    ap.add_argument("--mock", action="store_true", help="不联网，用假译文调试界面")
    ap.add_argument("--probe", nargs=2, type=int, metavar=("X", "Y"), help="只取一次词并打印")
    ap.add_argument("--selftest", action="store_true", help="启动几秒、试一遍取词后自动退出")
    ap.add_argument("--verbose", action="store_true", help="日志更详细")
    ap.add_argument("--version", action="version", version="TransBubble " + VERSION)
    args = ap.parse_args()

    winapi.enable_dpi_awareness()
    if args.probe:
        probe(*args.probe)
        return

    from config import Settings
    settings = Settings(args.config)
    try:
        setup_logging(os.path.join(os.path.dirname(settings.path), "trans_bubble.log"), args.verbose)
    except OSError:
        pass
    if not winapi.acquire_single_instance():
        if not args.selftest:                   # 自检时不弹窗，免得打扰正在用的实例
            messagebox.showinfo("随行翻译气泡", "已经在运行了（看右下角的托盘图标）。")
        return
    LOG.info("启动 TransBubble %s%s", VERSION, "（模拟模式）" if args.mock else "")
    root = tk.Tk()
    root.withdraw()
    try:
        root.iconbitmap(default=resource_path("bubble.ico"))
    except tk.TclError:
        LOG.debug("未能加载窗口图标", exc_info=True)
    app = App(root, settings, mock=args.mock, selftest=args.selftest)
    app.start()
    if args.selftest:
        # 离线打包自检同时验证托盘帧在单文件资源目录中可用。
        if args.mock:
            for delay, status in ((60, "paused"), (310, "busy"), (2310, "error"), (2600, "idle")):
                root.after(delay, app.tray.set_status, status)
        root.after(3000, lambda: selftest(app))
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        app.cache.save()
        LOG.info("退出")


if __name__ == "__main__":
    main()
