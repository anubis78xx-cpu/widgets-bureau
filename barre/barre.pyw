"""Taskbar tweaks without Windhawk, modelled on the user's Windhawk mods and settings:

- Auto-hide when maximized: the taskbar auto-hides while a window is maximized
  or touches it, and comes back otherwise (Windhawk mode "intersected").
- Volume control: scroll over the taskbar to change the volume by 2 %, with the
  Windows 11 volume indicator; middle-click the tray icons to mute.
- Remove suffixes: File Explorer windows lose " - Explorateur de fichiers".

Runs without a window. While Windhawk itself is running, every tweak stays idle
so the two never fight. Run with --stop to end it and restore the taskbar.

Each tweak can be switched off on its own (Widgets Bureau > Réglages, barre.json
read by commun.get_barre_options); a change applies within a second.
"""
import ctypes
import ctypes.wintypes as wt
import queue
import sys
import threading
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from commun import data_dir, flottante_running, get_barre_options, taskbar_guard  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
dwmapi = ctypes.WinDLL("dwmapi")
ctypes.windll.shcore.SetProcessDpiAwareness(2)

PID_FILE = data_dir(__file__) / "barre.pid"

CHECK_EVERY = 0.25  # seconds, auto-hide
HIDE_AFTER = 0.5  # a window must cover the taskbar this long before it hides (no flicker
SHOW_AFTER = 0.8  # while a window is dragged or a popup flashes), and be gone this long to show it
TOUCH = 3  # pixels: a window ending right above the taskbar counts as touching it
SUFFIXES = (" - Explorateur de fichiers", " - File Explorer")
IGNORED_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW",
                   "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow",
                   "TopLevelWindowForOverflowXamlIsland"}

WH_MOUSE_LL, WM_MOUSEWHEEL, WM_MBUTTONDOWN, WM_MBUTTONUP = 14, 0x020A, 0x0207, 0x0208
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
KEYEVENTF_KEYUP = 2
EVENT_OBJECT_NAMECHANGE, WINEVENT_OUTOFCONTEXT = 0x800C, 0
ABM_GETSTATE, ABM_SETSTATE, ABS_AUTOHIDE = 4, 10, 1
GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x80
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
MONITOR_DEFAULTTOPRIMARY = 1
WM_SETREDRAW, SMTO_ABORTIFHUNG = 0x000B, 0x0002
RDW_REPAINT = 0x0001 | 0x0004 | 0x0080 | 0x0100  # INVALIDATE | ERASE | ALLCHILDREN | UPDATENOW
ICONS_SETTLE = 1.0  # seconds the desktop icons stay frozen after a switch


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uCallbackMessage", wt.UINT),
                ("uEdge", wt.UINT), ("rc", wt.RECT), ("lParam", wt.LPARAM)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD)]


class LVITEMW(ctypes.Structure):
    _fields_ = [("mask", wt.UINT), ("iItem", ctypes.c_int), ("iSubItem", ctypes.c_int),
                ("state", wt.UINT), ("stateMask", wt.UINT), ("pszText", ctypes.c_void_p),
                ("cchTextMax", ctypes.c_int), ("iImage", ctypes.c_int), ("lParam", wt.LPARAM),
                ("iIndent", ctypes.c_int), ("iGroupId", ctypes.c_int), ("cColumns", wt.UINT),
                ("puColumns", ctypes.c_void_p), ("piColFmt", ctypes.c_void_p), ("iGroup", ctypes.c_int)]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
kernel32.VirtualAllocEx.restype = ctypes.c_size_t
kernel32.VirtualFreeEx.argtypes = [wt.HANDLE, ctypes.c_size_t, ctypes.c_size_t, wt.DWORD]
kernel32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
kernel32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
PROCESS_LV = 0x0008 | 0x0010 | 0x0020 | 0x0400  # VM_OPERATION | VM_READ | VM_WRITE | QUERY_INFORMATION
MEM_COMMIT, MEM_RELEASE, PAGE_READWRITE = 0x1000, 0x8000, 0x04
LVM_GETITEMCOUNT, LVM_SETITEMPOSITION, LVM_GETITEMPOSITION, LVM_GETITEMTEXTW = 0x1004, 0x100F, 0x1010, 0x1073

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG,
                                  wt.DWORD, wt.DWORD)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.WindowFromPoint.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.MonitorFromWindow.restype = wt.HANDLE
