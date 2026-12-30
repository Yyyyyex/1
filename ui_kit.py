"""主页与偏好设置共用的颜色、品牌图形和控件。"""
import tkinter as tk
from PIL import Image, ImageDraw, ImageTk, ImageColor

from sea_salt import BLUE, SEA, INK, TEAL, MUTED, PAGE, WHITE, MINT, LINE, CORAL, logo

FONT = 'Microsoft YaHei UI'


class Artwork:
    """以三倍分辨率绘制圆角和图标，再适配 Windows 缩放。"""
    def __init__(self, w, h, bg):
        self.im = Image.new('RGB', (w*3, h*3), bg)
        self.d = ImageDraw.Draw(self.im)

    def rect(self, x, y, w, h, r, color, outline=None):
        self.d.rounded_rectangle((3*x, 3*y, 3*(x+w)-1, 3*(y+h)-1), 3*r,
                                 color, outline, width=3)

    def ocean_fill(self, x, y, w, h, r):
        # 深色蓝绿渐变保证白色文字清晰，保持原有圆角和控件尺寸。
        mask = Image.new("L", (w*3,h*3))
        ImageDraw.Draw(mask).rounded_rectangle((0,0,w*3-1,h*3-1),3*r,fill=255)
        bar = Image.new("RGB",(2,1))
        bar.putdata([ImageColor.getrgb("#0576A0"), ImageColor.getrgb("#00806F")])
        self.im.paste(bar.resize(mask.size, Image.Resampling.BILINEAR),(x*3,y*3),mask)

    def line(self, color, *points, width=2):
        self.d.line([v*3 for v in points], color, width=width*3, joint='curve')

    def shape(self, color, *points):
        self.d.polygon([v*3 for v in points], color)

    def photo(self, scale, master):
        return ImageTk.PhotoImage(self.im.resize(tuple(scale(v//3) for v in self.im.size),
                                                 Image.Resampling.LANCZOS), master=master)


def brand(parent, px=int):
    """两窗口使用相同的 64px 顶栏标志和字标。"""
    mark = tk.Label(parent, bg=WHITE, bd=0, padx=0, pady=0)
    mark.photo = ImageTk.PhotoImage(logo(px(44)), master=parent)
    mark.configure(image=mark.photo)
    mark.place(x=px(28), y=px(10))
    tk.Label(parent, text='TransBubble', font=(FONT,-px(21),'bold'), anchor='w',
             bg=WHITE, fg=INK, bd=0, padx=0, pady=0).place(
                 x=px(78), y=px(13), width=px(201), height=px(38))


def speech_art():
    """双语对话插画，主页和设置横幅共用。"""
    a = Artwork(820, 252, MINT)
    for x in range(400, 822, 16):
        for y in range(78, 248, 16):
            a.rect(x, y, 2, 2, 1, '#A4DBE3')
    for x, y, w, color in [(462, 91, 190, WHITE), (552, 150, 196, TEAL)]:
        a.rect(x, y+5, w, 54, 18, '#B2E9E3')
        a.rect(x, y, w, 54, 18, color)
    a.shape(WHITE, 481, 138, 481, 155, 500, 138)
    a.shape(TEAL, 706, 200, 728, 214, 728, 192)
    for x,y,r,color in [(708,111,12,CORAL),(730,98,6,BLUE),(435,157,7,SEA)]:
        a.shape(color, x,y-r, x+3,y-3, x+r,y, x+3,y+3, x,y+r, x-3,y+3, x-r,y, x-3,y-3)
    return a.im.crop((400*3, 66*3, 820*3, 226*3))


def rounded_button(button, w, h, bg, fill, hover, fg, size=14, bold=True,
                   outline=None, px=int):
    """给 Tk 按钮添加圆角背景，保留键盘、禁用态和 command 行为。"""
    def image(color):
        tile = Artwork(w,h,bg)
        if color == TEAL and fg == WHITE:
            tile.ocean_fill(0,0,w,h,min(12,h//2))
        else:
            tile.rect(0,0,w,h,min(12,h//2),color,outline)
        return tile.photo(px, button)
    button.tiles = image(fill), image(hover)
    button.configure(image=button.tiles[0], compound='center', fg=fg, bg=bg,
                     activebackground=bg, activeforeground=fg, width=px(w), height=px(h),
                     disabledforeground='#799397', font=(FONT,-px(size),'bold' if bold else 'normal'),
                     bd=0, relief='flat', overrelief='flat', cursor='hand2',
                     padx=0, pady=0, highlightthickness=0)
    def highlight(event):
        active = (event.type in (tk.EventType.Enter, tk.EventType.FocusIn)
                  and button['cursor'] == 'hand2' and button['state'] != 'disabled')
        button.configure(image=button.tiles[int(active)])
    for event in ('<Enter>', '<Leave>', '<FocusIn>', '<FocusOut>'):
        button.bind(event, highlight)
    button.bind('<Return>', lambda e: (button.invoke(), 'break')[1])
    return button


def language_picker(parent, variable, choices, width, px=int):
    """主页和设置页的同款语言选择器，随容器宽度更新边框。"""
    b = tk.Button(parent, textvariable=variable)
    rounded_button(b, width, 52, WHITE, '#F7FBFB', MINT, INK, 17, px=px)
    menu = tk.Menu(b, tearoff=False, font=(FONT,-px(14)))
    for option in choices:
        menu.add_radiobutton(label=option, value=option, variable=variable)

    def open_menu(*_):
        menu.tk_popup(b.winfo_rootx(), b.winfo_rooty()+b.winfo_height())

    def paint(w):
        def tile(hover):
            a = Artwork(w,52,WHITE)
            a.rect(0,0,w,52,11,'#F7FBFB',TEAL if hover else LINE)
            a.line(TEAL,w-32,23,w-26,29,w-20,23)
            return a.photo(px, b)
        b.tiles = tile(False), tile(True)
        b.configure(image=b.tiles[0])
    paint(width)
    if px is int:
        b.bind('<Configure>', lambda e: paint(e.width) if e.width != b.tiles[0].width() else None)
    b.configure(command=open_menu)
    b.bind('<Down>', open_menu)
    return b
