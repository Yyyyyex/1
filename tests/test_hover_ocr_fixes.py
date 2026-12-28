# -*- coding: utf-8 -*-
"""悬停触发和 OCR 多语言自动选择的回归测试。运行：python -m unittest discover -s tests"""
import os
import itertools
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import capture
import ocrlang
import trans_bubble
import winapi


class OcrMappingTests(unittest.TestCase):
    def test_language_mapping_and_preference(self):
        self.assertEqual(ocrlang.pack_names_for_language("Français"), ("fr-FR", "fr-CA"))
        self.assertEqual(ocrlang.pack_language("zh-TW"), "繁体中文")
        self.assertEqual(ocrlang.pack_language("en-GB"), "English")
        self.assertEqual(ocrlang.preferred_pack_for_language("Français", {"fr-CA", "fr-FR"}), "fr-FR")
        self.assertEqual(ocrlang.preferred_pack_for_language("Français", {"fr-CA"}), "fr-CA")
        self.assertIsNone(ocrlang.preferred_pack_for_language("Français", set()))
        self.assertEqual(ocrlang.preferred_pack_for_language("繁体中文", {"zh-CN", "zh-TW"}), "zh-TW")
        self.assertEqual(ocrlang.preferred_pack_for_language("Українська", {"ru-RU"}), "ru-RU")
        self.assertIsNone(ocrlang.preferred_pack_for_language("ไทย", set(ocrlang.PACK_BY_NAME)))

    def test_han_hints_are_disjoint(self):
        self.assertTrue(ocrlang.HAN_TRADITIONAL)
        self.assertTrue(ocrlang.HAN_SIMPLIFIED)
        self.assertFalse(ocrlang.HAN_TRADITIONAL & ocrlang.HAN_SIMPLIFIED)

    def test_auto_pack_names_preferred_order_and_fallback(self):
        all_tags = [t for p in ocrlang.PACKS for t in p.tags]
        self.assertEqual(ocrlang.auto_pack_names(all_tags),
                         ["en-US", "ja-JP", "zh-CN", "ko-KR", "ru-RU", "ar-SA", "el-GR"])
        subset = ["en-GB", "fr-FR", "ja-JP", "zh-Hant-TW", "ko-KR",
                  "bg-BG", "ru-RU", "ar-SA", "el-GR"]
        self.assertEqual(ocrlang.auto_pack_names(subset),
                         ["en-GB", "ja-JP", "zh-TW", "ko-KR", "ru-RU", "ar-SA", "el-GR"])
        self.assertEqual(ocrlang.auto_pack_names(["fr-FR"]), ["fr-FR"])


class EffectiveOcrLangTests(unittest.TestCase):
    def test_fixed_pack_wins(self):
        self.assertEqual(trans_bubble.effective_ocr_lang(
            {"ocr_lang": "fr-FR", "source_lang": "日本語"}, installed={"fr-FR", "ja-JP"}), "fr-FR")

    def test_auto_uses_source_language_pack(self):
        settings = {"ocr_lang": "auto", "source_lang": "Français"}
        self.assertEqual(trans_bubble.effective_ocr_lang(settings, installed={"fr-FR"}), "fr-FR")
        self.assertEqual(trans_bubble.effective_ocr_lang(settings, installed=set()), "auto")
        self.assertEqual(trans_bubble.effective_ocr_lang(
            {"ocr_lang": "auto", "source_lang": "繁体中文"}, installed={"zh-TW"}), "zh-TW")

    def test_auto_with_auto_source_stays_auto(self):
        self.assertEqual(trans_bubble.effective_ocr_lang(
            {"ocr_lang": "auto", "source_lang": "自动识别"}, installed={"fr-FR"}), "auto")
        self.assertEqual(trans_bubble.effective_ocr_lang(
            {"ocr_lang": "auto", "source_lang": "ไทย"}, installed=set(ocrlang.PACK_BY_NAME)), "auto")


class FakeOcrReader(capture.OcrReader):
    def __init__(self, packs, outputs, requested="auto"):
        super().__init__(requested)
        self.packs = list(packs)
        self.outputs = outputs
        self.calls = []

    def _pack_names(self):
        return list(self.packs)

    def _engine_for(self, pack_name):
        return "engine:" + pack_name

    def _recognize(self, engine, image):
        name = engine.split(":", 1)[1]
        self.calls.append(name)
        text = self.outputs.get(name, "")
        if not text:
            return []
        return [(text, 0, 0, 100, 20, [])]

    def _recognize_batch(self, pairs, image):
        # 测试里按顺序调用，保持 calls 顺序可断言；真实实现是 asyncio.gather 并发
        out = []
        for name, engine in pairs:
            try:
                out.append((name, list(self._recognize(engine, image))))
            except Exception:
                pass
        return out


