'''设置窗口。'''

import logging
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import ocrlang
import winapi
from config import (AUTO_LANG, BUBBLE_SIDES, FONT_FAMILIES, LANGS, PROVIDER_BY_LABEL,
                    PROVIDER_LABELS, SOURCE_LANGS, STYLES, THEMES, _SECRET_LABELS,
                    clean_text, dedup, normalize_exe, safe_profile_name)
from translate import (TranslateError, Translator, has_custom_headers,
                       model_candidates, parse_headers)

log = logging.getLogger('transbubble')

HOLD_KEYS = [('lshift', '左 Shift'), ('ctrl', 'Ctrl'), ('alt', 'Alt')]
PAD = 8

HEADERS_TEMPLATE = (
    "# 每行一个请求头，格式：名称: 值（冒号用英文）\n"
    "# 示例：X-Relay-Token: abc123\n"
    "# 示例：User-Agent: MyClient/1.0\n"
    "# 要用哪行：删掉行首的 # 并填入真实值；不用可留空\n"
)

class _Snapshot:
    '''给"测试连接"用的临时配置：只读取，不保存。'''

    def __init__(self, data):
        self.data = data


class LanguagePackDialog:
    '''识别语言库：查看 35 个 Windows 文字识别包、搜索筛选、挑选下载、选择用哪一种识别。'''

    AUTO = '自动判断（按文字种类）'
    def __init__(self, root, settings, on_changed=None):
        self.root = root
        self.settings = settings
        self.on_changed = on_changed
        self._installing = False
        self._closed = False
        self._installed = set()
        self._current = 'auto'
        self._visible_names = []
        self._install_total = 0
        self._action_buttons = []
        self.win = tk.Toplevel(root)
        self.win.title('随行翻译气泡 · 识别语言库')
        self.win.geometry('840x680')
        self.win.minsize(700, 480)
        self.win.attributes('-topmost', True)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self._build()
        self.refresh()
        self.win.lift()
        self.win.focus_force()

    def _build(self):
        outer = tk.Frame(self.win, padx=PAD + 4, pady=PAD)
        outer.pack(fill='both', expand=True)
        tk.Label(outer, text='浏览器、Word、PDF 里可以直接选中的文字走系统文本接口，不需要语言包；只有图片、扫描件、旧式界面走截图识别（OCR）时，才需要下面这些语言包。', justify='left', anchor='w', wraplength=790).pack(fill='x')
        tk.Label(outer, text='想读哪种语言，就勾选它的包下载；下载时 Windows 会弹出管理员授权窗口，装完不用重启电脑，也不用重启本程序。', justify='left', anchor='w', wraplength=790, fg='#666').pack(fill='x', pady=(2, PAD))
        mode = tk.LabelFrame(outer, text='用哪一种识别', padx=PAD, pady=PAD)
        mode.pack(fill='x', pady=(0, PAD))
        self.v_mode = tk.StringVar()
        self.c_mode = ttk.Combobox(mode, textvariable=self.v_mode, state='readonly', width=34)
        self.c_mode.pack(side='left')
        self.c_mode.bind('<<ComboboxSelected>>', (lambda _e: self._save_mode()))
        self.l_mode = tk.Label(mode, text='', fg='#666', anchor='w', justify='left', wraplength=430)
        self.l_mode.pack(side='left', padx=(PAD, 0), fill='x', expand=True)
        chooser = tk.LabelFrame(outer, text='挑选语言包', padx=PAD, pady=PAD)
        chooser.pack(fill='x', pady=(0, PAD))
        line = tk.Frame(chooser)
        line.pack(fill='x')
        tk.Label(line, text='搜索').pack(side='left')
        self.v_search = tk.StringVar()
        self.e_search = tk.Entry(line, textvariable=self.v_search, width=28)
        self.e_search.pack(side='left', padx=(4, 12))
        tk.Label(line, text='分类').pack(side='left')
        self.v_cat = tk.StringVar(value='全部')
        self.c_cat = ttk.Combobox(line, textvariable=self.v_cat, values=ocrlang.CATEGORIES, state='readonly', width=10)
        self.c_cat.pack(side='left', padx=(4, 12))
        self.c_cat.bind('<<ComboboxSelected>>', (lambda _e: self._apply_filter()))
        self.l_count = tk.Label(line, text='', fg='#666')
        self.l_count.pack(side='right')
        self.v_search.trace_add('write', (lambda *_a: self._apply_filter()))
        presets = tk.Frame(chooser)
        presets.pack(fill='x', pady=(PAD, 0))
        tk.Label(presets, text='常用预设').pack(side='left')
        for label in [name for name, _names in ocrlang.PRESETS]:
            b = tk.Button(presets, text=label, padx=4, command=(lambda l=label: self._apply_preset(l)))
            b.pack(side='left', padx=(4, 0))
            self._action_buttons.append(b)
        b_all = tk.Button(presets, text='勾选当前未安装', padx=4, command=self._select_visible)
        b_all.pack(side='left', padx=(12, 0))
        self._action_buttons.append(b_all)
        b_clear = tk.Button(presets, text='清空', padx=4, command=self._clear_selection)
        b_clear.pack(side='left', padx=(4, 0))
        self._action_buttons.append(b_clear)
        head = tk.Frame(outer)
        head.pack(fill='x')
        tk.Label(head, text='语言', width=22, anchor='w').pack(side='left', padx=(PAD, 0))
        tk.Label(head, text='代码', width=13, anchor='w').pack(side='left')
        tk.Label(head, text='识别文字', width=10, anchor='w').pack(side='left')
        self.l_summary = tk.Label(head, text='', fg='#666', anchor='e')
        self.l_summary.pack(side='right')
        body = tk.Frame(outer)
        body.pack(fill='both', expand=True, pady=(2, PAD))
        self.canvas = tk.Canvas(body, borderwidth=1, relief='solid', highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.rows = tk.Frame(self.canvas)
        self._row_window = self.canvas.create_window((0, 0), window=self.rows, anchor='nw')
        self.rows.bind('<Configure>', (lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox('all'))))
        self.canvas.bind('<Configure>', (lambda e: self.canvas.itemconfigure(self._row_window, width=e.width)))
        self.win.bind('<MouseWheel>', self._wheel)
        self.vars, self.status, self.checks, self.buttons = {}, {}, {}, {}
        self._row_by_name = {}
        for pack in ocrlang.PACKS:
            row = tk.Frame(self.rows)
            self._row_by_name[pack.name] = row
            var = tk.BooleanVar(value=False)
            self.vars[pack.name] = var
            chk = tk.Checkbutton(row, text=pack.label, variable=var, anchor='w', width=22)
            chk.pack(side='left')
            self.checks[pack.name] = chk
            tk.Label(row, text=pack.name, fg='#888', width=13, anchor='w').pack(side='left')
            tk.Label(row, text=ocrlang.SCRIPT_LABELS.get(pack.script, pack.script), fg='#666', width=10, anchor='w').pack(side='left')
            status = tk.Label(row, text='', anchor='e', width=8)
            status.pack(side='right', padx=(0, 8))
            self.status[pack.name] = status
            btn = tk.Button(row, text='设为当前', width=9, command=(lambda n=pack.name: self.set_current(n)))
            btn.pack(side='right', padx=(0, 6))
            self.buttons[pack.name] = btn
            continue
        self.l_result = tk.Label(outer, text='', anchor='w', justify='left', wraplength=790, fg='#666')
        self.l_result.pack(fill='x', pady=(0, PAD))
        row = tk.Frame(outer)
        row.pack(fill='x')
        self.b_install = tk.Button(row, text='下载所选语言包', width=16, command=self.install_selected)
        self.b_install.pack(side='left')
        self.b_refresh = tk.Button(row, text='刷新', width=8, command=self.refresh)
        self.b_refresh.pack(side='left', padx=(PAD, 0))
        self.progress = ttk.Progressbar(row, mode='determinate', length=200)
        self.progress.pack(side='left', padx=(PAD, 0))
        tk.Button(row, text='关闭', width=8, command=self.close).pack(side='right')

    def _wheel(self, event):
        if event.delta:
            self.canvas.yview_scroll(-int(event.delta / 120), 'units')
        return 'break'

    def _alive(self):
        if self._closed:
            return False
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def _call_later(self, func):
        targets = self.win, self.root
        for widget in targets:
            try:
                if widget.winfo_exists():
                    widget.after(0, func)
                    return
            except (RuntimeError, tk.TclError):
                continue

    def _apply_filter(self):
        '''按搜索词和分类显示/隐藏行，不清空已经勾选的待安装项。'''

        if not self._alive():
            return
        packs = ocrlang.packs_in_category(self.v_cat.get(), self.v_search.get())
        visible = {p.name for p in packs}
        self._visible_names = [p.name for p in packs]
        for pack in ocrlang.PACKS:
            row = self._row_by_name[pack.name]
            if pack.name in visible:
                row.pack(fill='x', padx=4, pady=1)
            else:
                row.pack_forget()
        self.l_count.config(text='显示 %d / %d 个' % (len(packs), len(ocrlang.PACKS)))
        self.canvas.yview_moveto(0)
        try:
            self.canvas.after_idle((lambda: None))
        except tk.TclError:
            return

    def _sync_row(self, name):
        '''把某一行的状态同步成：已安装/未安装、是否当前、是否可点。'''

        installed = name in self._installed
        current = self._current
        chk, var, status, btn = self.checks[name], self.vars[name], self.status[name], self.buttons[name]
        if installed:
            var.set(False)
            chk.config(state='disabled')
            if name == current:
                status.config(text='当前', fg='#1a7f37')
            else:
                status.config(text='已安装', fg='#1a7f37')
            if self._installing or name == current:
                btn.config(text='当前使用' if name == current else '设为当前', state='disabled')
                return
            btn.config(text='设为当前', state='normal')
            return
        chk.config(state='disabled' if self._installing else 'normal')
        status.config(text='未安装', fg='#b42318')
        btn.config(text='设为当前', state='disabled')

    def _set_busy(self, busy):
        state = 'disabled' if busy else 'normal'
        self.b_install.config(state=state)
        self.b_refresh.config(state=state)
        for b in self._action_buttons:
            b.config(state=state)
        self.e_search.config(state='disabled' if busy else 'normal')
        self.c_cat.config(state='disabled' if busy else 'readonly')
        for name in self.status:
            self._sync_row(name)

    def refresh(self):
        '''重新读取已安装的包，刷新状态、识别方式和列表。'''

        try:
            tags = ocrlang.available_tags()
            installed = ocrlang.installed_names(tags)
        except Exception as e:
            log.warning('读取识别语言包失败：%r', e)
            tags, installed = [], set()
        self._installed = installed
        self._current = self.settings.get('ocr_lang', 'auto')
        for name in self.status:
            self._sync_row(name)
        self.l_summary.config(text=ocrlang.installed_summary(tags))
        values = [self.AUTO]
        self._mode_names = {self.AUTO: 'auto'}
        for pack in ocrlang.PACKS:
            if pack.name in installed:
                text = f'{pack.label!s}（{pack.name!s}）'
                values.append(text)
                self._mode_names[text] = pack.name
        self.c_mode['values'] = values
        wanted = self._current
        current = self.AUTO
        for text, name in self._mode_names.items():
            if name != wanted:
                continue
            current = text
            break
        self.v_mode.set(current)
        if wanted != 'auto' and current == self.AUTO:
            self.l_mode.config(text='原来选的包不在了，暂按自动判断')
        elif current == self.AUTO:
            self.l_mode.config(text='每种文字各试一个已安装的包，选结果最像的')
        else:
            self.l_mode.config(text='始终用这个包识别；也可以在左边列表里点「设为当前」切换')
        self._apply_filter()

    def _save_mode(self):
        name = self._mode_names.get(self.v_mode.get(), 'auto')
        if name == self.settings.get('ocr_lang', 'auto'):
            return
        self.settings.set('ocr_lang', name)
        if self.on_changed:
            self.on_changed()
        self.refresh()

    def set_current(self, name):
        '''把某个已安装的语言包设为固定识别包。'''

        if self._installing or name not in self._installed:
            return
        if self.settings.get('ocr_lang', 'auto') == name:
            return
        self.settings.set('ocr_lang', name)
        if self.on_changed:
            self.on_changed()
        self.refresh()
        self.l_result.config(text='已切换为固定使用「%s」识别。' % ocrlang.PACK_BY_NAME[name].label, fg='#1a7f37')

    def _apply_preset(self, label):
        '''点一个预设：只勾选该预设里还没安装的包，并把筛选恢复成全部，方便确认。'''

        if self._installing:
            return
        targets = set(ocrlang.preset_packs(label))
        if not targets:
            return
        if self.v_cat.get() != '全部':
            self.v_cat.set('全部')
        if self.v_search.get():
            self.v_search.set('')
        for name, var in self.vars.items():
            var.set(name in targets and name not in self._installed)
        self._apply_filter()
        missing = [n for n in ocrlang.preset_packs(label) if n not in self._installed]
        if missing:
            labels = '、'.join((ocrlang.PACK_BY_NAME[n].label for n in missing))
            self.l_result.config(text='已勾选「%s」预设里未安装的 %d 个包：%s。点「下载所选语言包」即可。' % (label, len(missing), labels), fg='#666')
            return
        self.l_result.config(text='「%s」预设的包都已安装，可在上方「用哪一种识别」里选择或点「设为当前」。' % label, fg='#1a7f37')

    def _select_visible(self):
        '''勾选当前筛选结果里所有未安装的包。'''

        if self._installing:
            return
        count = 0
        for name in self._visible_names:
            if name in self._installed:
                continue
            self.vars[name].set(True)
            count += 1
        if count:
            self.l_result.config(text='已勾选当前列表里的 %d 个未安装语言包。' % count, fg='#666')
            return
        self.l_result.config(text='当前列表里没有可勾选的未安装语言包。', fg='#666')

    def _clear_selection(self):
        if self._installing:
            return
        for var in self.vars.values():
            var.set(False)
        self.l_result.config(text='已清空勾选。', fg='#666')

    def install_selected(self):
        if self._installing:
            return
        try:
            installed = ocrlang.installed_names()
        except Exception:
            installed = set()
        names = [name for name, var in self.vars.items() if var.get() if name not in installed]
        if not names:
            self.l_result.config(text='请先在未安装的语言包前面打勾，或直接点一个常用预设。', fg='#b42318')
            return
        self._installing = True
        self._install_total = len(names)
        self._set_busy(True)
        self.progress.config(mode='determinate', maximum=max(1, len(names)), value=0)
        self.l_result.config(text='准备下载 %d 个语言包…请在 Windows 的管理员授权窗口点「是」，完成后会逐个显示进度。' % len(names), fg='#666')
        threading.Thread(target=self._install_worker, args=(names,), daemon=True).start()

    def _worker_progress(self, results):
        self._call_later((lambda r=list(results): self._install_progress(r)))

    def _install_progress(self, results):
        if not self._alive() or not results:
            return
        done = len(results)
        self.progress.config(value=done)
        name, ok, _note = results[-1]
        label = ocrlang.PACK_BY_NAME[name].label if name in ocrlang.PACK_BY_NAME else name
        bad = sum((1 for _n, good, _note in results if not good))
        text = '进度 %d/%d：%s %s' % (done, self._install_total, label, '完成' if ok else '失败')
        if bad:
            text += '（累计失败 %d 个）' % bad
        if ok and not bad:
            self.l_result.config(text=text, fg='#666')
            return
        self.l_result.config(text=text, fg='#b42318')

    def _install_worker(self, names):
        try:
            results, error = ocrlang.install_packs(names, on_progress=self._worker_progress)
        except Exception as e:
            log.exception('安装识别语言包失败')
            results, error = [], '安装出错：%s' % e
        self._call_later((lambda: self._install_done(results, error)))

    def _install_done(self, results, error):
        alive = self._alive()
        self._installing = False
        if alive:
            self.progress.stop()
            self._set_busy(False)
            if error:
                self.l_result.config(text=error, fg='#b42318')
            else:
                good = [name for name, ok, _note in results if ok]
                bad = [(name, note) for name, ok, note in results if not ok]
                text = '下载完成：成功 %d 个。' % len(good)
                if bad:
                    text += '失败 %d 个：' % len(bad) + '；'.join((f'{ocrlang.PACK_BY_NAME[n].label if n in ocrlang.PACK_BY_NAME else n!s}（{note[:60]!s}）' for n, note in bad))
                self.l_result.config(text=text, fg='#1a7f37' if not bad else '#b42318')
            self.refresh()
        if self.on_changed:
            self.on_changed()

    def close(self):
        if self._installing:
            try:
                self.l_result.config(text='语言包还在下载；关闭窗口后下载会继续，完成后自动失效识别缓存。', fg='#666')
                self.win.update_idletasks()
            except tk.TclError:
                pass
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            return


