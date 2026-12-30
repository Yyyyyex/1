"""随行翻译的对话框配色。仅对传入的控件树应用样式。"""
import tkinter as tk
from tkinter import ttk

from tkinter import font as tkfont
from sea_salt import HOVER, PRESSED, SEA
from ui_kit import Artwork, FONT, PAGE, WHITE, INK, MUTED, TEAL, MINT, LINE, rounded_button

BODY = (FONT, -13)
TITLE = (FONT, -16, 'bold')


def _register_styles(win):
    """借用 clam 的可着色元素，保持其他窗口使用的 Windows 主题不变。"""
    style = ttk.Style(win)
    if 'Ocean.tab' in style.element_names():
        return
    for name, source in [('tab', 'tab'), ('client', 'client'), ('field', 'Combobox.field'),
                         ('downarrow', 'downarrow')]:
        style.element_create('Ocean.' + name, 'from', 'clam', source)
    style.layout('Ocean.TNotebook', [('Ocean.client', {'sticky': 'nswe'})])
    style.layout('Ocean.TNotebook.Tab', [('Ocean.tab', {'sticky': 'nswe', 'children': [
        ('Notebook.padding', {'sticky': 'nswe', 'children': [
            ('Notebook.focus', {'sticky': 'nswe', 'children': [
                ('Notebook.label', {'sticky': 'nswe'})]})]})]})])
    style.configure('Ocean.TNotebook', background=WHITE, bordercolor=WHITE,
                    lightcolor=WHITE, darkcolor=WHITE, tabmargins=(0, 4, 0, 0))
    style.configure('Ocean.TNotebook.Tab', font=(FONT, -14, 'bold'), padding=(20, 9),
                    foreground=MUTED, background=PAGE, bordercolor=PAGE,
                    lightcolor=PAGE, darkcolor=PAGE)
    style.map('Ocean.TNotebook.Tab', background=[('selected', TEAL), ('active', MINT)],
              foreground=[('selected', WHITE), ('active', INK)])
    style.layout('Ocean.TCombobox', [
        ('Ocean.downarrow', {'side': 'right', 'sticky': 'ns'}),
        ('Ocean.field', {'sticky': 'nswe', 'children': [
            ('Combobox.padding', {'sticky': 'nswe', 'children': [
                ('Combobox.textarea', {'sticky': 'nswe'})]})]})])
    style.configure('Ocean.TCombobox', padding=(7, 5), arrowsize=18, arrowcolor=TEAL,
                    background=MINT, foreground=INK, bordercolor=LINE, lightcolor=MINT,
                    darkcolor=MINT, fieldbackground=WHITE, selectbackground=TEAL,
                    selectforeground=WHITE)
    style.map('Ocean.TCombobox', fieldbackground=[('readonly', WHITE)],
              bordercolor=[('focus', TEAL)], foreground=[('readonly', INK)])


def _button(button):
    if hasattr(button, 'tiles'):
        return
    if getattr(button.winfo_toplevel(), 'settings_view', False):
        text = button['text']
        danger = text.startswith(('删除','清空','重置'))
        fill, fg, hover = ('#FFF0E9','#AB4528','#FFDDCE') if danger else (MINT,TEAL,HOVER)
        width = tkfont.Font(root=button, font=BODY).measure(text) + 22
        rounded_button(button, width, 28 if text == '删除' else 34, WHITE,
                       fill, hover, fg, 13, False)
        return
    text = button['text']
    if text in ('应用设置', '复制译文', '复制解释', '下载所选语言包'):
        bg, fg, pressed = TEAL, WHITE, PRESSED
    elif text.startswith(('清空', '删除', '重置')):
        bg, fg, pressed = '#FFF0E9', '#A13B21', '#FFDFD2'
    elif text in ('关闭', '取消'):
        bg, fg, pressed = '#E3ECEE', INK, LINE
    else:
        bg, fg, pressed = MINT, TEAL, HOVER
    button.configure(bg=bg, fg=fg, activebackground=pressed, activeforeground=fg,
                     disabledforeground='#78929B' if bg != TEAL else HOVER,
                     font=BODY, bd=0, relief='flat', cursor='hand2', highlightthickness=1,
                     highlightbackground=bg, highlightcolor=INK,
                     padx=6, pady=2 if text == '删除' else 5)


def _toggle(widget, bg):
    if hasattr(widget, 'switch_images'):
        return
    def tile(on):
        a = Artwork(40,22,bg)
        a.rect(0,2,32,18,9,TEAL if on else '#B0C3C8')
        a.rect(16 if on else 2,4,14,14,7,WHITE)
        return a.photo(int, widget)
    widget.switch_images = tile(False), tile(True)
    widget.configure(indicatoron=False, image=widget.switch_images[0],
                     selectimage=widget.switch_images[1], compound='left',
                     selectcolor=bg, activebackground=bg, relief='flat', bd=0,
                     highlightthickness=1, highlightbackground=bg, highlightcolor=TEAL)