ALL_PACKS = set(ocrlang.PACK_BY_NAME)
FULL_ORDER = ["en-US", "ja-JP", "zh-CN", "ko-KR", "ru-RU", "ar-SA", "el-GR"]


class OcrSelectionTests(unittest.TestCase):
    def _run(self, reader):
        with mock.patch.object(ocrlang, "installed_names",
                               lambda *a, **k: set(reader.packs) | ALL_PACKS):
            out = reader._recognize_best(object())
        return out

    def test_english_early_exit(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "The quick brown fox jumps over the lazy dog."})
        out = self._run(r)
        self.assertEqual(r.calls, ["en-US"])
        self.assertEqual(r.lang, "en-US")
        self.assertIn("quick brown fox", out[0][0])

    def test_french_retries_native_pack(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "L'été Paris est trés agréable pour les touristes étrangers.",
            "fr-FR": "L'été à Paris est très agréable pour les touristes étrangers.",
        })
        self._run(r)
        self.assertEqual(r.calls, ["en-US", "fr-FR"])
        self.assertEqual(r.lang, "fr-FR")

    def test_spanish_retries_native_pack(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "El niho pequeäo camina por la calle con su perro marron.",
            "es-ES": "El niño pequeño camina por la calle con su perro marrón.",
        })
        self._run(r)
        self.assertEqual(r.calls, ["en-US", "es-ES"])
        self.assertEqual(r.lang, "es-ES")

    def test_polish_retries_native_pack(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "Maty chtopiec idzie ulica z psem i bardzo lubi te ksiqZke.",
            "pl-PL": "Mały chłopiec idzie ulicą z psem i bardzo lubi tę książkę.",
        })
        self._run(r)
        self.assertEqual(r.calls, ["en-US", "pl-PL"])
        self.assertEqual(r.lang, "pl-PL")

    def test_greek_beats_latin_and_cyrillic_transliteration(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "AUTh Eival Pla öOKlPCIOTlKh Trapdypaqog Yla ptTdqpaon.",
            "ru-RU": "Аитђ Eiva• кла боюџаоткђ ую ptTd(.ppaon.",
            "el-GR": "Αυτή είναι μια δοκιμαστική παράγραφος για μετάφραση.",
        })
        self._run(r)
        self.assertEqual(r.lang, "el-GR")
        self.assertEqual(r.calls[-1], "el-GR")

    def test_ukrainian_uses_russian_cyrillic_pack(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": '14e TeCTOBL,1V1 a63au YKpäiHcbKöi MOB" Ta nepemaay.',
            "ru-RU": "Це тестовий абзац для української мови та перекладу.",
        })
        self._run(r)
        self.assertEqual(r.lang, "ru-RU")
        self.assertIn("ru-RU", r.calls)

    def test_russian_native_result(self):
        r = FakeOcrReader(["en-US", "ru-RU"], {
            "en-US": "OTO TeCTOBblVl a63au Ann npoBepKY1 pyccKoro 93blKa nepeBoaa.",
            "ru-RU": "Это тестовый абзац для проверки русского языка и перевода.",
        })
        self._run(r)
        self.assertEqual(r.lang, "ru-RU")

    def test_simplified_chinese_stops_at_first_han_pack(self):
        r = FakeOcrReader(["zh-CN", "zh-TW"], {
            "zh-CN": "这 是 一 个 用 于 测 试 截 图 识 别 和 翻 译 的 简 体 中 文 段 落 。",
            "zh-TW": "這 是 一 個 用 於 測 試 截 圖 識 別 和 翻 譯 的 簡 體 中 文 段 落 。",
        })
        self._run(r)
        self.assertEqual(r.calls, ["zh-CN"])
        self.assertEqual(r.lang, "zh-CN")

    def test_traditional_chinese_retries_zh_tw(self):
        r = FakeOcrReader(["zh-CN", "zh-TW"], {
            "zh-CN": "這 是 一 個 用 於 測 試 截 圖 識 别 和 翻 譯 的 繁 中 文 段 落 。",
            "zh-TW": "這 是 一 個 用 於 測 試 截 圖 識 別 和 翻 譯 的 繁 體 中 文 段 落 。",
        })
        self._run(r)
        self.assertEqual(r.calls, ["zh-CN", "zh-TW"])
        self.assertEqual(r.lang, "zh-TW")

    def test_korean_not_captured_by_japanese_or_chinese(self):
        r = FakeOcrReader(["en-US", "ja-JP", "zh-CN", "ko-KR"], {
            "en-US": "0 74 _Q AEd14",
            "ja-JP": "ヨ 引 熨 入 ト 曰 ヱ ト 朝 号 E 引 △ 旦 古 ト 刀 旱 ト 号",
            "zh-CN": "彐 引 樊 人 h 卫 朝 巪 号 旦 鈄 刁 罟 凵 匚",
            "ko-KR": "이것은 스크린샷 문자 인식과 번역을 테스트하기 위한 한국어 문단입니다.",
        })
        self._run(r)
        self.assertEqual(r.lang, "ko-KR")
        self.assertIn("ko-KR", r.calls)

    def test_japanese_with_hiragana_stops_early(self):
        r = FakeOcrReader(["ja-JP", "zh-CN", "ko-KR"], {
            "ja-JP": "これはスクリーンショットの文字認識と翻訳をテストするための日本語の段落です。",
            "zh-CN": "乙 机 只 夕 丿 一 丿 头 彐 、 丿 卜 文 字 認 識 匕 翻 訊 亍",
            "ko-KR": "二札6次久夕 -2 수/ 크 년/ 卜 7)文字認言哉匕翻言尺춘굿久 卜才石尹t動7)日本",
        })
        self._run(r)
        self.assertEqual(r.calls, ["ja-JP"])
        self.assertEqual(r.lang, "ja-JP")

    def test_fixed_pack_only_runs_one_engine(self):
        r = FakeOcrReader(["fr-FR"], {
            "fr-FR": "The quick brown fox jumps over the lazy dog."}, requested="fr-FR")
        self._run(r)
        self.assertEqual(r.calls, ["fr-FR"])
        self.assertEqual(r.lang, "fr-FR")


    def test_korean_with_sparse_hiragana_not_accepted_as_japanese(self):
        ja_noise = "ヨ引熨入ト曰ヱト朝号引旦古ト刀旱ト号" * 4 + "のの"
        ko_text = "이것은 스크린샷 문자 인식과 번역을 테스트하기 위한 한국어 문단입니다. " * 2
        r = FakeOcrReader(["en-US", "ja-JP", "zh-CN", "ko-KR"], {
            "en-US": "0 74 _Q AEd14",
            "ja-JP": ja_noise,
            "zh-CN": "彐 引 樊 人 h 卫 朝 巪 号 旦 鈄 刁 罟 凵 匚",
            "ko-KR": ko_text,
        })
        self._run(r)
        self.assertEqual(r.lang, "ko-KR")
        self.assertIn("ja-JP", r.calls)
        self.assertIn("ko-KR", r.calls)

    def test_credibility_rejects_misfired_kana_and_cyrillic(self):
        self.assertFalse(capture._pack_result_credible(
            "ja-JP", "ヨ引熨入ト曰ヱト朝号引旦古ト刀旱ト号" * 4 + "のの"))
        self.assertFalse(capture._pack_result_credible(
            "ru-RU", "Аитђ Eiva• кла боюџаоткђ ую ptTd(.ppaon."))
        self.assertTrue(capture._pack_result_credible(
            "el-GR", "Αυτή είναι μια δοκιμαστική παράγραφος για μετάφραση."))
        self.assertTrue(capture._pack_result_credible(
            "ja-JP", "これはスクリーンショットの文字認識と翻訳をテストするための日本語の段落です。"))

    def test_russian_not_misled_by_french_guess_from_english_transliteration(self):
        en_garbage = "OTO TeCTOBblVl a63au a63au a63au a63au"
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": en_garbage,
            "fr-FR": en_garbage,
            "ru-RU": "Это тестовый абзац для проверки русского языка и перевода.",
        })
        self._run(r)
        self.assertEqual(r.lang, "ru-RU")
        self.assertEqual(r.calls[:2], ["en-US", "fr-FR"])
        self.assertIn("ru-RU", r.calls)

    def test_last_pack_fast_path_reuses_previous_pack(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "0 74 _Q AEd14",
            "ru-RU": "Это тестовый абзац для проверки русского языка и перевода.",
        })
        self._run(r)
        self.assertEqual(r.lang, "ru-RU")
        r.calls.clear()
        out = self._run(r)
        self.assertEqual(r.calls, ["ru-RU"])
        self.assertEqual(r.lang, "ru-RU")
        self.assertIn("тестовый", out[0][0])

    def test_last_pack_falls_back_and_retries_french_when_language_changes(self):
        r = FakeOcrReader(FULL_ORDER, {
            "en-US": "0 74 _Q AEd14",
            "ru-RU": "Это тестовый абзац для проверки русского языка и перевода.",
        })
        self._run(r)
        r.outputs["ru-RU"] = "0 74 _Q AEd14"
        r.outputs["en-US"] = "L'été Paris est trés agréable pour les touristes étrangers."
        r.outputs["fr-FR"] = "L'été à Paris est très agréable pour les touristes étrangers."
        r.calls.clear()
        self._run(r)
        self.assertEqual(r.lang, "fr-FR")
        self.assertIn("fr-FR", r.calls)

    def test_mangled_spanish_from_english_pack_still_tries_spanish_pack(self):
        r = FakeOcrReader(["en-US", "ja-JP", "zh-CN", "ko-KR", "ru-RU", "ar-SA", "el-GR", "es-ES"], {
            "en-US": "EI niho pequefio camina por Ia calle con su perro marron mientras Ia gente habla tranquilamente en Ia plaza.",
            "es-ES": "El niño pequeño camina por la calle con su perro marrón mientras la gente habla tranquilamente en la plaza.",
        })
        self._run(r)
        self.assertEqual(r.lang, "es-ES")
        self.assertEqual(r.calls[:2], ["en-US", "es-ES"])

    def test_last_pack_traditional_chinese_reuses_zh_tw(self):
        r = FakeOcrReader(["zh-CN", "zh-TW"], {
            "zh-CN": "這 是 一 個 用 於 測 試 截 圖 識 别 和 翻 譯 的 繁 中 文 段 落 。",
            "zh-TW": "這 是 一 個 用 於 測 試 截 圖 識 別 和 翻 譯 的 繁 體 中 文 段 落 。",
        })
        self._run(r)
        self.assertEqual(r.lang, "zh-TW")
        r.calls.clear()
        self._run(r)
        self.assertEqual(r.calls, ["zh-TW"])