class FullTextDialog:
    '''F9 全文窗口：把最近一次翻译的原文和译文放在普通窗口里，可滚动、可选中、可复制。'''

    def __init__(self, root, original, translation, status='', on_close=None):
        self.root = root
        self._closed = False
        self.on_close = on_close
        self.win = tk.Toplevel(root)
        self.win.title('随行翻译气泡 · 全文（Esc 关闭；F9 开关本窗口）')
        self.win.geometry('640x520')
        self.win.minsize(360, 240)
        self.win.attributes('-topmost', True)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.win.bind('<Escape>', lambda _e: self.close())
        self._build()
        self.update_text(original, translation, status)
        self.win.lift()
        self.win.focus_force()

    def _build(self):
        outer = tk.Frame(self.win, padx=PAD + 4, pady=PAD)
        outer.pack(fill='both', expand=True)
        self.l_head = tk.Label(outer, text='', fg='#666', anchor='w', justify='left', wraplength=600)
        self.l_head.pack(fill='x', pady=(0, PAD))
        body = tk.Frame(outer)
        body.pack(fill='both', expand=True)
        self.text = tk.Text(body, wrap='word', font=('Microsoft YaHei UI', 11), relief='solid', bd=1,
                            padx=10, pady=8, spacing1=2, spacing3=2)
        sb = tk.Scrollbar(body, orient='vertical', command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.text.pack(side='left', fill='both', expand=True)
        self.text.tag_configure('section', foreground='#1a7f37', font=('Microsoft YaHei UI', 10, 'bold'))
        self.text.tag_configure('original', foreground='#57606a')
        self.text.tag_configure('translation', foreground='#1f2328')
        row = tk.Frame(outer)
        row.pack(fill='x', pady=(PAD, 0))
        tk.Button(row, text='复制译文', width=10, command=self.copy_translation).pack(side='left')
        tk.Button(row, text='复制全部', width=10, command=self.copy_all).pack(side='left', padx=(PAD, 0))
        tk.Button(row, text='关闭', width=8, command=self.close).pack(side='right')

    def update_text(self, original, translation, status=''):
        '''刷新窗口内容（再次按 F9 时复用同一个窗口）。'''
        self.l_head.config(text=status or '最近一次翻译')
        self._original = original or ''
        self._translation = translation or ''
        self.text.config(state='normal')
        self.text.delete('1.0', 'end')
        if self._original:
            self.text.insert('end', '原文\n', 'section')
            self.text.insert('end', self._original + '\n', 'original')
        if self._translation:
            if self._original:
                self.text.insert('end', '\n')
            self.text.insert('end', '译文\n', 'section')
            self.text.insert('end', self._translation + '\n', 'translation')
        if not self._original and not self._translation:
            self.text.insert('end', '（当前没有可显示的原文或译文）\n')
        self.text.config(state='normal')     # 保持可选中、可复制，但不允许编辑
        self.text.bind('<Key>', self._readonly_key)
        self.text.mark_set('insert', '1.0')
        self.text.see('1.0')

    @staticmethod
    def _readonly_key(event):
        '''只拦普通字符输入和粘贴/剪切，放行 Ctrl+C / Ctrl+A / 方向键 / 翻页。'''
        if event.state & 0x4:                # Ctrl 按住：只放行复制和全选
            if str(event.keysym).lower() in ('c', 'a', 'insert'):
                return None
            return 'break'
        if event.keysym in ('Left', 'Right', 'Up', 'Down', 'Home', 'End', 'Prior', 'Next',
                            'Tab', 'Shift_L', 'Shift_R', 'Control_L', 'Control_R',
                            'Escape', 'F9'):
            return None
        return 'break'

    def copy_translation(self):
        winapi.set_clipboard_text(self._translation or self._original)
        self.l_head.config(text='已复制译文到剪贴板')

    def copy_all(self):
        parts = []
        if self._original:
            parts.append('原文：\n' + self._original)
        if self._translation:
            parts.append('译文：\n' + self._translation)
        winapi.set_clipboard_text('\n\n'.join(parts))
        self.l_head.config(text='已复制原文和译文到剪贴板')

    def alive(self):
        if self._closed:
            return False
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self):
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception:
                pass


