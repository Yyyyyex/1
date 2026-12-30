# -*- coding: utf-8 -*-
"""托盘图标与右键菜单：独立线程 + 独立消息循环（纯 ctypes，不依赖第三方库）。"""
import ctypes
import ctypes.wintypes as wt
import logging
from pathlib import Path
import threading

from winapi import VK_F7, VK_F8
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_void_p

log = logging.getLogger("transbubble")

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 菜单命令（由主程序解释）
CMD_TOGGLE = 1001
CMD_MODE_HOVER = 1010
CMD_MODE_HOLD_LSHIFT = 1011
CMD_MODE_HOLD_CTRL = 1012
CMD_MODE_HOLD_ALT = 1013
CMD_SHOW_ORIGINAL = 1020
CMD_FLOAT = 1025
CMD_DOT = 1021
CMD_OCR = 1022
CMD_CACHE = 1023
CMD_LANG = 1024
CMD_HOME = 1029
CMD_SETTINGS = 1030
CMD_TRANSLATE_CLIP = 1031
CMD_HISTORY = 1032
CMD_CAPTURE_REGION = 1033
CMD_AUTOSTART = 1040
CMD_QUIT = 1050

# 全局热键：id → (修饰键, 虚拟键, 派发的命令)
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_P = 0x50
VK_R = 0x52
VK_S = 0x53
VK_T = 0x54
HOTKEYS = {
    1: (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_P, CMD_TOGGLE),
    2: (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_S, CMD_SETTINGS),
    3: (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_T, CMD_TRANSLATE_CLIP),
    4: (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_R, CMD_CAPTURE_REGION),
}
HOTKEY_LABELS = {
    1: "Ctrl+Alt+P",
    2: "Ctrl+Alt+S",
    3: "Ctrl+Alt+T",
    4: "Ctrl+Alt+R",
}
# 暂停和设置优先回退到双键；四键组合只作最后备用。
HOTKEY_FALLBACKS = {
    hk_id: [(mods | MOD_SHIFT, vk, f"Ctrl+Alt+Shift+{chr(vk)}")]
    for hk_id, (mods, vk, _cmd) in HOTKEYS.items()
}
HOTKEY_FALLBACKS[1].insert(0, (MOD_CONTROL | MOD_NOREPEAT, VK_F8, "Ctrl+F8"))
HOTKEY_FALLBACKS[2].insert(0, (MOD_CONTROL | MOD_NOREPEAT, VK_F7, "Ctrl+F7"))
register_hook = None   # 测试钩子：(hwnd, hk_id, mods, vk) -> bool
# 实际生效的组合名：注册时若主热键被占用会改成备用组合，界面从这里读（空串 = 没注册上）
EFFECTIVE_LABELS = dict(HOTKEY_LABELS)


def hotkey_text(hk_id):
    """给界面用：热键名；没注册上时给个说明。"""
    label = EFFECTIVE_LABELS.get(hk_id, "")
    return label or "（热键被占用，未生效）"

WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_HOTKEY = 0x0312
WM_APP = 0x8000
TRAY_MSG = WM_APP + 1
STATUS_MSG = WM_APP + 2
WM_TIMER = 0x0113
ICON_TIMER = 52
FRAME_COUNT = 12
STATUS_LABELS = {"idle": "运行中", "paused": "已暂停", "busy": "翻译中", "error": "翻译失败"}

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x01, 0x02, 0x04, 0x10
NIIF_INFO = 0x01
MF_STRING, MF_SEPARATOR, MF_CHECKED, MF_UNCHECKED, MF_POPUP = 0x0, 0x800, 0x8, 0x0, 0x10
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
IDI_APPLICATION = 32512

LRESULT = ctypes.c_ssize_t
WNDPROC = WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", c_int), ("cbWndExtra", c_int), ("hInstance", wt.HINSTANCE),
                ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                ("hIconSm", wt.HICON)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
                ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON),
                ("szTip", wt.WCHAR * 128), ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                ("szInfo", wt.WCHAR * 256), ("uVersion", wt.UINT),
                ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wt.ATOM
