"""Desktop widget: floating taskbar, in place of the Windows taskbar (the Bloom app's style).

Two small see-through rounded panels at the bottom of the main screen:
- in the middle: the Start button, then the pinned apps and the open ones (a dot under an
  open app, a bar under the active one, an orange dot when an app asks for attention).
  Click: open, bring to front, or minimise; click again on an app with several windows to go
  through them; middle-click: a new window; right-click: pin, unpin, close.
- on the right: the apps running in the background (those with an icon by the clock and no
  window open), then Wi-Fi / sound (Windows quick settings) and the notifications bell.

The Windows taskbar is hidden while this widget runs, and shown again when it stops
(commun.show_taskbar, called as well by everything that stops the widgets). Its space is
given to the windows (auto-hide on): maximised windows fill the whole screen and are never
resized. The panels hide while a window covers the bottom of the screen, and come over it
when the mouse touches the bottom edge (Bloom's "smart" mode). Windows+Escape switches to
the Windows taskbar and back.
Pins are saved in flottante.json (first start: the pins of the Bloom app, else the taskbar's).
"""
import atexit
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import winreg
from ctypes import wintypes
from pathlib import Path

import psutil
import win32api
import win32con
import win32gui
import win32process
from PIL import Image, ImageTk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from commun import (DEFAULT_PALETTE, FLOTTANTE_MUTEX, KEY, LABEL, S, SAMPLE_EVERY, VALUE,  # noqa: E402
                    alpha, data_dir, glide, hexc, hide_taskbar, palette_from, rounded,
                    sample_wallpaper, show_taskbar)
import icones  # noqa: E402

CONFIG = data_dir(__file__) / "flottante.json"
BLOOM_PINS = Path(os.environ.get("APPDATA", "")) / "com.sehaz.bloom" / "pinned_apps.json"
TASKBAR_PINS = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Internet Explorer" / "Quick Launch" / \
    "User Pinned" / "TaskBar"

# layout at 96 dpi (scaled by S)
H = 44  # panel height
SLOT, ICON = 42, 28  # app slots of the middle panel
BG_SLOT, BG_ICON = 32, 20  # background apps of the right panel
SEP = 11  # separator width
QS_W, BELL_W, CHEV_W = 54, 38, 34  # quick settings, bell and "hidden icons" arrow
POP_SLOT, POP_ICON, POP_COLS, POP_PAD = 40, 24, 4, 8  # the panel of the background apps
RIGHT_MARGIN = 10
EDGE_MS = 150  # mouse on the bottom edge this long: the panels come up
LEAVE_MS = 700  # mouse away this long: they go down again (when a window covers them)
MAX_BG = 24
RADIUS = 14
POLL_MS = 600
CLAUDE = "#D97757"

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
GW_OWNER, GWL_EXSTYLE = 4, -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
DWMWA_CLOAKED = 14
SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
                "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow"}
# known folders in HKCU\Control Panel\NotifyIconSettings paths
KNOWN = {"{6D809377-6AF0-444B-8957-A3773F02200E}": os.environ.get("ProgramW6432", r"C:\Program Files"),
         "{905E63B6-C1BF-494E-B29C-65B732D3D21A}": os.environ.get("ProgramW6432", r"C:\Program Files"),
         "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}": os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
         "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
         "{D65231B0-B2F1-4857-A4CE-A8E7C6EA7D27}": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "SysWOW64"),
         "{F38BF404-1D43-42F2-9305-67DE0B28FC23}": os.environ.get("SystemRoot", r"C:\Windows")}
NOT_BACKGROUND = {"explorer.exe", "rundll32.exe", "python.exe", "pythonw.exe", "widgetsbureau.exe", "bloom.exe"}

WM_SHELLHOOK = user32.RegisterWindowMessageW("SHELLHOOK")
HSHELL_WINDOWCREATED, HSHELL_WINDOWDESTROYED, HSHELL_WINDOWACTIVATED = 1, 2, 4
HSHELL_RUDEAPPACTIVATED, HSHELL_FLASH = 0x8004, 0x8006
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


LLKBPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_hook_api = ctypes.WinDLL("user32", use_last_error=True)  # own copy: the argtypes stay ours
SetWindowsHookExW = _hook_api.SetWindowsHookExW
SetWindowsHookExW.argtypes = (ctypes.c_int, LLKBPROC, wintypes.HINSTANCE, wintypes.DWORD)
SetWindowsHookExW.restype = ctypes.c_void_p
CallNextHookEx = _hook_api.CallNextHookEx
CallNextHookEx.argtypes = (ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
CallNextHookEx.restype = ctypes.c_ssize_t


def px(v):
    return round(v * S)


def single_instance():
    global _mutex
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    _mutex = k32.CreateMutexW(None, False, FLOTTANTE_MUTEX)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: already running
        sys.exit(0)


def key_combo(*vks):
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)


def focus(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, win32con.SW_RESTORE)
    key_combo(0x12)  # a tap on Alt lets this process give the focus away
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        user32.SwitchToThisWindow(hwnd, True)


def startfile(path):
    try:
        os.startfile(path)
    except OSError:
        subprocess.Popen(["explorer.exe", path], close_fds=True)


# ---------------------------------------------------------------- what runs

_exe_cache = {}


def pid_exe(pid):
    if pid not in _exe_cache:
        try:
            _exe_cache[pid] = psutil.Process(pid).exe()
        except psutil.Error:
            _exe_cache[pid] = ""
        if len(_exe_cache) > 400:
            _exe_cache.clear()
    return _exe_cache.get(pid, "")


