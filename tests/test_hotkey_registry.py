"""托盘热键的回退、实际标签及注销。测试不会向系统发送按键。"""
import unittest
from unittest.mock import patch, call

import tray


class RegistryTests(unittest.TestCase):
    def setUp(self):
        labels = patch.dict(tray.EFFECTIVE_LABELS)
        labels.start()
        self.addCleanup(labels.stop)
        self.seen = []
        self.tray = tray.Tray(None, dict, self.seen.append, hotkeys_enabled=True)
        self.tray._hwnd = 123

    def test_real_registration_path_and_hook_share_the_same_candidates(self):
        expected_calls = []
        for key, (mods, vk, _) in tray.HOTKEYS.items():
            expected_calls.append(call(123, key, mods, vk))
            if key in (1, 2):
                expected_calls.append(call(123, key, tray.MOD_CONTROL | tray.MOD_NOREPEAT,
                                           {1: 0x77, 2: 0x76}[key]))
            expected_calls.append(call(123, key, mods | tray.MOD_SHIFT, vk))
        for error in (0, 1409):
            for is_hook in (False, True):
                with self.subTest(error=error, is_hook=is_hook):
                    registry = tray.Tray(None, dict, self.seen.append, hotkeys_enabled=True)
                    registry._hwnd = 123
                    with patch.object(tray.ctypes, 'get_last_error', return_value=error), \
                            patch.object(tray.user32, 'RegisterHotKey',
                                         side_effect=lambda h, i, m, v: bool(m & tray.MOD_SHIFT)) as register, \
                            patch.object(tray, 'register_hook', register if is_hook else None), \
                            self.assertLogs('transbubble', level='WARNING'):
                        registry._register_hotkeys()
                    self.assertEqual(register.call_args_list, expected_calls)
                    self.assertEqual(registry.hotkey_errors, [])
                    for key, (_, vk, cmd) in tray.HOTKEYS.items():
                        label = f'Ctrl+Alt+Shift+{chr(vk)}'
                        self.assertEqual(registry.hotkey_labels[key], label)
                        self.assertEqual(tray.hotkey_text(key), label)
                        registry._on_message(123, tray.WM_HOTKEY, key, 0)
                        self.assertEqual(self.seen.pop(), cmd)

    def test_short_fallbacks_before_shift(self):
        def available(hwnd, key, mods, vk):
            return key > 2 or not (mods & tray.MOD_ALT)
        with patch.object(tray, 'register_hook', available), self.assertLogs('transbubble'):
            self.tray._register_hotkeys()
        self.assertEqual(self.tray.hotkey_labels,
                         {1:'Ctrl+F8', 2:'Ctrl+F7', 3:'Ctrl+Alt+T', 4:'Ctrl+Alt+R'})

    def test_unregistered_ids_do_not_dispatch_and_retry_resets_status(self):
        with patch.object(tray, 'register_hook', lambda h, i, m, v: i != 2), \
                self.assertLogs('transbubble', level='WARNING'):
            self.tray._register_hotkeys()
        self.assertEqual(self.tray.hotkey_errors, ['Ctrl+Alt+S'])
        self.tray._on_message(123, tray.WM_HOTKEY, 2, 0)
        self.assertEqual(self.seen, [])
        with patch.object(tray.user32, 'UnregisterHotKey', return_value=True) as remove, \
                patch.object(tray, 'register_hook', lambda *args: True):
            self.tray._register_hotkeys()
            self.assertEqual(remove.call_args_list, [call(123, i) for i in (1, 3, 4)])
            self.assertEqual(self.tray.hotkey_errors, [])
            self.assertEqual(self.tray.hotkey_labels, tray.HOTKEY_LABELS)
            self.tray._unregister_hotkeys()
            self.tray._unregister_hotkeys()
            self.assertEqual(remove.call_count, 7)
        self.assertFalse(tray.EFFECTIVE_LABELS)
        self.tray._on_message(123, tray.WM_HOTKEY, 1, 0)
        self.assertEqual(self.seen, [])

    def test_menu_uses_registered_label_or_explicit_failure(self):
        for failed in tray.HOTKEYS:
            self.tray.hotkey_labels = {
                key: '' if key == failed else f'Ctrl+Alt+Shift+{chr(vk)}'
                for key, (_, vk, _) in tray.HOTKEYS.items()
            }
            with patch.object(tray, 'user32') as win:
                win.TrackPopupMenu.return_value = 0
                self.tray._show_menu()
            items = {args[2]: args[3] for args, _ in win.AppendMenuW.call_args_list}
            for key, (_, vk, command) in tray.HOTKEYS.items():
                if key == failed:
                    self.assertIn('未生效', items[command])
                    self.assertNotIn('Ctrl+', items[command])
                else:
                    self.assertIn(f'Ctrl+Alt+Shift+{chr(vk)}', items[command])

    def test_disabled_tray_does_not_claim_shortcuts(self):
        instance = tray.Tray(None, dict, self.seen.append, hotkeys_enabled=False)
        with patch.object(tray, 'user32') as win, patch.object(instance, '_add_icon'), \
                patch.object(instance, '_delete_icon'):
            win.GetMessageW.return_value = 0
            instance._run()
            win.RegisterHotKey.assert_not_called()
            win.UnregisterHotKey.assert_not_called()
        self.assertEqual(instance.hotkey_labels, {})

    def test_shutdown_and_restart_with_real_tray_window_and_stub_keys(self):
        # 两次初始化使用真正的 Windows 消息循环，隔离图标和系统快捷键。
        instance = tray.Tray(None, dict, self.seen.append, hotkeys_enabled=True)
        with patch.object(instance, '_add_icon'), patch.object(instance, '_delete_icon'), \
                patch.object(tray, 'register_hook', lambda *a: True), \
                patch.object(tray.user32, 'UnregisterHotKey', return_value=True) as remove:
            for iteration in (1, 2):
                try:
                    instance.start()
                    self.assertTrue(instance._hwnd)
                    self.assertEqual(instance.hotkey_labels, tray.HOTKEY_LABELS)
                finally:
                    instance.stop()
                self.assertFalse(instance._thread.is_alive())
                self.assertIsNone(instance._hwnd)
                self.assertEqual(remove.call_count, len(tray.HOTKEYS)*iteration)
                self.assertFalse(instance.hotkey_labels)
