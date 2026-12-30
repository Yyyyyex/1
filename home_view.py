"""随行翻译的主页视图。示例完全离线，不向翻译服务发送请求。"""
import tkinter as tk
from bubble_scene import BubbleScene
from sea_salt import HOVER, PRESSED, SEA, BLUE
from ui_kit import (Artwork, brand, rounded_button, language_picker, FONT,
                    INK, TEAL, MUTED, PAGE, WHITE, MINT, LINE)
from config import AUTO_LANG, LANGS, SOURCE_LANGS

HELLO = {
    '简体中文': '你好，世界！', '繁体中文': '你好，世界！', 'English': 'Hello, world!',
    '日本語': 'こんにちは、世界！', '한국어': '안녕, 세상!', 'Français': 'Bonjour, monde !',
    'Deutsch': 'Hallo, Welt!', 'Español': '¡Hola, mundo!', 'Português': 'Olá, mundo!',
    'Italiano': 'Ciao, mondo!', 'Nederlands': 'Hallo, wereld!', 'Polski': 'Witaj, świecie!',
    'Русский': 'Привет, мир!', 'Українська': 'Привіт, світе!', 'Türkçe': 'Merhaba, dünya!',
    'Tiếng Việt': 'Xin chào thế giới!', 'Bahasa Indonesia': 'Halo, dunia!',
    'ไทย': 'สวัสดีชาวโลก!', 'العربية': 'مرحبًا بالعالم!', 'हिन्दी': 'नमस्ते दुनिया!',
}


def backdrop():
    a = Artwork(820, 626, PAGE)
    a.rect(0, 0, 820, 64, 0, WHITE)
    a.rect(0, 64, 820, 196, 0, MINT)
    a.rect(32, 231, 756, 159, 19, '#E6EFF0')
    a.rect(32, 228, 756, 159, 19, WHITE, LINE)
    a.rect(32, 492, 756, 1, 0, LINE)
    a.line(MUTED, 35,584, 42,581, 49,584, 49,591, 47,595, 42,599, 37,595, 35,591, 35,584)
    a.line(TEAL, 39,589, 42,592, 46,587)
    return a


def action_tile(region, hover):
    a = Artwork(370, 76, PAGE)
    a.rect(0, 0, 370, 76, 15, '#F7FFFD' if hover else WHITE, TEAL if hover else LINE)
    a.rect(18, 16, 44, 44, 13, '#DCF2FC' if region else MINT)
    if region:
        for dx in (-1, 1):
            for dy in (-1, 1):
                x, y = 40+dx*10, 38+dy*10
                a.line(TEAL, x-dx*6,y, x,y, x,y-dy*6)
        a.rect(35, 34, 10, 8, 1, BLUE)
    else:
        a.rect(31, 28, 18, 22, 3, TEAL)
        a.rect(33, 30, 14, 18, 2, MINT)
        a.rect(35, 26, 10, 6, 2, SEA)
        a.line(TEAL, 36,37, 44,37)
        a.line(TEAL, 36,42, 42,42)
    a.line(MUTED, 343,34, 348,39, 343,44)
    return a


