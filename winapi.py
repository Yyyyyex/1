# -*- coding: utf-8 -*-
"""Win32 封装：DPI、鼠标、显示器、鼠标穿透的分层窗口、开机自启、单实例。"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import sys
import time
import tkinter as tk
from ctypes import POINTER, byref, c_int, c_long, c_short, c_uint, c_void_p

from PIL import Image, ImageChops, ImageGrab

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ------------------------------------------------------------------ 常量 ----
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
GA_ROOT = 2
HWND_TOPMOST = c_void_p(-1)
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 0x00000002
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = c_void_p(-4)
MDT_EFFECTIVE_DPI = 0

VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_C = 0x43
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
HOLD_KEYS = {"lshift": VK_LSHIFT, "ctrl": VK_CONTROL, "alt": VK_MENU}

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

ERROR_ALREADY_EXISTS = 183


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", c_void_p)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", c_void_p)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUT_UNION)]


# ------------------------------------------------------------ 函数签名 ------
user32.GetCursorPos.argtypes = [POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.GetAsyncKeyState.argtypes = [c_int]
user32.GetAsyncKeyState.restype = c_short
user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
user32.MonitorFromPoint.restype = c_void_p
user32.GetMonitorInfoW.argtypes = [c_void_p, POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
shcore.GetDpiForMonitor.argtypes = [c_void_p, c_int, POINTER(c_uint), POINTER(c_uint)]
shcore.GetDpiForMonitor.restype = c_long
user32.GetAncestor.argtypes = [c_void_p, wt.UINT]
user32.GetAncestor.restype = c_void_p
user32.GetWindowLongW.argtypes = [c_void_p, c_int]
user32.GetWindowLongW.restype = c_long
user32.SetWindowLongW.argtypes = [c_void_p, c_int, c_long]
user32.SetWindowLongW.restype = c_long
user32.SetWindowPos.argtypes = [c_void_p, c_void_p, c_int, c_int, c_int, c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.ShowWindow.argtypes = [c_void_p, c_int]
user32.ShowWindow.restype = wt.BOOL
user32.IsWindow.argtypes = [c_void_p]
user32.IsWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [c_void_p]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetDC.argtypes = [c_void_p]
user32.GetDC.restype = c_void_p
user32.ReleaseDC.argtypes = [c_void_p, c_void_p]
user32.UpdateLayeredWindow.argtypes = [
    c_void_p, c_void_p, POINTER(wt.POINT), POINTER(wt.SIZE), c_void_p, POINTER(wt.POINT),
    wt.DWORD, POINTER(BLENDFUNCTION), wt.DWORD]
user32.UpdateLayeredWindow.restype = wt.BOOL
gdi32.CreateCompatibleDC.argtypes = [c_void_p]
gdi32.CreateCompatibleDC.restype = c_void_p
gdi32.CreateDIBSection.argtypes = [c_void_p, POINTER(BITMAPINFO), wt.UINT,
                                   POINTER(c_void_p), c_void_p, wt.DWORD]
gdi32.CreateDIBSection.restype = c_void_p
gdi32.SelectObject.argtypes = [c_void_p, c_void_p]
gdi32.SelectObject.restype = c_void_p
gdi32.DeleteObject.argtypes = [c_void_p]
gdi32.DeleteDC.argtypes = [c_void_p]
kernel32.CreateMutexW.argtypes = [c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = c_void_p
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = c_void_p
kernel32.CloseHandle.argtypes = [c_void_p]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [c_void_p, wt.DWORD, wt.LPWSTR,
                                                POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = c_void_p
kernel32.GlobalLock.argtypes = [c_void_p]
kernel32.GlobalLock.restype = c_void_p
kernel32.GlobalUnlock.argtypes = [c_void_p]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalFree.argtypes = [c_void_p]
kernel32.GlobalFree.restype = c_void_p
user32.OpenClipboard.argtypes = [c_void_p]
user32.OpenClipboard.restype = wt.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wt.BOOL
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = c_void_p
user32.SetClipboardData.argtypes = [wt.UINT, c_void_p]
user32.SetClipboardData.restype = c_void_p
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), c_int]
user32.SendInput.restype = wt.UINT
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = c_void_p
user32.GetWindowThreadProcessId.argtypes = [c_void_p, POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetWindowTextLengthW.argtypes = [c_void_p]
user32.GetWindowTextLengthW.restype = c_int
user32.GetWindowTextW.argtypes = [c_void_p, wt.LPWSTR, c_int]
user32.GetWindowTextW.restype = c_int


# ---------------------------------------------------------------- DPI ------
def enable_dpi_awareness():
    """让本进程看到真实像素坐标（否则高分屏上取词会点到错误的窗口）。"""
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wt.BOOL
        if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return
    except AttributeError:
        pass
    try:
        shcore.SetProcessDpiAwareness(2)
    except Exception:
        user32.SetProcessDPIAware()


# -------------------------------------------------------------- 鼠标/键盘 ----
# 仅供自动化测试：把鼠标位置/按键状态换成自定义函数（不碰真实鼠标）。
cursor_hook = None
key_hook = None


def cursor_pos():
    if cursor_hook is not None:
        return cursor_hook()
    pt = wt.POINT()
    user32.GetCursorPos(byref(pt))
    return pt.x, pt.y


def key_down(vk):
    if key_hook is not None:
        return bool(key_hook(vk))
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def hold_key_down(name):
    return key_down(HOLD_KEYS.get(name, VK_LSHIFT))


# ------------------------------------------------------- 剪贴板/前台窗口 -----
# 仅供自动化测试：替换剪贴板、按键注入、前台窗口查询，避免影响真实系统。
clipboard_hook = None      # 可调用对象：mode ("get"/"set")，value
sendinput_hook = None      # 可调用对象：接收输入事件列表
foreground_hook = None     # 可调用对象：返回 (hwnd, exe, title)


def get_clipboard_text():
    """读取剪贴板文本；没有文本或打开失败时返回 ""。"""
    if clipboard_hook is not None:
        return clipboard_hook("get", None) or ""
    for _ in range(5):                       # 剪贴板可能被别的程序短暂占用
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text):
    """把文本放进剪贴板；成功返回 True。"""
    text = "" if text is None else str(text)
    if clipboard_hook is not None:
        clipboard_hook("set", text)
        return True
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def wait_hotkey_released(timeout=0.35, poll=0.01):
    """等用户松开 Ctrl/Alt/Shift 再模拟按键，避免 Ctrl+Alt+T 被前台收成 Ctrl+Alt+C。"""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if not any(key_down(vk) for vk in (VK_CONTROL, VK_MENU, VK_SHIFT)):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(max(0.0, poll))


def send_ctrl_c():
    """向当前前台窗口注入 Ctrl+C，用来复制选中的文字。"""
    events = []
    for vk, flags in ((VK_CONTROL, 0), (VK_C, 0), (VK_C, KEYEVENTF_KEYUP),
                      (VK_CONTROL, KEYEVENTF_KEYUP)):
        ev = INPUT()
        ev.type = INPUT_KEYBOARD
        ev.u.ki = KEYBDINPUT(vk, 0, flags, 0, None)
        events.append(ev)
    if sendinput_hook is not None:
        sendinput_hook(events)
        return True
    arr = (INPUT * len(events))(*events)
    sent = user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))
    return sent == len(events)


def foreground_info():
    """返回当前前台窗口的 (hwnd, 进程名小写, 窗口标题)；拿不到时对应项为空。"""
    if foreground_hook is not None:
        return foreground_hook()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, "", ""
    title = ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length > 0:
        buf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
    exe = ""
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    if pid.value:
        proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if proc:
            try:
                size = wt.DWORD(1024)
                buf = ctypes.create_unicode_buffer(size.value)
                if kernel32.QueryFullProcessImageNameW(proc, 0, buf, byref(size)):
                    exe = os.path.basename(buf.value).lower()
            finally:
                kernel32.CloseHandle(proc)
    return hwnd, exe, title


# ---------------------------------------------------------------- 显示器 ----
def monitor_at(x, y, *, work_area=False):
    """返回 (left, top, right, bottom, dpi)。"""
    hmon = user32.MonitorFromPoint(wt.POINT(x, y), 2 if work_area else 0)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, byref(info)):
        w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        return 0, 0, w, h, 96
    dpi_x, dpi_y = c_uint(96), c_uint(96)
    try:
        shcore.GetDpiForMonitor(hmon, MDT_EFFECTIVE_DPI, byref(dpi_x), byref(dpi_y))
    except Exception:
        pass
    r = info.rcWork if work_area else info.rcMonitor
    return r.left, r.top, r.right, r.bottom, dpi_x.value or 96


def virtual_screen():
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
            user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


# ---------------------------------------------------------------- 截图 ------
def grab_screen(rect):
    """截取屏幕矩形（真实像素坐标，可为负）。不包含分层窗口，所以不会拍到自己的气泡。"""
    return ImageGrab.grab(bbox=tuple(int(v) for v in rect), all_screens=True)


def region_signature(x, y, half=48):
    """鼠标周围一小块画面的指纹：用来判断"鼠标没动，但内容变了"（比如页面滚动）。

    截屏不可用时（锁屏、会话断开等）返回空指纹，不影响主流程。
    """
    left, top, right, bottom, _ = monitor_at(x, y)
    x0, y0 = max(left, x - half), max(top, y - half)
    x1, y1 = min(right, x + half), min(bottom, y + half)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return b""
    try:
        img = grab_screen((x0, y0, x1, y1))
    except OSError:
        return b""
    return hashlib.blake2b(img.tobytes(), digest_size=8).digest()


# ------------------------------------------------------------ 分层窗口 ------
def is_window(hwnd):
    """HWND 是否仍然有效（窗口销毁后为 False）。"""
    return bool(hwnd) and bool(user32.IsWindow(hwnd))


def is_window_visible(hwnd):
    """窗口当前是否真的可见（以 Win32 状态为准，不看 Python 的 visible 标记）。"""
    return bool(hwnd) and bool(user32.IsWindowVisible(hwnd))


def _premultiplied_bgra(image):
    """Pillow RGBA → 预乘 alpha 的 BGRA 字节（UpdateLayeredWindow 要求）。"""
    r, g, b, a = image.split()
    return Image.merge("RGBA", (ImageChops.multiply(b, a), ImageChops.multiply(g, a),
                                ImageChops.multiply(r, a), a)).tobytes()


class LayeredWindow:
    """一个用位图绘制的置顶小窗口。

    click_through=True 时鼠标点击、滚轮都会穿过去（WS_EX_TRANSPARENT），
    UI 自动化取词和截图也不会被它挡住。
    """

    def __init__(self, root, click_through=True):
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.update_idletasks()
        self.hwnd = user32.GetAncestor(self.win.winfo_id(), GA_ROOT)
        user32.ShowWindow(self.hwnd, SW_HIDE)   # 用 Win32 控制显隐（Tk 仍认为窗口已映射，事件才能送达）
        style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        if click_through:
            style |= WS_EX_TRANSPARENT
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        self.click_through = click_through
        self.visible = False
        self.rect = (0, 0, 0, 0)          # 窗口在屏幕上的矩形
        self._hdc_screen = user32.GetDC(None)
        self._hdc_mem = gdi32.CreateCompatibleDC(self._hdc_screen)
        self._dib = None
        self._dib_size = (0, 0)
        self._old = None

    # -- 内部：位图缓冲 --
    def _ensure_dib(self, w, h):
        if (w, h) == self._dib_size and self._dib:
            return
        if self._dib:
            gdi32.SelectObject(self._hdc_mem, self._old)
            gdi32.DeleteObject(self._dib)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h            # 自上而下
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0        # BI_RGB
        bits = c_void_p()
        self._dib = gdi32.CreateDIBSection(self._hdc_mem, byref(bmi), 0, byref(bits), None, 0)
        if not self._dib:
            raise ctypes.WinError(ctypes.get_last_error())
        self._bits = bits
        self._old = gdi32.SelectObject(self._hdc_mem, self._dib)
        self._dib_size = (w, h)

    # -- 显示/更新 --
    def update(self, image, x, y, *, preserve_order=False):
        """把一张 RGBA 图贴到屏幕 (x, y)，并确保窗口可见且位于置顶带最上面。"""
        w, h = image.size
        if w <= 0 or h <= 0:
            return
        self._ensure_dib(w, h)
        data = _premultiplied_bgra(image)
        ctypes.memmove(self._bits, data, len(data))
        # visible 标记可能与 Win32 实际状态不一致（被外部隐藏、hide/show 打乱等），
        # 以 IsWindowVisible 为准，每次更新都保证窗口真的显示出来。
        if not self.visible or not user32.IsWindowVisible(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True
        dst = wt.POINT(int(x), int(y))
        size = wt.SIZE(w, h)
        src = wt.POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, 255, 1)   # AC_SRC_OVER, AC_SRC_ALPHA
        ok = user32.UpdateLayeredWindow(self.hwnd, self._hdc_screen, byref(dst), byref(size),
                                        self._hdc_mem, byref(src), 0, byref(blend), ULW_ALPHA)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        # hide/show、截图高亮恢复或别的置顶窗口都会打乱同一组气泡窗口的层级
        # （卡片被文档窗口盖住但按钮还在、或卡片盖住按钮）。每次更新后重新置顶，
        # 最终的叠放顺序由 update 调用顺序决定：高亮 → 卡片 → 按钮。
        # 动画帧保持已有层级，防止气泡在刷新时短暂遮住独立的工具按钮。
        if not preserve_order:
            self.raise_topmost()
        self.rect = (int(x), int(y), int(x) + w, int(y) + h)

    def raise_topmost(self):
        """把窗口重新放到置顶带最上面；窗口已销毁或调用失败时返回 False。"""
        if not is_window(self.hwnd):
            return False
        return bool(user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE))

    def place_below(self, other_hwnd):
        """把窗口插到另一个置顶窗口正下方（恢复高亮在卡片下面的叠放）。"""
        if not is_window(self.hwnd) or not is_window(other_hwnd):
            return False
        return bool(user32.SetWindowPos(self.hwnd, other_hwnd, 0, 0, 0, 0,
                                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE))

    def hide(self):
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False

    def contains(self, x, y):
        l, t, r, b = self.rect
        return self.visible and l <= x < r and t <= y < b

    def destroy(self):
        try:
            if self._dib:
                gdi32.SelectObject(self._hdc_mem, self._old)
                gdi32.DeleteObject(self._dib)
                self._dib = None
            gdi32.DeleteDC(self._hdc_mem)
            user32.ReleaseDC(None, self._hdc_screen)
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass


# ------------------------------------------------------------ 单实例/自启 ----
def acquire_single_instance(name="Local\\TransBubbleSingleton"):
    """已有实例在运行时返回 False。"""
    kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def startup_command(main_script):
    if getattr(sys, "frozen", False):
        return '"%s"' % sys.executable
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pythonw if os.path.exists(pythonw) else sys.executable
    return '"%s" "%s"' % (exe, os.path.abspath(main_script))


def set_autostart(enable, main_script):
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
        if enable:
            winreg.SetValueEx(k, "TransBubble", 0, winreg.REG_SZ, startup_command(main_script))
        else:
            try:
                winreg.DeleteValue(k, "TransBubble")
            except FileNotFoundError:
                pass


def get_autostart():
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, "TransBubble")
            return True
    except FileNotFoundError:
        return False
