"""桌面悬浮开关。主窗口负责点击和拖动，提示与粒子层始终穿透鼠标。"""
import math
import time
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

import winapi
from bubble import get_font
from bubble_scene import sprite
from sea_salt import INK, BLUE, logo

IDLE_SECONDS = 5 * 60
BURST_SECONDS = 1.85
DOCK_SECONDS = .48
SIZE = 68


@lru_cache(maxsize=32)
def switch_image(dpi, enabled, hover, badge_left=False):
    """透明阴影包围的玻璃圆球，图形和颜色同时区分开关状态。"""
    n = round(SIZE*dpi/96)
    u = n*3/SIZE
    image = Image.new('RGBA', (3*n,3*n))
    d = ImageDraw.Draw(image)
    def circle(x,y,r,fill,edge=None,line=1):
        d.ellipse(((x-r)*u,(y-r)*u,(x+r)*u,(y+r)*u), fill, edge, width=round(line*u))
    circle(34,36,26,(7,48,68,94))
    image = image.filter(ImageFilter.GaussianBlur(3*u))
    d = ImageDraw.Draw(image)
    rim = BLUE if enabled else '#C17936'
    circle(34,34,27, '#F8FFFF', '#FFFFFF',2)
    circle(34,34,25.6, '#DAF6F3' if enabled else '#EAF1F4', rim if hover else '#AFD9DF',1.5)
    circle(34,32,23,'#F8FFFF' if enabled else '#F6F9FB')
    d.arc((11*u,11*u,57*u,57*u),198,286,'white',width=round(2*u))
    image = image.resize((n,n),Image.Resampling.LANCZOS)
    size = round(40*dpi/96)
    mark = logo(size)
    if not enabled:
        mark = Image.blend(mark,mark.convert('LA').convert('RGBA'),.62)
    image.alpha_composite(mark,((n-size)//2, (n-size)//2))
    badge = Image.new('RGBA',(3*n,3*n))
    d = ImageDraw.Draw(badge)
    circle(52,52,10.2, '#009D83' if enabled else '#E87A25', '#FFFFFF',1.8)
    if enabled:
        d.line([(x*u,y*u) for x,y in ((47.4,52),(50.7,55.3),(56.7,48.5))],
               'white',width=round(2.3*u),joint='curve')
    else:
        for x in (48.5,53):
            d.rounded_rectangle((x*u,48*u,(x+2.5)*u,56*u),u,fill='white')
    image.alpha_composite(badge.resize((n,n),Image.Resampling.LANCZOS),
                          (-round(36*dpi/96) if badge_left else 0, 0))
    return image


@lru_cache(maxsize=24)
def caption(dpi, text):
    s = dpi/96
    font = get_font(round(13*s))
    w, h = round(font.getlength(text)+26*s), round(34*s)
    im = Image.new('RGBA',(w,h))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0,0,w-1,h-1),round(14*s),INK+'F2')
    d.text((w//2,h//2),text,font=font,anchor='mm',fill='white')
    return im


def _rise_path(i, p, space):
    """以开关中心为原点。纵向位移恒为负，顶部空间不足时沿上沿散开。"""
    room = max(0., min(1., (space - 34) / 116))
    rise = min(space - 7, 80 + i*31 % 64)
    spread = (12 + i*43 % 76) + (1-room)*35
    x = 5 + spread*(1-(1-p)**2) + math.sin(p*7+i)*7
    dy = -(17 + (rise-17) * (.8*p + .2*p*p))
    return x, dy


def burst(dpi, elapsed, inward, headroom):
    """24 颗小泡交错上浮。可用高度按当前显示器工作区计算。"""
    s = dpi/96
    size = round(312*s)
    im = Image.new('RGBA',(size,size))
    space = headroom / s
    room = max(0., min(1., (space - 34) / 116))
    for i in range(24):
        p = (elapsed-(i*7 % 24)*.026)/(.97+(i%5)*.065)
        if not 0 < p < 1:
            continue
        x,dy = _rise_path(i,p,space)
        r = max(1,round((3+i*5%9)*s*min(1,p*7)*(.45+.55*room)))
        bead = sprite(r, ('mint','sky','mint','sky','amber')[i%5])
        fade = .42 + .20*room
        if p > fade:
            bead = bead.copy()
            bead.putalpha(bead.getchannel('A').point(lambda a:a*(1-p)/(1-fade)))
        im.alpha_composite(bead,(round(size/2+inward*x*s-r*2-2),
                                 round(size/2+dy*s-r*2-2)))
    return im


class FloatingSwitch:
    def __init__(self, root, toggle, save_position, position='', *, clock=time.monotonic):
        self.clock = clock
        self.toggle = toggle
        self.save_position = save_position
        self.button = winapi.LayeredWindow(root, click_through=False)
        self.fx = winapi.LayeredWindow(root)
        self.hint = winapi.LayeredWindow(root)
        self.button.win.configure(cursor='hand2')
        self.button.win.bind('<ButtonPress-1>',self._press)
        self.button.win.bind('<B1-Motion>',self._drag)
        self.button.win.bind('<ButtonRelease-1>',self._release)
        self.pressed = None
        self.dragged = False
        self.last = clock()
        self.next_tick = self.next_monitor = 0
        self.key = self.hint_key = None
        self.peek = False
        self.enabled = True
        self.previous_mouse = None
        try:
            x,y = map(int,position.split(','))
            if max(abs(x),abs(y)) > 100000:
                raise ValueError
        except (ValueError,AttributeError):
            l,t,r,b,dpi = winapi.monitor_at(*winapi.cursor_pos(),work_area=True)
            x,y = r-round(58*dpi/96), round(t+(b-t)*.58)
        self._locate(x,y)
        self.center = self.anchor

    def _locate(self,x,y):
        self.area = winapi.monitor_at(x,y,work_area=True)
        l,t,r,b,self.dpi = self.area
        self.scale = self.dpi/96
        pad = round(SIZE*self.scale/2)
        self.anchor = max(l+pad,min(r-pad,x)),max(t+pad,min(b-pad,y))

    def contains(self,x,y):
        cx,cy = self.center
        return self.pressed is not None or (self.button.visible and
            self.button.contains(x,y) and math.hypot(x-cx,y-cy) <= 31*self.scale)

    def _press(self,event):
        self.pressed = event.x_root,event.y_root,self.center
        self.dragged = False

    def _drag(self,event):
        if self.pressed is None:
            return
        x,y,(cx,cy) = self.pressed
        dx,dy = event.x_root-x,event.y_root-y
        if not self.dragged and math.hypot(dx,dy) < 5*self.scale:
            return
        self.dragged = True
        self.last = self.clock()
        self._locate(cx+dx,cy+dy)
        self.tick(self.enabled,force=True)

    def _release(self,event):
        if self.pressed is None:
            return
        self._drag(event)
        self.pressed = None
        self.last = self.clock()
        self.peek = False
        if self.dragged:
            self.save_position('%d,%d' % self.anchor)
        else:
            self._locate(*self.center)
            self.toggle()
        self.next_tick = 0

    def _message(self,text,inward):
        if not text:
            self.hint_key = None
            self.hint.hide()
            return
        x,y = self.center
        key = text,x,y,self.dpi
        if self.hint_key != key:
            im = caption(self.dpi,text)
            gap = round(36*self.scale)
            self.hint.update(im,x+gap if inward>0 else x-gap-im.width,y-im.height//2)
            self.hint_key = key

    def tick(self,enabled,force=False):
        now = self.clock()
        if not force and now < self.next_tick and enabled == self.enabled:
            return
        self.enabled = enabled
        if now >= self.next_monitor:
            self._locate(*self.anchor)
            self.next_monitor = now + 2
        l,t,r,b,dpi = self.area
        x,y = self.anchor
        mouse = winapi.cursor_pos()
        inward = 1 if x < (l+r)/2 else -1
        idle = now-self.last-IDLE_SECONDS
        moving = 0 <= idle < BURST_SECONDS+DOCK_SECONDS
        self.next_tick = now + (.032 if moving else .08)
        if 0 <= idle < BURST_SECONDS and not self.pressed:
            fx = burst(dpi, idle, inward, y-t)
            self.fx.update(fx,x-fx.width//2,y-fx.height//2)
        else:
            self.fx.hide()

        # 只有开关本身的点击或拖动会重置计时，普通鼠标移动不会重复触发提醒。
        progress = min(1.,max(0.,(idle-BURST_SECONDS)/DOCK_SECONDS))
        progress = progress*progress*(3-2*progress)
        edge = l if inward>0 else r
        rest = edge + inward*round(7*self.scale)
        if progress == 1 and mouse != self.previous_mouse:
            distance = math.hypot(mouse[0]-rest,mouse[1]-y)
            self.peek = distance < (70 if self.peek else 39)*self.scale
        elif progress < 1:
            self.peek = False
        self.previous_mouse = mouse
        target = edge + inward*round(26*self.scale) if self.peek else rest
        if self.pressed and not self.dragged:
            cx,cy = self.pressed[2]
        else:
            cx,cy = round(x+(target-x)*progress),y
        self.center = cx,cy
        over = math.hypot(mouse[0]-cx,mouse[1]-cy) < 30*self.scale
        opacity = 1 if self.peek else 1-.52*progress
        key = cx,cy,dpi,enabled,over,opacity
        if self.key != key or not self.button.visible:
            img = switch_image(dpi,enabled,over,progress > .45 and inward < 0)
            ox,oy = cx-img.width//2,cy-img.height//2
            if opacity < 1 or ox < l or ox+img.width > r:
                img = img.copy()
                img.putalpha(img.getchannel('A').point(lambda a:a*opacity))
                # 相邻显示器之间也只露出半颗，避免另一半跨屏挡住内容。
                a,bound = max(0,l-ox),min(img.width,r-ox)
                img = img.crop((a,0,bound,img.height))
                ox += a
            self.button.update(img,ox,oy)
            self.key = key
        if self.pressed:
            text = ''
        elif 0 <= idle < BURST_SECONDS:
            text = '5 分钟未点击，即将半隐藏'
        elif over and (progress == 0 or self.peek):
            text = '点击暂停翻译' if enabled else '点击恢复翻译'
        else:
            text = ''
        self._message(text,inward)

    def hide(self):
        self.pressed = self.hint_key = self.key = None
        for layer in (self.button,self.hint,self.fx):
            layer.hide()

    def destroy(self):
        for layer in (self.button,self.hint,self.fx):
            layer.destroy()