def build_home(home):
    win = home.win
    factor = min(win.winfo_fpixels('1i')/96, (win.winfo_screenwidth()-32)/820,
                 (win.winfo_screenheight()-94)/626)
    def px(n):
        return round(n*factor)

    def font(size, bold=False):
        return (FONT, -px(size), 'bold' if bold else 'normal')

    def place(widget, x, y, w, h):
        widget.place(x=px(x), y=px(y), width=px(w), height=px(h))
        return widget

    def label(text, x, y, w, h, size=14, fg=INK, bg=WHITE, bold=False, anchor='w'):
        return place(tk.Label(panel, text=text, bg=bg, fg=fg, anchor=anchor, bd=0,
                              padx=0, pady=0, font=font(size, bold)), x,y,w,h)

    def button(text, command, x,y,w,h, normal, hover, fg=INK, size=14, bold=False):
        photos = [a.photo(px, win) for a in (normal, hover)]
        b = tk.Button(panel, text=text, command=command, image=photos[0], compound='center',
                      fg=fg, activeforeground=fg, bg=WHITE, activebackground=WHITE,
                      relief='flat', overrelief='flat', bd=0, highlightthickness=0,
                      font=font(size, bold), cursor='hand2', padx=0, pady=0,
                      disabledforeground='#80989E')
        def highlight(event):
            active = event.type in (tk.EventType.Enter, tk.EventType.FocusIn) and b['cursor'] == 'hand2'
            b.configure(image=photos[active and b['state'] != 'disabled'])
        for event in ('<Enter>', '<Leave>', '<FocusIn>', '<FocusOut>'):
            b.bind(event, highlight)
        b.bind('<Return>', lambda e: (b.invoke(), 'break')[1])
        return place(b,x,y,w,h)

    def pill(text, command, x,y,w,h, bg=WHITE, color=WHITE, hover=MINT,
             fg=TEAL, border=None, size=14, bold=True):
        b = tk.Button(panel, text=text, command=command)
        rounded_button(b, w, h, bg, color, hover, fg, size, bold, border, px)
        return place(b,x,y,w,h)

    panel = tk.Frame(win, bg=PAGE, width=px(820), height=px(626))
    panel.pack()
    panel.art = backdrop().photo(px, win)
    place(tk.Label(panel, image=panel.art, bd=0), 0,0,820,626)
    brand(panel, px)
    if home.on_shortcuts:
        home.b_shortcuts = pill('快捷键', home.on_shortcuts, 262,14,88,36, fg=INK, border=LINE)
    home.l_state = label('', 385, 15, 208, 34, 13, anchor='e')
    if home.on_toggle:
        home.b_pause = pill('', home.on_toggle, 606,14,94,36, color=MINT, hover=HOVER)
    if home.on_settings:
        pill('设置', home._open_settings, 712,14,76,36, fg=INK, border=LINE)
    home.set_enabled(home.enabled)
    label('随行翻译气泡', 46, 94, 346, 52, 34, INK, MINT, True)
    label('鼠标悬停在文字上，即可查看译文。', 48, 155, 344, 30, 16, MUTED, MINT)
    label('启动后可从系统托盘重新打开主页。', 48, 184, 344, 22, 13, MUTED, MINT)
    home.scene = place(BubbleScene(panel, factor), 400,66,420,160)
    home.example_source = label('', 470,101,174,29,18,INK,WHITE,True,'center')
    home.example_target = label('', 562,157,176,40,18,WHITE,TEAL,True,'center')

    def language(title, key, choices, x):
        value = home.data.get(key)
        var = tk.StringVar(win, value if value in choices else choices[0])
        label(title, x,246,180,24,13,MUTED)
        b = language_picker(panel, var, choices, 314, px)
        return var, place(b, x,276,314,52)

    home.v_source,home.c_source = language('原文语言','source_lang',SOURCE_LANGS,56)
    home.v_target,home.c_target = language('译文语言','target_lang',LANGS,450)
    def swap():
        src, tgt = home.v_source.get(), home.v_target.get()
        if src != AUTO_LANG:
            home.v_source.set(tgt)
            home.v_target.set(src)
    home.swap = pill('',swap,388,280,44,44,color=MINT,hover=HOVER,size=22)
    home.l_hint = label('',56,338,704,32,13,MUTED)
    home.l_error = label('',56,338,704,32,13,'#B42318')
    if home.on_translate:
        for region, x, text, action in [(False,32,'剪贴板翻译','clipboard'),
                                        (True,418,'框选截图翻译','region')]:
            if home.hotkey_labels is not None:
                shortcut = home.hotkey_labels.get(4 if region else 3)
                text += '\n' + (shortcut or '快捷键未生效')
            b = button(text, lambda a=action: home._translate(a), x,402,370,76,
                       action_tile(region,False), action_tile(region,True),INK,14 if home.hotkey_labels is not None else 16,True)
            if region:
                home.b_region = b
            else:
                home.b_clipboard = b
    home.l_api = label('',34,507,461,26,14,TEAL,PAGE,True)
    if home.on_settings:
        home.b_settings = pill('接口设置', home._open_settings, 32,535,90,30,PAGE,MINT,HOVER,TEAL)
    pill('退出程序' if home.startup else '关闭',home._exit if home.startup else home.close,
         492,510,104,50,PAGE,PAGE,'#E4EDEE',MUTED)
    home.b_start = pill('开始使用  →' if home.startup else '保存并关闭', home._start,
                        608,510,180,50,PAGE,TEAL,PRESSED,WHITE,size=16)
    label('翻译内容会发送给所选服务商。可在「设置 → 隐私与排除」中跳过敏感窗口。',
          58,576,724,28,13,MUTED,PAGE)
    for var in (home.v_source, home.v_target):
        var.trace_add('write', lambda *_: home._update_hint())
    home._update_hint()
    home._refresh_api()
