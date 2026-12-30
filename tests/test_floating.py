"""悬浮开关的点击、时间边界、吸附、缩放与资源释放。"""
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from config import Settings
from floating import FloatingSwitch, BURST_SECONDS, DOCK_SECONDS
import winapi


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.point = (50, 50)
        self.work = (0,0,1280,720,96)
        self.enterContext(patch.object(winapi,'cursor_pos',lambda:self.point))
        self.enterContext(patch.object(winapi,'monitor_at',lambda *a,**kw:self.work))
        def layer(*args, **kwargs):
            w = Mock(visible=False)
            def update(im,x,y):
                w.visible = True
                w.rect = (x,y,x+im.width,y+im.height)
                w.image = im
            w.update.side_effect = update
            w.hide.side_effect = lambda:setattr(w,'visible',False)
            return w
        self.enterContext(patch.object(winapi,'LayeredWindow',layer))
        self.toggle, self.save = Mock(), Mock()
        self.f = FloatingSwitch(None,self.toggle,self.save,'800,350',clock=lambda:self.now)
        self.f.tick(True)

    def at(self,seconds):
        self.now = seconds
        self.f.tick(True,force=True)

    def test_all_24_bubbles_rise_even_at_top_edge(self):
        from floating import _rise_path, burst
        for space in (34, 48, 90, 134, 149, 150, 400):
            for i in range(24):
                heights = [_rise_path(i, j/30, space)[1] for j in range(31)]
                self.assertTrue(all(y2 < y1 < 0 for y1,y2 in zip(heights, heights[1:])))
            for dpi in (96, 144, 192):
                for side in (-1, 1):
                    px = round(space*dpi/96)
                    frame = burst(dpi, .8, side, px)
                    bounds = frame.getbbox()
                    self.assertIsNotNone(bounds)
                    self.assertGreaterEqual(bounds[1], frame.height//2-px)
                    self.assertLessEqual(bounds[3], frame.height//2)

    def test_one_burst_and_no_automatic_toggle(self):
        self.at(299.99)
        self.assertFalse(self.f.fx.visible)
        self.at(300.3)
        self.assertTrue(self.f.fx.visible)
        self.assertTrue(self.f.hint.visible)
        calls = self.f.fx.update.call_count
        self.at(300+BURST_SECONDS+DOCK_SECONDS+.01)
        self.assertFalse(self.f.fx.visible)
        self.assertLess(self.f.button.image.getchannel('A').getextrema()[1],150)
        self.assertEqual(self.f.button.rect[2],1280)
        self.at(980)
        self.assertEqual(self.f.fx.update.call_count,calls)
        self.toggle.assert_not_called()

    def test_hover_wakes_and_click_resets(self):
        self.at(310)
        self.point = (1267,350)
        self.at(311)
        self.assertTrue(self.f.peek)
        self.assertTrue(self.f.hint.visible)
        self.point=(30,20)
        self.at(312)
        self.assertFalse(self.f.peek)
        click=SimpleNamespace(x_root=1268,y_root=350)
        self.f._press(click)
        self.f._release(click)
        self.toggle.assert_called_once()
        self.save.assert_not_called()
        self.at(611.9)
        self.assertFalse(self.f.fx.visible)
        self.at(612.3)
        self.assertTrue(self.f.fx.visible)

    def test_drag_never_toggles_and_remembers_second_monitor(self):
        self.f._press(SimpleNamespace(x_root=800,y_root=350))
        self.work=(-1920,0,0,1040,144)
        end=SimpleNamespace(x_root=-300,y_root=480)
        self.f._drag(end)
        self.f._release(end)
        self.toggle.assert_not_called()
        self.save.assert_called_once_with('-300,480')
        self.at(305)
        self.assertEqual(self.f.button.rect[2],0)
        self.work=(0,0,1280,720,96)
        self.at(309)
        self.assertEqual(self.f.button.rect[0],0)
        self.f.destroy()
        for layer in (self.f.button,self.f.hint,self.f.fx):
            layer.destroy.assert_called_once()

    def test_settings_survive_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/'settings.json')
            Settings(path).update(show_float=False,float_position='-104,422')
            settings=Settings(path)
            self.assertFalse(settings['show_float'])
            self.assertEqual(settings['float_position'],'-104,422')


class NativeSwitchTests(unittest.TestCase):
    def test_click_and_drag_bindings_on_real_layer(self):
        try:
            r=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        r.withdraw()
        self.addCleanup(r.destroy)
        clicks,saved=Mock(),Mock()
        f=FloatingSwitch(r,clicks,saved,'400,350')
        self.addCleanup(f.destroy)
        f.tick(True)
        r.update()
        self.assertTrue(winapi.is_window_visible(f.button.hwnd))
        def event(name,x,y):
            f.button.win.event_generate(name,x=34,y=34,rootx=x,rooty=y)
            r.update()
        event('<ButtonPress-1>',400,350)
        event('<ButtonRelease-1>',400,350)
        clicks.assert_called_once()
        event('<ButtonPress-1>',400,350)
        event('<B1-Motion>',510,430)
        event('<ButtonRelease-1>',510,430)
        saved.assert_called_once_with('510,430')
        clicks.assert_called_once()
        f.hide()
        self.assertFalse(winapi.is_window_visible(f.button.hwnd))
