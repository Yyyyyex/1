"""气泡布局、状态和指向回归测试。"""
import unittest
from PIL import ImageChops
import bubble


class SpeechBubbleTests(unittest.TestCase):
    def test_tail_and_controls(self):
        for dpi in (96, 120, 144, 192):
            for theme in ('light', 'dark'):
                for side in ('above', 'below'):
                    img, m, (w, h), pos = bubble.render_card(
                        '一杯热茶让雨天的午后更加惬意。', '', 'model', False,
                        round(17*dpi/96), 500, dpi, theme=theme, side=side, pointer=100)
                    tip_y = m+h+round(4*dpi/96) if side == 'above' else m-round(4*dpi/96)
                    self.assertGreater(img.getpixel((m+100,tip_y))[3], 200)
                    self.assertLess(img.getpixel((m+145,tip_y))[3], 160)
                    last = m
                    for key in ('alt','retry','copy_original','copy','original'):
                        x,y = pos[key]
                        self.assertGreaterEqual(x, last)
                        bw,bh = bubble.button_size('已复制' if key == 'copy' else '原文', dpi)
                        last = x+bw
                        self.assertLessEqual(y+bh, m+h)
                    self.assertLessEqual(last, m+w)

    def test_model_hidden_until_hover(self):
        def card(status, hover=None):
            return bubble.render_card('你好', '', status, False, 17, 450, 96, hover=hover)
        idle, short, hover = card('very-long-name'*10), card('abc'), card('abc','body')
        self.assertEqual(idle[1:], hover[1:])
        self.assertEqual(idle[0].tobytes(), short[0].tobytes())
        diff = ImageChops.difference(short[0], hover[0]).convert('RGB').getbbox()
        self.assertIsNotNone(diff)
        self.assertGreater(diff[1], short[3]['alt'][1])

    def test_loading_and_arrival_frames(self):
        def frame(text, age, ready):
            return bubble.render_card(text, '', '翻译中…', False, 17, 420, 96,
                                      age=age, result_age=ready)
        start = frame('', 0, None)
        wait = frame('', .36, None)
        delayed = frame('', 6, None)
        self.assertEqual(start[1:], wait[1:])
        self.assertNotEqual(start[0].tobytes(), wait[0].tobytes())
        self.assertNotEqual(wait[0].tobytes(), delayed[0].tobytes())
        burst = frame('气泡', 3, .38)
        settled = frame('气泡', 5, 2)
        self.assertEqual(burst[1:], settled[1:])
        self.assertNotEqual(burst[0].tobytes(), settled[0].tobytes())
        self.assertEqual(settled[0].tobytes(), frame('气泡', 10, 7)[0].tobytes())
        self.assertEqual(bubble._float_offset(5, 2), 0)

    def test_stream_does_not_restart_animation(self):
        from unittest.mock import patch, Mock
        b = object.__new__(bubble.Bubble)
        b._render = Mock()
        b._state = dict(text='', error=False, born=0)
        with patch.object(bubble.time, 'monotonic', side_effect=[1, 3, 4]):
            b.update('气', '翻译中…')
            b.update('气泡', 'model')
            self.assertEqual(b._state['ready'], 1)
            b.update('', '翻译中…')
            self.assertIsNone(b._state['ready'])
            b.update('泡泡', 'model')
            self.assertEqual(b._state['ready'], 4)