user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
user32.UnregisterClassW.restype = wt.BOOL
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, c_int, c_int, c_int, c_int, wt.HWND,
    wt.HMENU, wt.HINSTANCE, c_void_p]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.GetMessageW.argtypes = [POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = c_int
user32.TranslateMessage.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostQuitMessage.argtypes = [c_int]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
user32.RegisterWindowMessageW.restype = wt.UINT
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.DestroyIcon.argtypes = [wt.HICON]
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, c_int, c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
user32.LoadIconW.restype = wt.HICON
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.SetMenuDefaultItem.argtypes = [wt.HMENU, wt.UINT, wt.UINT]
user32.SetMenuDefaultItem.restype = wt.BOOL
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, c_int, c_int, c_int, wt.HWND, c_void_p]
user32.TrackPopupMenu.restype = c_int
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.GetCursorPos.argtypes = [POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
user32.RegisterHotKey.argtypes = [wt.HWND, c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, c_int]
user32.UnregisterHotKey.restype = wt.BOOL


class Tray:
    """托盘图标。左键 = 暂停/恢复；右键 = 菜单。

    get_state() 返回菜单要显示的当前状态（主线程会原子地替换这个字典）。
    on_event(cmd) 在托盘线程里被调用，必须是线程安全的（主程序用队列转交）。
    """

    def __init__(self, icon_path, get_state, on_event, hotkeys_enabled=False):
        self._icon_path = icon_path
        self._get_state = get_state
        self._on_event = on_event
        self._ready = threading.Event()
        self._thread = None
        self._wndproc = None
        self._hwnd = None
        self._hicon = None
        self._icons = {}
        self._status = "idle"
        self._requested = "idle"
        self._frame = 0
        self._taskbar_created = 0
        self._tip = "随行翻译气泡 · 运行中"
        self.hotkeys_enabled = bool(hotkeys_enabled)
        self._hotkeys = []            # 已成功注册的热键 id
        self.hotkey_errors = []       # 注册失败的热键说明（供主程序提示）
        self.hotkey_labels = {}       # id → 实际生效的组合名

    # ------------------------------------------------------------ 生命周期 --
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="tray")
        self._thread.start()
        self._ready.wait(5)

    def stop(self):
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        thread = getattr(self, "_thread", None)
        if thread and thread is not threading.current_thread():
            thread.join(timeout=0.5)  # 退出前给托盘线程留出注销热键的时间

    def _run(self):
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc = WNDPROC(self._on_message)      # 必须留着引用，否则会被回收
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "TransBubbleTrayWnd"
        registered = user32.RegisterClassExW(byref(wc))
        try:
            if not registered:
                log.error("注册托盘窗口类失败：%s", ctypes.get_last_error())
                return
            self._hwnd = user32.CreateWindowExW(
                0, wc.lpszClassName, "TransBubble", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not self._hwnd:
                log.error("创建托盘窗口失败：%s", ctypes.get_last_error())
                return
            self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
            self._add_icon()
            if self.hotkeys_enabled:
                self._register_hotkeys()
            self._ready.set()
            msg = wt.MSG()
            while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(byref(msg))
                user32.DispatchMessageW(byref(msg))
        finally:
            self._unregister_hotkeys()
            if self._hwnd:
                self._delete_icon()
                user32.DestroyWindow(self._hwnd)
                self._hwnd = None
            for icon in self._icons.values():
                user32.DestroyIcon(icon)
            self._icons.clear()
            self._hicon = None
            self._requested = self._status = "idle"
            self._tip = "随行翻译气泡 · 运行中"
            if registered:
                # 避免同进程重启托盘时复用上一次的窗口回调。
                user32.UnregisterClassW(wc.lpszClassName, hinst)
            self._ready.set()

    # ---------------------------------------------------------- 全局热键 ----
    def _register_hotkeys(self):
        """实机和测试钩子使用同一组候选键。各命令独立回退，不依赖残留的错误码。"""
        if self._hotkeys:
            self._unregister_hotkeys()
        self.hotkey_errors = []
        labels = {}
        for hk_id, (mods, vk, _cmd) in HOTKEYS.items():
            label = HOTKEY_LABELS[hk_id]
            if self._try_hotkey(hk_id, mods, vk):
                labels[hk_id] = label
                continue
            log.warning("全局热键 %s 注册失败，错误码 %s", label, ctypes.get_last_error())
            for f_mods, f_vk, f_label in HOTKEY_FALLBACKS.get(hk_id, ()):
                if self._try_hotkey(hk_id, f_mods, f_vk):
                    labels[hk_id] = f_label
                    log.warning("已改用备用热键 %s", f_label)
                    break
                log.warning("备用热键 %s 注册失败，错误码 %s", f_label, ctypes.get_last_error())
            else:
                self.hotkey_errors.append(label)
                labels[hk_id] = ""
        self.hotkey_labels = labels
        EFFECTIVE_LABELS.update(labels)

    def _try_hotkey(self, hk_id, mods, vk):
        if register_hook is not None:
            ok = bool(register_hook(self._hwnd, hk_id, mods, vk))
        else:
            ok = bool(user32.RegisterHotKey(self._hwnd, hk_id, mods, vk))
        if ok:
            self._hotkeys.append(hk_id)
        return ok

    def _unregister_hotkeys(self):
        for hk_id in self._hotkeys:
            if not user32.UnregisterHotKey(self._hwnd, hk_id):
                log.warning("注销热键 %s 失败，错误码 %s", hk_id, ctypes.get_last_error())
        self._hotkeys = []
        self.hotkey_labels = {}
        if getattr(self, "hotkeys_enabled", True):
            EFFECTIVE_LABELS.clear()

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == STATUS_MSG:
            if self._status == self._requested:
                return 0
            if self._status == "busy":
                user32.KillTimer(hwnd, ICON_TIMER)
            self._status = self._requested
            self._frame = 0
            if self._status == "busy":
                user32.SetTimer(hwnd, ICON_TIMER, 100, None)
            self._tip = "随行翻译气泡 · " + STATUS_LABELS[self._status]
            self._refresh_icon(NIF_ICON | NIF_TIP)
            return 0
        if msg == WM_TIMER and wparam == ICON_TIMER:
            if self._status == "busy":
                self._frame = (self._frame + 1) % FRAME_COUNT
                self._refresh_icon(NIF_ICON)
            return 0
        if msg == WM_HOTKEY:
            entry = HOTKEYS.get(int(wparam))
            if entry and int(wparam) in getattr(self, "_hotkeys", HOTKEYS):
                self._on_event(entry[2])
            return 0
        if msg == TRAY_MSG:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONUP:
                self._on_event(CMD_TOGGLE)
            elif event == WM_RBUTTONUP:
                self._show_menu()
            return 0
        if msg == self._taskbar_created:           # 资源管理器重启：图标要重新加
            self._add_icon()
            return 0
        if msg == WM_CLOSE:
            self._unregister_hotkeys()
            self._delete_icon()
            user32.DestroyWindow(hwnd)
            return 0
        if msg == 0x0002:                            # WM_DESTROY
            self._hwnd = None
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -------------------------------------------------------------- 图标 ----
    def loaded_icons(self):
        """返回已成功创建的图标名快照，用于打包自检。"""
        return {key[0] for key in self._icons.copy()}

    def set_status(self, status):
        """主线程仅提交状态变化。图标与定时器均由托盘线程拥有。"""
        if self._hwnd and self._requested != status:
            self._requested = status
            if not user32.PostMessageW(self._hwnd, STATUS_MSG, 0, 0):
                self._requested = self._status

    def _refresh_icon(self, flags):
        self._hicon = None
        if self._hwnd and not shell32.Shell_NotifyIconW(NIM_MODIFY, byref(self._nid(flags))):
            log.debug("托盘刷新失败：%s", self._status)

    def _load_icon(self):
        if self._hicon:
            return self._hicon
        if self._icon_path:
            base = Path(self._icon_path)
            name = f"busy-{self._frame:02d}" if self._status == "busy" else self._status
            path = base if name == "idle" else base.parent / "assets" / "tray" / (name + ".ico")
            # SM_CXSMICON：按系统托盘的小图标尺寸请求，避免从 32 px 二次缩放。
            side = user32.GetSystemMetrics(49) or 16
            key = (name, side)
            if key not in self._icons:
                handle = user32.LoadImageW(None, str(path), IMAGE_ICON, side, side, LR_LOADFROMFILE)
                if handle:
                    self._icons[key] = handle
                elif name != "idle":
                    log.warning("无法读取托盘图标 %s", name)
            self._hicon = self._icons.get(key) or self._icons.get(("idle", side))
        if not self._hicon:
            self._hicon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPCWSTR))
        return self._hicon

    def _nid(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = TRAY_MSG
        if flags & NIF_ICON:
            nid.hIcon = self._load_icon()
        nid.szTip = self._tip[:127]
        return nid

    def _add_icon(self):
        if not self._hwnd:
            return
        shell32.Shell_NotifyIconW(NIM_ADD, byref(self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)))

    def _delete_icon(self):
        if self._hwnd:
            shell32.Shell_NotifyIconW(NIM_DELETE, byref(self._nid(0)))

    def balloon(self, title, message):
        if not self._hwnd:
            return
        nid = self._nid(NIF_INFO)
        nid.szInfoTitle = title[:63]
        nid.szInfo = message[:255]
        nid.dwInfoFlags = NIIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, byref(nid))

    # -------------------------------------------------------------- 菜单 ----
    def _show_menu(self):
        try:
            st = self._get_state() or {}
        except Exception:
            st = {}
        hmenu = user32.CreatePopupMenu()
        sub = user32.CreatePopupMenu()

        def item(menu, cmd, text, checked=False):
            user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if checked else MF_UNCHECKED),
                               cmd, text)

        def sep(menu):
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

        mode, key = st.get("trigger_mode"), st.get("hold_key")

        def hk(hk_id):
            if not getattr(self, "hotkeys_enabled", True):
                return ""
            label = self.hotkey_labels.get(hk_id, "")
            return "（%s）" % label if label else "（快捷键未生效）"

        item(hmenu, CMD_TOGGLE, ("恢复翻译" if st.get("paused") else "暂停翻译") + hk(1))
        item(hmenu, CMD_FLOAT, "显示桌面悬浮开关", st.get("show_float", True))
        item(hmenu, CMD_TRANSLATE_CLIP, "翻译剪贴板/选中文字" + hk(3))
        item(hmenu, CMD_CAPTURE_REGION, "框选截图翻译" + hk(4))
        item(hmenu, CMD_HISTORY, "翻译历史与生词本…")
        sep(hmenu)
        user32.AppendMenuW(hmenu, MF_POPUP, sub, "触发方式")
        item(sub, CMD_MODE_HOVER, "悬停即译", mode == "hover")
        item(sub, CMD_MODE_HOLD_LSHIFT, "按住左 Shift", mode == "hold" and key == "lshift")
        item(sub, CMD_MODE_HOLD_CTRL, "按住 Ctrl", mode == "hold" and key == "ctrl")
        item(sub, CMD_MODE_HOLD_ALT, "按住 Alt", mode == "hold" and key == "alt")
        item(hmenu, CMD_SHOW_ORIGINAL, "显示原文", st.get("show_original"))
        item(hmenu, CMD_DOT, "随行小圆点（单词解释）", st.get("show_dot"))
        item(hmenu, CMD_OCR, "截图识别兜底", st.get("ocr_fallback"))
        item(hmenu, CMD_CACHE, "译文存到硬盘", st.get("cache_to_disk"))
        item(hmenu, CMD_LANG, "识别语言库…")
        sep(hmenu)
        item(hmenu, CMD_HOME, "主页（翻译语言）…")
        item(hmenu, CMD_SETTINGS, "设置…" + hk(2))
        item(hmenu, CMD_AUTOSTART, "开机自启", st.get("autostart"))
        sep(hmenu)
        item(hmenu, CMD_QUIT, "退出")
        user32.SetMenuDefaultItem(hmenu, CMD_TOGGLE, 0)

        pt = wt.POINT()
        user32.GetCursorPos(byref(pt))
        user32.SetForegroundWindow(self._hwnd)       # 这样点别处时菜单会自动收起
        cmd = user32.TrackPopupMenu(
            hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self._hwnd, None)
        user32.DestroyMenu(hmenu)
        user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        if cmd:
            self._on_event(cmd)