user32.MonitorFromPoint.restype = wt.HANDLE
user32.SetWinEventHook.restype = wt.HANDLE
shell32.SHAppBarMessage.argtypes = [wt.DWORD, ctypes.POINTER(APPBARDATA)]
shell32.SHAppBarMessage.restype = ctypes.c_size_t
user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowExW.restype = wt.HWND
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                       ctypes.c_void_p]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user32.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.HANDLE, wt.UINT]

state = {"windhawk": False, "opts": get_barre_options()}
jobs = queue.Queue()  # work done outside the hooks so they always return fast


def class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_text(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def window_rect(hwnd):
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r


def tray():
    return user32.FindWindowW("Shell_TrayWnd", None)


def unhide_tray():
    """Shows the taskbar again when another program hid the window itself (the Bloom app does,
    and leaves it hidden when it is closed by force). Skipped while Bloom runs."""
    if flottante_running() or any((p.info["name"] or "").lower() == "bloom.exe"
                                  for p in psutil.process_iter(["name"])):
        return

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        if class_name(hwnd) in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd") and not user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, 8)  # SW_SHOWNA
        return True
    user32.EnumWindows(each, 0)


def windhawk_running():
    return any(p.info["name"] and p.info["name"].lower() == "windhawk.exe"
               for p in psutil.process_iter(["name"]))


def watch_windhawk():
    n = 0
    while True:
        if n % 3 == 0:
            state["windhawk"] = windhawk_running()
        try:
            taskbar_guard()  # never leave the screen without a taskbar
        except Exception:
            pass
        n += 1
        time.sleep(2)


def watch_options():
    """Picks up the switches of the centre while running."""
    while True:
        time.sleep(1)
        before, state["opts"] = state["opts"], get_barre_options()
        if state["opts"]["titres"] and not before["titres"] and not state["windhawk"]:
            jobs.put(("all_titles", None))


# ---------------------------------------------------------------- auto-hide

def appbar(msg, lparam=0):
    abd = APPBARDATA(cbSize=ctypes.sizeof(APPBARDATA), hWnd=tray(), lParam=lparam)
    return shell32.SHAppBarMessage(msg, ctypes.byref(abd))


def autohide_on():
    return bool(appbar(ABM_GETSTATE) & ABS_AUTOHIDE)


def desktop_icons():
    """The list view that holds the desktop icons (under Progman, or a WorkerW on older builds)."""
    found = []

    def each(hwnd, _):
        view = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
        if view:
            found.append(user32.FindWindowExW(view, None, "SysListView32", None))
            return False
        return True
    user32.EnumWindows(WNDENUMPROC(each), 0)
    return found[0] if found and found[0] else None


class IconPositions:
    """Reads and sets the desktop icons' places. The icon list view lives in Explorer, so its
    item texts and positions go through a buffer allocated inside Explorer's memory."""

    def __init__(self, view):
        self.view, self.proc, self.buf = view, None, None
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(view, ctypes.byref(pid))
        self.proc = kernel32.OpenProcess(PROCESS_LV, False, pid.value)
        if self.proc:
            self.buf = kernel32.VirtualAllocEx(self.proc, None, 4096, MEM_COMMIT, PAGE_READWRITE)

    def close(self):
        if self.proc:
            if self.buf:
                kernel32.VirtualFreeEx(self.proc, self.buf, 0, MEM_RELEASE)
            kernel32.CloseHandle(self.proc)
        self.proc = self.buf = None

    def _send(self, msg, wparam=0, lparam=0):
        res = ctypes.c_size_t()
        if not user32.SendMessageTimeoutW(self.view, msg, wparam, lparam, SMTO_ABORTIFHUNG, 1000,
                                          ctypes.byref(res)):
            raise OSError("desktop icons do not answer")
        return res.value

    def _read(self, offset, size):
        out = ctypes.create_string_buffer(size)
        if not kernel32.ReadProcessMemory(self.proc, self.buf + offset, out, size, None):
            raise OSError("ReadProcessMemory")
        return out.raw

    def read(self):
        """[(key, index, x, y)], key = icon name plus its rank among icons of the same name."""
        if not self.buf:
            return []
        items, seen = [], {}
        for i in range(self._send(LVM_GETITEMCOUNT)):
            item = LVITEMW(iSubItem=0, pszText=self.buf + 512, cchTextMax=1700)
            if not kernel32.WriteProcessMemory(self.proc, self.buf + 64, ctypes.byref(item),
                                               ctypes.sizeof(item), None):
                raise OSError("WriteProcessMemory")
            n = self._send(LVM_GETITEMTEXTW, i, self.buf + 64)
            name = self._read(512, n * 2).decode("utf-16-le", "replace")
            self._send(LVM_GETITEMPOSITION, i, self.buf)
            pt = wt.POINT.from_buffer_copy(self._read(0, ctypes.sizeof(wt.POINT)))
            seen[name] = seen.get(name, 0) + 1
            items.append((f"{name}\0{seen[name]}", i, pt.x, pt.y))
        return items

    def snapshot(self):
        return {key: (x, y) for key, _, x, y in self.read()}

    def restore(self, saved):
        """Puts back every icon that Explorer moved. Returns how many moved back."""
        moved = 0
        for key, i, x, y in self.read():
            if key in saved and saved[key] != (x, y):
                sx, sy = saved[key]
                self._send(LVM_SETITEMPOSITION, i, (sy & 0xFFFF) << 16 | (sx & 0xFFFF))
                moved += 1
        return moved


def set_autohide(on):
    """Each switch changes the work area, so Explorer lays the desktop icons out again: when the
    taskbar comes back, the icons of the bottom row are pushed up and never return. Their places
    are noted before the switch and put back after it, with the icon view frozen meanwhile."""
    if autohide_on() == on:
        return
    view = desktop_icons()
    icons = IconPositions(view) if view else None
    try:
        saved = icons.snapshot() if icons else {}
    except OSError:
        saved = {}
    if view:
        user32.SendMessageTimeoutW(view, WM_SETREDRAW, 0, 0, SMTO_ABORTIFHUNG, 500, None)
    try:
        appbar(ABM_SETSTATE, ABS_AUTOHIDE if on else 0)
        if view:
            time.sleep(ICONS_SETTLE)
            if saved:
                try:
                    icons.restore(saved)
                except OSError:
                    pass
    finally:
        if view:
            user32.SendMessageTimeoutW(view, WM_SETREDRAW, 1, 0, SMTO_ABORTIFHUNG, 500, None)
            user32.RedrawWindow(view, None, None, RDW_REPAINT)
        if icons:
            if saved:  # Explorer sometimes lays the icons out a second time, a moment later
                threading.Timer(ICONS_SETTLE, _restore_late, (icons, saved)).start()
            else:
                icons.close()


def _restore_late(icons, saved):
    try:
        icons.restore(saved)
    except OSError:
        pass
    finally:
        icons.close()


def primary_monitor():
    mon = user32.MonitorFromPoint(wt.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    return mon, info


def taskbar_band(height):
    """Where the taskbar sits when shown (bottom of the primary screen)."""
    _, info = primary_monitor()
    m = info.rcMonitor
    return m.left, m.bottom - height, m.right, m.bottom


def covers_taskbar(hwnd, band, primary):
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return False
    if user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
        return False  # widgets, menus, floating palettes
    if class_name(hwnd) in IGNORED_CLASSES:
        return False
    cloaked = wt.DWORD()
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
    if cloaked.value:
        return False  # hidden UWP shells, windows on other virtual desktops
    if user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTOPRIMARY) != primary:
        return False
    if user32.IsZoomed(hwnd):
        return True
    r = wt.RECT()  # visible frame, without the invisible resize border
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r),
                                    ctypes.sizeof(r)):
        r = window_rect(hwnd)
    if r.right - r.left < 2 or r.bottom - r.top < 2:
        return False
    x0, y0, x1, y1 = band
    return r.left < x1 and r.right > x0 and r.top < y1 and r.bottom > y0 - TOUCH


