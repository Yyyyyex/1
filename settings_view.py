"""设置页的导航、标题与表单容器，和主页共用品牌图形。"""
import tkinter as tk
from PIL import Image, ImageDraw, ImageFont, ImageTk
from bubble_scene import BubbleScene
from ui_kit import (Artwork, brand, rounded_button, FONT, INK,
                    MUTED, TEAL, WHITE, PAGE, LINE, MINT)

# 导航名称、当前页说明和 Windows 系统图标。
CATEGORIES = {
    'provider': ('接口与模型', '选择翻译服务，配置密钥和主用模型。', '\ue774'),
    'translation': ('翻译偏好', '选择原文和译文语言，调整翻译风格与术语。', '\ue8c1'),
    'trigger': ('触发方式', '设置鼠标悬停时间，或按住指定按键翻译。', '\ue7c9'),
    'appearance': ('气泡外观', '调整阅读时的主题、字体和气泡位置。', '\ue790'),
    'ocr': ('截图识别', '管理文字识别引擎与本机语言包。', '\ue722'),
    'privacy': ('隐私与排除', '指定无需读取和翻译的程序或窗口。', '\ue72e'),
    'history': ('历史与数据', '管理本地记录、缓存和每日翻译用量。', '\ue81c'),
    'actions': ('快捷键', '查看按键组合、注册状态和常用操作。', '\ue765'),
    'profiles': ('配置与档案', '保存常用设置，随时切换不同的翻译方案。', '\ue8b7'),
}


def _custom(w):
    # 这些组件已带有交互样式，无需再套用对话框的默认控件样式。
    w.custom_style = True
    return w


def settings_header(dialog):
    header = _custom(tk.Frame(dialog.win, height=64, bg=WHITE))
    header.pack(fill='x')
    header.pack_propagate(False)
    brand(header)
    tk.Frame(header, bg=LINE).place(x=228, y=22, width=1, height=21)
    tk.Label(header, text='设置', font=(FONT,-16,'bold'), bg=WHITE, fg=INK).place(x=244,y=18)
    save = tk.Button(header, text='应用设置', command=dialog.save)
    rounded_button(save, 114, 38, WHITE, TEAL, '#00665F', WHITE).pack(
        side='right', padx=(10,32))
    dialog._save_button = save
    cancel = tk.Button(header, text='取消', command=dialog.close)
    rounded_button(cancel, 78, 38, WHITE, WHITE, MINT, INK, outline=LINE).pack(side='right')
    tk.Frame(dialog.win, height=1, bg=LINE).pack(fill='x')
    return header


def _corners(parent, color, edge, backdrop=PAGE):
    """只绘制四个圆角，调整窗口大小时不用重新生成整张背景。"""
    a = Artwork(36,36,backdrop)
    a.rect(0,0,36,36,18,color,edge)
    for i in range(2):
        for j in range(2):
            corner = a.im.crop((i*54,j*54,(i+1)*54,(j+1)*54))
            label = _custom(tk.Label(parent, bd=0, bg=PAGE, padx=0, pady=0))
            label.art = ImageTk.PhotoImage(corner.resize((18,18),Image.Resampling.LANCZOS), master=parent)
            label.configure(image=label.art)
            label.place(relx=i, rely=j, x=-18*i, y=-18*j, bordermode='outside')


def category_banner(dialog):
    banner = _custom(tk.Frame(dialog._outer, height=102, bg=MINT))
    banner.pack(fill='x', pady=(0,14))
    banner.pack_propagate(False)
    _corners(banner, MINT, None)
    dialog.category_title = tk.Label(banner, font=(FONT,-25,'bold'), bg=MINT, fg=INK)
    dialog.category_title.place(x=21, y=14)
    dialog.category_hint = tk.Label(banner, font=(FONT,-14), bg=MINT, fg=MUTED, anchor='w',
                                    justify='left', wraplength=317)
    dialog.category_hint.place(x=22, y=56)
    art = dialog.scene = BubbleScene(banner, .6)
    art.place(relx=1, x=-16, y=3, anchor='ne')
    for text, x, y, color, fill in [('Hello!', 82,31,INK,WHITE), ('你好！',150,67,WHITE,TEAL)]:
        tk.Label(art, text=text, font=(FONT,-14,'bold'), fg=color, bg=fill,
                 padx=0, pady=0, bd=0).place(x=x,y=y,anchor='center')