class OcrBatchTests(unittest.TestCase):
    def test_batch_runs_engines_concurrently(self):
        import asyncio
        reader = capture.OcrReader("auto")

        async def slow(engine, image):
            await asyncio.sleep(0.12)
            return [("line", 0, 0, 10, 10, [])]

        reader._recognize_async = slow
        started = time.monotonic()
        out = reader._recognize_batch([("a", "e1"), ("b", "e2"), ("c", "e3"), ("d", "e4")],
                                      object())
        elapsed = time.monotonic() - started
        if reader._loop is not None:
            reader._loop.close()
        self.assertEqual([name for name, _ in out], ["a", "b", "c", "d"])
        self.assertLess(elapsed, 0.36)       # 顺序执行需要 0.48 秒

    def test_batch_skips_failing_engine(self):
        import asyncio
        reader = capture.OcrReader("auto")

        async def fake(engine, image):
            if engine == "bad":
                raise RuntimeError("boom")
            return [("ok", 0, 0, 1, 1, [])]

        reader._recognize_async = fake
        out = reader._recognize_batch([("x", "bad"), ("y", "good")], object())
        if reader._loop is not None:
            reader._loop.close()
        self.assertEqual(out, [("y", [("ok", 0, 0, 1, 1, [])])])

    def test_single_pair_failure_returns_empty(self):
        reader = capture.OcrReader("auto")
        reader._recognize = lambda engine, image: (_ for _ in ()).throw(RuntimeError("boom"))
        self.assertEqual(reader._recognize_batch([("x", object())], object()), [])


