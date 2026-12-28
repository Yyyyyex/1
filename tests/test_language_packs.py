# -*- coding: utf-8 -*-
"""语言库、文字判断和日韩文整理逻辑的单元测试。运行：python -m unittest discover -s tests"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import capture
import ocrlang


class PackListTests(unittest.TestCase):
    def test_35_unique_packs(self):
        names = [p.name for p in ocrlang.PACKS]
        self.assertEqual(len(names), 35)
        self.assertEqual(len(set(names)), 35)
        self.assertTrue(all(p.name in ocrlang._CATEGORY for p in ocrlang.PACKS))

    def test_pack_for_tag(self):
        self.assertEqual(ocrlang.pack_for_tag("ja-JP").name, "ja-JP")
        self.assertEqual(ocrlang.pack_for_tag("zh-Hans-CN").name, "zh-CN")
        self.assertEqual(ocrlang.pack_for_tag("sr-Cyrl-RS").name, "sr-CYRL-RS")
        self.assertEqual(ocrlang.pack_for_tag("sr-Latn-RS").name, "sr-LATN-RS")
        self.assertIsNone(ocrlang.pack_for_tag("xx-YY"))

    def test_search_and_category(self):
        self.assertIn("ja-JP", [p.name for p in ocrlang.packs_in_category("全部", "日文")])
        self.assertIn("ja-JP", [p.name for p in ocrlang.packs_in_category("全部", "ja-JP")])
        en = [p.name for p in ocrlang.packs_in_category("全部", "英文")]
        self.assertIn("en-US", en)
        self.assertIn("en-GB", en)
        east = [p.name for p in ocrlang.packs_in_category("东亚")]
        self.assertTrue(set(east) >= {"ja-JP", "ko-KR", "zh-CN", "zh-TW", "zh-HK"})
        self.assertEqual(len(ocrlang.packs_in_category("常用")), len(ocrlang.COMMON_PACKS))
        self.assertEqual(ocrlang.packs_in_category("全部", "不存在的语言"), [])

    def test_presets(self):
        self.assertEqual(ocrlang.preset_packs("日语"), ("ja-JP",))
        self.assertEqual(ocrlang.preset_missing("日语", set()), ("ja-JP",))
        self.assertEqual(ocrlang.preset_missing("日语", {"ja-JP"}), ())
        europe = ocrlang.preset_packs("欧洲常用")
        self.assertIn("en-US", europe)
        self.assertIn("fr-FR", europe)
        self.assertTrue(all(n in ocrlang.PACK_BY_NAME for n in europe))


class ScriptTests(unittest.TestCase):
    JP = "東京都立大学の研究論文を翻訳する"
    ZH = "这是一个用于测试的中文段落内容"
    KO = "안녕하세요 세계 이것은 한국어 문장입니다"
    EN = "This is a test paragraph for English detection."
    RU = "Это тестовый абзац для проверки русского языка."
    AR = "هذه فقرة اختبار للتعرف على اللغة العربية."

    def test_dominant_script(self):
        self.assertEqual(ocrlang.dominant_script(self.JP), "kana")
        self.assertEqual(ocrlang.dominant_script(self.ZH), "han")
        self.assertEqual(ocrlang.dominant_script("東京都立大学研究論文翻訳"), "han")
        self.assertEqual(ocrlang.dominant_script(self.KO), "hangul")
        self.assertEqual(ocrlang.dominant_script(self.EN), "latin")
        self.assertEqual(ocrlang.dominant_script(self.RU), "cyrillic")
        self.assertEqual(ocrlang.dominant_script(self.AR), "arabic")

    def test_kanji_heavy_japanese_still_translatable(self):
        self.assertTrue(capture.is_translatable(self.JP, "简体中文"))
        self.assertFalse(capture.is_translatable(self.JP, "日本語"))
        self.assertFalse(capture.is_translatable(self.ZH, "简体中文"))
        self.assertTrue(capture.is_translatable(self.KO, "简体中文"))
        self.assertFalse(capture.is_translatable(self.KO, "한국어"))

    def test_accented_latin_translatable(self):
        text = "L'été à Paris est très agréable pour les touristes."
        self.assertEqual(ocrlang.dominant_script(text), "latin")
        self.assertTrue(capture.is_translatable(text, "简体中文"))
        # 相同文字但能判定为法语：目标是英语时仍应翻译；目标是法语本身时才跳过
        self.assertTrue(capture.is_translatable(text, "English"))
        self.assertFalse(capture.is_translatable(text, "Français"))

    def test_script_score(self):
        self.assertGreater(ocrlang.script_score("ja-JP", self.JP),
                           ocrlang.script_score("zh-CN", self.JP))
        self.assertGreater(ocrlang.script_score("zh-CN", self.ZH),
                           ocrlang.script_score("ja-JP", self.ZH))
        self.assertGreater(ocrlang.script_score("ko-KR", self.KO),
                           ocrlang.script_score("zh-CN", self.KO))

    def test_auto_pack_names_one_per_script(self):
        names = ocrlang.auto_pack_names({"ja-JP", "zh-Hans-CN", "en-US", "en-GB", "ko-KR"})
        self.assertEqual(set(names), {"en-US", "ja-JP", "ko-KR", "zh-CN"})
        self.assertNotIn("en-GB", names)


class TextCleanTests(unittest.TestCase):
    def test_korean_spaces_preserved(self):
        self.assertEqual(capture.clean_text("안녕하세요\n세계"), "안녕하세요 세계")
        self.assertEqual(capture.clean_text("안녕하세요.\n세계"), "안녕하세요. 세계")

    def test_japanese_spaces_removed(self):
        self.assertEqual(capture.clean_text("こ ん に ち は\n世 界"), "こんにちは世界")

    def test_latin_and_hyphen(self):
        self.assertEqual(capture.clean_text("hello\nworld"), "hello world")
        self.assertEqual(capture.clean_text("inter-\nnational"), "international")


class InstallParseTests(unittest.TestCase):
    def test_parse_result_lines(self):
        lines = ["ja-JP|OK|False", "ko-KR|FAIL|not found", "bogus|OK|x", "zh-CN|MAYBE|x"]
        self.assertEqual(ocrlang._parse_result_lines(lines),
                         [("ja-JP", True, "False"), ("ko-KR", False, "not found")])


if __name__ == "__main__":
    unittest.main()
