"""Alt+Tab without Windhawk: a simple window switcher with live previews.

Alt+Tab opens a dark panel on the screen under the mouse with a live preview
of each open window (Windows' own DWM thumbnails) and its title. The panel stays
open when Alt is released: Tab, Shift+Tab, the arrows, the mouse wheel or the
mouse over a preview choose; Enter, Space or a click switch to that window; Esc
or a click outside the panel closes it without switching.
Stays idle while Windhawk runs (its Alt+Tab mod would fight with this one).
"""
import ctypes
import ctypes.wintypes as wt
import math
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from commun import DEFAULT_PALETTE, KEY, alpha, LABEL, S, VALUE, hexc, rounded  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

MAX_WINDOWS = 20
MAX_COLS = 6
TITLE_H, PAD, GAP = 38, 28, 18
PANEL_SIDE = (1 / 3) ** 0.5  # the panel is this share of the screen width and height: 1/3 of its surface
RATIO = 16 / 10  # width / height of a preview

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
VK_TAB, VK_SHIFT, VK_ESCAPE, VK_RETURN, VK_SPACE = 0x09, 0x10, 0x1B, 0x0D, 0x20
VK_LBUTTON, VK_RBUTTON = 0x01, 0x02
VK_LEFT, VK_RIGHT, VK_UP, VK_DOWN = 0x25, 0x27, 0x26, 0x28
VK_MENU, VK_LMENU, VK_RMENU = 0x12, 0xA4, 0xA5
VK_DUMMY = 0xE8  # unassigned key: stops apps from opening their menu bar on Alt release
LLKHF_INJECTED, LLKHF_ALTDOWN = 0x10, 0x20
KEYEVENTF_KEYUP = 2
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
GW_OWNER, GA_ROOT, SW_RESTORE = 4, 2, 9
DWMWA_CLOAKED = 14
DWM_TNP_RECTDESTINATION, DWM_TNP_OPACITY, DWM_TNP_VISIBLE = 0x1, 0x4, 0x8
DWM_TNP_SOURCECLIENTAREAONLY = 0x10
MONITOR_DEFAULTTONEAREST = 2
IGNORED_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW",
                   "Windows.UI.Core.CoreWindow"}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [("dwFlags", wt.DWORD), ("rcDestination", wt.RECT), ("rcSource", wt.RECT),
                ("opacity", ctypes.c_ubyte), ("fVisible", wt.BOOL),
                ("fSourceClientAreaOnly", wt.BOOL)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetWindow.restype = wt.HWND
user32.GetAncestor.restype = wt.HWND
user32.GetForegroundWindow.restype = wt.HWND
user32.MonitorFromPoint.restype = wt.HANDLE
dwmapi.DwmRegisterThumbnail.argtypes = [wt.HWND, wt.HWND, ctypes.POINTER(ctypes.c_void_p)]
dwmapi.DwmUnregisterThumbnail.argtypes = [ctypes.c_void_p]
dwmapi.DwmUpdateThumbnailProperties.argtypes = [ctypes.c_void_p,
                                                ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES)]
dwmapi.DwmQueryThumbnailSourceSize.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.SIZE)]

windhawk = {"running": False}


def watch_windhawk():
    while True:
        windhawk["running"] = any((p.info["name"] or "").lower() == "windhawk.exe"
                                  for p in psutil.process_iter(["name"]))
        time.sleep(5)


