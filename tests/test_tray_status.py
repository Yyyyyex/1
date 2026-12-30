"""Windows 托盘图标资源、状态优先级与计时器回归。"""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from PIL import Image

import trans_bubble
import tray
from sea_salt import logo

ROOT = Path(__file__).resolve().parents[1]


class TrayStatusTests(TestCase):
    def test_icon_sizes_and_open_join(self):
        with Image.open(ROOT/'bubble.ico') as ico:
            for size in [16,20,24,32,48,64,128,256]:
                self.assertIn((size,size),ico.ico.sizes())
        for dark in [False,True]:
            im=logo(256,dark)
            self.assertEqual(im.getpixel((150,126))[3],0)
            self.assertEqual(im.getpixel((0,0))[3],0)
            self.assertGreater(im.getpixel((55,78))[3],200)
        frames=[]
        for i in range(tray.FRAME_COUNT):
            with Image.open(ROOT/'assets'/'tray'/f'busy-{i:02d}.ico') as ico:
                frames.append(ico.ico.getimage((16,16)).tobytes())
        self.assertEqual(len(set(frames)),tray.FRAME_COUNT)

    def test_manual_translation_while_paused(self):
        app=SimpleNamespace(_charge=None, _wcharge=None, shown=True, error=False,
                            word_error=False, enabled=True, tray=Mock(),
                            bubble=SimpleNamespace(word_visible=False))
        def expect(state):
            trans_bubble.App._update_tip(app)
            app.tray.set_status.assert_called_with(state)
        expect('idle')
        app.enabled=False
        expect('paused')
        app._charge=(1,None)
        expect('busy')
        app._wcharge=(2,None)
        app._charge=None
        expect('busy')
        app._wcharge=None
        app.error=True
        expect('error')
        app.shown=False
        expect('paused')

    def test_animation_only_when_busy(self):
        t=tray.Tray(None,dict,lambda _:None)
        t._hwnd=123
        with patch.object(tray,'user32') as api, patch.object(t,'_refresh_icon') as redraw:
            t.set_status('busy')
            t.set_status('busy')
            api.PostMessageW.assert_called_once()
            t._on_message(123,tray.STATUS_MSG,0,0)
            api.SetTimer.assert_called_once()
            t._on_message(123,tray.WM_TIMER,tray.ICON_TIMER,0)
            self.assertEqual(t._frame,1)
            t.set_status('paused')
            t._on_message(123,tray.STATUS_MSG,0,0)
            api.KillTimer.assert_called_once()
            redraw.reset_mock()
            t._on_message(123,tray.WM_TIMER,tray.ICON_TIMER,0)
            redraw.assert_not_called()