def settings_section(outer, title):
    # Tk 在子控件获焦时也会绘制父框的焦点边，须与四个固定圆角同色。
    panel = tk.Frame(outer, bg=WHITE, highlightthickness=1,
                     highlightbackground=LINE, highlightcolor=LINE)
    _corners(panel, WHITE, LINE)
    heading = _custom(tk.Frame(panel, bg=WHITE))
    heading.pack(fill='x', padx=20, pady=(14,7))
    dot = Artwork(18,20,WHITE)
    dot.rect(0,4,12,11,4,TEAL)
    dot.shape(TEAL,2,12,2,18,8,13)
    dot.rect(10,1,6,6,3,'#FF875B')
    heading.art = dot.photo(int, heading)
    tk.Label(heading, image=heading.art, bg=WHITE, bd=0).pack(side='left', padx=(0,6))
    tk.Label(heading, text=title, font=(FONT,-16,'bold'), bg=WHITE, fg=INK).pack(side='left')
    panel.body = tk.Frame(panel, bg=WHITE)
    panel.body.form_body = True
    panel.body.pack(fill='x', padx=20, pady=(0,16))
    return panel


def _nav_image(button, glyph, fill, color):
    a = Artwork(182,42,WHITE)
    a.rect(0,0,182,42,12,fill)
    try:
        font = ImageFont.truetype('segmdl2.ttf', 48)
        ImageDraw.Draw(a.im).text((72,63), glyph, font=font, anchor='mm', fill=color)
    except OSError:
        a.rect(20,17,8,8,4,color)
    if fill == MINT:
        a.rect(164,18,6,6,3,TEAL)
    return a.photo(int, button)


def navigation(dialog):
    side = _custom(dialog._settings_sidebar)
    tk.Label(side, text='偏好设置', bg=WHITE, fg=MUTED, font=(FONT,-13,'bold'),
             anchor='w').pack(fill='x', padx=15, pady=(0,10))
    dialog._settings_nav_buttons = {}
    for key, (title, _, glyph) in CATEGORIES.items():
        b = tk.Button(side, text=title, bg=WHITE, fg=MUTED, bd=0, relief='flat',
                      activebackground=WHITE, activeforeground=TEAL, highlightthickness=0,
                      font=(FONT,-14), cursor='hand2', compound='center', padx=0, pady=0,
                      command=lambda k=key: dialog._scroll_to_setting(k))
        b.tiles = tuple(_nav_image(b, glyph, fill, color) for fill, color in
                        ((WHITE,MUTED), (PAGE,TEAL), (MINT,TEAL)))
        b.selected = False
        b.configure(image=b.tiles[0])
        for event in ('<Enter>', '<FocusIn>'):
            b.bind(event, lambda e: _nav_state(e.widget, True))
        for event in ('<Leave>', '<FocusOut>'):
            b.bind(event, lambda e: _nav_state(e.widget, False))
        b.pack(pady=1)
        dialog._settings_nav_buttons[key] = b


def _nav_state(button, hover):
    selected = button.selected
    button.configure(image=button.tiles[2 if selected else int(hover)],
                     fg=TEAL if selected or hover else MUTED,
                     font=(FONT,-14,'bold' if selected else 'normal'))


def select_category(dialog, key):
    title, hint, _ = CATEGORIES[key]
    dialog.category_title.configure(text=title)
    dialog.category_hint.configure(text=hint)
    for name, button in dialog._settings_nav_buttons.items():
        button.selected = name == key
        _nav_state(button, False)