def text_of(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def class_of(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def switchable_windows():
    """Windows the system Alt+Tab would list, most recently used first."""
    me = psutil.Process().pid
    found = []

    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or not text_of(hwnd):
            return True
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        owned = bool(user32.GetWindow(hwnd, GW_OWNER))
        if (ex & WS_EX_TOOLWINDOW or owned) and not ex & WS_EX_APPWINDOW:
            return True
        if class_of(hwnd) in IGNORED_CLASSES:
            return True
        cloaked = wt.DWORD()
        dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != me:
            found.append(hwnd)
        return len(found) < MAX_WINDOWS
    user32.EnumWindows(WNDENUMPROC(each), 0)
    return found


def activate(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # A process may only take the foreground right after sending input.
    user32.keybd_event(VK_DUMMY, 0, 0, 0)
    user32.keybd_event(VK_DUMMY, 0, KEYEVENTF_KEYUP, 0)
    if not user32.SetForegroundWindow(hwnd):
        fg = user32.GetForegroundWindow()
        a = user32.GetWindowThreadProcessId(fg, None)
        b = user32.GetWindowThreadProcessId(hwnd, None)
        user32.AttachThreadInput(a, b, True)
        user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(a, b, False)


def monitor_under_mouse():
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    mon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    return info.rcWork


class Switcher:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", alpha(1.0, 0.85))  # previews stay readable
        self.root.attributes("-topmost", True)
        self.root.withdraw()
        self.cv = tk.Canvas(self.root, bg=KEY, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_hover)
        self.cv.bind("<MouseWheel>", lambda e: self.move(-1 if e.delta > 0 else 1))
        self.f_title = tkfont.Font(family="Segoe UI", size=12)
        self.f_hint = tkfont.Font(family="Segoe UI Semibold", size=14)
        self.pal = {k: hexc(v) for k, v in DEFAULT_PALETTE.items()}

        self.active = False
        self.windows, self.thumbs, self.tiles = [], [], []
        self.sel = 0
        self.root.update_idletasks()
        self.hwnd = user32.GetAncestor(self.root.winfo_id(), GA_ROOT)
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)

        # The keyboard hook lives in its own thread with its own message loop. Run from
        # Tk's thread, the hook was called inside Tk's event wait and calling Tk from
        # there killed Python ("PyEval_RestoreThread ... GIL is released"). From this
        # thread, root.after() is handed over to the Tk thread safely.
        self.hook_proc = HOOKPROC(self.on_key)
        threading.Thread(target=self.hook_loop, daemon=True).start()

    # -------------------------------------------------------- keys

    def hook_loop(self):
        self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.hook_proc, None, 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def on_key(self, code, wparam, lparam):
        try:
            if code == 0 and not windhawk["running"]:
                k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not k.flags & LLKHF_INJECTED and self.handle_key(k.vkCode, wparam, k.flags):
                    return 1  # swallowed
        except Exception:
            pass  # never break the keyboard: let the key through
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def handle_key(self, vk, wparam, flags):
        down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
        shift = user32.GetAsyncKeyState(VK_SHIFT) & 0x8000
        if vk == VK_TAB and flags & LLKHF_ALTDOWN:
            if down:
                step = -1 if shift else 1
                self.root.after(0, self.move if self.active else self.open, step)
            return True
        if not self.active:
            return False
        if vk in (VK_MENU, VK_LMENU, VK_RMENU) and not down:
            # Swallow the real Alt release and replay it after a dummy key, so the
            # window behind does not open its menu bar. The panel stays open.
            user32.keybd_event(VK_DUMMY, 0, 0, 0)
            user32.keybd_event(VK_DUMMY, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            return True
        if down and vk == VK_TAB:  # Tab without Alt, once Alt is released
            self.root.after(0, self.move, -1 if shift else 1)
        elif down and vk == VK_ESCAPE:
            self.root.after(0, self.close)
        elif down and vk in (VK_RIGHT, VK_DOWN):
            self.root.after(0, self.move, 1)
        elif down and vk in (VK_LEFT, VK_UP):
            self.root.after(0, self.move, -1)
        elif down and vk in (VK_RETURN, VK_SPACE):
            self.root.after(0, self.commit)
        return vk in (VK_ESCAPE, VK_RIGHT, VK_DOWN, VK_LEFT, VK_UP, VK_RETURN, VK_SPACE, VK_TAB)

    # -------------------------------------------------------- switcher

    def open(self, step=1):
        self.windows = switchable_windows()
        if not self.windows:
            return
        self.active = True
        self.sel = step % len(self.windows) if len(self.windows) > 1 else 0
        n = len(self.windows)
        title_h, pad, gap = (round(v * S) for v in (TITLE_H, PAD, GAP))
        area = monitor_under_mouse()
        # The panel always covers 1/3 of the screen, in the middle; the previews take
        # the biggest size that fits, with the number of columns that allows it.
        w = int((area.right - area.left) * PANEL_SIDE)
        h = int((area.bottom - area.top) * PANEL_SIDE)
        best = None
        for c in range(1, min(n, MAX_COLS) + 1):
            r = math.ceil(n / c)
            tw_c = (w - 2 * pad - (c - 1) * gap) / c
            th_c = (h - 2 * pad - (r - 1) * gap - r * title_h) / r
            tw_c = min(tw_c, th_c * RATIO)
            if best is None or tw_c > best[0]:
                best = (tw_c, c, r)
        tw, cols, rows = int(best[0]), best[1], best[2]
        th = int(tw / RATIO)
        grid_w = cols * tw + (cols - 1) * gap
        grid_h = rows * (th + title_h) + (rows - 1) * gap
        left, top = (w - grid_w) // 2, (h - grid_h) // 2  # the grid sits in the middle of the panel
        x = area.left + (area.right - area.left - w) // 2
        y = area.top + (area.bottom - area.top - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.cv.config(width=w, height=h)
        self.tiles = []
        for i in range(n):
            r, c = divmod(i, cols)
            last_row_cols = n - r * cols if r == rows - 1 else cols
            offset = (cols - last_row_cols) * (tw + gap) // 2  # centre a short last row
            tx = left + offset + c * (tw + gap)
            ty = top + r * (th + title_h + gap)
            self.tiles.append((tx, ty, tw, th + title_h))
        self.draw()
        self.root.deiconify()
        self.root.update_idletasks()
        self.show_thumbs()
        self.root.after(150, self.watch_outside)

    def watch_outside(self):
        """While open: a click outside the panel closes it (the panel never takes the focus,
        so there is no focus-out event to rely on). Only runs while the panel is shown."""
        if not self.active:
            return
        if user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000 or user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000:
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            if not (x <= pt.x < x + self.root.winfo_width() and y <= pt.y < y + self.root.winfo_height()):
                self.close()
                return
        self.root.after(100, self.watch_outside)

    def show_thumbs(self):
        self.clear_thumbs()
        inset = round(8 * S)
        for hwnd, (tx, ty, tw, th) in zip(self.windows, self.tiles):
            thumb = ctypes.c_void_p()
            if dwmapi.DwmRegisterThumbnail(self.hwnd, hwnd, ctypes.byref(thumb)):
                continue
            self.thumbs.append(thumb)
            if user32.IsIconic(hwnd):
                continue  # minimised windows have no live picture: the title stays
            size = wt.SIZE()
            dwmapi.DwmQueryThumbnailSourceSize(thumb, ctypes.byref(size))
            box_w, box_h = tw - 2 * inset, th - round(TITLE_H * S) - inset
            if size.cx <= 0 or size.cy <= 0:
                continue
            scale = min(box_w / size.cx, box_h / size.cy)
            dw, dh = int(size.cx * scale), int(size.cy * scale)
            dx = tx + inset + (box_w - dw) // 2
            dy = ty + inset + (box_h - dh) // 2
            props = DWM_THUMBNAIL_PROPERTIES(
                dwFlags=DWM_TNP_RECTDESTINATION | DWM_TNP_VISIBLE | DWM_TNP_OPACITY
                | DWM_TNP_SOURCECLIENTAREAONLY,
                rcDestination=wt.RECT(dx, dy, dx + dw, dy + dh), opacity=255, fVisible=True,
                fSourceClientAreaOnly=False)
            dwmapi.DwmUpdateThumbnailProperties(thumb, ctypes.byref(props))

    def clear_thumbs(self):
        for thumb in self.thumbs:
            dwmapi.DwmUnregisterThumbnail(thumb)
        self.thumbs = []

    def draw(self):
        cv, p = self.cv, self.pal
        cv.delete("all")
        w, h = int(self.cv["width"]), int(self.cv["height"])
        rounded(cv, 0, 0, w, h, 28 * S, fill=p["card"], outline=p["card"])
        for i, (hwnd, (tx, ty, tw, th)) in enumerate(zip(self.windows, self.tiles)):
            chosen = i == self.sel
            rounded(cv, tx, ty, tx + tw, ty + th, 14 * S, fill=p["tile"],
                    outline=p["accent"] if chosen else p["tile"], width=3 * S if chosen else 1)
            title = text_of(hwnd)
            if user32.IsIconic(hwnd):
                cv.create_text(tx + tw / 2, ty + (th - TITLE_H * S) / 2, text="Réduite",
                               font=self.f_hint, fill=LABEL)
            max_w = tw - 20 * S
            while title and self.f_title.measure(title) > max_w:
                title = title[:-2] + "…" if len(title) > 2 else ""
            cv.create_text(tx + tw / 2, ty + th - TITLE_H * S / 2, text=title,
                           font=self.f_title, fill=VALUE if chosen else LABEL)

    def move(self, step):
        if self.active and self.windows:
            self.sel = (self.sel + step) % len(self.windows)
            self.draw()

    def on_hover(self, e):
        for i, (tx, ty, tw, th) in enumerate(self.tiles):
            if tx <= e.x < tx + tw and ty <= e.y < ty + th and i != self.sel:
                self.sel = i
                self.draw()
                return

    def on_click(self, e):
        for i, (tx, ty, tw, th) in enumerate(self.tiles):
            if tx <= e.x < tx + tw and ty <= e.y < ty + th:
                self.sel = i
                self.commit()
                return

    def commit(self):
        if not self.active:
            return
        target = self.windows[self.sel] if self.windows else None
        self.close()
        if target and user32.IsWindow(target):
            activate(target)

    def close(self):
        self.active = False
        self.clear_thumbs()
        self.root.withdraw()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    threading.Thread(target=watch_windhawk, daemon=True).start()
    Switcher().run()