class _FakeSettings:
    def __init__(self, mode):
        self.data = {"trigger_mode": mode, "show_dot": False,
                     "hover_delay_ms": 20, "hold_key": "ctrl"}

    def __getitem__(self, key):
        return self.data[key]


class _FakeBubble:
    word_visible = False

    def over_own_ui(self, x, y):
        return False

    def set_dot(self, *args):
        pass


class _FakeCapture:
    def __init__(self, ok=True):
        self.requests = []
        self.ok = ok

    def request(self, seq, x, y):
        self.requests.append((seq, x, y))
        return self.ok


class _FakeEvents:
    def __init__(self):
        self.items = []

    def put(self, event):
        self.items.append(event)


class WatchIdleThrottleTests(unittest.TestCase):
    def _make_app(self, mode):
        app = trans_bubble.App.__new__(trans_bubble.App)
        app._stop = threading.Event()
        app.bubble = _FakeBubble()
        app.enabled = True
        app.settings = _FakeSettings(mode)
        app._f9_was_down = False
        app._key_down = lambda vk: False
        app._fulltext_open_flag = lambda: False
        app._is_excluded = lambda: False
        app._region_selector = None
        app.cur = None
        app.word = None
        app.word_rect = None
        app.shown = False
        app.seq = 0
        app.capture = _FakeCapture()
        app.events = _FakeEvents()
        return app

    def _run_idle(self, mode):
        app = self._make_app(mode)
        sig_calls = []
        with mock.patch.object(trans_bubble, "TICK", 0.01), \
                mock.patch.object(trans_bubble, "PROBE_GAP", 0.05), \
                mock.patch.object(winapi, "cursor_pos", lambda: (100, 100)), \
                mock.patch.object(winapi, "hold_key_down", lambda key: True), \
                mock.patch.object(winapi, "region_signature",
                                  lambda x, y: sig_calls.append((x, y)) or "same"):
            t = threading.Thread(target=app._watch, daemon=True)
            t.start()
            time.sleep(0.45)
            app._stop.set()
            t.join(timeout=2.0)
        self.assertFalse(t.is_alive())
        self.assertGreaterEqual(len(app.capture.requests), 1)
        return len(sig_calls)

    def test_hover_idle_signature_is_throttled(self):
        # 不节流时每 10ms 截一次，0.45 秒约 40 次；节流后约每 50ms 一次（<= 15）
        self.assertLessEqual(self._run_idle("hover"), 15)

    def test_hold_idle_signature_is_throttled(self):
        self.assertLessEqual(self._run_idle("hold"), 15)

    def _run_with_cursor(self, app, coords, seconds, **patches):
        with mock.patch.object(trans_bubble, "TICK", 0.005), \
                mock.patch.object(trans_bubble, "PROBE_GAP", patches.get("probe_gap", 0.02)), \
                mock.patch.object(winapi, "cursor_pos", lambda: next(coords)), \
                mock.patch.object(winapi, "hold_key_down", lambda key: False), \
                mock.patch.object(winapi, "key_down", lambda vk: False), \
                mock.patch.object(winapi, "region_signature", patches.get("signature", lambda x, y: b"same")):
            t = threading.Thread(target=app._watch, daemon=True)
            t.start()
            time.sleep(seconds)
            app._stop.set()
            t.join(timeout=2.0)
        self.assertFalse(t.is_alive())

    def test_hover_small_jitter_does_not_reset_timer(self):
        app = self._make_app("hover")
        app.settings.data["hover_delay_ms"] = 40
        coords = itertools.cycle([(100, 100), (108, 100), (100, 104), (108, 104)])
        self._run_with_cursor(app, coords, 0.075, probe_gap=0.25)
        self.assertGreaterEqual(len(app.capture.requests), 1)

    def test_jitter_inside_current_paragraph_does_not_requery_and_signature_uses_anchor(self):
        app = self._make_app("hover")
        app.cur = capture.Paragraph("This is the current paragraph.", (0, 0, 500, 500), "ocr")
        app.shown = True
        coords = itertools.cycle([(100, 100), (108, 100), (100, 104), (108, 104)])
        sig = []
        self._run_with_cursor(app, coords, 0.08,
                              signature=lambda x, y: sig.append((x, y)) or b"same")
        self.assertEqual(app.capture.requests, [])
        self.assertTrue(sig)
        self.assertTrue(all(pos == (100, 100) for pos in sig))

    def test_moving_inside_current_paragraph_does_not_requery(self):
        app = self._make_app("hover")
        app.cur = capture.Paragraph("This is the current paragraph.", (0, 0, 500, 500), "ocr")
        app.shown = True
        coords = itertools.cycle([(100, 100), (160, 100), (250, 100)])
        self._run_with_cursor(app, coords, 0.08)
        self.assertEqual(app.capture.requests, [])

    def test_word_mode_still_requeries_after_move_inside_paragraph(self):
        app = self._make_app("hover")
        app.settings.data["show_dot"] = True
        app.cur = capture.Paragraph("This is the current paragraph.", (0, 0, 500, 500), "ocr")
        app.shown = True
        self._run_with_cursor(app, itertools.cycle([(180, 200)]), 0.06, probe_gap=0.01)
        self.assertGreaterEqual(len(app.capture.requests), 1)

    def test_busy_capture_does_not_spam_region_signature(self):
        app = self._make_app("hover")
        app.settings.data["hover_delay_ms"] = 5
        app.capture = _FakeCapture(ok=False)
        sig = []
        self._run_with_cursor(app, itertools.cycle([(100, 100)]), 0.06, probe_gap=0.01,
                              signature=lambda x, y: sig.append((x, y)) or b"same")
        self.assertGreater(len(app.capture.requests), 1)
        self.assertEqual(sig, [])


if __name__ == "__main__":
    unittest.main()