def window_exe(hwnd):
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    if win32gui.GetClassName(hwnd) == "ApplicationFrameWindow":  # a Store app: its real process
        found = []

        def child(h, _):
            p = win32process.GetWindowThreadProcessId(h)[1]
            if p != pid:
                found.append(p)
            return True
        try:
            win32gui.EnumChildWindows(hwnd, child, None)
        except win32gui.error:
            pass
        if found:
            pid = found[0]
    return pid_exe(pid)


def app_windows():
    """Windows that the taskbar would show, top of the stack first: [(hwnd, exe, title)]."""
    me = os.getpid()
    out = []

    def each(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            if ex & WS_EX_TOOLWINDOW or (ex & WS_EX_NOACTIVATE and not ex & WS_EX_APPWINDOW):
                return True
            if user32.GetWindow(hwnd, GW_OWNER) and not ex & WS_EX_APPWINDOW:
                return True
            title = win32gui.GetWindowText(hwnd)
            if not title or win32gui.GetClassName(hwnd) in SKIP_CLASSES:
                return True
            cloaked = wintypes.DWORD()
            dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
            if cloaked.value:
                return True
            if win32process.GetWindowThreadProcessId(hwnd)[1] == me:
                return True
            exe = window_exe(hwnd)
            if exe:
                out.append((hwnd, exe, title))
        except Exception:
            pass
        return True
    win32gui.EnumWindows(each, None)
    return out


def tray_programs():
    """Exe paths (lowercase) of the programs that registered an icon by the clock."""
    paths = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings") as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        p = winreg.QueryValueEx(k, "ExecutablePath")[0]
                except OSError:
                    continue
                for guid, folder in KNOWN.items():
                    if p.upper().startswith(guid):
                        p = folder + p[len(guid):]
                        break
                paths.add(os.path.normcase(p))
    except OSError:
        pass
    return paths


def store_ids():
    """Store apps: package family name -> app id (shell:AppsFolder\\<id>), to launch them."""
    ids = {}
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        folder = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
        for item in folder.Items():
            aumid = item.Path
            if "!" in aumid:
                ids.setdefault(aumid.split("!")[0].lower(), aumid)
    except Exception:
        pass
    return ids


def family_of(exe):
    """Package family name of an exe inside WindowsApps, or ''."""
    parts = Path(exe).parts
    low = [p.lower() for p in parts]
    if "windowsapps" not in low:
        return ""
    folder = parts[low.index("windowsapps") + 1] if low.index("windowsapps") + 1 < len(parts) else ""
    bits = folder.split("_")
    return f"{bits[0]}_{bits[-1]}".lower() if len(bits) >= 5 else ""


_names = {}


def app_name(exe):
    if exe not in _names:
        _names[exe] = _app_name(exe)
    return _names[exe]


def _app_name(exe):
    try:
        lang, cp = win32api.GetFileVersionInfo(exe, "\\VarFileInfo\\Translation")[0]
        desc = win32api.GetFileVersionInfo(exe, f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription")
        if desc and desc.strip():
            return desc.strip()
    except Exception:
        pass
    return Path(exe).stem


def key_of_exe(exe):
    """Group key of a running program: its Store package, else its exe path."""
    fam = family_of(exe)
    return "pkg:" + fam if fam else os.path.normcase(exe)


def key_of_pin(pin):
    path = pin["path"]
    if path.lower().startswith("shell:appsfolder\\"):
        return "pkg:" + path[len("shell:AppsFolder\\"):].split("!")[0].lower()
    return key_of_exe(pin.get("exe") or path)


def shortcut_target(lnk):
    try:
        import win32com.client
        return win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(lnk)).TargetPath or ""
    except Exception:
        return ""


# ---------------------------------------------------------------- pins

def first_pins():
    pins = []
    taskbar = {}
    try:
        for lnk in TASKBAR_PINS.glob("*.lnk"):
            taskbar[os.path.normcase(shortcut_target(lnk))] = str(lnk)
    except OSError:
        pass
    try:
        for b in json.loads(BLOOM_PINS.read_text(encoding="utf-8")):
            path = b.get("path") or ""
            if os.path.isfile(path):
                pins.append({"name": b.get("name") or Path(path).stem, "path": path, "exe": path})
            elif "!" in path:  # a Store app id
                pins.append({"name": b.get("name") or path, "path": "shell:AppsFolder\\" + path, "exe": ""})
            elif b.get("name", "").lower() == "firefox":
                lnk = next((v for k, v in taskbar.items() if k.endswith("firefox.exe")), "")
                if lnk:
                    pins.append({"name": "Firefox", "path": lnk, "exe": shortcut_target(lnk)})
    except (OSError, ValueError):
        pass
    if not pins:
        pins = [{"name": Path(lnk).stem, "path": lnk, "exe": exe} for exe, lnk in taskbar.items() if exe]
    return pins


DEFAULT_SHOWN = ["ambiance.exe"]  # background programs shown next to the arrow, not under it


def read_config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_pins():
    cfg = read_config()
    if "pins" in cfg:
        return cfg["pins"]
    pins = first_pins()
    save_pins(pins)
    return pins


def load_shown():
    return [x.lower() for x in read_config().get("visibles", DEFAULT_SHOWN)]


def save_config(**changes):
    cfg = read_config()
    cfg.update(changes)
    try:
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def save_pins(pins):
    save_config(pins=pins)


# ---------------------------------------------------------------- the bar

class Panel:
    """One see-through rounded window at the bottom of the screen."""

    def __init__(self, master, owner):
        self.win = tk.Toplevel(master) if master else tk.Tk()
        self.win.overrideredirect(True)
        self.win.configure(bg=KEY)
        self.win.attributes("-transparentcolor", KEY)
        self.win.attributes("-alpha", alpha(0.93))
        self.win.attributes("-topmost", True)
        self.cv = tk.Canvas(self.win, bg=KEY, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.size = None
        self.owner = owner
        self.hits = []  # (x0, x1, action) in design units

    def place(self, x, y, w, h):
        geo = (w, h, x, y)
        if geo != self.size:
            if self.size is None or self.size[:2] != (w, h):
                self.win.geometry(f"{w}x{h}+{x}+{y}")
                self.cv.config(width=w, height=h)
                self.win.update_idletasks()
            # moved by Windows itself: Tk ignores a move back from under the screen edge
            try:
                hwnd = win32gui.GetParent(self.win.winfo_id()) or self.win.winfo_id()
                win32gui.SetWindowPos(hwnd, -1, x, y, w, h, 0x0010)  # TOPMOST, no activate
            except Exception:
                self.win.geometry(f"{w}x{h}+{x}+{y}")
            self.size = geo

    def to_front(self):
        """Back above every window: Windows can put a window that fills the screen over the
        always-on-top ones."""
        try:
            hwnd = win32gui.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            win32gui.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # TOPMOST, no size/move/activate
        except Exception:
            pass

    def hit(self, e):
        x = e.x / S
        return next((a for x0, x1, a in self.hits if x0 <= x < x1), None)


class Flottante:
    def __init__(self):
        single_instance()
        self.pins = load_pins()
        self.shown = load_shown()  # exe names shown next to the arrow
        self.store = {}
        self.tray = set()
        self.background = []  # [(exe, name)]
        self.windows = []
        self.items = []
        self.order = []  # running apps not pinned, in order of appearance
        self.flash = set()
        self.icons = {}  # (path, size) -> PIL image or None (loading)
        import queue
        self.icon_jobs = queue.Queue()
        threading.Thread(target=self.icon_loader, daemon=True).start()
        self.photos = {}
        self.hover = None  # (panel name, action)
        self.pal, self.target = dict(DEFAULT_PALETTE), dict(DEFAULT_PALETTE)
        self.last_sample = 0.0
        self.sig = None
        self.hidden = False
        self.tip = None
        self.tip_job = None
        self.popup = None  # panel of the background apps, opened by the arrow
        self.popup_hot = None

        self.mid = Panel(None, self)
        self.root = self.mid.win
        self.right = Panel(self.root, self)
        self.f_icon = tkfont.Font(family="Segoe Fluent Icons" if "Segoe Fluent Icons" in tkfont.families()
                                  else "Segoe MDL2 Assets", size=12)
        self.f_tip = tkfont.Font(family="Segoe UI", size=9)
        self.f_icon_small = tkfont.Font(family=self.f_icon.actual("family"), size=10)
        for name, panel in (("mid", self.mid), ("right", self.right)):
            cv = panel.cv
            cv.bind("<Motion>", lambda e, n=name, p=panel: self.on_motion(n, p, e))
            cv.bind("<Leave>", lambda e: self.set_hover(None))
            cv.bind("<Button-1>", lambda e, p=panel: self.on_click(p, e, 1))
            cv.bind("<Button-2>", lambda e, p=panel: self.on_click(p, e, 2))
            cv.bind("<Button-3>", lambda e, p=panel: self.on_click(p, e, 3))

        self.hide_windows_taskbar()
        atexit.register(show_taskbar)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.covered = False  # a window covers the bottom of the screen
        self.reveal = False  # shown over it because the mouse came to the bottom edge
        self.edge_since = self.away_since = None
        self.visible = True
        self.toggle_req = self.refresh_req = False
        self.windows_mode = False  # Windows+Escape: the Windows taskbar instead of this one
        self.listen_shell()
        threading.Thread(target=self.background_loop, daemon=True).start()
        self.poll_flags()
        self.tick()

    # -------------------------------------------------------- Windows taskbar

    def hide_windows_taskbar(self):
        """Gives the taskbar's space to the windows (auto-hide on) and hides the taskbar."""
        self.autohide_before = self.set_autohide(True)
        hide_taskbar()

    @staticmethod
    def set_autohide(on):
        """Sets the taskbar auto-hide; returns the state before. Uses the Barre widget's switch,
        which puts the desktop icons back where they were."""
        class APPBARDATA(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                        ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]
        abd = APPBARDATA(cbSize=ctypes.sizeof(APPBARDATA), hWnd=user32.FindWindowW("Shell_TrayWnd", None))
        before = bool(ctypes.windll.shell32.SHAppBarMessage(4, ctypes.byref(abd)) & 1)
        if before == on:
            return before
        try:
            if not getattr(sys, "frozen", False):
                sys.path.insert(0, str(HERE.parent / "barre"))
            import barre
            barre.set_autohide(on)
        except Exception:
            abd.lParam = 1 if on else 0
            ctypes.windll.shell32.SHAppBarMessage(10, ctypes.byref(abd))
        return before

    def give_back(self):
        """The Windows taskbar as it was before this widget."""
        show_taskbar()
        if not getattr(self, "autohide_before", True):
            self.set_autohide(False)

    def quit(self):
        self.give_back()
        self.root.destroy()

    # -------------------------------------------------------- shell events

    def listen_shell(self):
        """In its own thread, with its own hidden window (never inside Tk's window procedure:
        that crashed the bar): window created, closed, activated or flashing, and the
        Windows+Escape shortcut. It only sets flags, read by the Tk loop (poll_flags)."""
        threading.Thread(target=self.shell_thread, daemon=True).start()

    def shell_thread(self):
        def wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_SHELLHOOK:
                if wparam == HSHELL_FLASH:
                    self.flash.add(lparam)
                elif wparam in (HSHELL_WINDOWACTIVATED, HSHELL_RUDEAPPACTIVATED):
                    self.flash.discard(lparam)
                self.refresh_req = True
                return 0
            return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

        try:
            wc = win32gui.WNDCLASS()
            wc.lpszClassName = "WidgetsBureauFlottanteShell"
            wc.lpfnWndProc = wndproc
            wc.hInstance = win32api.GetModuleHandle(None)
            win32gui.RegisterClass(wc)
            hwnd = win32gui.CreateWindow(wc.lpszClassName, "", 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
            user32.RegisterShellHookWindow(hwnd)
        except Exception:
            pass

        @LLKBPROC
        def keyboard(code, wparam, lparam):
            if code == 0 and wparam in (0x100, 0x104):  # key down
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if kb.vkCode == 0x1B and (user32.GetAsyncKeyState(0x5B) & 0x8000 or
                                          user32.GetAsyncKeyState(0x5C) & 0x8000):
                    self.toggle_req = True
                    # an unused key, so releasing Windows does not open the Start menu
                    user32.keybd_event(0xE8, 0, 0, 0)
                    user32.keybd_event(0xE8, 0, 2, 0)
                    return 1  # Windows+Escape is ours
            return CallNextHookEx(None, code, wparam, lparam)
        self._kb = keyboard
        SetWindowsHookExW(13, keyboard, None, 0)  # WH_KEYBOARD_LL
        win32gui.PumpMessages()

    def poll_flags(self):
        try:
            self.update_visibility()
            if self.toggle_req:
                self.toggle_req = False
                self.toggle_windows_mode()
            if self.refresh_req:
                self.refresh_req = False
                self.refresh()
        except Exception:
            pass
        self.root.after(100, self.poll_flags)

    def toggle_windows_mode(self):
        """Windows+Escape: the Windows taskbar back (the floating bar hides), or the other way."""
        self.windows_mode = not self.windows_mode
        self.close_popup()
        if self.windows_mode:
            show_taskbar()
            for p in (self.mid, self.right):
                p.win.withdraw()
        else:
            hide_taskbar()
            for p in (self.mid, self.right):
                p.win.deiconify()
            self.sig = None
            self.refresh()

    # -------------------------------------------------------- data

    def background_loop(self):
        """Every 5 s: programs with an icon by the clock that run without a window."""
        self.store = store_ids()
        while True:
            try:
                self.tray = tray_programs()
                running = {}
                for p in psutil.process_iter(["exe"]):
                    exe = p.info.get("exe")
                    if exe:
                        running.setdefault(os.path.normcase(exe), exe)
                with_window = {os.path.normcase(e) for _, e, _ in self.windows}
                bg = []
                for path in sorted(self.tray):
                    if path in running and path not in with_window and Path(path).name not in NOT_BACKGROUND:
                        bg.append((running[path], app_name(running[path])))
                self.background = bg[:MAX_BG]
            except Exception:
                pass
            time.sleep(5)

    def groups(self):
        """Items of the middle panel: dicts with key, name, path, exe, windows."""
        by_exe = {}
        for hwnd, exe, title in self.windows:
            by_exe.setdefault(key_of_exe(exe), []).append((hwnd, title))
        items, used = [], set()
        for pin in self.pins:
            key = key_of_pin(pin)
            items.append({"key": key, "name": pin["name"], "path": pin["path"], "exe": pin.get("exe") or "",
                          "windows": by_exe.get(key, []), "pinned": True})
            used.add(key)
        for hwnd, exe, title in self.windows:
            key = key_of_exe(exe)
            if key not in used and key not in self.order:
                self.order.append(key)
        self.order = [k for k in self.order if k in by_exe and k not in used]
        names = {key_of_exe(e): e for _, e, _ in self.windows}
        for key in self.order:
            exe = names[key]
            items.append({"key": key, "name": app_name(exe), "path": self.launch_path(exe), "exe": exe,
                          "windows": by_exe[key], "pinned": False})
        return items

    def launch_path(self, exe):
        fam = family_of(exe)
        if fam and fam in self.store:
            return "shell:AppsFolder\\" + self.store[fam]
        return exe

    def icon(self, path, size):
        """PIL image of path's icon, or None while it loads (one loader thread, in order)."""
        k = (path, size)
        if k not in self.icons:
            self.icons[k] = None
            self.icon_jobs.put((k, 0))
        return self.icons[k]

    def icon_loader(self):
        import queue
        while True:
            (path, size), tries = self.icon_jobs.get()
            img = None
            try:
                img = icones.shell_icon(path, px(size))
            except Exception:
                pass
            if img is None and tries < 4:  # the shell is sometimes busy: try again a bit later
                threading.Timer(2 + 3 * tries, self.icon_jobs.put, (((path, size), tries + 1),)).start()
                continue
            self.icons[(path, size)] = img or Image.new("RGBA", (px(size), px(size)), (0, 0, 0, 0))
            self.sig = None  # redraw with it

    def photo(self, path, size):
        img = self.icon(path, size)
        if img is None:
            return None
        k = (path, size)
        if k not in self.photos:
            self.photos[k] = ImageTk.PhotoImage(img)
        return self.photos[k]

    # -------------------------------------------------------- loop

    def tick(self):
        try:
            self.refresh()
        except Exception:
            pass
        self.root.after(POLL_MS, self.tick)

    def refresh(self):
        if self.windows_mode or not self.check_fullscreen():
            return
        self.windows = app_windows()
        self.covered = self.window_over_bar()
        hide_taskbar()  # Explorer shows it again after a restart or a screen change
        self.update_colors()
        fg = user32.GetForegroundWindow()
        live = {h for h, _, _ in self.windows}
        self.flash &= live
        items = self.groups()
        sig = (tuple((i["key"], len(i["windows"]), any(h == fg for h, _ in i["windows"]),
                      any(h in self.flash for h, _ in i["windows"])) for i in items),
               tuple(self.background), tuple(self.shown), self.hover, self.popup is not None, tuple(self.pal["card"]))
        if sig == self.sig:
            return
        self.sig = sig
        self.items = items
        self.draw_mid(items, fg)
        self.draw_right()

    def check_fullscreen(self):
        """Hidden while a video or a game fills the screen. True when shown."""
        hwnd = user32.GetForegroundWindow()
        full = False
        try:
            if hwnd and win32gui.GetClassName(hwnd) not in SKIP_CLASSES and not user32.IsZoomed(hwnd) \
                    and win32process.GetWindowThreadProcessId(hwnd)[1] != os.getpid():
                x0, y0, x1, y1 = win32gui.GetWindowRect(hwnd)
                m = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd))["Monitor"]
                full = x0 <= m[0] and y0 <= m[1] and x1 >= m[2] and y1 >= m[3]
        except Exception:
            pass
        if full != self.hidden:
            self.hidden = full
            for p in (self.mid, self.right):
                p.win.withdraw() if full else p.win.deiconify()
            self.sig = None
        return not full

    def update_colors(self):
        if time.monotonic() - self.last_sample >= SAMPLE_EVERY:
            self.last_sample = time.monotonic()
            try:
                w = self.mid.win
                x, y = w.winfo_rootx(), w.winfo_rooty()
                rgb = sample_wallpaper(x, y, x + w.winfo_width(), y + w.winfo_height())
                if rgb is not None:
                    self.target = palette_from(rgb)
            except Exception:
                pass
        glide(self.pal, self.target, 1.0)

    # -------------------------------------------------------- smart hiding

    def window_over_bar(self):
        """True when an app window (maximised, or reaching the bottom) lies where the panels are."""
        left, right, top, bottom = self.band()
        primary = win32api.MonitorFromPoint((0, 0), 1)
        spans = [(p.size[2], p.size[2] + p.size[0]) for p in (self.mid, self.right) if p.size]
        for hwnd, _exe, _title in self.windows:
            try:
                if user32.IsIconic(hwnd) or int(win32api.MonitorFromWindow(hwnd, 1)) != int(primary):
                    continue
                if user32.IsZoomed(hwnd):
                    return True
                r = wintypes.RECT()
                if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)):  # frame bounds
                    r.left, r.top, r.right, r.bottom = win32gui.GetWindowRect(hwnd)
                if r.bottom > bottom - px(H) - px(8) and any(r.left < x1 and r.right > x0 for x0, x1 in spans):
                    return True
            except Exception:
                continue
        return False

    def update_visibility(self):
        """Every 100 ms: up when nothing covers them, or while the mouse is at the bottom."""
        if self.windows_mode or self.hidden:
            return
        try:
            x, y = win32api.GetCursorPos()
        except Exception:
            return
        now = time.monotonic()
        _left, _right, _top, bottom = self.band()
        if y >= bottom - 2:  # on the bottom edge
            self.edge_since = self.edge_since or now
            if now - self.edge_since >= EDGE_MS / 1000:
                self.reveal = True
        else:
            self.edge_since = None
        if self.reveal:
            near = y >= bottom - px(H) - px(24) or self.popup is not None or self.tip is not None
            if near:
                self.away_since = None
            else:
                self.away_since = self.away_since or now
                if now - self.away_since >= LEAVE_MS / 1000:
                    self.reveal, self.away_since = False, None
        visible = not self.covered or self.reveal
        if visible != self.visible:
            self.visible = visible
            if not visible:
                self.close_popup()
                self.hide_tip()
            for p in (self.mid, self.right):
                if p.size:
                    w, h, px_, _y = p.size
                    p.place(px_, self.bar_y(), w, h)
                    if visible:
                        p.to_front()
        if self.visible and now - getattr(self, "fronted", 0) > 1.0:
            self.fronted = now
            for p in (self.mid, self.right, self.popup):
                if p is not None:
                    p.to_front()

    def bar_y(self):
        """y of the panels: in place, or just under the screen while hidden."""
        return self.y_for() if self.visible else self.band()[3] + 2

    # -------------------------------------------------------- geometry

    def band(self):
        """(left, right, top, bottom) of the space under the work area of the main screen."""
        mon = win32api.MonitorFromPoint((0, 0), 1)
        info = win32api.GetMonitorInfo(mon)
        m, w = info["Monitor"], info["Work"]
        bottom = m[3]
        top = w[3] if w[3] < bottom else bottom - px(48)
        return m[0], m[2], top, bottom

    def y_for(self):
        left, right, top, bottom = self.band()
        h = px(H)
        return max(top + (bottom - top - h) // 2, bottom - h - px(4))

    # -------------------------------------------------------- drawing

    def draw_mid(self, items, fg):
        p = {k: hexc(v) for k, v in self.pal.items()}
        panel, cv = self.mid, self.mid.cv
        w = 8 + SLOT + SEP + SLOT * len(items) + 8
        left, right, _, _ = self.band()
        x = (left + right) // 2 - px(w) // 2
        panel.place(x, self.bar_y(), px(w), px(H))
        cv.delete("all")
        panel.hits = []
        rounded(cv, 0, 0, w, H, RADIUS, fill=p["card"], outline=p["card"])
        # Start: the Windows logo in the accent color
        x0 = 8
        self.slot_bg(cv, x0, ("mid", "start"), p)
        cx, cy, a, g = x0 + SLOT / 2, H / 2, 6.5, 1.2
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            sx, sy = cx + (g if dx > 0 else -g - a), cy + (g if dy > 0 else -g - a)
            cv.create_rectangle(sx, sy, sx + a, sy + a, fill=p["accent"], width=0)
        panel.hits.append((x0, x0 + SLOT, "start"))
        sx = x0 + SLOT + SEP / 2
        cv.create_line(sx, 12, sx, H - 12, fill=p["track"], width=1.2 * S)
        x0 = 8 + SLOT + SEP
        images = []
        for i, it in enumerate(items):
            self.slot_bg(cv, x0, ("mid", f"app:{i}"), p)
            active = any(h == fg for h, _ in it["windows"])
            if active:
                rounded(cv, x0 + 3, 4, x0 + SLOT - 3, H - 4, 10, fill=p["tile"], outline=p["tile"])
            images.append((x0 + (SLOT - ICON) / 2, (H - ICON) / 2 - 2, it["path"] if it["path"].startswith("shell:")
                           else (it["exe"] or it["path"])))
            if it["windows"]:
                flashing = any(h in self.flash for h, _ in it["windows"])
                color = CLAUDE if flashing else (p["accent"] if active else LABEL)
                bw = 14 if active else 4
                cv.create_line(x0 + SLOT / 2 - bw / 2, H - 5, x0 + SLOT / 2 + bw / 2, H - 5, fill=color,
                               width=3 * S, capstyle="round")
            panel.hits.append((x0, x0 + SLOT, f"app:{i}"))
            x0 += SLOT
        cv.scale("all", 0, 0, S, S)
        for x, y, path in images:
            ph = self.photo(path, ICON)
            if ph:
                cv.create_image(round(x * S), round(y * S), image=ph, anchor="nw")

    def slot_bg(self, cv, x0, key, p, w=SLOT):
        if self.hover == key:
            rounded(cv, x0 + 2, 4, x0 + w - 2, H - 4, 10, fill=p["track"], outline=p["track"])

    def draw_right(self):
        p = {k: hexc(v) for k, v in self.pal.items()}
        panel, cv = self.right, self.right.cv
        out, under = self.bg_split()
        n = len(under)
        w = 8 + BG_SLOT * len(out) + (SEP if out else 0) + (CHEV_W if n else 0) + QS_W + BELL_W + 8
        left, right, _, _ = self.band()
        panel.place(right - px(RIGHT_MARGIN) - px(w), self.bar_y(), px(w), px(H))
        cv.delete("all")
        panel.hits = []
        rounded(cv, 0, 0, w, H, RADIUS, fill=p["card"], outline=p["card"])
        x0 = 8
        images = []
        for exe, _name in out:  # shown next to the arrow (Ambiance by default)
            i = self.background.index((exe, _name))
            self.slot_bg(cv, x0, ("right", f"bg:{i}"), p, BG_SLOT)
            images.append((x0 + (BG_SLOT - BG_ICON) / 2, (H - BG_ICON) / 2, self.bg_path(exe)))
            panel.hits.append((x0, x0 + BG_SLOT, f"bg:{i}"))
            x0 += BG_SLOT
        if out:
            cv.create_line(x0 + SEP / 2, 12, x0 + SEP / 2, H - 12, fill=p["track"], width=1.2 * S)
            x0 += SEP
        if n:  # the arrow that opens the background apps, like Windows' hidden icons
            if self.popup is not None:
                rounded(cv, x0 + 2, 4, x0 + CHEV_W - 2, H - 4, 10, fill=p["tile"], outline=p["tile"])
            else:
                self.slot_bg(cv, x0, ("right", "chev"), p, CHEV_W)
            cv.create_text(x0 + CHEV_W / 2, H / 2, text="\ue70d" if self.popup is not None else "\ue70e",
                           font=self.f_icon_small, fill=VALUE)  # chevron down / up
            panel.hits.append((x0, x0 + CHEV_W, "chev"))
            x0 += CHEV_W
        self.slot_bg(cv, x0, ("right", "qs"), p, QS_W)
        cv.create_text(x0 + QS_W / 2 - 10, H / 2, text="\ue701", font=self.f_icon, fill=VALUE)  # Wi-Fi
        cv.create_text(x0 + QS_W / 2 + 11, H / 2, text="\ue767", font=self.f_icon, fill=VALUE)  # volume
        panel.hits.append((x0, x0 + QS_W, "qs"))
        x0 += QS_W
        self.slot_bg(cv, x0, ("right", "bell"), p, BELL_W)
        cv.create_text(x0 + BELL_W / 2, H / 2, text="\uea8f", font=self.f_icon, fill=VALUE)  # bell
        panel.hits.append((x0, x0 + BELL_W, "bell"))
        cv.scale("all", 0, 0, S, S)
        for x, y, path in images:
            ph = self.photo(path, BG_ICON)
            if ph:
                cv.create_image(round(x * S), round(y * S), image=ph, anchor="nw")
        if self.popup is not None:
            self.draw_popup()

    # -------------------------------------------------------- background apps panel

    def bg_split(self):
        """(next to the arrow, under the arrow) of the background programs."""
        out, under = [], []
        for b in self.background:
            (out if Path(b[0]).name.lower() in self.shown else under).append(b)
        return out, under

    def bg_path(self, exe):
        return self.launch_path(exe) if family_of(exe) else exe

    def toggle_popup(self):
        if self.popup is not None:
            self.close_popup()
            return
        self.popup = Panel(self.root, self)
        cv = self.popup.cv
        cv.bind("<Motion>", self.popup_motion)
        cv.bind("<Leave>", lambda e: self.popup_hover(None))
        cv.bind("<Button-1>", lambda e: self.popup_click(e, 1))
        cv.bind("<Button-3>", lambda e: self.popup_click(e, 3))
        self.popup_hot = None
        self.sig = None
        self.refresh()
        self.root.after(400, self.watch_popup)

    def close_popup(self):
        if self.popup is not None:
            self.popup.win.destroy()
            self.popup = None
            self.hide_tip()
            self.sig = None
            self.refresh()

    def watch_popup(self, away=0):
        """Closes the panel once the mouse has been away from it and from the arrow a moment."""
        if self.popup is None:
            return
        x, y = win32api.GetCursorPos()
        inside = False
        for w in (self.popup.win, self.right.win):
            rx, ry = w.winfo_rootx(), w.winfo_rooty()
            if rx <= x < rx + w.winfo_width() and ry - px(10) <= y < ry + w.winfo_height():
                inside = True
        away = 0 if inside else away + 1
        if away >= 4:  # 4 x 250 ms
            self.close_popup()
            return
        self.root.after(250, self.watch_popup, away)

    def popup_layout(self):
        n = len(self.bg_split()[1])
        cols = max(1, min(POP_COLS, n))
        rows = (n + cols - 1) // cols
        return cols, rows, POP_PAD * 2 + cols * POP_SLOT, POP_PAD * 2 + rows * POP_SLOT

    def draw_popup(self):
        p = {k: hexc(v) for k, v in self.pal.items()}
        pop, cv = self.popup, self.popup.cv
        cols, rows, w, h = self.popup_layout()
        rw = self.right.win
        out = self.bg_split()[0]
        chev_x = 8 + (BG_SLOT * len(out) + SEP if out else 0) + CHEV_W / 2
        gx = rw.winfo_rootx() + px(chev_x) - px(w) // 2
        gy = rw.winfo_rooty() - px(10) - px(h)
        pop.place(max(0, gx), gy, px(w), px(h))
        cv.delete("all")
        rounded(cv, 0, 0, w, h, RADIUS, fill=p["card"], outline=p["card"])
        images = []
        under = self.bg_split()[1]
        for i, (exe, _name) in enumerate(under):
            c, r = i % cols, i // cols
            x0, y0 = POP_PAD + c * POP_SLOT, POP_PAD + r * POP_SLOT
            if self.popup_hot == i:
                rounded(cv, x0 + 2, y0 + 2, x0 + POP_SLOT - 2, y0 + POP_SLOT - 2, 9, fill=p["track"], outline=p["track"])
            images.append((x0 + (POP_SLOT - POP_ICON) / 2, y0 + (POP_SLOT - POP_ICON) / 2, self.bg_path(exe)))
        cv.scale("all", 0, 0, S, S)
        for x, y, path in images:
            ph = self.photo(path, POP_ICON)
            if ph:
                cv.create_image(round(x * S), round(y * S), image=ph, anchor="nw")

    def popup_index(self, e):
        cols, rows, _w, _h = self.popup_layout()
        c, r = int((e.x / S - POP_PAD) // POP_SLOT), int((e.y / S - POP_PAD) // POP_SLOT)
        i = r * cols + c
        return i if 0 <= c < cols and 0 <= r < rows and i < len(self.bg_split()[1]) else None

    def popup_motion(self, e):
        self.popup_hover(self.popup_index(e), e)

    def popup_hover(self, i, e=None):
        if i == self.popup_hot or self.popup is None:
            return
        self.popup_hot = i
        self.draw_popup()
        if self.tip_job:
            self.root.after_cancel(self.tip_job)
            self.tip_job = None
        self.hide_tip()
        if i is not None and e is not None:
            text = self.bg_split()[1][i][1]
            self.tip_job = self.root.after(400, lambda: self.show_tip(self.popup, e.x, text))

    def popup_click(self, e, button):
        i = self.popup_index(e)
        if i is None:
            return
        bg = self.bg_split()[1][i]
        if button == 1:
            self.close_popup()
        self.bg_click(bg, button, e)

    # -------------------------------------------------------- mouse

    def on_motion(self, name, panel, e):
        action = panel.hit(e)
        self.set_hover((name, action) if action else None, panel, e)

    def set_hover(self, key, panel=None, e=None):
        if key == self.hover:
            return
        self.hover = key
        self.sig = None
        self.refresh()
        if self.tip_job:
            self.root.after_cancel(self.tip_job)
            self.tip_job = None
        self.hide_tip()
        if key and panel is not None:
            text = self.tip_text(key[1])
            if text:
                self.tip_job = self.root.after(450, lambda: self.show_tip(panel, e.x, text))

    def tip_text(self, action):
        if action == "start":
            return "Démarrer"
        if action == "qs":
            return "Wi-Fi, son et réglages rapides"
        if action == "bell":
            return "Notifications"
        if action == "chev":
            return "Logiciels en arrière-plan"
        if action.startswith("app:"):
            i = int(action[4:])
            if i < len(self.items):
                it = self.items[i]
                wins = it["windows"]
                return wins[0][1] if len(wins) == 1 else it["name"] + (f" ({len(wins)} fenêtres)" if wins else "")
        if action.startswith("bg:"):
            i = int(action[3:])
            if i < len(self.background):
                return self.background[i][1] + " (en arrière-plan)"
        return ""

    def show_tip(self, panel, x, text):
        self.tip_job = None
        self.hide_tip()
        tip = self.tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        p = {k: hexc(v) for k, v in self.pal.items()}
        tk.Label(tip, text=text, font=self.f_tip, bg=p["card"], fg=VALUE, padx=10, pady=5).pack()
        tip.update_idletasks()
        gx = panel.win.winfo_rootx() + x - tip.winfo_reqwidth() // 2
        gy = panel.win.winfo_rooty() - tip.winfo_reqheight() - px(8)
        tip.geometry(f"+{max(0, gx)}+{gy}")

    def hide_tip(self):
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    def on_click(self, panel, e, button):
        action = panel.hit(e)
        self.hide_tip()
        if not action:
            return
        if action == "start":
            if button == 3:
                key_combo(0x5B, 0x58)  # Win+X: the power user menu
            else:
                key_combo(0x5B)
        elif action == "chev":
            self.toggle_popup()
        elif action == "qs":
            key_combo(0x5B, 0x41)  # Win+A
        elif action == "bell":
            key_combo(0x5B, 0x4E)  # Win+N
        elif action.startswith("app:"):
            i = int(action[4:])
            if i < len(self.items):
                self.app_click(self.items[i], button, e)
        elif action.startswith("bg:"):
            i = int(action[3:])
            if i < len(self.background):
                self.bg_click(self.background[i], button, e)
        self.root.after(250, self.refresh)

    def app_click(self, it, button, e):
        wins = [h for h, _ in it["windows"]]
        if button == 2 or (button == 1 and not wins):
            startfile(it["path"])
            return
        if button == 3:
            self.app_menu(it, e)
            return
        fg = user32.GetForegroundWindow()
        if fg in wins:
            if len(wins) == 1:
                user32.ShowWindow(fg, win32con.SW_MINIMIZE)
            else:  # go through the windows of this app, the lowest in the stack next
                focus(wins[-1])
        else:
            focus(wins[0])

    def app_menu(self, it, e):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=it["name"], state="disabled")
        m.add_separator()
        m.add_command(label="Nouvelle fenêtre" if it["windows"] else "Ouvrir", command=lambda: startfile(it["path"]))
        if it["pinned"]:
            m.add_command(label="Retirer de la barre", command=lambda: self.unpin(it))
        else:
            m.add_command(label="Épingler à la barre", command=lambda: self.pin(it))
        if it["pinned"]:
            m.add_command(label="Déplacer à gauche", command=lambda: self.move_pin(it, -1))
            m.add_command(label="Déplacer à droite", command=lambda: self.move_pin(it, 1))
        if it["windows"]:
            n = len(it["windows"])
            m.add_separator()
            m.add_command(label="Fermer la fenêtre" if n == 1 else f"Fermer les {n} fenêtres",
                          command=lambda: [win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0) for h, _ in it["windows"]])
        m.tk_popup(e.x_root, e.y_root)

    def bg_click(self, bg, button, e):
        exe, name = bg
        path = self.launch_path(exe) if family_of(exe) else exe
        if button == 3:
            m = tk.Menu(self.root, tearoff=0)
            m.add_command(label=name, state="disabled")
            m.add_separator()
            m.add_command(label="Ouvrir", command=lambda: startfile(path))
            key = Path(exe).name.lower()
            if key in self.shown:
                m.add_command(label="Ranger sous la flèche", command=lambda: self.set_shown(key, False))
            else:
                m.add_command(label="Afficher à côté de la flèche", command=lambda: self.set_shown(key, True))
            m.add_separator()
            m.add_command(label=f"Quitter {name}", command=lambda: self.kill(exe))
            m.tk_popup(e.x_root, e.y_root)
        else:
            startfile(path)  # a program already running shows its window when started again

    def set_shown(self, key, on):
        self.shown = [k for k in self.shown if k != key] + ([key] if on else [])
        save_config(visibles=self.shown)
        self.close_popup()
        self.sig = None
        self.refresh()

    def kill(self, exe):
        target = os.path.normcase(exe)
        for p in psutil.process_iter(["exe"]):
            try:
                if p.info.get("exe") and os.path.normcase(p.info["exe"]) == target:
                    p.terminate()
            except psutil.Error:
                pass
        self.background = [b for b in self.background if os.path.normcase(b[0]) != target]
        self.sig = None

    def pin(self, it):
        self.pins.append({"name": it["name"], "path": it["path"], "exe": it["exe"]})
        save_pins(self.pins)
        self.sig = None

    def unpin(self, it):
        self.pins = [p for p in self.pins if key_of_pin(p) != it["key"]]
        save_pins(self.pins)
        self.sig = None

    def move_pin(self, it, d):
        idx = next((i for i, p in enumerate(self.pins) if key_of_pin(p) == it["key"]), None)
        if idx is None or not 0 <= idx + d < len(self.pins):
            return
        self.pins[idx], self.pins[idx + d] = self.pins[idx + d], self.pins[idx]
        save_pins(self.pins)
        self.sig = None

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self.give_back()


def crash_log():
    """A native crash leaves its Python stack in flottante-crash.log (next to flottante.json)."""
    import faulthandler
    global _crash_file
    try:
        _crash_file = open(CONFIG.with_name("flottante-crash.log"), "a", encoding="utf-8")
        faulthandler.enable(_crash_file)
    except OSError:
        pass


if __name__ == "__main__":
    crash_log()
    Flottante().run()