class SettingsDialog:
    def __init__(self, root, settings, on_save, main_script, first_run=False, on_ocr_changed=None,
                 cache=None, usage=None, on_cache_clear=None, on_usage_reset=None):
        self.settings = settings
        self.on_save = on_save
        self.on_ocr_changed = on_ocr_changed
        self.main_script = main_script
        self.cache = cache
        self.usage = usage
        self.on_cache_clear = on_cache_clear
        self.on_usage_reset = on_usage_reset
        self.win = tk.Toplevel(root)
        self.win.title('随行翻译气泡 · 设置')
        self.win.geometry('1040x720')
        self.win.minsize(860, 560)
        self.win.resizable(True, True)
        self.win.attributes('-topmost', True)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self._testing = False
        self._fetching = False
        self._build(first_run)
        self.win.update_idletasks()
        req_w = self._outer.winfo_reqwidth()
        req_h = self._outer.winfo_reqheight()
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        max_h = max(360, sh - 160)
        self._scroll_canvas.configure(width=req_w, height=min(req_h, max_h))
        self.win.update_idletasks()
        self.win.bind('<MouseWheel>', self._on_mousewheel)
        self._scroll_canvas.yview_moveto(0.0)
        w, h = self.win.winfo_width(), self.win.winfo_height()
        self.win.geometry('+%d+%d' % (max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        self.win.lift()
        self.win.focus_force()
        self._describe_ocr()
        self._apply_settings_theme()

    def _apply_settings_theme(self):
        """统一设置窗口的底色、卡片和控件层级，不改变现有字段与保存逻辑。"""
        colors = {
            "page": "#f6f7fb", "surface": "#ffffff", "ink": "#1f2633",
            "muted": "#667085", "line": "#e4e7ec", "primary": "#5865f2",
        }
        try:
            self.win.configure(bg=colors["page"])
        except tk.TclError:
            return

        def visit(widget, surface=False):
            try:
                cls = widget.winfo_class()
                is_surface = surface or cls == "Labelframe"
                if cls in ("Frame", "Labelframe"):
                    keep_dark = str(widget.cget("bg")).lower() == "#202633"
                    keep_header = widget is getattr(self, "_settings_header", None)
                    widget.configure(bg="#202633" if keep_dark else ("#ffffff" if keep_header else (colors["surface"] if is_surface else colors["page"])))
                    if cls == "Labelframe":
                        widget.configure(fg=colors["ink"], relief="flat", bd=0,
                                         highlightthickness=1, highlightbackground=colors["line"],
                                         highlightcolor=colors["line"])
                elif cls == "Label":
                    old_fg = str(widget.cget("fg")).lower()
                    old_bg = str(widget.cget("bg")).lower()
                    in_header = widget.master is getattr(self, "_settings_header", None)
                    widget.configure(bg="#202633" if old_bg == "#202633" else ("#ffffff" if in_header else (colors["surface"] if surface else colors["page"])),
                                     fg=old_fg)
                elif cls in ("Entry", "Text", "Spinbox"):
                    widget.configure(bg=colors["surface"], fg=colors["ink"],
                                     insertbackground=colors["ink"], relief="solid", bd=1)
                elif cls == "Canvas":
                    widget.configure(bg=colors["page"], highlightthickness=0)
                elif cls == "Button":
                    old_bg = str(widget.cget("bg")).lower()
                    if old_bg in ("#202633", "#30394a"):
                        widget.configure(bg=old_bg, fg="#ffffff" if old_bg == "#30394a" else "#c5cedc",
                                         activebackground="#39445a", relief="flat", bd=0)
                    else:
                        widget.configure(bg=colors["surface"], fg=colors["muted"],
                                         activebackground="#eef0ff", relief="solid", bd=1)
                elif cls in ("Checkbutton", "Radiobutton"):
                    widget.configure(bg=colors["surface"] if surface else colors["page"],
                                     fg=colors["ink"], activebackground=colors["surface"] if surface else colors["page"])
                for child in widget.winfo_children():
                    visit(child, is_surface)
            except tk.TclError:
                return

        for child in self.win.winfo_children():
            visit(child, False)
        try:
            self.b_test.configure(bg=colors["primary"], fg="#ffffff", activebackground="#4752c4",
                                  activeforeground="#ffffff", relief="flat", bd=0)
            self._save_button.configure(bg=colors["primary"], fg="#ffffff", activebackground="#4752c4",
                                        activeforeground="#ffffff", relief="flat", bd=0,
                                        padx=10, pady=7)
        except tk.TclError:
            pass

    def _build(self, first_run):
        s = self.settings.data
        win = self.win
        header = tk.Frame(win, bg='#ffffff', height=56, padx=24)
        header.pack(fill='x')
        header.pack_propagate(False)
        self._settings_header = header
        tk.Label(header, text='TransBubble', bg='#ffffff', fg='#1f2633',
                 font=('Microsoft YaHei UI', 16, 'bold')).pack(side='left', pady=13)
        tk.Frame(header, bg='#e4e7ec', width=1, height=18).pack(side='left', padx=12, pady=19)
        tk.Label(header, text='设置', bg='#ffffff', fg='#667085',
                 font=('Microsoft YaHei UI', 10)).pack(side='left', pady=17)
        shell = tk.Frame(win, bg='#f6f7fb')
        shell.pack(fill='both', expand=True)
        self._settings_shell = shell
        self._settings_sidebar = tk.Frame(shell, bg='#202633', width=208, padx=12, pady=16)
        self._settings_sidebar.pack(side='left', fill='y')
        self._settings_sidebar.pack_propagate(False)
        self._scroll_canvas = tk.Canvas(shell, highlightthickness=0, bg='#f6f7fb')
        scrollbar = tk.Scrollbar(shell, orient='vertical', command=self._scroll_canvas.yview)
        self._scroll_canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self._scroll_canvas.pack(side='left', fill='both', expand=True)
        outer = tk.Frame(self._scroll_canvas, padx=24, pady=18, bg='#f6f7fb')
        self._outer = outer
        self._section_widgets = {}
        self._outer_window = self._scroll_canvas.create_window((0, 0), window=outer, anchor='nw')
        outer.bind('<Configure>', (lambda e: self._scroll_canvas.configure(scrollregion=self._scroll_canvas.bbox('all'))))
        self._scroll_canvas.bind('<Configure>', (lambda e: self._scroll_canvas.itemconfigure(self._outer_window, width=e.width)))
        if first_run:
            tk.Label(outer, text='第一次使用：请填写接口地址和 API Key，点「获取模型列表」选一个主用模型，再点「测试连接」。', fg='#b42318', anchor='w', justify='left').pack(fill='x', pady=(0, PAD))
            tk.Label(outer, text='隐私提示：被翻译的段落会发送给你配置的接口服务商。担心敏感内容时，请在下面的「排除列表」里填上网银、密码管理器等程序名或窗口标题关键词；排除后这些窗口不会被取词或翻译。', fg='#b42318', anchor='w', justify='left', wraplength=520).pack(fill='x', pady=(0, PAD))
        elif self.settings.key_error:
            tk.Label(outer, text='保存的密钥解不开了（可能是换了 Windows 用户），请重新填写。', fg='#b42318', anchor='w', justify='left').pack(fill='x', pady=(0, PAD))
        if getattr(self.settings, 'secret_error', ''):
            tk.Label(outer, text='密钥上次没能加密保存（%s）。请重新填写后点「保存」。'
                     % self.settings.secret_error, fg='#b42318', anchor='w', justify='left',
                     wraplength=520).pack(fill='x', pady=(0, PAD))
        if getattr(self.settings, 'plaintext_secrets', None):
            tk.Label(outer, text='配置文件里的密钥是明文（%s）。点「保存」会重新加密；在此之前请勿把 settings.json 发给别人。'
                     % '、'.join(_SECRET_LABELS.get(k, k) for k in sorted(self.settings.plaintext_secrets)),
                     fg='#b42318', anchor='w', justify='left', wraplength=520).pack(fill='x', pady=(0, PAD))
        box = tk.LabelFrame(outer, text='翻译引擎', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['provider'] = box
        cur_provider = s.get('provider', 'openai')
        if cur_provider not in PROVIDER_LABELS:
            cur_provider = 'openai'
        self.v_provider = tk.StringVar(value=PROVIDER_LABELS[cur_provider])
        self._row(box, 0, '引擎', ttk.Combobox(box, textvariable=self.v_provider, width=26,
                                               values=list(PROVIDER_LABELS.values()), state='readonly'))
        self.l_provider_hint = tk.Label(box, text='', fg='#666', anchor='w', justify='left', wraplength=460)
        self.l_provider_hint.grid(row=1, column=0, columnspan=2, sticky='w')
        box = tk.LabelFrame(outer, text='AI 接口', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['api'] = box
        self.v_base = tk.StringVar(value=s['api_base'])
        self.v_key = tk.StringVar(value=s['api_key'])
        self.v_proxy = tk.StringVar(value=s['proxy'])
        self.v_provider.trace_add('write', lambda *_: self._on_provider_changed())
        self._on_provider_changed()
        self._row(box, 0, '接口地址', tk.Entry(box, textvariable=self.v_base, width=44))
        self._row(box, 1, 'API Key', tk.Entry(box, textvariable=self.v_key, show='•', width=44))
        tk.Label(box, text='模型', anchor='w').grid(row=2, column=0, sticky='nw', padx=(0, PAD), pady=2)
        mf = tk.Frame(box)
        mf.grid(row=2, column=1, sticky='w', pady=2)
        mrow = tk.Frame(mf)
        mrow.pack(fill='x')
        self.b_models = tk.Button(mrow, text='获取模型列表', width=12, command=self.fetch_models)
        self.b_models.pack(side='left')
        self.l_models = tk.Label(mrow, text='', fg='#666', anchor='w', justify='left', wraplength=240)
        self.l_models.pack(side='left', padx=(PAD, 0))
        mlw = tk.Frame(mf, bd=1, relief='solid')
        mlw.pack(fill='x', pady=(4, 0))
        self.model_canvas = tk.Canvas(mlw, width=360, height=112, highlightthickness=0)
        msb = tk.Scrollbar(mlw, orient='vertical', command=self.model_canvas.yview)
        self.model_canvas.configure(yscrollcommand=msb.set)
        msb.pack(side='right', fill='y')
        self.model_canvas.pack(side='left', fill='both', expand=True)
        self._model_frame = tk.Frame(self.model_canvas)
        self._model_window = self.model_canvas.create_window((0, 0), window=self._model_frame, anchor='nw')
        self._model_frame.bind('<Configure>', (lambda e: self.model_canvas.configure(scrollregion=self.model_canvas.bbox('all'))))
        self.model_canvas.bind('<Configure>', (lambda e: self.model_canvas.itemconfigure(self._model_window, width=e.width)))
        self._model_order = []
        self._model_vars = {}
        self.v_primary_model = tk.StringVar()
        self._init_models()
        self.l_model_hint = tk.Label(mf, text='', fg='#666', anchor='w', justify='left')
        self.l_model_hint.pack(anchor='w', pady=(2, 0))
        arow = tk.Frame(mf)
        arow.pack(fill='x', pady=(4, 0))
        self.v_manual_model = tk.StringVar()
        manual_entry = tk.Entry(arow, textvariable=self.v_manual_model, width=22)
        manual_entry.pack(side='left')
        manual_entry.bind('<Return>', (lambda e: self.add_manual_model()))
        tk.Button(arow, text='添加', width=5, command=self.add_manual_model).pack(side='left', padx=(4, 0))
        tk.Button(arow, text='全选', width=5, command=self.select_all_models).pack(side='left', padx=(4, 0))
        tk.Button(arow, text='清空', width=5, command=self.clear_models).pack(side='left', padx=(4, 0))
        self._update_model_hint()
        self._row(box, 3, '代理', tk.Entry(box, textvariable=self.v_proxy, width=24))
        tk.Label(box, text='留空 = 跟随系统代理；填 direct = 不走代理', fg='#666', anchor='w').grid(row=4, column=1, sticky='w', pady=(2, PAD))
        tk.Label(box, text='自定义请求头', anchor='w').grid(row=5, column=0, sticky='nw', padx=(0, PAD), pady=2)
        self.t_headers = tk.Text(box, width=44, height=5, font=('Consolas', 9), wrap='none')
        self.t_headers.grid(row=5, column=1, sticky='w', pady=2)
        raw_headers = s.get('custom_headers', '')
        self.t_headers.insert('1.0', raw_headers if raw_headers.strip() else HEADERS_TEMPLATE)
        tk.Label(box, text="格式：每行一个「名称: 值」，名称和值之间用英文冒号加空格。\n"
                           "示例：X-Relay-Token: abc123\n"
                           "示例：User-Agent: MyClient/1.0\n"
                           "带 # 的行只是说明，不会发送；要用哪行就删掉行首的 #，填上真实值。\n"
                           "中转站没有额外要求时保持模板不动或留空即可。",
                 fg='#666', anchor='w', justify='left', wraplength=380).grid(
            row=6, column=1, sticky='w', pady=(2, PAD))
        self.v_stream = tk.BooleanVar(value=bool(s.get('stream', True)))
        tk.Checkbutton(box, text='流式输出（关掉后整段译文一次返回；有的中转站不支持流式）', variable=self.v_stream).grid(row=7, column=0, columnspan=2, sticky='w', pady=(0, PAD))
        row = tk.Frame(box)
        row.grid(row=8, column=0, columnspan=2, sticky='w')
        self.b_test = tk.Button(row, text='测试连接', width=10, command=self.test_connection)
        self.b_test.pack(side='left')
        self.l_test = tk.Label(row, text='', fg='#666', anchor='w', justify='left', wraplength=360)
        self.l_test.pack(side='left', padx=(PAD, 0))
        box = tk.LabelFrame(outer, text='触发', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['trigger'] = box
        self.v_mode = tk.StringVar(value=s['trigger_mode'])
        self.v_delay = tk.IntVar(value=s['hover_delay_ms'])
        self.v_hold = tk.StringVar(value=dict(HOLD_KEYS).get(s['hold_key'], '左 Shift'))
        self.v_min_words = tk.IntVar(value=s['min_words'])
        f = tk.Frame(box)
        f.grid(row=0, column=0, columnspan=2, sticky='w')
        tk.Radiobutton(f, text='悬停即译', variable=self.v_mode, value='hover').pack(side='left')
        tk.Radiobutton(f, text='按住按键才译', variable=self.v_mode, value='hold').pack(side='left', padx=(PAD, 0))
        self._row(box, 1, '悬停时长', self._delay_widget(box))
        self._row(box, 2, '按住哪个键', ttk.Combobox(box, textvariable=self.v_hold, width=12, values=[n for _, n in HOLD_KEYS], state='readonly'))
        tk.Label(box, text='只认左 Shift：按住右 Shift 超过 8 秒会触发 Windows 的筛选键', fg='#666', anchor='w').grid(row=3, column=1, sticky='w', pady=(2, PAD))
        self._row(box, 4, '至少几个单词', tk.Spinbox(box, from_=1, to=20, textvariable=self.v_min_words, width=6))
        box = tk.LabelFrame(outer, text='显示', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['appearance'] = box
        self.v_source = tk.StringVar(value=s.get('source_lang', AUTO_LANG))
        self.v_lang = tk.StringVar(value=s['target_lang'])
        self.v_font = tk.IntVar(value=s['font_size'])
        self.v_original = tk.BooleanVar(value=s['show_original'])
        self.v_dot = tk.BooleanVar(value=s['show_dot'])
        self.v_theme = tk.StringVar(value='深色' if s.get('theme') == 'dark' else '浅色')
        fam = s.get('font_family', '微软雅黑')
        self.v_font_family = tk.StringVar(value=fam if fam in FONT_FAMILIES else '微软雅黑')
        self.v_bubble_width = tk.IntVar(value=int(s.get('bubble_width', 430)))
        self.v_bubble_side = tk.StringVar(value={
            'auto': '自动', 'below': '下方', 'above': '上方', 'cursor': '鼠标旁',
        }.get(s.get('bubble_side', 'auto'), '自动'))
        self._row(box, 0, '原文语言', ttk.Combobox(box, textvariable=self.v_source, width=14,
                                                values=SOURCE_LANGS, state='readonly'))
        self._row(box, 1, '译文语言', ttk.Combobox(box, textvariable=self.v_lang, width=14,
                                                values=LANGS, state='readonly'))
        self.l_lang_error = tk.Label(box, text='', fg='#b42318', anchor='w', justify='left')
        self.l_lang_error.grid(row=2, column=1, sticky='w')
        self._row(box, 3, '气泡字号', tk.Spinbox(box, from_=10, to=20, textvariable=self.v_font, width=6))
        self._row(box, 5, '气泡主题', ttk.Combobox(box, textvariable=self.v_theme, width=14,
                                                values=['浅色', '深色'], state='readonly'))
        self._row(box, 6, '气泡字体', ttk.Combobox(box, textvariable=self.v_font_family, width=14,
                                                values=FONT_FAMILIES, state='readonly'))
        self._row(box, 7, '气泡宽度', tk.Spinbox(box, from_=300, to=760, increment=10,
                                              textvariable=self.v_bubble_width, width=6))
        self._row(box, 8, '气泡位置', ttk.Combobox(box, textvariable=self.v_bubble_side, width=14,
                                                values=['自动', '下方', '上方', '鼠标旁'], state='readonly'))
        tk.Label(box, text='主题只作用于气泡、单词卡与按钮；设置窗口保持系统默认配色', fg='#666', anchor='w').grid(
            row=9, column=1, sticky='w')
        f = tk.Frame(box)
        f.grid(row=10, column=0, columnspan=2, sticky='w', pady=(PAD, 0))
        tk.Checkbutton(f, text='显示原文（也可以点气泡右上角的「原文」）', variable=self.v_original).pack(side='left')
        tk.Checkbutton(f, text='随行小圆点（开启后鼠标停在单词上会解释单词）', variable=self.v_dot).pack(side='left', padx=(PAD, 0))
        self.v_source.trace_add('write', lambda *_: self._update_lang_error())
        self.v_lang.trace_add('write', lambda *_: self._update_lang_error())
        self._update_lang_error()
        box = tk.LabelFrame(outer, text='其他', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['ocr'] = box
        self.v_ocr = tk.BooleanVar(value=s['ocr_fallback'])
        self.v_autostart = tk.BooleanVar(value=winapi.get_autostart())
        tk.Checkbutton(box, text='读不到文字时用截图识别兜底', variable=self.v_ocr).pack(anchor='w')
        self.l_ocr = tk.Label(box, text='识别引擎：检查中…', fg='#666', anchor='w', justify='left', wraplength=430)
        self.l_ocr.pack(anchor='w', padx=(PAD + 4, 0), pady=(0, 4))
        row = tk.Frame(box)
        row.pack(anchor='w', padx=(PAD + 4, 0), pady=(0, PAD))
        tk.Button(row, text='识别语言库…', command=self.open_language_packs).pack(side='left')
        tk.Label(row, text='仅截图识别需要语言包；浏览器、Word 取词不需要', fg='#666', anchor='w').pack(side='left', padx=(PAD, 0))
        self.v_cache = tk.BooleanVar(value=bool(s.get('cache_to_disk', False)))
        tk.Checkbutton(box, text='把译文存到硬盘（下次启动可以直接用；关掉会删除已存的文件）', variable=self.v_cache).pack(anchor='w')
        row = tk.Frame(box)
        row.pack(anchor='w', padx=(PAD + 4, 0), pady=(0, 4))
        self.l_cache_count = tk.Label(row, text='', fg='#666', anchor='w')
        self.l_cache_count.pack(side='left')
        tk.Button(row, text='清空缓存', command=self._clear_cache_clicked).pack(side='left', padx=(PAD, 0))
        tk.Checkbutton(box, text='开机自动启动', variable=self.v_autostart).pack(anchor='w')
        self.v_history = tk.BooleanVar(value=bool(s.get('history_enabled', True)))
        tk.Checkbutton(box, text='记录翻译历史与生词本（保存在程序目录，可导出 CSV / Anki）', variable=self.v_history).pack(anchor='w')
        row = tk.Frame(box)
        row.pack(anchor='w', pady=(4, 0))
        tk.Label(row, text='每日字符上限').pack(side='left')
        self.v_daily_limit = tk.IntVar(value=int(s.get('daily_limit_chars', 0)))
        tk.Spinbox(row, from_=0, to=10000000, increment=1000, textvariable=self.v_daily_limit, width=10).pack(side='left', padx=(4, PAD))
        tk.Label(row, text='0 = 不限；达到上限后当天不再翻译并弹出托盘提示', fg='#666').pack(side='left')
        row = tk.Frame(box)
        row.pack(anchor='w', pady=(4, 0))
        tk.Label(row, text='费用估算单价（元 / 百万字符）').pack(side='left')
        self.v_price = tk.StringVar(value=str(s.get('price_per_million_chars', 0.0)))
        tk.Entry(row, textvariable=self.v_price, width=10).pack(side='left', padx=(4, PAD))
        tk.Label(row, text='0 = 不估算；只按字符数粗略估算，实际以服务商账单为准', fg='#666').pack(side='left')
        self.l_usage = tk.Label(box, text='', fg='#666', anchor='w', justify='left', wraplength=430)
        self.l_usage.pack(anchor='w', pady=(4, 0))
        tk.Button(box, text='重置今日统计', command=self._reset_usage_clicked).pack(anchor='w', pady=(4, 0))
        self.v_price.trace_add('write', lambda *_: self._refresh_usage())
        self.v_daily_limit.trace_add('write', lambda *_: self._refresh_usage())
        box = tk.LabelFrame(outer, text='翻译风格与术语', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['style'] = box
        self.v_style = tk.StringVar(value=s.get('style', '默认'))
        if self.v_style.get() not in STYLES:
            self.v_style.set('默认')
        self._row(box, 0, '翻译风格', ttk.Combobox(box, textvariable=self.v_style, width=16,
                                                values=STYLES, state='readonly'))
        tk.Label(box, text='选「默认」时不追加任何风格要求', fg='#666', anchor='w').grid(
            row=1, column=1, sticky='w', pady=(0, PAD))
        tk.Label(box, text='术语表', anchor='w').grid(row=2, column=0, sticky='nw', padx=(0, PAD), pady=2)
        self.t_glossary = tk.Text(box, width=44, height=4, font=('Consolas', 9))
        self.t_glossary.grid(row=2, column=1, sticky='w', pady=2)
        self.t_glossary.insert('1.0', s.get('glossary', ''))
        tk.Label(box, text='每行一个术语，格式：原文=译文（也支持 Tab、冒号、=>）。\n'
                           '最多 80 条；原文出现时要求模型按你给的译法翻译。\n'
                           '带 # 的行是说明，不会发送。',
                 fg='#666', anchor='w', justify='left', wraplength=380).grid(
            row=3, column=1, sticky='w', pady=(2, PAD))
        tk.Label(box, text='额外要求', anchor='w').grid(row=4, column=0, sticky='nw', padx=(0, PAD), pady=2)
        self.t_custom_prompt = tk.Text(box, width=44, height=3, font=('Consolas', 9))
        self.t_custom_prompt.grid(row=4, column=1, sticky='w', pady=2)
        self.t_custom_prompt.insert('1.0', s.get('custom_prompt', ''))
        tk.Label(box, text='可选：写给模型的额外翻译要求，会追加到系统提示词里\n'
                           '（例如：保留原有换行；人名不要翻译）。',
                 fg='#666', anchor='w', justify='left', wraplength=380).grid(
            row=5, column=1, sticky='w', pady=(2, PAD))
        box = tk.LabelFrame(outer, text='排除列表（不取词、不翻译）', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['privacy'] = box
        tk.Label(box, text='排除的程序', anchor='w').grid(row=0, column=0, sticky='nw', padx=(0, PAD), pady=2)
        self.t_exclude_apps = tk.Text(box, width=44, height=3, font=('Consolas', 9))
        self.t_exclude_apps.grid(row=0, column=1, sticky='w', pady=2)
        self.t_exclude_apps.insert('1.0', '\n'.join(s.get('exclude_apps', []) or []))
        tk.Label(box, text='每行一个进程名，如 chrome.exe；不写 .exe 会自动补上。\n'
                           '这些程序在前台时，悬停、按住、剪贴板翻译都会被跳过。',
                 fg='#666', anchor='w', justify='left', wraplength=380).grid(
            row=1, column=1, sticky='w', pady=(2, PAD))
        tk.Label(box, text='排除的标题关键词', anchor='w').grid(row=2, column=0, sticky='nw', padx=(0, PAD), pady=2)
        self.t_exclude_titles = tk.Text(box, width=44, height=3, font=('Consolas', 9))
        self.t_exclude_titles.grid(row=2, column=1, sticky='w', pady=2)
        self.t_exclude_titles.insert('1.0', '\n'.join(s.get('exclude_title_keywords', []) or []))
        tk.Label(box, text='每行一个窗口标题关键词（不区分大小写），标题里包含就跳过。\n'
                           '例如：网银、密码、Bank。',
                 fg='#666', anchor='w', justify='left', wraplength=380).grid(
            row=3, column=1, sticky='w', pady=(2, PAD))
        box = tk.LabelFrame(outer, text='配置与档案', padx=PAD, pady=PAD)
        box.pack(fill='x', pady=(0, PAD))
        self._section_widgets['profiles'] = box
        row = tk.Frame(box)
        row.pack(anchor='w')
        tk.Button(row, text='导出配置…', command=self._export_config).pack(side='left')
        tk.Button(row, text='导入配置…', command=self._import_config).pack(side='left', padx=(PAD, 0))
        tk.Label(row, text='API Key 仍用当前 Windows 用户的密钥加密，只能给同一个用户导入', fg='#666').pack(
            side='left', padx=(PAD, 0))
        row = tk.Frame(box)
        row.pack(anchor='w', pady=(PAD, 0))
        tk.Label(row, text='档案').pack(side='left')
        self.v_profile = tk.StringVar(value='')
        self.c_profile = ttk.Combobox(row, textvariable=self.v_profile, width=18, values=[])
        self.c_profile.pack(side='left', padx=(4, PAD))
        tk.Button(row, text='加载档案', command=self._load_profile).pack(side='left')
        tk.Button(row, text='另存为档案…', command=self._save_profile).pack(side='left', padx=(PAD, 0))
        tk.Label(box, text='档案保存在程序目录的 profiles 文件夹；保存前会先保存当前设置。', fg='#666', anchor='w').pack(
            anchor='w', pady=(4, 0))
        self._refresh_profiles()
        box = tk.LabelFrame(outer, text='操作说明', padx=16, pady=12)
        self._section_widgets['actions'] = box
        for title, desc in (
                ('暂停或恢复', '点击主页的「暂停翻译」或「恢复翻译」。运行中也可以左键点击托盘图标。'),
                ('打开设置', '点击主页的「打开设置」，或右键点击托盘图标，选择「设置」。'),
                ('剪贴板翻译', '先复制文字，再点击主页的「剪贴板翻译」。'),
                ('选中文字', '选中文字后，右键点击托盘图标，选择「翻译剪贴板/选中文字」。'),
                ('框选截图', '点击「框选截图翻译」，然后拖动鼠标选取屏幕区域。'),
                ('翻译气泡', '点击气泡按钮可复制、显示原文、重试或切换模型。')):
            tk.Label(box, text=title, font=('Microsoft YaHei UI', 10, 'bold'),
                     fg='#1f2633').pack(anchor='w', pady=(6, 2))
            tk.Label(box, text=desc, fg='#667085', justify='left',
                     wraplength=550).pack(anchor='w', pady=(0, 8))
        self._refresh_usage()
        self._refresh_cache_count()
        row = tk.Frame(outer)
        row.pack(fill='x')
        self._settings_footer = row
        self._save_button = tk.Button(row, text='应用设置', width=10, command=self.save)
        self._save_button.pack(side='right')
        tk.Button(row, text='取消', width=10, command=self.close).pack(side='right', padx=(0, PAD))
        self._populate_settings_sidebar()
        self._show_settings_sections('provider')

    def _populate_settings_sidebar(self):
        """构建左侧分类导航，点击后滚动到对应设置区。"""
        side = self._settings_sidebar
        tk.Label(side, text='设置', bg='#202633', fg='#ffffff',
                 font=('Microsoft YaHei UI', 14, 'bold')).pack(anchor='w')
        tk.Label(side, text='按类别管理翻译体验', bg='#202633', fg='#aeb8c9',
                 font=('Microsoft YaHei UI', 9)).pack(anchor='w', pady=(3, 19))
        nav = (
            ('provider', '接口与模型', '服务、密钥和模型'),
            ('translation', '翻译', '语言、风格和术语'),
            ('trigger', '触发', '悬停和快捷触发'),
            ('appearance', '外观', '气泡、字体和主题'),
            ('ocr', 'OCR', '截图识别与语言包'),
            ('privacy', '隐私与排除', '敏感窗口控制'),
            ('history', '历史与数据', '缓存、历史和用量'),
            ('actions', '操作说明', '主页和托盘操作'),
            ('profiles', '配置与档案', '导入、导出和档案'),
        )
        self._settings_nav_buttons = {}
        for key, title, desc in nav:
            button = tk.Button(side, text=title, anchor='w', relief='flat', bd=0,
                               bg='#30394a' if key == 'provider' else '#202633',
                               fg='#ffffff' if key == 'provider' else '#c5cedc',
                               activebackground='#39445a', activeforeground='#ffffff',
                               padx=10, pady=7,
                               command=(lambda k=key: self._scroll_to_setting(k)))
            button.pack(fill='x', pady=2)
            self._settings_nav_buttons[key] = button
        tk.Frame(side, bg='#3a4353', height=1).pack(fill='x', pady=16)
        tk.Label(side, text='保存前请确认接口地址和 API Key。\n隐私敏感窗口可以在排除列表中跳过。',
                 bg='#202633', fg='#9aa6bb', font=('Microsoft YaHei UI', 8),
                 justify='left', wraplength=155).pack(anchor='w')

    def _scroll_to_setting(self, key):
        if key not in self._settings_nav_buttons:
            return
        try:
            self._show_settings_sections(key)
            self._scroll_canvas.yview_moveto(0.0)
            for name, button in self._settings_nav_buttons.items():
                selected = name == key
                button.configure(bg='#30394a' if selected else '#202633',
                                 fg='#ffffff' if selected else '#c5cedc')
        except tk.TclError:
            pass

    def _show_settings_sections(self, key):
        """只显示当前分类相关的卡片，让左侧导航和右侧内容保持对应。"""
        groups = {
            'provider': ['provider', 'api'],
            'translation': ['appearance', 'style'],
            'trigger': ['trigger'],
            'appearance': ['appearance'],
            'ocr': ['ocr'],
            'privacy': ['privacy'],
            'history': ['ocr'],
            'actions': ['actions'],
            'profiles': ['profiles'],
        }
        wanted = groups.get(key, ['provider'])
        for section in self._section_widgets.values():
            try:
                section.pack_forget()
            except tk.TclError:
                pass
        for name in wanted:
            section = self._section_widgets.get(name)
            if section is None:
                continue
            section.pack(fill='x', pady=(0, PAD), before=self._settings_footer)
        try:
            self._outer.update_idletasks()
            self._scroll_canvas.configure(scrollregion=self._scroll_canvas.bbox('all'))
        except tk.TclError:
            pass
        try:
            self._settings_active_category = key
        except Exception:
            pass

    @staticmethod
    def _row(parent, row, label, widget):
        tk.Label(parent, text=label, anchor='w').grid(row=row, column=0, sticky='w', padx=(0, PAD), pady=2)
        widget.grid(row=row, column=1, sticky='w', pady=2)

    def _delay_widget(self, parent):
        f = tk.Frame(parent)
        self.l_delay = tk.Label(f, text='%d 毫秒' % self.v_delay.get(), width=8, anchor='w')
        scale = tk.Scale(f, from_=200, to=1000, resolution=50, orient='horizontal', length=220, showvalue=False, variable=self.v_delay, command=(lambda v: self.l_delay.config(text='%s 毫秒' % v)))
        scale.pack(side='left')
        self.l_delay.pack(side='left', padx=(PAD, 0))
        return f

    def _set_models_status(self, text, color):
        try:
            if self.win.winfo_exists():
                self.l_models.config(text=text, fg=color)
                return
        except tk.TclError:
            pass

    def _init_models(self):
        checked = []
        raw = self.settings.data.get('models')
        if isinstance(raw, list):
            for m in raw:
                if isinstance(m, str):
                    m = m.strip()
                    if not m:
                        continue
                    if m not in checked:
                        checked.append(m)
        if not checked:
            m = str(self.settings.data.get('model') or '').strip()
            if m:
                checked = [m]
        self._model_order = list(checked)
        primary = str(self.settings.data.get('model') or '').strip()
        if primary not in checked:
            primary = checked[0] if checked else ''
        self._model_vars = {m: tk.BooleanVar(value=(m != primary)) for m in checked}
        self.v_primary_model.set(primary)
        self._render_models()

    def _render_models(self):
        for w in self._model_frame.winfo_children():
            w.destroy()
        active = self.v_primary_model.get()
        for name in self._model_order:
            var = self._model_vars.get(name)
            if var is None:
                var = tk.BooleanVar(value=False)
                self._model_vars[name] = var
            row = tk.Frame(self._model_frame)
            row.pack(fill='x', anchor='w')
            tk.Radiobutton(row, text=name, variable=self.v_primary_model, value=name,
                           command=self._on_primary_changed, anchor='w', justify='left',
                           wraplength=205).pack(side='left', anchor='w')
            tk.Button(row, text='删除', width=4, padx=2, pady=0,
                      command=(lambda n=name: self.remove_model(n))).pack(side='right', padx=(PAD, 0))
            if name == active:
                tk.Label(row, text='主用', fg='#1a7f37').pack(side='right', padx=(PAD, 0))
            else:
                tk.Checkbutton(row, text='备用', variable=var,
                               command=self._update_model_hint).pack(side='right', padx=(PAD, 0))
        self._model_frame.update_idletasks()
        self.model_canvas.configure(scrollregion=self.model_canvas.bbox('all') or (0, 0, 0, 0))
        self._update_model_hint()

    def _on_primary_changed(self):
        name = self.v_primary_model.get()
        if name not in self._model_vars:
            self._model_vars[name] = tk.BooleanVar(value=False)
            self._model_order.append(name)
        self._render_models()

    def _selected_models(self):
        active = self.v_primary_model.get()
        out = []
        if active and active in self._model_order:
            out.append(active)
        for name in self._model_order:
            if name == active:
                continue
            var = self._model_vars.get(name)
            if var is not None and var.get():
                out.append(name)
        return out

    def _update_model_hint(self):
        if not hasattr(self, 'l_model_hint'):
            return
        active = self.v_primary_model.get()
        selected = self._selected_models()
        if active and active in self._model_order:
            n = max(0, len(selected) - 1)
            if n:
                text = '主用：%s；备用 %d 个（主用失败时按列表顺序尝试）' % (active, n)
            else:
                text = '主用：%s（未选备用模型）' % active
        elif selected:
            text = '已勾选 %d 个模型；请点模型前面的圆点选一个主用模型' % len(selected)
        elif self._model_order:
            text = '未选择模型；在列表里点模型前面的圆点选主用，或点「全选」启用全部'
        else:
            text = '未选择模型；点「获取模型列表」选主用模型，或在下面手动添加'
        self.l_model_hint.config(text=text)

    def add_manual_model(self):
        name = self.v_manual_model.get().strip()
        if not name:
            return
        if name not in self._model_vars:
            self._model_vars[name] = tk.BooleanVar(value=False)
            self._model_order.append(name)
        self.v_primary_model.set(name)
        self.v_manual_model.set('')
        self._render_models()

    def select_all_models(self):
        if not self._model_order:
            self._render_models()
            return
        active = self.v_primary_model.get()
        if active not in self._model_order:
            active = self._model_order[0]
            self.v_primary_model.set(active)
        for name, var in self._model_vars.items():
            var.set(name != active)
        self._render_models()

    def remove_model(self, name):
        self._model_vars.pop(name, None)
        if name in self._model_order:
            self._model_order.remove(name)
        active = self.v_primary_model.get()
        if active == name:
            active = self._model_order[0] if self._model_order else ''
            self.v_primary_model.set(active)
            if active in self._model_vars:
                self._model_vars[active].set(False)
        self._render_models()

    def clear_models(self):
        for var in self._model_vars.values():
            var.set(False)
        self.v_primary_model.set('')
        self._render_models()

    def fetch_models(self):
        if self._fetching:
            return
        base = self.v_base.get().strip()
        if not base:
            self._set_models_status('请先填写接口地址', '#b42318')
            return
        values = {'api_base': base, 'api_key': self.v_key.get().strip(), 'custom_headers': self._headers_text(), 'proxy': self.v_proxy.get().strip(), 'timeout_s': self.settings.data.get('timeout_s', 40)}
        if not values['api_key'] and not has_custom_headers(values['custom_headers']):
            self._set_models_status('请先填写 API Key（或自定义请求头）', '#b42318')
            return
        self._fetching = True
        self.b_models.config(state='disabled')
        self._set_models_status('正在获取模型列表…', '#666')
        threading.Thread(target=self._fetch_models_worker, args=(values,), daemon=True).start()

    def _fetch_models_worker(self, values):
        try:
            models = Translator(_Snapshot(values), None).list_models()
        except TranslateError as e:
            msg = str(e)[:120]
            self._call_later(lambda: (self._set_models_status(msg, '#b42318'), self._end_fetch()))
            return
        except Exception as e:
            log.exception('获取模型列表失败')
            msg = ('出错：%s' % e)[:120]
            self._call_later(lambda: (self._set_models_status(msg, '#b42318'), self._end_fetch()))
            return
        self._call_later(lambda: self._apply_fetched_models(models))

    def _apply_fetched_models(self, fetched):
        old_active = self.v_primary_model.get()
        backups = [m for m in self._selected_models() if m != old_active]
        names = []
        for m in fetched:
            if m not in names:
                names.append(m)
        for m in backups:
            if m not in names:
                names.append(m)
        if old_active and old_active not in names:
            names.append(old_active)
        self._model_order = names
        self._model_vars = {m: tk.BooleanVar(value=(m in backups)) for m in names}
        active = old_active if old_active in names else ''
        if not active and names:
            active = backups[0] if backups and backups[0] in names else names[0]
        self.v_primary_model.set(active)
        if active:
            self._model_vars[active].set(False)
        self._render_models()
        self._set_models_status('获取到 %d 个模型；点圆点选主用，其余可勾备用' % len(fetched), '#1a7f37')
        self._end_fetch()

    def _end_fetch(self):
        self._fetching = False
        try:
            if self.win.winfo_exists():
                self.b_models.config(state='normal')
                return
        except tk.TclError:
            pass

    def _headers_text(self):
        text = self.t_headers.get('1.0', 'end').strip()
        if text == HEADERS_TEMPLATE.strip():
            return ''
        return text

    def _update_lang_error(self):
        if not hasattr(self, 'l_lang_error'):
            return
        same = self.v_source.get() == self.v_lang.get()
        self.l_lang_error.config(text='原文语言和译文语言不能相同' if same else '')

    def _on_provider_changed(self, *_):
        p = PROVIDER_BY_LABEL.get(self.v_provider.get(), 'openai')
        base = self.v_base.get().strip()
        if p == 'ollama' and (not base or 'api.deepseek.com' in base):
            self.v_base.set('http://127.0.0.1:11434/v1')
        elif p != 'ollama' and '127.0.0.1:11434' in base:
            self.v_base.set('https://api.deepseek.com/v1' if p == 'openai' else '')
        elif p == 'openai' and not base:
            self.v_base.set('https://api.deepseek.com/v1')
        hint = {
            'openai': '默认 DeepSeek；也支持其它 OpenAI 兼容接口（填接口地址、Key，再选模型）。',
            'ollama': '本地离线翻译：不填 Key；接口地址默认 http://127.0.0.1:11434/v1，模型填本机已下载的（如 qwen2.5:7b）。',
            'deepl': 'DeepL：只填 API Key；接口地址留空自动用官方地址（Key 以 :fx 结尾用免费版）。不需要选模型。',
            'google': 'Google Cloud Translation：只填 API Key；接口地址留空自动用官方地址。不需要选模型。',
        }.get(p, '')
        if hasattr(self, 'l_provider_hint'):
            self.l_provider_hint.config(text=hint)

    def _refresh_usage(self):
        if not hasattr(self, 'l_usage'):
            return
        if self.usage is None:
            text = '今日用量：当前窗口未提供用量信息'
        else:
            try:
                t = self.usage.today()
            except Exception:
                t = None
            if t is None:
                text = '今日用量：读取失败'
            else:
                try:
                    price = max(0.0, float(self.v_price.get()))
                except (ValueError, tk.TclError):
                    price = 0.0
                try:
                    limit = max(0, int(self.v_daily_limit.get()))
                except (ValueError, tk.TclError):
                    limit = 0
                cost = (t.get('chars_in', 0) + t.get('chars_out', 0)) * price / 1000000.0
                lim = ('每日上限 %d 字符' % limit) if limit else '每日上限：不限'
                text = ('今日用量：%d 次请求，输入 %d 字符，输出 %d 字符；%s；估算费用 ¥%.4f'
                        % (t.get('requests', 0), t.get('chars_in', 0), t.get('chars_out', 0),
                           lim, cost))
        try:
            self.l_usage.config(text=text)
        except tk.TclError:
            pass

    def _refresh_cache_count(self):
        if not hasattr(self, 'l_cache_count'):
            return
        if self.cache is None:
            text = '缓存：当前窗口未提供缓存信息'
        else:
            try:
                n = len(self.cache)
            except Exception:
                n = 0
            text = '缓存：%d 条' % n
        try:
            self.l_cache_count.config(text=text)
        except tk.TclError:
            pass

    def _clear_cache_clicked(self):
        try:
            if self.on_cache_clear:
                self.on_cache_clear()
            elif self.cache is not None:
                self.cache.clear()
        except Exception:
            log.exception('清空缓存失败')
        self._refresh_cache_count()

    def _reset_usage_clicked(self):
        try:
            if self.on_usage_reset:
                self.on_usage_reset()
            elif self.usage is not None:
                self.usage.reset_today()
        except Exception:
            log.exception('重置用量统计失败')
        self._refresh_usage()

    def _refresh_profiles(self):
        try:
            names = self.settings.list_profiles()
        except Exception:
            names = []
        if hasattr(self, 'c_profile'):
            try:
                self.c_profile.config(values=names)
            except tk.TclError:
                pass

    def _apply_current_values(self):
        values = self._values()
        self.settings.data.update(values)
        self.settings.save()

    def _export_config(self):
        path = filedialog.asksaveasfilename(
            parent=self.win, title='导出配置', defaultextension='.json',
            initialfile='transbubble-settings.json',
            filetypes=[('JSON 配置', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        try:
            self._apply_current_values()
            self.settings.export_to(path)
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '导出配置失败：%s' % e, parent=self.win)
            return
        messagebox.showinfo('随行翻译气泡',
                            '配置已导出到：\n%s\n\nAPI Key 仍用当前 Windows 用户加密保存，只能在同一用户下导入。'
                            % path, parent=self.win)

    def _import_config(self):
        path = filedialog.askopenfilename(
            parent=self.win, title='导入配置',
            filetypes=[('JSON 配置', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        if not messagebox.askyesno('随行翻译气泡',
                                   '导入会用文件里的配置覆盖当前设置，确定继续？', parent=self.win):
            return
        try:
            self.settings.import_from(path)
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '导入配置失败：%s' % e, parent=self.win)
            return
        if self.on_save:
            self.on_save()
        messagebox.showinfo('随行翻译气泡',
                            '配置已导入并生效。'
                            + ('\n注意：文件里的密钥无法解密，请重新填写 API Key。'
                               if self.settings.key_error else '')
                            + ('\n' + self.settings.secret_error
                               if getattr(self.settings, 'secret_error', '') else ''),
                            parent=self.win)
        self.close()

    def _load_profile(self):
        name = self.v_profile.get().strip()
        if not name:
            messagebox.showinfo('随行翻译气泡', '请先在档案列表里选一个档案。', parent=self.win)
            return
        try:
            self.settings.load_profile(name)
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '加载档案失败：%s' % e, parent=self.win)
            return
        if self.on_save:
            self.on_save()
        messagebox.showinfo('随行翻译气泡', '档案「%s」已加载并生效。' % name, parent=self.win)
        self.close()

    def _save_profile(self):
        name = simpledialog.askstring('保存档案', '档案名（不能包含 \\ / : * ? " < > |）：', parent=self.win)
        if name is None:
            return
        if not safe_profile_name(name):
            messagebox.showwarning('随行翻译气泡',
                                   '档案名不能为空，不能包含 \\ / : * ? " < > |，也不能超过 60 个字符。',
                                   parent=self.win)
            return
        try:
            self._apply_current_values()
            safe = self.settings.save_profile(name)
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '保存档案失败：%s' % e, parent=self.win)
            return
        self._refresh_profiles()
        self.v_profile.set(safe)
        messagebox.showinfo('随行翻译气泡', '已保存档案「%s」。' % safe, parent=self.win)

    def _values(self):
        hold = dict(((n, k) for k, n in HOLD_KEYS)).get(self.v_hold.get(), 'lshift')
        try:
            min_words = max(1, min(20, int(self.v_min_words.get())))
        except (ValueError, tk.TclError):
            min_words = self.settings.data['min_words']
        try:
            font = max(10, min(20, int(self.v_font.get())))
        except (ValueError, tk.TclError):
            font = self.settings.data['font_size']
        models = list(self._selected_models())
        manual = self.v_manual_model.get().strip()
        if manual and manual not in models:
            models.append(manual)
        if not models:
            fallback = (self.settings.data.get('model') or 'deepseek-chat').strip()
            models = [fallback or 'deepseek-chat']
        try:
            width = max(300, min(760, int(self.v_bubble_width.get())))
        except (ValueError, tk.TclError):
            width = self.settings.data.get('bubble_width', 430)
        side = {'自动': 'auto', '下方': 'below', '上方': 'above', '鼠标旁': 'cursor'}.get(self.v_bubble_side.get(), 'auto')
        if side not in BUBBLE_SIDES:
            side = 'auto'
        try:
            daily_limit = max(0, int(self.v_daily_limit.get()))
        except (ValueError, tk.TclError):
            daily_limit = self.settings.data.get('daily_limit_chars', 0)
        try:
            price = max(0.0, float(self.v_price.get()))
        except (ValueError, tk.TclError):
            price = self.settings.data.get('price_per_million_chars', 0.0)
        values = {'api_base': self.v_base.get().strip(), 'api_key': self.v_key.get().strip(), 'custom_headers': self._headers_text(), 'stream': bool(self.v_stream.get()), 'model': models[0], 'models': models, 'proxy': self.v_proxy.get().strip(), 'trigger_mode': self.v_mode.get(), 'hover_delay_ms': int(self.v_delay.get()), 'hold_key': hold, 'min_words': min_words, 'source_lang': self.v_source.get().strip() or AUTO_LANG, 'target_lang': self.v_lang.get().strip() or '简体中文', 'font_size': font, 'show_original': bool(self.v_original.get()), 'show_dot': bool(self.v_dot.get()), 'ocr_fallback': bool(self.v_ocr.get()), 'cache_to_disk': bool(self.v_cache.get()), 'style': self.v_style.get().strip() if self.v_style.get().strip() in STYLES else '默认', 'glossary': clean_text(self.t_glossary.get('1.0', 'end'), limit=4000), 'custom_prompt': clean_text(self.t_custom_prompt.get('1.0', 'end')), 'exclude_apps': self._parse_list(self.t_exclude_apps, exe=True), 'exclude_title_keywords': self._parse_list(self.t_exclude_titles)}
        values.update({
            'provider': PROVIDER_BY_LABEL.get(self.v_provider.get(), 'openai'),
            'theme': 'dark' if self.v_theme.get() == '深色' else 'light',
            'font_family': self.v_font_family.get().strip() if self.v_font_family.get().strip() in FONT_FAMILIES else '微软雅黑',
            'bubble_width': width,
            'bubble_side': side,
            'history_enabled': bool(self.v_history.get()),
            'daily_limit_chars': daily_limit,
            'price_per_million_chars': price,
        })
        return values

    @staticmethod
    def _parse_list(widget, exe=False):
        '''把多行文本框解析成去重后的列表：进程名统一小写带 .exe，关键词统一小写。'''
        out = []
        for line in widget.get('1.0', 'end').splitlines():
            value = line.strip()
            if not value:
                continue
            out.append(normalize_exe(value) if exe else value.lower())
        return dedup(out)

    def test_connection(self):
        if self._testing:
            return
        provider = PROVIDER_BY_LABEL.get(self.v_provider.get(), 'openai')
        if provider in ('openai', 'ollama') and not (self._selected_models() or self.v_manual_model.get().strip()):
            self._set_test('请先选一个主用模型（可点「获取模型列表」或手动添加）', '#b42318')
            return
        values = self._values()
        if provider != 'ollama' and not values['api_key'] and not has_custom_headers(values['custom_headers']):
            self._set_test('请先填写 API Key（或自定义请求头）', '#b42318')
            return
        self._testing = True
        self.b_test.config(state='disabled')
        self._set_test('正在连接…', '#666')
        threading.Thread(target=self._test_worker, args=(values,), daemon=True).start()

    def _test_worker(self, values):
        try:
            result = Translator(_Snapshot(values), None).test()
            msg, color = '连接成功：%s' % result[:40], '#1a7f37'
        except TranslateError as e:
            msg, color = str(e)[:90], '#b42318'
        except Exception as e:
            log.exception('测试连接失败')
            msg, color = '出错：%s' % e, '#b42318'
        self._call_later(lambda: (self._set_test(msg, color), self._end_test()))

    def _call_later(self, func):
        '''从工作线程回到界面线程；窗口已关闭或主循环没在跑时静默放弃。'''

        try:
            self.win.after(0, func)
            return
        except (RuntimeError, tk.TclError):
            return

    def _set_test(self, text, color):
        if self.win.winfo_exists():
            self.l_test.config(text=text, fg=color)

    def _end_test(self):
        self._testing = False
        if self.win.winfo_exists():
            self.b_test.config(state='normal')

    def open_language_packs(self):
        def changed():
            if self.on_ocr_changed:
                self.on_ocr_changed()
            self._describe_ocr()

        LanguagePackDialog(self.win, self.settings, changed)

    def _describe_ocr(self):
        def work():
            try:
                from capture import OcrReader
                text = OcrReader(self.settings.get('ocr_lang', 'auto')).describe()
            except Exception as e:
                text = '不可用（%s）' % e
            def show():
                if self.win.winfo_exists():
                    self.l_ocr.config(text='识别引擎：' + text)

            self._call_later(show)

        threading.Thread(target=work, daemon=True).start()

    def save(self):
        provider = PROVIDER_BY_LABEL.get(self.v_provider.get(), 'openai')
        if provider in ('openai', 'ollama') and not (self._selected_models() or self.v_manual_model.get().strip()):
            self._set_test('请先选一个主用模型（可点「获取模型列表」或手动添加）', '#b42318')
            return
        values = self._values()
        if provider == 'openai' and not values['api_base']:
            self._set_test('请先填写接口地址', '#b42318')
            return
        if values['source_lang'] != AUTO_LANG and values['source_lang'] == values['target_lang']:
            messagebox.showwarning('随行翻译气泡', '原文语言和译文语言不能相同，请重新选择。',
                                   parent=self.win)
            return
        try:
            parse_headers(values['custom_headers'])
        except TranslateError as e:
            messagebox.showwarning('随行翻译气泡',
                                   '%s\n\n示例：X-Relay-Token: abc123' % e, parent=self.win)
            return
        try:
            winapi.set_autostart(bool(self.v_autostart.get()), self.main_script)
        except OSError as e:
            log.warning('设置开机自启失败：%r', e)
        self.settings.update(**values)
        self.on_save()
        if getattr(self.settings, 'secret_error', ''):
            # 密钥没能加密保存：配置已生效，但磁盘上不会留下明文，重启后要重新填写
            messagebox.showwarning('随行翻译气泡',
                                   '密钥没能加密保存：%s。\n\n设置已生效，但重启后需要重新填写密钥。'
                                   % self.settings.secret_error, parent=self.win)
        self.close()

    def _on_mousewheel(self, event):
        try:
            delta = int(-event.delta / 120)
            if not delta:
                return
            mc = self.model_canvas
            if mc.winfo_rootx() <= event.x_root < mc.winfo_rootx() + mc.winfo_width():
                if mc.winfo_rooty() <= event.y_root < mc.winfo_rooty() + mc.winfo_height() and mc.yview() != (0.0, 1.0):
                    mc.yview_scroll(delta, 'units')
                    return
            if self._scroll_canvas.yview() != (0.0, 1.0):
                self._scroll_canvas.yview_scroll(delta, 'units')
                return
        except tk.TclError:
            pass

    def close(self):
        try:
            self.win.destroy()
            return
        except tk.TclError:
            return


class HomeDialog:
    '''启动主页 / 主页窗口：确认原文语言和译文语言，再进入托盘常驻翻译。'''

    def __init__(self, root, settings, on_start, on_settings=None, on_exit=None,
                 startup=True, on_toggle=None, on_translate=None, enabled=True):
        self.root = root
        self.settings = settings
        self.data = settings.data if hasattr(settings, 'data') else settings
        self.on_start = on_start
        self.on_settings = on_settings
        self.on_exit = on_exit
        self.startup = startup
        self.on_toggle = on_toggle
        self.on_translate = on_translate
        self.enabled = enabled
        self._closed = False
        self.win = tk.Toplevel(root)
        self.win.title('随行翻译气泡' if startup else '随行翻译气泡 · 主页')
        self.win.resizable(False, False)
        self.win.attributes('-topmost', True)
        self.win.protocol('WM_DELETE_WINDOW', self._on_window_close)
        self._build()
        self.win.update_idletasks()
        self._center()
        self.win.lift()
        self.win.focus_force()
        self.win.bind('<Return>', lambda _e: self._start())

    def _build(self):
        shell = tk.Frame(self.win, bg='#f6f7fb')
        shell.pack(fill='both', expand=True)
        sidebar = tk.Frame(shell, bg='#202633', width=208, padx=15, pady=18)
        self._home_sidebar = sidebar
        sidebar.pack(side='left', fill='y')
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text='TransBubble', bg='#202633', fg='#ffffff',
                 font=('Microsoft YaHei UI', 13, 'bold')).pack(anchor='w')
        tk.Label(sidebar, text='随行翻译气泡', bg='#202633', fg='#aeb8c9',
                 font=('Microsoft YaHei UI', 9)).pack(anchor='w', pady=(2, 24))
        for number, title, desc in (
                ('01', '翻译语言', '选择原文与译文'),
                ('02', '阅读方式', '悬停即可翻译'),
                ('03', '开始使用', '托盘中随时调整')):
            item = tk.Frame(sidebar, bg='#202633')
            item.pack(fill='x', pady=(0, 17))
            tk.Label(item, text=number, bg='#5865f2' if number == '01' else '#30394a',
                     fg='#ffffff', width=3, font=('Consolas', 8, 'bold'), pady=4).pack(side='left', anchor='n')
            copy = tk.Frame(item, bg='#202633')
            copy.pack(side='left', padx=(8, 0))
            tk.Label(copy, text=title, bg='#202633', fg='#ffffff',
                     font=('Microsoft YaHei UI', 9, 'bold')).pack(anchor='w')
            tk.Label(copy, text=desc, bg='#202633', fg='#9aa6bb',
                     font=('Microsoft YaHei UI', 8)).pack(anchor='w')
        tk.Frame(sidebar, bg='#394358', height=1).pack(fill='x', pady=(6, 14))
        tk.Label(sidebar, text='常用操作', bg='#202633', fg='#b8c2d6',
                 font=('Microsoft YaHei UI', 9)).pack(anchor='w', pady=(0, 6))

        def action(title, callback):
            button = tk.Button(sidebar, text=title, command=callback, anchor='w',
                               bg='#30394a', fg='#ffffff', activebackground='#4752c4',
                               activeforeground='#ffffff', font=('Microsoft YaHei UI', 10),
                               relief='flat', bd=0, padx=14, pady=7, cursor='hand2')
            button.pack(fill='x', pady=3)
            button.bind('<Enter>', lambda e: button.configure(bg='#414e68'))
            button.bind('<Leave>', lambda e: button.configure(bg='#30394a'))
            return button

        if self.on_toggle:
            self.b_pause = action('暂停翻译', self.on_toggle)
        if self.on_settings:
            self.b_settings = action('打开设置', self._open_settings)
        if self.on_translate:
            self.b_clipboard = action('剪贴板翻译', lambda: self._translate('clipboard'))
            self.b_region = action('框选截图翻译', lambda: self._translate('region'))
        self.l_state = tk.Label(sidebar, bg='#202633', fg='#b8c2d6', justify='left',
                                font=('Microsoft YaHei UI', 9))
        self.l_state.pack(anchor='w', pady=(10, 0))
        self.set_enabled(self.enabled)
        outer = tk.Frame(shell, padx=24, pady=20, bg='#f6f7fb')
        outer.pack(side='left', fill='both', expand=True)

        tk.Label(outer, text='开始一次舒适的阅读' if self.startup else '调整你的翻译偏好',
                 font=('Microsoft YaHei UI', 24, 'bold'),
                 anchor='w').pack(fill='x')
        intro = ('选好语言后，鼠标停在文字上即可看到译文。')
        if not self.startup:
            intro = '修改语言后会立即应用到托盘翻译。'
        tk.Label(outer, text=intro, fg='#667085', anchor='w', justify='left',
                 font=('Microsoft YaHei UI', 10), wraplength=700).pack(fill='x', pady=(4, 16))

        lang_box = tk.LabelFrame(outer, text='翻译语言', padx=14, pady=12)
        lang_box.pack(fill='x')
        row = tk.Frame(lang_box)
        row.pack(fill='x')

        left = tk.Frame(row)
        left.pack(side='left', anchor='n')
        tk.Label(left, text='原文语言（要翻译什么语言）', anchor='w').pack(anchor='w')
        source = str(self.data.get('source_lang') or AUTO_LANG)
        if source not in SOURCE_LANGS:
            source = AUTO_LANG
        self.v_source = tk.StringVar(value=source)
        self.c_source = ttk.Combobox(left, textvariable=self.v_source, values=SOURCE_LANGS, height=14,
                                     state='readonly', width=18)
        self.c_source.pack(anchor='w', pady=(5, 0))

        tk.Label(row, text='→', font=('Microsoft YaHei UI', 16), fg='#666').pack(
            side='left', padx=16, pady=(18, 0))

        right = tk.Frame(row)
        right.pack(side='left', anchor='n')
        tk.Label(right, text='译文语言（翻译成什么语言）', anchor='w').pack(anchor='w')
        target = str(self.data.get('target_lang') or '简体中文')
        if target not in LANGS:
            target = '简体中文'
        self.v_target = tk.StringVar(value=target)
        self.c_target = ttk.Combobox(right, textvariable=self.v_target, values=LANGS, height=14,
                                     state='readonly', width=18)
        self.c_target.pack(anchor='w', pady=(5, 0))

        self.l_hint = tk.Label(lang_box, text='', fg='#666', anchor='w', justify='left',
                               wraplength=510)
        self.l_hint.pack(fill='x', pady=(10, 0))
        self.l_error = tk.Label(lang_box, text='', fg='#b42318', anchor='w', justify='left',
                                wraplength=510)
        self.l_error.pack(fill='x')

        self.l_api = tk.Label(outer, text='', fg='#666', anchor='w', justify='left',
                              wraplength=510)
        self.l_api.pack(fill='x', pady=(12, 0))

        btns = tk.Frame(outer)
        btns.pack(fill='x', pady=(16, 0))
        self.b_start = tk.Button(btns, text='开始使用' if self.startup else '保存并关闭',
                                 width=13, command=self._start, default='active')
        self.b_start.pack(side='right')
        if self.on_settings:
            tk.Button(btns, text='接口设置…', width=12,
                      command=self._open_settings).pack(side='right', padx=(0, 10))
        if self.startup:
            tk.Button(btns, text='退出程序', width=8, command=self._exit).pack(side='left')
        else:
            tk.Button(btns, text='关闭', width=8, command=self.close).pack(side='left')

        tk.Label(outer, text='之后可在右下角托盘图标右键选择「主页（翻译语言）…」重新打开这里。',
                 fg='#888', anchor='w', justify='left', wraplength=510).pack(
            fill='x', pady=(12, 0))
        tk.Label(outer, text='点击剪贴板或截图翻译会按当前语言进入托盘。左键点击托盘图标可暂停或恢复自动翻译。\n'
                             '翻译内容会发送给配置的服务商，可在「设置 → 隐私与排除」里排除敏感窗口。',
                 fg='#667085', anchor='w', justify='left', wraplength=700).pack(fill='x', pady=(6, 0))

        self.v_source.trace_add('write', lambda *_: self._update_hint())
        self.v_target.trace_add('write', lambda *_: self._update_hint())
        self._update_hint()
        self._refresh_api()
        self._apply_home_theme()

    def _apply_home_theme(self):
        """给主页套用统一的轻量桌面主题，保留现有控件和业务行为。"""
        colors = {
            "page": "#f6f7fb", "surface": "#ffffff", "ink": "#1f2633",
            "muted": "#667085", "line": "#e4e7ec", "primary": "#5865f2",
            "primary_dark": "#4752c4",
        }
        try:
            self.win.configure(bg=colors["page"])
            self.win.geometry("1040x700")
            self.win.minsize(900, 620)
            self.win.resizable(True, False)
        except tk.TclError:
            return

        def visit(widget, surface=False):
            if widget is self._home_sidebar:
                return
            try:
                cls = widget.winfo_class()
                is_surface = surface or cls == "Labelframe"
                if cls in ("Frame", "Labelframe"):
                    widget.configure(bg=colors["surface"] if is_surface else colors["page"])
                    if cls == "Labelframe":
                        widget.configure(fg=colors["ink"], relief="flat", bd=0,
                                         highlightthickness=1, highlightbackground=colors["line"],
                                         highlightcolor=colors["line"])
                elif cls == "Label":
                    old_fg = str(widget.cget("fg")).lower()
                    semantic = old_fg in ("#b42318", "#d92d20", "#1a7f37", "#12b76a")
                    old_bg = str(widget.cget("bg")).lower()
                    bg = "#202633" if old_bg == "#202633" else (colors["surface"] if surface else colors["page"])
                    widget.configure(bg=bg,
                                     fg=old_fg if semantic or old_bg == "#202633" else colors["muted"])
                elif cls == "Button":
                    if widget is self.b_start:
                        widget.configure(bg=colors["primary"], fg="#ffffff",
                                         activebackground=colors["primary_dark"],
                                         activeforeground="#ffffff", relief="flat", bd=0,
                                         padx=12, pady=9)
                    else:
                        widget.configure(bg=colors["surface"], fg=colors["muted"],
                                         activebackground="#eef0ff", relief="solid", bd=1)
                for child in widget.winfo_children():
                    visit(child, is_surface)
            except tk.TclError:
                return

        children = self.win.winfo_children()
        if children:
            visit(children[0], False)
        try:
            self.b_start.configure(font=("Microsoft YaHei UI", 10, "bold"))
            self.l_error.configure(fg="#d92d20")
        except tk.TclError:
            pass

    def set_enabled(self, enabled):
        if self._closed:
            return
        self.enabled = enabled
        if self.on_toggle:
            self.b_pause.configure(text='暂停翻译' if enabled else '恢复翻译')
        state = '开启' if enabled else '暂停'
        self.l_state.configure(text=('启动后自动翻译' if self.startup else '自动翻译') + ' · ' + state,
                               fg='#a5e5cf' if enabled else '#ffce87')

    def _translate(self, action):
        if self._closed or not self.on_translate:
            return
        source, target = self.v_source.get(), self.v_target.get()
        if source == target:
            self._update_hint()
            return
        error = self.on_translate(action, source, target)
        if error:
            self.l_error.config(text=error)
        else:
            self.close()

    def _update_hint(self):
        if not hasattr(self, 'l_hint') or self._closed:
            return
        source = self.v_source.get()
        target = self.v_target.get()
        if source == target:
            self.l_error.config(text='原文语言和译文语言不能相同，请换一个。')
        else:
            self.l_error.config(text='')
            if source == AUTO_LANG:
                text = '选「自动识别」：鼠标停在哪国文字上，就按那种语言翻译成「%s」。' % target
            else:
                text = '只翻译「%s」的段落，并翻译成「%s」；其他语言会跳过。' % (source, target)
            self.l_hint.config(text=text)
        try:
            state = 'disabled' if source == target else 'normal'
            self.b_start.config(state=state)
            if self.on_translate:
                self.b_clipboard.config(state=state)
                self.b_region.config(state=state)
        except tk.TclError:
            pass

    def _refresh_api(self):
        if not hasattr(self, 'l_api') or self._closed:
            return
        api_key = str(self.data.get('api_key') or '')
        headers = self.data.get('custom_headers') or ''
        configured = self.data.get("provider") == "ollama" or bool(api_key or has_custom_headers(headers))
        if configured:
            models = model_candidates(self.data)
            model_text = ' / '.join(models[:3])
            if len(models) > 3:
                model_text += ' 等 %d 个' % len(models)
            text = '接口：已配置  ·  模型：%s' % model_text
            base = str(self.data.get('api_base') or '').strip()
            if base:
                text += '\n接口地址：%s' % base
            color = '#1a7f37'
        else:
            text = '接口：还没有配置。点下面「接口设置…」填写接口地址、API Key 并获取模型。'
            color = '#b42318'
        self.l_api.config(text=text, fg=color)

    def refresh_from_settings(self):
        if self._closed:
            return
        source = str(self.data.get('source_lang') or AUTO_LANG)
        if source not in SOURCE_LANGS:
            source = AUTO_LANG
        target = str(self.data.get('target_lang') or '简体中文')
        if target not in LANGS:
            target = '简体中文'
        self.v_source.set(source)
        self.v_target.set(target)
        self._update_hint()
        self._refresh_api()

    def _center(self):
        try:
            sw = self.win.winfo_screenwidth()
            sh = self.win.winfo_screenheight()
            w = self.win.winfo_reqwidth()
            h = self.win.winfo_reqheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 3)
            self.win.geometry('+%d+%d' % (x, y))
        except tk.TclError:
            pass

    def _open_settings(self):
        if self._closed or not self.on_settings:
            return
        self.on_settings()

    def _start(self):
        if self._closed:
            return
        source = self.v_source.get()
        target = self.v_target.get()
        if source == target:
            self.l_error.config(text='原文语言和译文语言不能相同，请换一个。')
            return
        self.on_start(source, target)
        self.close()

    def _on_window_close(self):
        if self.startup:
            self._exit()
        else:
            self.close()

    def _exit(self):
        self.close()
        if self.on_exit:
            self.on_exit()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass


class HistoryDialog:
    '''翻译历史与生词本：查看、复制选中、导出 CSV / Anki、清空。'''

    def __init__(self, root, history, vocab):
        self.history = history
        self.vocab = vocab
        self._history_items = []
        self._vocab_items = []
        self.win = tk.Toplevel(root)
        self.win.title('随行翻译气泡 · 翻译历史与生词本')
        self.win.minsize(620, 420)
        self.win.attributes('-topmost', True)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self._build()
        self._refresh_history()
        self._refresh_vocab()
        self.win.update_idletasks()
        try:
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            w, h = 680, 460
            self.win.geometry('%dx%d+%d+%d' % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 3)))
        except tk.TclError:
            pass
        self.win.lift()
        self.win.focus_force()

    def _build(self):
        win = self.win
        nb = ttk.Notebook(win)
        nb.pack(fill='both', expand=True, padx=PAD, pady=(PAD, 0))
        # 翻译历史
        ht = tk.Frame(nb)
        nb.add(ht, text='翻译历史')
        self.lb_history = self._listbox(ht)
        self._buttons(ht, [
            ('复制译文', self._copy_history),
            ('导出 CSV…', lambda: self._export(self.history.export_csv, '.csv', [('CSV 文件', '*.csv')], 'history.csv')),
            ('导出 Anki…', lambda: self._export(self.history.export_anki, '.tsv', [('Anki 文本', '*.tsv'), ('文本文件', '*.txt')], 'history-anki.tsv')),
            ('清空', self._clear_history),
        ])
        # 生词本
        vt = tk.Frame(nb)
        nb.add(vt, text='生词本')
        self.lb_vocab = self._listbox(vt)
        self._buttons(vt, [
            ('复制解释', self._copy_vocab),
            ('导出 CSV…', lambda: self._export(self.vocab.export_csv, '.csv', [('CSV 文件', '*.csv')], 'vocab.csv')),
            ('导出 Anki…', lambda: self._export(self.vocab.export_anki, '.tsv', [('Anki 文本', '*.tsv'), ('文本文件', '*.txt')], 'vocab-anki.tsv')),
            ('清空', self._clear_vocab),
        ])
        self.l_status = tk.Label(win, text='', fg='#666', anchor='w')
        self.l_status.pack(fill='x', padx=PAD, pady=(4, 0))
        row = tk.Frame(win)
        row.pack(fill='x', padx=PAD, pady=PAD)
        tk.Button(row, text='关闭', width=10, command=self.close).pack(side='right')

    def _listbox(self, parent):
        f = tk.Frame(parent)
        f.pack(fill='both', expand=True, padx=PAD, pady=PAD)
        sb = tk.Scrollbar(f, orient='vertical')
        lb = tk.Listbox(f, yscrollcommand=sb.set, exportselection=False, activestyle='dotbox')
        sb.config(command=lb.yview)
        sb.pack(side='right', fill='y')
        lb.pack(side='left', fill='both', expand=True)
        return lb

    def _buttons(self, parent, specs):
        row = tk.Frame(parent)
        row.pack(fill='x', padx=PAD, pady=(0, PAD))
        for text, command in specs:
            tk.Button(row, text=text, command=command).pack(side='left', padx=(0, PAD))

    def _status(self, text):
        try:
            self.l_status.config(text=text)
        except tk.TclError:
            pass

    def _alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def _refresh_history(self):
        self.lb_history.delete(0, 'end')
        self._history_items = []
        try:
            entries = self.history.list()
        except Exception:
            entries = []
        for e in entries:
            source = str(e.get('source', '')).replace('\n', ' ')
            trans = str(e.get('translation', '')).replace('\n', ' ')
            self._history_items.append(e)
            self.lb_history.insert('end', '%s  |  %s → %s' % (e.get('time', ''), source[:40], trans[:40]))
        self.l_status.config(text='翻译历史 %d 条' % len(self._history_items))

    def _refresh_vocab(self):
        self.lb_vocab.delete(0, 'end')
        self._vocab_items = []
        try:
            entries = self.vocab.list()
        except Exception:
            entries = []
        for e in entries:
            expl = str(e.get('explanation', '')).replace('\n', ' ')
            self._vocab_items.append(e)
            self.lb_vocab.insert('end', '%s — %s' % (e.get('word', ''), expl[:60]))
        self.l_status.config(text='生词本 %d 条' % len(self._vocab_items))

    def _copy_history(self):
        sel = self.lb_history.curselection()
        if not sel:
            self._status('请先在列表里选一条')
            return
        e = self._history_items[sel[0]]
        try:
            winapi.set_clipboard_text(str(e.get('translation', '')))
            self._status('已复制译文')
        except Exception as ex:
            self._status('复制失败：%s' % ex)

    def _copy_vocab(self):
        sel = self.lb_vocab.curselection()
        if not sel:
            self._status('请先在列表里选一个单词')
            return
        e = self._vocab_items[sel[0]]
        text = str(e.get('word', ''))
        if e.get('explanation'):
            text += '\n' + str(e.get('explanation'))
        try:
            winapi.set_clipboard_text(text)
            self._status('已复制解释')
        except Exception as ex:
            self._status('复制失败：%s' % ex)

    def _export(self, func, ext, types, initial):
        path = filedialog.asksaveasfilename(parent=self.win, title='导出', defaultextension=ext,
                                            initialfile=initial, filetypes=types + [('所有文件', '*.*')])
        if not path:
            return
        try:
            func(path)
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '导出失败：%s' % e, parent=self.win)
            return
        self._status('已导出到：%s' % path)

    def _clear_history(self):
        if not messagebox.askyesno('随行翻译气泡', '清空全部翻译历史？此操作不能撤销。', parent=self.win):
            return
        try:
            self.history.clear()
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '清空失败：%s' % e, parent=self.win)
        self._refresh_history()

    def _clear_vocab(self):
        if not messagebox.askyesno('随行翻译气泡', '清空全部生词？此操作不能撤销。', parent=self.win):
            return
        try:
            self.vocab.clear()
        except Exception as e:
            messagebox.showwarning('随行翻译气泡', '清空失败：%s' % e, parent=self.win)
        self._refresh_vocab()

    def alive(self):
        return self._alive()

    def lift(self):
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


class RegionSelector:
    '''全屏半透明蒙层，拖出矩形后回调 on_done((left, top, right, bottom))（屏幕坐标）。'''

    def __init__(self, root, on_done, on_cancel=None):
        self.root = root
        self.on_done = on_done
        self.on_cancel = on_cancel
        self._start = None
        self._rect_id = None
        self._done = False
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes('-topmost', True)
        try:
            self.win.attributes('-alpha', 0.28)
        except tk.TclError:
            pass
        try:
            l, t, r, b = winapi.virtual_screen()
        except Exception:
            l, t = 0, 0
            r, b = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        self._origin = (int(l), int(t))
        w, h = max(1, int(r) - int(l)), max(1, int(b) - int(t))
        self.win.geometry('%dx%d%+d%+d' % (w, h, self._origin[0], self._origin[1]))
        self.canvas = tk.Canvas(self.win, width=w, height=h, bg='#101010', highlightthickness=0,
                                cursor='crosshair')
        self.canvas.pack(fill='both', expand=True)
        self.canvas.create_text(w // 2, 26, text='拖动鼠标框选要翻译的区域；Esc 或右键取消',
                                fill='#ffffff', font=('Microsoft YaHei UI', 11))
        self.canvas.bind('<ButtonPress-1>', self._on_press)
        self.canvas.bind('<B1-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<ButtonPress-3>', lambda e: self._cancel())
        self.win.bind('<Escape>', lambda e: self._cancel())
        self.win.focus_force()

    def _canvas_xy(self, event):
        return (int(getattr(event, 'x_root', 0)) - self._origin[0],
                int(getattr(event, 'y_root', 0)) - self._origin[1])

    def _on_press(self, event):
        self._start = (int(event.x_root), int(event.y_root))
        x, y = self._canvas_xy(event)
        if self._rect_id is not None:
            try:
                self.canvas.delete(self._rect_id)
            except tk.TclError:
                pass
        self._rect_id = self.canvas.create_rectangle(x, y, x, y, outline='#ff4d4f', width=2)

    def _on_drag(self, event):
        if not self._start or self._rect_id is None:
            return
        x0, y0 = self._canvas_xy(type('E', (), {'x_root': self._start[0], 'y_root': self._start[1]}))
        x1, y1 = self._canvas_xy(event)
        try:
            self.canvas.coords(self._rect_id, x0, y0, x1, y1)
        except tk.TclError:
            pass

    def _on_release(self, event):
        if not self._start:
            return
        x0, y0 = self._start
        x1, y1 = int(event.x_root), int(event.y_root)
        self._start = None
        rect = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if rect[2] - rect[0] < 8 or rect[3] - rect[1] < 8:
            self._cancel()
            return
        self._finish(rect)

    def _finish(self, rect):
        if self._done:
            return
        self._done = True
        try:
            self.win.withdraw()
            self.win.destroy()
        except tk.TclError:
            pass
        # 等覆盖层完全消失再截图
        try:
            self.root.after(80, lambda: self.on_done(rect) if self.on_done else None)
        except (tk.TclError, RuntimeError):
            if self.on_done:
                self.on_done(rect)

    def _cancel(self):
        if self._done:
            return
        self._done = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self.on_cancel:
            try:
                self.on_cancel()
            except Exception:
                log.exception('region cancel callback failed')

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self):
        if self._done:
            return
        self._done = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