def _field(widget):
    widget.configure(bg=WHITE, fg=INK, bd=4, relief='flat', highlightthickness=1,
                     highlightcolor=TEAL, highlightbackground=LINE,
                     selectbackground=TEAL, selectforeground=WHITE)
    if isinstance(widget, tk.Listbox):
        widget.configure(font=(FONT, -14), activestyle='none', height=1)
        return
    widget.configure(insertbackground=INK)
    if getattr(widget.winfo_toplevel(), 'settings_view', False):
        widget.configure(bg='#F7FBFB', bd=6)
    if not isinstance(widget, tk.Text):
        widget.configure(font=BODY)
    elif 'translation' in widget.tag_names():
        # 由 expand 分配余下高度，避免默认 24 行把复制按钮挤出窗口。
        widget.configure(width=1, height=1, padx=18, pady=12, spacing2=5, font=(FONT, -16))
        widget.tag_configure('section', foreground=TEAL, font=(FONT, -14, 'bold'), spacing3=7)
        widget.tag_configure('original', foreground=MUTED)
        widget.tag_configure('translation', foreground=INK)


def _section(box):
    box.configure(bg=WHITE, fg=TEAL, font=TITLE, relief='flat', bd=0, padx=16,
                  pady=12, highlightthickness=1, highlightbackground='#E0ECEE', highlightcolor='#E0ECEE')
    if not box['labelwidget']:
        heading = tk.Frame(box, bg=WHITE, padx=17, pady=2)
        tk.Frame(heading, bg=SEA, width=4, height=16).pack(side='left', padx=(0, 9))
        tk.Label(heading, text=box['text'], font=TITLE, fg=INK, bg=WHITE).pack(side='left')
        box.configure(labelwidget=heading)
    _form_layout(box)


def _form_layout(box):
    # 表单的主列随窗口伸缩，短数字和下拉选项保留原宽。
    if box.grid_slaves():
        box.grid_columnconfigure(0, minsize=102)
        box.grid_columnconfigure(1, weight=1)
        for field in box.grid_slaves(column=1):
            if isinstance(field, tk.Text) or (isinstance(field, tk.Entry) and int(field['width']) >= 40):
                field.grid_configure(sticky='ew', pady=4)
            elif isinstance(field, tk.Frame) and field.grid_info()['columnspan'] == 1:
                field.grid_configure(sticky='ew')


def _wrap_label(label):
    """整行的说明随容器换行，行末提示只占前面控件剩下的空间。"""
    if label.winfo_manager() != 'pack':
        return
    info = label.pack_info()
    if info['fill'] == 'x' and int(label['wraplength']):
        label.bind('<Configure>', lambda e: label.configure(wraplength=max(100, e.width - 6)),
                   add='+')
    elif info['side'] == 'left' and len(label['text']) > 18 and not int(label['width']):
        # 按设置窗口最小宽度、同一行其余控件的占用量留出说明栏。
        label.configure(wraplength=244, justify='left')


def _visit(w, bg):
    if getattr(w,'custom_style',False):
        return
    if isinstance(w, tk.LabelFrame):
        bg = WHITE
        _section(w)
    elif isinstance(w, tk.Frame):
        old = w['bg'].lower()
        if getattr(w,'form_body',False):
            _form_layout(w)
        if old == SEA.lower():
            bg = old
        elif old == LINE.lower():
            bg = LINE
        elif old == WHITE.lower():
            bg = WHITE
        if w['relief'] == 'solid':
            w.configure(relief='flat', bd=0, highlightthickness=1,
                        highlightbackground=LINE, highlightcolor=LINE)
        w.configure(bg=bg)
    elif isinstance(w, tk.Canvas):
        if w['relief'] == 'solid':
            bg = WHITE
            w.configure(height=1, relief='flat')
        w.configure(bg=bg, bd=0, highlightthickness=0)
    elif isinstance(w, tk.Label):
        fg = w['fg'].lower()
        if fg in ('#666', '#888', '#667085'):
            fg = MUTED
        elif fg in ('#1a7f37', '#1f2633') or w['text'] == 'TransBubble':
            fg = TEAL
        elif not fg.startswith('#'):
            fg = INK
        w.configure(bg=bg, fg=fg)
        if str(w['font']) == 'TkDefaultFont':
            w.configure(font=BODY)
        _wrap_label(w)
    elif isinstance(w, tk.Button):
        _button(w)
    elif isinstance(w, (tk.Checkbutton, tk.Radiobutton)):
        w.configure(bg=bg, fg=INK, font=BODY, activebackground=MINT, activeforeground=INK,
                    selectcolor=MINT, disabledforeground=MUTED, cursor='hand2', pady=3)
        if (isinstance(w, tk.Checkbutton) and getattr(w.winfo_toplevel(), 'settings_view', False)
                and w['text'] != '备用'):
            _toggle(w, bg)
    elif isinstance(w, ttk.Combobox):
        w.configure(style='Ocean.TCombobox', font=BODY)
    elif isinstance(w, (tk.Entry, tk.Spinbox, tk.Text, tk.Listbox)):
        _field(w)
    elif isinstance(w, tk.Scale):
        w.configure(bg=TEAL, activebackground=INK, troughcolor=MINT, bd=0,
                    sliderrelief='flat', highlightthickness=0, width=12, sliderlength=18)
    elif isinstance(w, ttk.Notebook):
        w.configure(style='Ocean.TNotebook')
        bg = WHITE
    for child in w.winfo_children():
        if not isinstance(child, tk.Toplevel):
            _visit(child, bg)


def apply_dialog_style(win):
    """支持整窗初始化，或在模型列表更新时仅处理新渲染的行。"""
    if isinstance(win, tk.Toplevel):
        _register_styles(win)
        win.configure(bg=PAGE)
        _visit(win, PAGE)
    else:
        _visit(win, WHITE)
