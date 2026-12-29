"""翻译主页和分类设置的交互回归。"""
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
import bubble
import dialogs
from home_view import HELLO


class DesktopViewTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_preview_and_swap(self):
        self.assertEqual(set(HELLO), set(config.LANGS))
        translate = Mock(return_value='剪贴板为空')
        home = dialogs.HomeDialog(self.root, config.DEFAULTS.copy(), Mock(), on_translate=translate)
        home.swap.invoke()
        self.assertEqual(home.v_source.get(), config.AUTO_LANG)
        for language in config.LANGS:
            home.v_target.set(language)
            self.assertEqual(home.example_target['text'], HELLO[language])
            self.assertNotEqual(home.example_source['text'], HELLO[language])
        home.v_source.set('日本語')
        home.v_target.set('English')
        home.swap.invoke()
        self.assertEqual((home.v_source.get(), home.v_target.get()), ('English', '日本語'))
        translate.assert_not_called()
        home.b_clipboard.invoke()
        translate.assert_called_once_with('clipboard', 'English', '日本語')
        self.assertEqual(home.l_error['text'], '剪贴板为空')
        home.v_target.set('English')
        home.b_region.invoke()
        translate.assert_called_once()

    @patch.object(dialogs.SettingsDialog, '_describe_ocr')
    @patch.object(dialogs.winapi, 'get_autostart', return_value=False)
    def test_settings_sections(self, *_):
        with tempfile.TemporaryDirectory() as folder:
            settings = config.Settings(str(Path(folder) / 'settings.json'))
            d = dialogs.SettingsDialog(self.root, settings, Mock(), '')
            d.win.geometry('860x560')
            for key, button in d._settings_nav_buttons.items():
                button.invoke()
                self.root.update()
                self.assertTrue(d._save_button.winfo_viewable())
                self.assertTrue(button.selected)
                self.assertEqual(button['text'], d.category_title['text'])
                self.assertEqual(sum(b.selected for b in d._settings_nav_buttons.values()), 1)
                if key == 'appearance':
                    appearance = bubble.APPEARANCE.copy()
                    preview = d.preview_label['image']
                    d.v_theme.set('深色')
                    d.v_original.set(True)
                    d.v_bubble_width.set(300)
                    self.root.update()
                    self.assertNotEqual(preview, d.preview_label['image'])
                    self.assertEqual(appearance, bubble.APPEARANCE)
                if key == 'translation':
                    d.v_source.set('English')
                    d.v_lang.set('日本語')
                    d.swap.invoke()
                    self.assertEqual((d.v_source.get(), d.v_lang.get()), ('日本語', 'English'))
                shown = {k for k, box in d._section_widgets.items() if box.winfo_ismapped()}
                self.assertTrue(shown)
                for name in shown:
                    panel = d._section_widgets[name]
                    self.assertEqual(panel['highlightcolor'], panel['highlightbackground'])
                    self.assertEqual(panel['highlightbackground'], dialogs.LINE)
                if key in ('history', 'ocr', 'appearance'):
                    self.assertEqual(shown, {key})
                if key == 'translation':
                    self.assertEqual(shown, {'language', 'style'})
            d.close()

    @patch.object(dialogs.SettingsDialog, '_describe_ocr')
    @patch.object(dialogs.winapi, 'get_autostart', return_value=False)
    def test_interface_settings_first_visible_layout_is_final(self, *_):
        with tempfile.TemporaryDirectory() as folder:
            settings = config.Settings(str(Path(folder) / 'settings.json'))
            opened = []
            visible = []
            original = tk.Toplevel.attributes

            def layout(win):
                d = opened[-1]
                return (win.geometry(), d._scroll_canvas.winfo_geometry(),
                        d._section_widgets['api'].winfo_geometry(), d.b_models.winfo_ismapped())

            def track(win, *args, **kwargs):
                if args == ('-alpha', 1.0) and getattr(win, 'settings_view', False):
                    visible.append(layout(win))
                return original(win, *args, **kwargs)

            def show_settings():
                opened.append(dialogs.SettingsDialog(self.root, settings, Mock(), '',
                                                     first_run=not opened))

            home = dialogs.HomeDialog(self.root, settings, Mock(), on_settings=show_settings)
            with patch.object(tk.Toplevel, 'attributes', track):
                for count in (1, 12):
                    settings.data['models'] = ['example-%d' % i for i in range(count)]
                    home.b_settings.invoke()
                    d = opened[-1]
                    self.assertEqual(d.win.attributes('-alpha'), 0.0)
                    self.root.update()
                    self.assertEqual(d.win.attributes('-alpha'), 1.0)
                    self.assertTrue(d.b_models.winfo_ismapped())
                    self.assertEqual(visible, [layout(d.win)])
                    visible.clear()
                    d.close()
                    self.root.update()
            home.close()

    def test_banner_bubbles_pop_and_stop(self):
        from bubble_scene import TRACKS
        home = dialogs.HomeDialog(self.root, config.DEFAULTS.copy(), Mock())
        self.root.update()
        scene = home.scene
        self.assertIsNotNone(scene.timer)
        item = scene.items[0]
        x, y = scene.coords(item)
        scene.event_generate('<Motion>', x=round(x), y=round(y))
        self.assertIn(item, scene.pops)
        start = scene.pops[item][0]
        scene.after_cancel(scene.timer)
        with patch('bubble_scene.time.monotonic', return_value=start + .8):
            scene._tick()
        self.assertNotIn(item, scene.pops)
        self.assertLess(scene._position(item, TRACKS[0], start + .801)[2], 1)
        self.assertGreater(scene._position(item, TRACKS[0], start + 1.8)[2], 1)
        home.close()
        self.root.update()
        self.assertIsNone(scene.timer)

    @patch.object(dialogs.SettingsDialog, '_describe_ocr')
    @patch.object(dialogs.winapi, 'get_autostart', return_value=False)
    def test_shortcut_page_switches_from_defaults_to_actual_registration(self, *_):
        with tempfile.TemporaryDirectory() as folder:
            settings = config.Settings(str(Path(folder)/'settings.json'))
            d = dialogs.SettingsDialog(self.root, settings, Mock(), '', category='actions')
            self.root.update()
            self.assertTrue(d._section_widgets['actions'].winfo_ismapped())
            self.assertEqual(d.hotkey_rows[1][1]['text'], '待启动')
            active = {1:'Ctrl+Alt+Shift+P', 2:'', 3:'Ctrl+Alt+T', 4:'Ctrl+Alt+Shift+R'}
            d.refresh_hotkeys(active)
            self.assertEqual(d.hotkey_rows[1][0]['text'],active[1])
            self.assertEqual(d.hotkey_rows[1][1]['text'],'备用已生效')
            self.assertEqual(d.hotkey_rows[2][1]['text'],'未生效')
            self.assertEqual(d.hotkey_rows[3][1]['text'],'已生效')
            self.assertIn('Ctrl+Alt+S', d.l_shortcuts['text'])
            d.close()
            callback = Mock()
            home = dialogs.HomeDialog(self.root, settings, Mock(), startup=False, on_translate=Mock(),
                                      on_shortcuts=callback, hotkey_labels=active)
            home.b_shortcuts.invoke()
            callback.assert_called_once_with()
            self.assertIn(active[4],home.b_region['text'])
            self.assertIn(active[3],home.b_clipboard['text'])
            home.close()
