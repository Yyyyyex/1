# -*- coding: utf-8 -*-
"""取词兜底测试：UIA 结果不可用时必须继续截图识别，OCR 先局部放大再全屏回退。"""
import os
import queue
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import capture
from capture import Capture, CaptureService, OcrReader, Paragraph, UiaReader, usable_capture


EN = "This is the actual English paragraph drawn inside the browser canvas."
EN_LOCAL = "This is the English paragraph recognized from the local crop."
ZH = "这是网页控件里读到的中文标题"


class ServiceFallbackTests(unittest.TestCase):
    def _run_service(self, uia_result, ocr_result, accept=None, ocr_enabled=True):
        out = queue.Queue()
        ocr_calls = []

        class FakeUia:
            def read(self, x, y):
                return uia_result

        class FakeOcr:
            def __init__(self, lang="auto"):
                self.lang = lang

            def read(self, x, y, exclude_rects=(), accept=None):
                ocr_calls.append((x, y, exclude_rects, accept))
                return ocr_result

        with mock.patch.object(capture, "UiaReader", FakeUia), \
                mock.patch.object(capture, "OcrReader", FakeOcr):
            service = CaptureService(out, lambda: ocr_enabled, accept=accept)
            try:
                self.assertTrue(service.request(1, 100, 100))
                kind, seq, result = out.get(timeout=3)
            finally:
                service.stop()
        self.assertEqual((kind, seq), ("capture", 1))
        return result, ocr_calls

    def test_uia_usable_skips_ocr(self):
        uia = Capture(Paragraph(EN, (50, 50, 400, 140), "uia"))
        ocr = Capture(Paragraph(EN_LOCAL, (50, 50, 400, 140), "ocr"))
        res, calls = self._run_service(uia, ocr, accept=lambda p: capture.is_translatable(p.text))
        self.assertIs(res, uia)
        self.assertEqual(calls, [])

    def test_uia_paragraph_not_translatable_triggers_ocr(self):
        # 微信读书等 canvas 页面里，UIA 可能读到旁边的中文控件；不能因为有 paragraph 就跳过 OCR
        uia = Capture(Paragraph(ZH, (50, 50, 400, 140), "uia"))
        ocr = Capture(Paragraph(EN, (50, 50, 400, 140), "ocr"))
        accept = lambda p: capture.is_translatable(p.text, "简体中文")
        res, calls = self._run_service(uia, ocr, accept=accept)
        self.assertIs(res, ocr)
        self.assertEqual(len(calls), 1)

    def test_uia_rect_not_containing_cursor_triggers_ocr(self):
        uia = Capture(Paragraph(EN, (500, 500, 900, 600), "uia"))
        ocr = Capture(Paragraph(EN, (50, 50, 400, 140), "ocr"))
        res, calls = self._run_service(uia, ocr, accept=lambda p: capture.is_translatable(p.text))
        self.assertIs(res, ocr)
        self.assertEqual(len(calls), 1)

    def test_ocr_disabled_keeps_uia_result(self):
        uia = Capture(Paragraph(EN, (500, 500, 900, 600), "uia"))
        ocr = Capture(Paragraph(EN, (50, 50, 400, 140), "ocr"))
        res, calls = self._run_service(uia, ocr, accept=lambda p: capture.is_translatable(p.text),
                                       ocr_enabled=False)
        self.assertIs(res, uia)
        self.assertEqual(calls, [])

    def test_usable_capture_checks_margin_and_accept(self):
        para = Paragraph(EN, (50, 50, 400, 140), "uia")
        result = Capture(para)
        self.assertTrue(usable_capture(result, 45, 45))
        self.assertTrue(usable_capture(result, 400, 140))
        self.assertFalse(usable_capture(result, 500, 100))
        self.assertFalse(usable_capture(result, 100, 100, accept=lambda p: False))
        self.assertTrue(usable_capture(result, 100, 100, accept=lambda p: True))