def should_hide(band):
    primary, _ = primary_monitor()
    found = []

    def check(hwnd, _):
        if covers_taskbar(hwnd, band, primary):
            found.append(hwnd)
            return False
        return True
    user32.EnumWindows(WNDENUMPROC(check), 0)
    return bool(found)


def buttons_down():
    """A mouse button held: a window is being moved or resized, wait for the drop."""
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (1, 2, 4))


def auto_hide_loop(height):
    """Hides the taskbar while a window covers or touches it. A change is applied only once
    the situation has stayed the same for a moment, and each order is sent once: every
    switch makes Windows resize the maximized windows, so switching often looks like flicker."""
    band = taskbar_band(height)
    managed = False
    applied = autohide_on()
    wanted, since = applied, time.monotonic()
    while True:
        time.sleep(CHECK_EVERY)
        if state["windhawk"] or flottante_running():  # the floating bar handles the taskbar
            continue
        try:
            if not state["opts"]["masquer"]:
                if managed:  # switched off: give the taskbar back once
                    set_autohide(False)
                    managed, applied = False, False
                continue
            managed = True
            if buttons_down():
                since = time.monotonic()
                continue
            want = should_hide(band)
            now = time.monotonic()
            if want != wanted:
                wanted, since = want, now
            if wanted == applied or now - since < (HIDE_AFTER if wanted else SHOW_AFTER):
                continue
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            if wanted and over_taskbar(pt):
                continue  # never pull the taskbar away from under the mouse
            set_autohide(wanted)
            applied = wanted
        except OSError:
            pass


