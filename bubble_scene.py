"""主页和设置横幅中的浮泡。只移动小图像，避免重复绘制文字和背景。"""
import math
import time
import tkinter as tk
from functools import lru_cache

from PIL import Image, ImageDraw, ImageTk

from ui_kit import MINT, speech_art

# 插画坐标系为 420 × 160，运动路径绕开两块语言示例。
# 横坐标、起始高度、结束高度、半径、周期、相位、颜色
TRACKS = (
    (15, 145, 18, 8, 4.2, .39, 'mint'),
    (45, 76, 12, 5, 3.2, .66, 'sky'),
    (69, 151, 98, 11, 4.8, .31, 'mint'),
    (95, 153, 112, 5, 3.0, .54, 'amber'),
    (273, 71, 15, 7, 3.8, .26, 'sky'),
    (373, 147, 18, 13, 5.1, .49, 'mint'),
    (396, 142, 18, 6, 3.7, .21, 'amber'),
    (404, 129, 14, 5, 4.6, .77, 'sky'),
    (105, 86, 109, 4, 2.8, .12, 'sky'),
    (105, 86, 109, 5, 2.8, .62, 'mint'),
)
COLORS = {
    'mint': ('#38BDAD','#8CE7DB'),
    'sky': ('#4AACC0','#A4E4F0'),
    'amber': ('#FA8854','#FFC590'),
}


def position(track, elapsed):
    x, start, end, radius, period, phase, color = track
    t = (phase + elapsed/period) % 1
    y = start + (end-start)*t
    if end > start:
        # 两颗小泡沿弧线从原文下缘滑向译文左侧。
        x += 40*t
        y += 6*math.sin(math.pi*t)
    else:
        x += min(radius*.6, 6) * math.sin(math.tau*t + phase*8)
    # 平滑长出，到顶端时收小消失。
    scale = min(1., t*7, (1-t)*6)
    scale = scale*scale*(3-2*scale)
    return x, y, radius*scale, color


@lru_cache(maxsize=160)
def sprite(r, color, pop=0):
    """带半透明轮廓和弧形反光的气泡。破裂时扩散为六颗小水珠。"""
    outline, fill = COLORS[color]
    size = 4*r+4
    k = 3
    c, radius = size*k//2, r*k
    im = Image.new('RGBA', (size*k, size*k))
    d = ImageDraw.Draw(im)
    if pop:
        p = pop/8
        for n in range(6):
            angle = math.tau*n/6 + .3
            distance = radius*(.7+1.15*p)
            x = c + math.cos(angle)*distance
            y = c + math.sin(angle)*distance
            dot = max(1, radius*.25*(1-p))
            d.ellipse((x-dot,y-dot,x+dot,y+dot), fill=outline)
    else:
        d.ellipse((c-radius,c-radius,c+radius,c+radius), fill=fill+'99',
                  outline=outline+'DF', width=k)
        a = radius*.73
        d.arc((c-a,c-a,c+a,c+a), 195,278,'white',width=max(k,round(radius*.23)))
        d.arc((c-a,c-a,c+a,c+a), 12,73,outline+'8F',width=k)
        d.ellipse((c+.23*radius,c+.18*radius,c+.46*radius,c+.41*radius),fill='white')
    return im.resize((size,size),Image.Resampling.LANCZOS)


class BubbleScene(tk.Canvas):
    def __init__(self, parent, scale=1.):
        self.scale = scale
        size = (round(420*scale),round(160*scale))
        super().__init__(parent, width=size[0], height=size[1], bd=0, highlightthickness=0, bg=MINT)
        self.background = ImageTk.PhotoImage(speech_art().resize(size,Image.Resampling.LANCZOS), master=self)
        self.create_image(0,0,image=self.background,anchor='nw')
        self.items = [self.create_image(0,0) for _ in TRACKS]
        self.images = {}
        self.pops = {}
        self.restart = {}
        self.current = {}
        self.timer = None
        self.start = time.monotonic()
        self.bind('<Map>', self._start)
        self.bind('<Unmap>', self._stop)
        self.bind('<Destroy>', self._stop)
        self.bind('<Motion>', self._touch)

    def _start(self, _):
        if self.timer is None:
            self._tick()

    def _stop(self, _):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None

    def _position(self, item, track, now):
        # 破裂后从路径底部重新长出，避免在半空突然闪现。
        elapsed = now - self.restart.get(item, self.start)
        return position(track, elapsed)

    def _touch(self, event):
        now = time.monotonic()
        for item, track in zip(self.items, TRACKS):
            if item in self.pops:
                continue
            x,y,r,_ = self._position(item, track, now)
            if r > 2 and math.hypot(event.x/self.scale-x, event.y/self.scale-y) <= r+2:
                self.pops[item] = now, x, y, r

    def _tick(self):
        now = time.monotonic()
        for item, track in zip(self.items, TRACKS):
            x,y,r,color = self._position(item, track, now)
            pop = 0
            if item in self.pops:
                since, x, y, r = self.pops[item]
                pop = 1 + int((now-since)*28)
                if pop > 8:
                    if now-since < .7:
                        self.itemconfigure(item, state='hidden')
                        continue
                    self.current.pop(item, None)
                    del self.pops[item]
                    self.restart[item] = now + track[4]*track[5]
                    self.itemconfigure(item, state='hidden')
                    continue
            radius = round(r*self.scale)
            if radius < 1:
                self.itemconfigure(item, state='hidden')
                self.current.pop(item, None)
                continue
            key = radius,color,pop
            if key not in self.images:
                self.images[key] = ImageTk.PhotoImage(sprite(*key),master=self)
            self.coords(item,round(x*self.scale),round(y*self.scale))
            if self.current.get(item) != key:
                self.itemconfigure(item,image=self.images[key],state='normal')
                self.current[item] = key
        self.timer = self.after(33,self._tick)