def appearance_preview(dialog, body):
    """使用与托盘相同的排版器，只读取待应用的选项，不更改运行中的气泡。"""
    import bubble

    sample = _custom(tk.Frame(body, bg=PAGE, width=245, height=200))
    sample.grid(row=3, column=2, rowspan=6, sticky='nsew', padx=(14,0))
    sample.grid_propagate(False)
    _corners(sample, PAGE, None, WHITE)
    body.grid_columnconfigure(2, weight=4)
    label = tk.Label(sample, bg=PAGE, bd=0)
    label.place(relx=.5, rely=.55, anchor='center')
    tk.Label(sample, text='效果预览', fg=MUTED, bg=PAGE,
             font=(FONT,-12)).place(x=12, y=7)
    dialog.preview_label = label

    def draw(*_):
        if not sample.winfo_ismapped():
            return
        try:
            size = min(20, max(10, dialog.v_font.get()))
            width = min(760, max(300, dialog.v_bubble_width.get()))
        except (tk.TclError, ValueError):
            return  # 正在手动输入数字
        theme = 'dark' if dialog.v_theme.get() == '深色' else 'light'
        family = dialog.v_font_family.get()
        above = dialog.v_bubble_side.get() == '上方'
        text = '细小的气泡向水面飘去，升起时映着光。'
        original = 'Tiny bubbles drift toward the surface, catching the light as they rise.'
        img, _, _, pos = bubble.render_card(
            text, original if dialog.v_original.get() else '', '', False,
            round(size*96/72), 420, 96, theme, family,
            side='above' if above else 'below', pointer=80, max_width=width)
        for key, title in [('original','原文'), ('copy','复制'), ('copy_original','复制原文'),
                           ('retry','重试'), ('alt','换模型')]:
            active = key == 'original' and dialog.v_original.get()
            icon, m = bubble.render_button(active, 96, title, theme, family)
            img.alpha_composite(icon, tuple(v-m for v in pos[key]))
        img.thumbnail((max(1,sample.winfo_width()-6), max(1,sample.winfo_height()-34)),
                      Image.Resampling.LANCZOS)
        label.art = ImageTk.PhotoImage(img, master=sample)
        label.configure(image=label.art)

    sample.bind('<Map>', draw)
    sample.bind('<Configure>', draw)
    for v in (dialog.v_font, dialog.v_theme, dialog.v_font_family,
              dialog.v_bubble_width, dialog.v_bubble_side, dialog.v_original):
        v.trace_add('write', draw)


def language_row(dialog, parent):
    from config import AUTO_LANG, SOURCE_LANGS, LANGS
    from ui_kit import language_picker

    row = _custom(tk.Frame(parent, bg=WHITE))
    row.pack(fill='x')
    for index, title, variable, choices in (
            (0, '原文语言', dialog.v_source, SOURCE_LANGS),
            (2, '译文语言', dialog.v_lang, LANGS)):
        row.grid_columnconfigure(index, weight=1, uniform='languages')
        tk.Label(row, text=title, fg=MUTED, bg=WHITE, font=(FONT,-13)).grid(
            row=0, column=index, sticky='w', pady=(0,5))
        language_picker(row, variable, choices, 225).grid(row=1, column=index, sticky='ew')

    def swap():
        src, tgt = dialog.v_source.get(), dialog.v_lang.get()
        if src != AUTO_LANG:
            dialog.v_source.set(tgt)
            dialog.v_lang.set(src)

    button = tk.Button(row, command=swap)
    rounded_button(button,44,44,WHITE,MINT,'#BDE8E2',TEAL,22)
    button.grid(row=1, column=1, padx=16)
    dialog.swap = button

    def refresh(*_):
        auto = dialog.v_source.get() == AUTO_LANG
        button.configure(text='→' if auto else '⇄', fg=MUTED if auto else TEAL,
                         cursor='arrow' if auto else 'hand2', takefocus=not auto)
    dialog.v_source.trace_add('write',refresh)
    refresh()
    dialog.l_lang_error = tk.Label(row, fg='#B42318', bg=WHITE, font=(FONT,-13))
    dialog.l_lang_error.grid(row=2, column=0, columnspan=3, sticky='w')