class OcrCropTests(unittest.TestCase):
    def _reader(self):
        return OcrReader("auto")

    def test_local_crop_first_with_high_scale(self):
        ocr = self._reader()
        local = Capture(Paragraph(EN_LOCAL, (0, 0, 300, 100), "ocr"))
        full = Capture(Paragraph("full screen result", (0, 0, 300, 100), "ocr"))
        with mock.patch.object(capture.winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)), \
                mock.patch.object(ocr, "_read_box", side_effect=[local, full]) as read_box:
            res = ocr.read(100, 100, accept=lambda p: capture.is_translatable(p.text))
        self.assertIs(res, local)
        read_box.assert_called_once()
        args = read_box.call_args.args
        self.assertEqual(args[0], 100)
        self.assertEqual(args[1], 100)
        self.assertEqual(args[2], ())
        self.assertEqual(args[3], (0, 0, 740, 420))
        self.assertEqual(args[4], capture.OCR_LOCAL_SCALE)

    def test_full_monitor_fallback_when_local_clipped(self):
        ocr = self._reader()
        # 鼠标 (500,500) 下局部框为 (0,180,1140,820)；段落贴到局部框右边界，可能被裁断 → 回退整屏
        local = Capture(Paragraph(ZH, (200, 300, 1140, 700), "ocr"))
        full = Capture(Paragraph(EN_LOCAL, (0, 0, 1000, 1000), "ocr"))
        accept = lambda p: capture.is_translatable(p.text, "简体中文")
        with mock.patch.object(capture.winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)), \
                mock.patch.object(ocr, "_read_box", side_effect=[local, full]) as read_box:
            res = ocr.read(500, 500, accept=accept)
        self.assertIs(res, full)
        self.assertEqual(read_box.call_count, 2)
        second = read_box.call_args_list[1].args
        self.assertEqual(second[3], (0, 0, 1920, 1080))
        self.assertEqual(second[4], capture.ocr_scale(1920))

    def test_local_rejected_by_accept_but_not_clipped_skips_full_screen(self):
        ocr = self._reader()
        local = Capture(Paragraph(ZH, (200, 300, 900, 700), "ocr"))
        full = Capture(Paragraph(EN_LOCAL, (0, 0, 1000, 1000), "ocr"))
        accept = lambda p: capture.is_translatable(p.text, "简体中文")
        with mock.patch.object(capture.winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)), \
                mock.patch.object(ocr, "_read_box", side_effect=[local, full]) as read_box:
            res = ocr.read(500, 500, accept=accept)
        self.assertIs(res, local)
        read_box.assert_called_once()

    def test_local_box_clamped_to_monitor_edges(self):
        ocr = self._reader()
        local = Capture(Paragraph(EN_LOCAL, (1100, 600, 1920, 1080), "ocr"))
        with mock.patch.object(capture.winapi, "monitor_at", return_value=(0, 0, 1920, 1080, 96)), \
                mock.patch.object(ocr, "_read_box", return_value=local) as read_box:
            res = ocr.read(1900, 1050)
        self.assertIs(res, local)
        read_box.assert_called_once()
        box = read_box.call_args.args[3]
        self.assertEqual(box, (1260, 730, 1920, 1080))


class _FakeRange:
    def __init__(self, pattern):
        self.pattern = pattern
        self.unit = None

    def ExpandToEnclosingUnit(self, unit):
        self.unit = unit

    def GetText(self, _max_len):
        return {
            self.pattern.U.TextUnit_Word: self.pattern.word,
            self.pattern.U.TextUnit_Line: self.pattern.line,
            self.pattern.U.TextUnit_Paragraph: self.pattern.paragraph,
        }.get(self.unit, "")

    def GetBoundingRectangles(self):
        if self.unit == self.pattern.U.TextUnit_Word:
            return [100.0, 102.0, 40.0, 12.0]
        if self.unit == self.pattern.U.TextUnit_Line:
            return [10.0, 100.0, 500.0, 16.0]
        return [10.0, 20.0, 500.0, 600.0]


class _FakePattern:
    def __init__(self, U, paragraph, line, word):
        self.U = U
        self.paragraph = paragraph
        self.line = line
        self.word = word

    def RangeFromPoint(self, _point):
        return _FakeRange(self)


class UiaLineFallbackTests(unittest.TestCase):
    def test_oversized_paragraph_falls_back_to_line(self):
        reader = UiaReader.__new__(UiaReader)
        reader._U = types.SimpleNamespace(TextUnit_Word=2, TextUnit_Line=3, TextUnit_Paragraph=4)
        line = "This is the line under the mouse with enough words."
        pattern = _FakePattern(reader._U, "long text " * 500, line, "line")
        res = reader.read_pattern(pattern, 120, 105)
        self.assertIsNotNone(res.paragraph)
        self.assertEqual(res.paragraph.text, line)
        self.assertEqual(res.paragraph.rect, (10, 100, 510, 116))
        self.assertEqual(res.word, "line")

    def test_normal_paragraph_is_kept(self):
        reader = UiaReader.__new__(UiaReader)
        reader._U = types.SimpleNamespace(TextUnit_Word=2, TextUnit_Line=3, TextUnit_Paragraph=4)
        para = "A normal paragraph returned by UI Automation should stay intact."
        pattern = _FakePattern(reader._U, para, para, "paragraph")
        res = reader.read_pattern(pattern, 120, 105)
        self.assertEqual(res.paragraph.text, para)
        self.assertEqual(res.paragraph.rect, (10, 20, 510, 620))


if __name__ == "__main__":
    unittest.main()