# ---------------------------------------------------------------- volume

def over_taskbar(pt):
    root = user32.GetAncestor(user32.WindowFromPoint(pt), 2)
    return class_name(root) in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")


def over_tray_icons(pt):
    notify = user32.FindWindowExW(tray(), None, "TrayNotifyWnd", None)
    if not notify:
        return False
    r = window_rect(notify)
    return r.left <= pt.x < r.right and r.top <= pt.y < r.bottom


def press(vk):
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


@HOOKPROC
def mouse_hook(code, wparam, lparam):
    if code == 0 and not state["windhawk"] and state["opts"]["volume"]:
        info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
        if wparam == WM_MOUSEWHEEL and over_taskbar(info.pt):
            delta = ctypes.c_short(info.mouseData >> 16).value
            jobs.put(("key", VK_VOLUME_UP if delta > 0 else VK_VOLUME_DOWN))
            return 1  # swallow: the taskbar itself does nothing with the wheel
        if wparam in (WM_MBUTTONDOWN, WM_MBUTTONUP) and over_tray_icons(info.pt):
            if wparam == WM_MBUTTONDOWN:
                jobs.put(("key", VK_VOLUME_MUTE))
            return 1
    return user32.CallNextHookEx(None, code, wparam, lparam)


# ---------------------------------------------------------------- suffixes

def clean_title(hwnd):
    if class_name(hwnd) != "CabinetWClass":
        return
    title = window_text(hwnd)
    for suffix in SUFFIXES:
        if title.endswith(suffix):
            user32.SetWindowTextW(hwnd, title[: -len(suffix)])
            return


@WINEVENTPROC
def name_changed(_hook, _event, hwnd, id_object, _id_child, _thread, _time):
    if id_object == 0 and hwnd and not state["windhawk"] and state["opts"]["titres"]:  # OBJID_WINDOW
        jobs.put(("title", hwnd))


def clean_all_titles():
    def each(hwnd, _):
        clean_title(hwnd)
        return True
    user32.EnumWindows(WNDENUMPROC(each), 0)


# ---------------------------------------------------------------- main

def worker():
    while True:
        kind, arg = jobs.get()
        try:
            if kind == "key":
                press(arg)
            elif kind == "title":
                clean_title(arg)
            elif kind == "all_titles":
                clean_all_titles()
        except OSError:
            pass


def stop_running():
    """--stop: end the running copy and give the taskbar back."""
    try:
        proc = psutil.Process(int(PID_FILE.read_text()))
        cmd = " ".join(proc.cmdline()).lower()
        # the pid may have been reused since, even by another widget of the same .exe
        if proc.name() == psutil.Process().name() and ("--barre" in cmd or "barre.pyw" in cmd):
            proc.terminate()
    except (OSError, ValueError, psutil.Error):
        pass
    PID_FILE.unlink(missing_ok=True)
    set_autohide(False)


def main():
    if "--stop" in sys.argv:
        stop_running()
        return
    stop_running()  # only one copy at a time
    PID_FILE.write_text(str(psutil.Process().pid))
    unhide_tray()
    _, info = primary_monitor()
    height = info.rcMonitor.bottom - info.rcWork.bottom
    if autohide_on() or height <= 0:
        height = round(48 * ctypes.windll.user32.GetDpiForSystem() / 96)

    state["windhawk"] = windhawk_running()
    for target, args in ((watch_windhawk, ()), (watch_options, ()), (worker, ()), (auto_hide_loop, (height,))):
        threading.Thread(target=target, args=args, daemon=True).start()
    if not state["windhawk"] and state["opts"]["titres"]:
        clean_all_titles()

    hooks = [user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_hook, None, 0),
             user32.SetWinEventHook(EVENT_OBJECT_NAMECHANGE, EVENT_OBJECT_NAMECHANGE, None,
                                    name_changed, 0, 0, WINEVENT_OUTOFCONTEXT)]
    msg = wt.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        del hooks
        set_autohide(False)


if __name__ == "__main__":
    main()
