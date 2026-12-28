# -*- coding: utf-8 -*-
"""密钥保存回归测试：API Key / 自定义请求头绝不以明文落到磁盘。

背景：旧实现 `_encode_key` 在 DPAPI 加密失败时"退回明文，至少不丢数据"，会把密钥
明文写进 settings.json（以及导出的配置、档案）。现在加密失败一律不写明文：
磁盘上保留原有密文（没有就留空），并通过 `secret_error` 告诉界面需要重新填写。
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import config


class SecretEncodingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.path = os.path.join(self.dir, "settings.json")

    def tearDown(self):
        self._tmp.cleanup()

    def _raw(self, path=None):
        with open(path or self.path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _text(self, path=None):
        with open(path or self.path, "r", encoding="utf-8") as f:
            return f.read()

    def test_encode_key_returns_none_on_dpapi_failure(self):
        with mock.patch.object(config, "dpapi_protect", side_effect=OSError("dpapi down")):
            self.assertIsNone(config.Settings._encode_key("sk-secret"))
        self.assertEqual(config.Settings._encode_key(""), "")

    def test_save_never_writes_plaintext_when_dpapi_fails(self):
        s = config.Settings(self.path)
        s.data["api_key"] = "sk-plaintext-must-not-hit-disk"
        s.data["custom_headers"] = "X-Relay-Token: token-abcdef"
        with mock.patch.object(config, "dpapi_protect", side_effect=OSError("dpapi down")):
            s.save()
        text = self._text()
        self.assertNotIn("sk-plaintext-must-not-hit-disk", text)
        self.assertNotIn("token-abcdef", text)
        self.assertEqual(self._raw()["api_key"], "")
        self.assertEqual(self._raw()["custom_headers"], "")
        self.assertIn("API Key", s.secret_error)
        self.assertIn("自定义请求头", s.secret_error)
        self.assertEqual(s.plaintext_secrets, set())
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_save_keeps_previous_ciphertext_when_dpapi_fails(self):
        s = config.Settings(self.path)
        s.data["api_key"] = "sk-old"
        s.data["custom_headers"] = "X-Relay-Token: old-token"
        s.save()
        before = self._raw()

        s.data["api_key"] = "sk-new"
        s.data["custom_headers"] = "X-Relay-Token: new-token"
        with mock.patch.object(config, "dpapi_protect", side_effect=OSError("dpapi down")):
            s.save()
        after = self._raw()
        self.assertEqual(after["api_key"], before["api_key"])
        self.assertEqual(after["custom_headers"], before["custom_headers"])
        self.assertTrue(after["api_key"].startswith(config._KEY_PREFIX))
        self.assertNotIn("sk-new", self._text())
        self.assertNotIn("new-token", self._text())
        self.assertTrue(s.secret_error)
        # 内存里仍是新值（本次运行有效），磁盘上还是旧密文
        self.assertEqual(s["api_key"], "sk-new")

    def test_roundtrip_encrypted_and_no_plaintext_on_disk(self):
        s = config.Settings(self.path)
        s.data["api_key"] = "sk-roundtrip"
        s.data["custom_headers"] = "X-Relay-Token: roundtrip-token"
        s.data["target_lang"] = "English"
        s.save()
        raw = self._raw()
        self.assertTrue(raw["api_key"].startswith(config._KEY_PREFIX))
        self.assertTrue(raw["custom_headers"].startswith(config._KEY_PREFIX))
        self.assertNotIn("sk-roundtrip", self._text())
        self.assertNotIn("roundtrip-token", self._text())
        again = config.Settings(self.path)
        self.assertEqual(again["api_key"], "sk-roundtrip")
        self.assertEqual(again["custom_headers"], "X-Relay-Token: roundtrip-token")
        self.assertEqual(again["target_lang"], "English")
        self.assertFalse(again.key_error)
        self.assertEqual(again.secret_error, "")
        self.assertEqual(again.plaintext_secrets, set())

    def test_legacy_plaintext_is_flagged_then_reencrypted(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"api_key": "sk-legacy", "custom_headers": "X-Token: legacy"},
                      f, ensure_ascii=False)
        s = config.Settings(self.path)
        self.assertEqual(s["api_key"], "sk-legacy")
        self.assertEqual(s.plaintext_secrets, {"api_key", "custom_headers"})
        s.save()
        raw = self._raw()
        self.assertTrue(raw["api_key"].startswith(config._KEY_PREFIX))
        self.assertTrue(raw["custom_headers"].startswith(config._KEY_PREFIX))
        self.assertEqual(s.plaintext_secrets, set())
        self.assertNotIn("sk-legacy", self._text())

    def test_undecryptable_key_reports_key_error(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"api_key": config._KEY_PREFIX + "bm90LWEtcmVhbC1ibG9i"}, f)
        with mock.patch.object(config, "dpapi_unprotect", side_effect=OSError("bad blob")):
            s = config.Settings(self.path)
        self.assertEqual(s["api_key"], "")
        self.assertTrue(s.key_error)

    def test_clearing_key_writes_empty_not_ciphertext(self):
        s = config.Settings(self.path)
        s.data["api_key"] = "sk-x"
        s.save()
        s.data["api_key"] = ""
        s.save()
        self.assertEqual(self._raw()["api_key"], "")
        self.assertEqual(config.Settings(self.path)["api_key"], "")

    def test_import_never_leaves_plaintext_on_disk(self):
        src = os.path.join(self.dir, "imported.json")
        with open(src, "w", encoding="utf-8") as f:
            json.dump({"api_key": "sk-imported", "custom_headers": "X-Token: imported"},
                      f, ensure_ascii=False)
        s = config.Settings(self.path)
        s.import_from(src)
        self.assertNotIn("sk-imported", self._text())
        self.assertNotIn("imported", self._text().replace("imported.json", ""))
        self.assertTrue(self._raw()["api_key"].startswith(config._KEY_PREFIX))
        self.assertEqual(s["api_key"], "sk-imported")
        self.assertEqual(s.plaintext_secrets, set())

    def test_import_with_broken_dpapi_keeps_disk_free_of_plaintext(self):
        src = os.path.join(self.dir, "imported2.json")
        with open(src, "w", encoding="utf-8") as f:
            json.dump({"api_key": "sk-imported2"}, f, ensure_ascii=False)
        s = config.Settings(self.path)
        with mock.patch.object(config, "dpapi_protect", side_effect=OSError("dpapi down")):
            s.import_from(src)
        self.assertNotIn("sk-imported2", self._text())
        self.assertEqual(self._raw()["api_key"], "")
        self.assertTrue(s.secret_error)

    def test_export_and_profile_copy_encrypted_file(self):
        s = config.Settings(self.path)
        s.data["api_key"] = "sk-export"
        out = os.path.join(self.dir, "exported.json")
        s.export_to(out)
        with open(out, "r", encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("sk-export", text)
        self.assertTrue(json.loads(text)["api_key"].startswith(config._KEY_PREFIX))
        safe = s.save_profile("备份")
        prof = os.path.join(self.dir, "profiles", safe + ".json")
        with open(prof, "r", encoding="utf-8") as f:
            self.assertNotIn("sk-export", f.read())

    def test_stored_secrets_ignores_broken_file(self):
        s = config.Settings(self.path)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(s._stored_secrets(), {})
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump([1, 2, 3], f)
        self.assertEqual(s._stored_secrets(), {})


if __name__ == "__main__":
    unittest.main()
