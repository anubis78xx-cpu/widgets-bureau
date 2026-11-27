"""Desktop widget: quick launch dock on the screen edge.

Replaces the Windhawk "Quick Launch Dock" mod the user had: a slim column of
program icons on the right edge (or the left one), folded into a thin strip
until the mouse touches the edge. Drop a shortcut, an .exe, a file or a folder
onto it, or click "+" to pick one, then click an icon to launch it.
Right-click an icon: open, run as administrator, show in folder, move, remove.
Drag an icon up or down to reorder it. Right-click "+" for the dock menu
(paste a copied path, auto-hide, side, close).
The list is saved in dock.json; on the first start it is taken from the
Windhawk mod when that one was used on this PC.
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import winreg
from ctypes import wintypes
from pathlib import Path
from tkinter import filedialog

import psutil
import win32api
import win32gui
from PIL import Image, ImageTk

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from commun import (DEFAULT_PALETTE, DESKTOP_CLASSES, KEY, alpha, LABEL, S, SAMPLE_EVERY,  # noqa: E402
                    VALUE, data_dir, glide, hexc, palette_from, rounded, sample_wallpaper)

CONFIG = data_dir(__file__) / "dock.json"
WINDHAWK_MOD = r"SOFTWARE\Windhawk\Engine\Mods\quick-launch-dock"
WINDHAWK_ITEMS = r"SOFTWARE\Windhawk\Engine\ModsWritable\quick-launch-dock\LocalStorage"

# Layout at 96 dpi, scaled by S.
ICON, SLOT, PAD = 36, 48, 8
W = SLOT + 2 * PAD
MARGIN = 6  # gap between the open dock and the screen edge
STRIP, HANDLE_H = 4, 72  # the folded dock: a thin pill on the edge
POLL_MS = 40
HIDE_AFTER = 0.45  # seconds outside the dock before it folds
SLIDE_MS = 160
DRAG_START = 6  # pixels before a press on an icon becomes a move

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
shell32 = ctypes.windll.shell32
HANDLE = ctypes.c_void_p


def px(v):
    return round(v * S)


# ---------------------------------------------------------------- icons

class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
                ("yHotspot", wintypes.DWORD), ("hbmMask", HANDLE), ("hbmColor", HANDLE)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG),
                ("bmHeight", wintypes.LONG), ("bmWidthBytes", wintypes.LONG),
                ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD), ("bmBits", HANDLE)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", HANDLE), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", wintypes.WCHAR * 260), ("szTypeName", wintypes.WCHAR * 80)]


user32.PrivateExtractIconsW.argtypes = (wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.POINTER(HANDLE), ctypes.POINTER(wintypes.UINT),
                                        wintypes.UINT, wintypes.UINT)
user32.PrivateExtractIconsW.restype = wintypes.UINT
user32.GetIconInfo.argtypes = (HANDLE, ctypes.POINTER(ICONINFO))
user32.DestroyIcon.argtypes = (HANDLE,)
user32.GetDC.argtypes = (HANDLE,)
user32.GetDC.restype = HANDLE
user32.ReleaseDC.argtypes = (HANDLE, HANDLE)
gdi32.GetObjectW.argtypes = (HANDLE, ctypes.c_int, ctypes.c_void_p)
gdi32.GetDIBits.argtypes = (HANDLE, HANDLE, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT)
gdi32.DeleteObject.argtypes = (HANDLE,)
shell32.SHGetFileInfoW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(SHFILEINFOW),
                                   wintypes.UINT, wintypes.UINT)
shell32.SHGetFileInfoW.restype = ctypes.c_size_t
SHGFI_ICON, SHGFI_USEFILEATTRIBUTES, FILE_ATTRIBUTE_NORMAL = 0x100, 0x10, 0x80


def bitmap_rgba(hbm):
    bm = BITMAP()
    gdi32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm))
    w, h = bm.bmWidth, abs(bm.bmHeight)
    bi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h,
                          biPlanes=1, biBitCount=32)
    buf = ctypes.create_string_buffer(w * h * 4)
    dc = user32.GetDC(None)
    try:
        gdi32.GetDIBits(dc, hbm, 0, h, buf, ctypes.byref(bi), 0)
    finally:
        user32.ReleaseDC(None, dc)
    return Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1)


def hicon_image(hicon):
    """An HICON as a PIL image with its transparency (alpha channel, or the
    mask for old icons without one). Destroys the icon."""
    info = ICONINFO()
    try:
        if not user32.GetIconInfo(hicon, ctypes.byref(info)) or not info.hbmColor:
            return None
        img = bitmap_rgba(info.hbmColor)
        if img.getextrema()[3][1] == 0:
            mask = bitmap_rgba(info.hbmMask).convert("L").resize(img.size)
            img.putalpha(mask.point(lambda v: 0 if v else 255))
        return img
    finally:
        for hbm in (info.hbmColor, info.hbmMask):
            if hbm:
                gdi32.DeleteObject(hbm)
        user32.DestroyIcon(hicon)


def icon_source(path):
    """The file and index that hold an item's icon (a shortcut points elsewhere)."""
    if path.lower().endswith(".lnk"):
        try:
            import win32com.client
            link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(path)
            loc, _, idx = link.IconLocation.rpartition(",")
            loc = os.path.expandvars(loc)
            if loc and os.path.exists(loc):
                return loc, int(idx or 0)
            if link.TargetPath and os.path.exists(link.TargetPath):
                return link.TargetPath, 0
        except Exception:
            pass
    return path, 0


def load_icon(path, size):
    src, idx = icon_source(path)
    hicon, got = HANDLE(), wintypes.UINT()
    img = None
    if os.path.isfile(src) and user32.PrivateExtractIconsW(src, idx, size, size, ctypes.byref(hicon),
                                                           ctypes.byref(got), 1, 0) and hicon:
        img = hicon_image(hicon)
    if img is None:  # folders, documents, missing files: the shell's own icon
        sfi = SHFILEINFOW()
        if os.path.exists(path):
            ok = shell32.SHGetFileInfoW(path, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), SHGFI_ICON)
        else:  # the generic program icon
            ok = shell32.SHGetFileInfoW(".exe", FILE_ATTRIBUTE_NORMAL, ctypes.byref(sfi),
                                        ctypes.sizeof(sfi), SHGFI_ICON | SHGFI_USEFILEATTRIBUTES)
        if ok and sfi.hIcon:
            img = hicon_image(sfi.hIcon)
    if img is None:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    return img.resize((size, size), Image.LANCZOS) if img.size != (size, size) else img


def title_of(path):
    """The program name: its description for an .exe, else the file name."""
    p = Path(path)
    if p.suffix.lower() == ".exe":
        try:
            lang, cp = win32api.GetFileVersionInfo(path, "\\VarFileInfo\\Translation")[0]
            desc = win32api.GetFileVersionInfo(path, f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription")
            if desc and desc.strip():
                return desc.strip()
        except Exception:
            pass
    return p.stem or str(p)


def on_color(img, rgb):
    bg = Image.new("RGBA", img.size, tuple(round(c) for c in rgb) + (255,))
    bg.alpha_composite(img)
    return ImageTk.PhotoImage(bg.convert("RGB"))


# ---------------------------------------------------------------- drop target

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, HANDLE, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowLongPtrW.argtypes = (HANDLE, ctypes.c_int, ctypes.c_void_p)
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.CallWindowProcW.argtypes = (ctypes.c_void_p, HANDLE, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.CallWindowProcW.restype = ctypes.c_ssize_t
shell32.DragAcceptFiles.argtypes = (HANDLE, wintypes.BOOL)
shell32.DragQueryFileW.argtypes = (HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
shell32.DragQueryFileW.restype = wintypes.UINT
shell32.DragQueryPoint.argtypes = (HANDLE, ctypes.POINTER(wintypes.POINT))
shell32.DragFinish.argtypes = (HANDLE,)


def accept_drops(widget, callback):
    """Files dropped from Explorer onto a Tk widget call callback(paths, y)."""
    hwnd = widget.winfo_id()
    shell32.DragAcceptFiles(hwnd, True)

    def proc(h, msg, wparam, lparam):
        if msg == WM_DROPFILES:
            drop = HANDLE(wparam)
            n = shell32.DragQueryFileW(drop, 0xFFFFFFFF, None, 0)
            paths = []
            for i in range(n):
                buf = ctypes.create_unicode_buffer(shell32.DragQueryFileW(drop, i, None, 0) + 1)
                shell32.DragQueryFileW(drop, i, buf, len(buf))
                paths.append(buf.value)
            pt = wintypes.POINT()
            shell32.DragQueryPoint(drop, ctypes.byref(pt))
            shell32.DragFinish(drop)
            widget.after(0, callback, paths, pt.y)
            return 0
        return user32.CallWindowProcW(old, h, msg, wparam, lparam)

    widget._drop_proc = WNDPROC(proc)  # keep it alive as long as the widget
    old = user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(widget._drop_proc, ctypes.c_void_p))


# ---------------------------------------------------------------- helpers

def windhawk_items():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINDHAWK_ITEMS) as k:
            return [p for p in winreg.QueryValueEx(k, "items")[0].split("|") if p]
    except OSError:
        return []


def windhawk_dock_on():
    """True while the Windhawk dock itself is enabled and running (two docks would stack)."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINDHAWK_MOD) as k:
            if winreg.QueryValueEx(k, "Disabled")[0]:
                return False
    except OSError:
        return False
    return any((p.info["name"] or "").lower() == "windhawk.exe" for p in psutil.process_iter(["name"]))


def fullscreen_app():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    try:
        if win32gui.GetClassName(hwnd) in DESKTOP_CLASSES | {"Shell_TrayWnd"}:
            return False
        if win32gui.GetWindowThreadProcessId(hwnd)[1] == os.getpid():
            return False
        x0, y0, x1, y1 = win32gui.GetWindowRect(hwnd)
        m = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd))["Monitor"]
    except Exception:
        return False
    return x0 <= m[0] and y0 <= m[1] and x1 >= m[2] and y1 >= m[3]


def cursor_pos():
    """The mouse position, or None while Windows shows the secure desktop (UAC prompt, lock
    screen, Ctrl+Alt+Del): win32api.GetCursorPos raises "access denied" there."""
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return pt.x, pt.y


def single_instance():
    """Only one dock at a time (the sources and the installed .exe may both start one)."""
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "WidgetsBureau-Dock")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        sys.exit(0)


def clean_path(text):
    return os.path.expandvars(text.strip().strip('"').strip())


class Dock:
    def __init__(self):
        single_instance()
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", alpha())
        self.root.attributes("-topmost", True)
        self.cv = tk.Canvas(self.root, bg=KEY, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)

        self.items = []  # dicts: path, name, img (PIL), normal/hover (PhotoImage)
        self.side, self.auto_hide = "right", True
        self.load()
        self.pal = dict(DEFAULT_PALETTE)
        self.target = dict(DEFAULT_PALETTE)
        self.painted_for = None
        self.last_sample = 0.0

        self.shown = False
        self.x = None  # current window x while sliding
        self.anim = None
        self.closing = False
        self.leave_since = None
        self.busy = False  # a menu or a dialog is open: never fold under it
        self.paused = {"windhawk": False}
        self.hover = None
        self.press = None  # (index, y) of a press that may become a move
        self.moving = False
        self.tip = None

        self.item_menu = tk.Menu(self.root, tearoff=0)
        self.item_menu.add_command(label="Ouvrir", command=lambda: self.launch(self.menu_for))
        self.item_menu.add_command(label="Exécuter en tant qu'administrateur",
                                   command=lambda: self.launch(self.menu_for, admin=True))
        self.item_menu.add_command(label="Afficher dans le dossier", command=self.show_in_folder)
        self.item_menu.add_separator()
        self.item_menu.add_command(label="Monter", command=lambda: self.move(self.menu_for, -1))
        self.item_menu.add_command(label="Descendre", command=lambda: self.move(self.menu_for, 1))
        self.item_menu.add_separator()
        self.item_menu.add_command(label="Retirer du dock", command=self.remove)

        self.v_auto = tk.BooleanVar(value=self.auto_hide)
        self.v_side = tk.StringVar(value=self.side)
        self.dock_menu = tk.Menu(self.root, tearoff=0)
        self.dock_menu.add_command(label="Ajouter un logiciel...", command=self.pick)
        self.dock_menu.add_command(label="Coller le chemin copié", command=self.paste)
        self.dock_menu.add_separator()
        self.dock_menu.add_checkbutton(label="Se cacher tout seul", variable=self.v_auto,
                                       command=self.set_auto_hide)
        self.dock_menu.add_radiobutton(label="Bord droit", value="right", variable=self.v_side,
                                       command=self.set_side)
        self.dock_menu.add_radiobutton(label="Bord gauche", value="left", variable=self.v_side,
                                       command=self.set_side)
        self.dock_menu.add_separator()
        self.dock_menu.add_command(label="Fermer le dock", command=self.root.destroy)

        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<Leave>", lambda e: self.set_hover(None))
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Button-3>", self.on_right)
        accept_drops(self.cv, self.on_drop)

        threading.Thread(target=self.watch_windhawk, daemon=True).start()
        self.layout(folded=not self.should_stay_open())
        self.poll()

    # ------------------------------------------------------------ data

    def load(self):
        try:
            cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
            paths = cfg.get("apps", [])
            self.side = cfg.get("side", "right")
            self.auto_hide = cfg.get("auto_hide", True)
        except (OSError, ValueError):
            paths = windhawk_items()  # first start: take over the Windhawk dock's list
        for p in paths:
            self.items.append(self.make_item(p))
        if not CONFIG.exists():
            self.save()

    def save(self):
        try:
            CONFIG.write_text(json.dumps({"apps": [it["path"] for it in self.items], "side": self.side,
                                          "auto_hide": self.auto_hide}, ensure_ascii=False, indent=1),
                              encoding="utf-8")
        except OSError:
            pass

    def make_item(self, path):
        return {"path": path, "name": title_of(path), "img": load_icon(path, px(ICON))}

    def max_items(self):
        _, top, _, bottom = self.work_area()
        return max(1, int((bottom - top - px(2 * PAD + 20)) // px(SLOT)) - 1)

    def add(self, paths, index=None):
        index = len(self.items) if index is None else index
        known = {it["path"].lower() for it in self.items}
        for p in paths:
            p = clean_path(p)
            if not p or p.lower() in known or not os.path.exists(p):
                continue
            if len(self.items) >= self.max_items():
                self.say("Le dock est plein.")
                break
            self.items.insert(index, self.make_item(p))
            known.add(p.lower())
            index += 1
        self.save()
        self.layout(folded=False)

    # ------------------------------------------------------------ geometry

    def work_area(self):
        info = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), 1))
        return info["Work"]

    def screen_edges(self):
        info = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), 1))
        return info["Monitor"][0], info["Monitor"][2]

    def size(self):
        return px(W), px(2 * PAD + SLOT * (len(self.items) + 1))

    def top(self, h):
        _, wtop, _, wbottom = self.work_area()
        return wtop + max(0, (wbottom - wtop - h) // 2)

    def open_x(self):
        left, right = self.screen_edges()
        w, _ = self.size()
        return right - w - px(MARGIN) if self.side == "right" else left + px(MARGIN)

    def closed_x(self):
        """Where the open dock slides to before it folds: just past the edge."""
        left, right = self.screen_edges()
        w, _ = self.size()
        return right - px(STRIP) if self.side == "right" else left - w + px(STRIP)

    def slot_top(self, i):
        return px(PAD) + i * px(SLOT)

    def index_at(self, y):
        return int((y - px(PAD)) // px(SLOT))

    def layout(self, folded):
        """Redraw the canvas, either folded into the thin strip or as the full dock."""
        cv = self.cv
        cv.delete("all")
        self.hover = None
        self.hide_tip()
        if folded:
            left, right = self.screen_edges()
            w, h = px(STRIP), px(HANDLE_H)
            x = right - w if self.side == "right" else left
            rounded(cv, 0, 0, w, h, w / 2, fill=LABEL, outline=LABEL)
            self.root.geometry(f"{w}x{h}+{x}+{self.top(h)}")
            self.shown, self.x = False, None
            return
        w, h = self.size()
        rounded(cv, 1, 1, w - 1, h - 1, px(18), tags="card")
        s = px(SLOT)
        x0 = px(PAD)
        for i in range(len(self.items) + 1):
            y0 = self.slot_top(i)
            rounded(cv, x0 + 2, y0 + 2, x0 + s - 2, y0 + s - 2, px(10), tags=("tile", f"tile{i}"),
                    state="hidden")
        for i, it in enumerate(self.items):
            cv.create_image(x0 + s // 2, self.slot_top(i) + s // 2, tags=("icon", f"icon{i}"))
        cx, cy, r = x0 + s // 2, self.slot_top(len(self.items)) + s // 2, px(8)
        cv.create_line(cx - r, cy, cx + r, cy, width=px(2), capstyle="round", tags="plus")
        cv.create_line(cx, cy - r, cx, cy + r, width=px(2), capstyle="round", tags="plus")
        self.painted_for = None
        self.paint()
        if self.x is None:
            self.x = self.closed_x() if self.auto_hide else self.open_x()
        self.root.geometry(f"{w}x{h}+{round(self.x)}+{self.top(h)}")
        self.shown = True

    def paint(self):
        p = {k: hexc(v) for k, v in self.pal.items()}
        key = (p["card"], p["tile"])
        cv = self.cv
        cv.itemconfig("card", fill=p["card"], outline=p["tile"])
        cv.itemconfig("tile", fill=p["tile"], outline=p["tile"])
        cv.itemconfig("plus", fill=LABEL)
        if key != self.painted_for:
            for it in self.items:
                it["normal"] = on_color(it["img"], self.pal["card"])
                it["hover"] = on_color(it["img"], self.pal["tile"])
            self.painted_for = key
        for i, it in enumerate(self.items):
            cv.itemconfig(f"icon{i}", image=it["hover"] if i == self.hover else it["normal"])

    def update_colors(self):
        if time.monotonic() - self.last_sample >= SAMPLE_EVERY:
            self.last_sample = time.monotonic()
            try:
                x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
                rgb = sample_wallpaper(x, y, x + self.root.winfo_width(), y + self.root.winfo_height())
            except Exception:
                rgb = None
            if rgb is not None:
                self.target = palette_from(rgb)
        glide(self.pal, self.target)
        self.paint()

    # ------------------------------------------------------------ show / hide

    def should_stay_open(self):
        return not self.auto_hide

    def slide(self, goal, then=None):
        if self.anim:
            self.root.after_cancel(self.anim)
        start, t0 = self.x, time.monotonic()

        def step():
            k = min(1.0, (time.monotonic() - t0) * 1000 / SLIDE_MS)
            k = 1 - (1 - k) ** 3  # ease out
            self.x = start + (goal - start) * k
            w, h = self.size()
            self.root.geometry(f"{w}x{h}+{round(self.x)}+{self.top(h)}")
            if k < 1:
                self.anim = self.root.after(12, step)
            else:
                self.anim = None
                if then:
                    then()
        step()

    def open(self):
        self.closing = False
        if not self.shown:
            self.x = self.closed_x()
            self.layout(folded=False)
        self.slide(self.open_x())

    def fold(self):
        self.closing = True
        self.hide_tip()
        self.slide(self.closed_x(), then=lambda: self.layout(folded=True))

    def poll(self):
        """Always schedules the next round, even when this one fails: an exception here used to
        end the loop for good, leaving the dock frozen on the edge (it no longer opened)."""
        try:
            hidden = self.paused["windhawk"] or fullscreen_app()
            if hidden:
                if self.root.state() != "withdrawn":
                    self.root.withdraw()
            else:
                if self.root.state() == "withdrawn":
                    self.root.deiconify()
                    self.root.attributes("-topmost", True)
                self.track_mouse()
                if self.shown and self.anim is None:
                    self.follow_cursor()
                    self.update_colors()
        except Exception:
            pass
        finally:
            self.root.after(POLL_MS, self.poll)

    def track_mouse(self):
        if not self.auto_hide or self.busy or self.moving:
            self.leave_since = None
            return
        pos = cursor_pos()
        if pos is None:
            return
        cx, cy = pos
        left, right = self.screen_edges()
        w, h = self.size()
        top = self.top(h)
        at_edge = (cx >= right - 1 if self.side == "right" else cx <= left) and \
            top - px(24) <= cy <= top + h + px(24)
        if not self.shown:
            if at_edge:
                self.open()
            return
        x0 = self.root.winfo_rootx()
        inside = x0 - px(8) <= cx <= x0 + w + px(8) and top - px(8) <= cy <= top + h + px(8)
        if (inside or at_edge) and self.anim and self.closing:
            self.open()  # the mouse came back while it was folding
        elif inside or at_edge:
            self.leave_since = None
        elif self.leave_since is None:
            self.leave_since = time.monotonic()
        elif time.monotonic() - self.leave_since >= HIDE_AFTER and self.anim is None:
            self.leave_since = None
            self.fold()

    def follow_cursor(self):
        """Hover from the real cursor position: Tk misses moves while the dock is not focused."""
        if self.busy or self.moving:
            return
        pos = cursor_pos()
        if pos is None:
            return
        cx, cy = pos
        x, y = cx - self.root.winfo_rootx(), cy - self.root.winfo_rooty()
        w, h = self.size()
        i = self.index_at(y) if 0 <= x < w and 0 <= y < h else None
        self.set_hover(i if i is not None and 0 <= i <= len(self.items) else None)

    def watch_windhawk(self):
        while True:
            self.paused["windhawk"] = windhawk_dock_on()
            time.sleep(5)

    # ------------------------------------------------------------ mouse

    def slot_of(self, e):
        if not self.shown:
            return None
        i = self.index_at(e.y)
        return i if 0 <= i <= len(self.items) else None

    def set_hover(self, i):
        if i == self.hover:
            return
        if self.hover is not None:
            self.cv.itemconfig(f"tile{self.hover}", state="hidden")
        self.hover = i
        if i is not None:
            self.cv.itemconfig(f"tile{i}", state="normal")
            self.cv.tag_raise(f"icon{i}")
            self.cv.tag_raise("plus")
        self.paint()
        if i is None:
            self.hide_tip()
        elif not self.moving:
            self.show_tip(i, self.items[i]["name"] if i < len(self.items) else "Ajouter un logiciel")

    def on_motion(self, e):
        if self.press and abs(e.y - self.press[1]) > px(DRAG_START):
            self.moving = True
            self.cv.configure(cursor="sb_v_double_arrow")
            self.hide_tip()
        self.set_hover(self.slot_of(e))

    def on_press(self, e):
        i = self.slot_of(e)
        self.press = (i, e.y) if i is not None and i < len(self.items) else None

    def on_release(self, e):
        press, moving = self.press, self.moving
        self.press, self.moving = None, False
        self.cv.configure(cursor="")
        i = self.slot_of(e)
        if moving and press:
            dest = min(max(0, self.index_at(e.y)), len(self.items) - 1)
            if dest != press[0]:
                self.items.insert(dest, self.items.pop(press[0]))
                self.save()
                self.layout(folded=False)
            return
        if i is None:
            return
        if i == len(self.items):
            self.pick()
        elif press and press[0] == i:
            self.launch(i)

    def on_right(self, e):
        i = self.slot_of(e)
        self.busy = True
        self.hide_tip()
        try:
            if i is not None and i < len(self.items):
                self.menu_for = i
                last = len(self.items) - 1
                self.item_menu.entryconfig("Monter", state="disabled" if i == 0 else "normal")
                self.item_menu.entryconfig("Descendre", state="disabled" if i == last else "normal")
                self.item_menu.tk_popup(e.x_root, e.y_root)
            else:
                self.dock_menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.item_menu.grab_release()
            self.dock_menu.grab_release()
            self.root.after(300, lambda: setattr(self, "busy", False))

    def on_drop(self, paths, y):
        i = self.index_at(y) if self.shown else None
        self.add(paths, None if i is None or i >= len(self.items) else max(0, i))

    # ------------------------------------------------------------ tooltip

    def show_tip(self, i, text):
        self.hide_tip()
        tip = self.tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=text, bg=hexc(self.pal["card"]), fg=VALUE, font=("Segoe UI", 9),
                 padx=px(8), pady=px(3), bd=0).pack()
        tip.update_idletasks()
        y = self.root.winfo_rooty() + self.slot_top(i) + px(SLOT) // 2 - tip.winfo_height() // 2
        if self.side == "right":
            x = self.root.winfo_rootx() - tip.winfo_width() - px(8)
        else:
            x = self.root.winfo_rootx() + self.root.winfo_width() + px(8)
        tip.geometry(f"+{x}+{y}")

    def hide_tip(self):
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    def say(self, text):
        """A short message where the tooltip goes, for a couple of seconds."""
        if self.shown:
            self.show_tip(min(len(self.items), max(0, self.hover or 0)), text)
            self.root.after(2500, self.hide_tip)

    # ------------------------------------------------------------ actions

    def launch(self, i, admin=False):
        path = self.items[i]["path"]
        if not os.path.exists(path):
            self.say("Introuvable : " + self.items[i]["name"])
            return
        cwd = None
        if not path.lower().endswith(".lnk") and os.path.isfile(path):
            cwd = os.path.dirname(path)
        try:
            os.startfile(path, "runas" if admin else "open", cwd=cwd)
        except OSError:
            if not admin:  # a refused admin prompt is not an error
                self.say("Impossible d'ouvrir " + self.items[i]["name"])
        if self.auto_hide:
            self.fold()

    def show_in_folder(self):
        path = self.items[self.menu_for]["path"]
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])

    def move(self, i, delta):
        j = i + delta
        if 0 <= j < len(self.items):
            self.items[i], self.items[j] = self.items[j], self.items[i]
            self.save()
            self.layout(folded=False)

    def remove(self):
        del self.items[self.menu_for]
        self.save()
        self.layout(folded=False)

    def pick(self):
        self.busy = True
        try:
            paths = filedialog.askopenfilenames(
                parent=self.root, title="Ajouter au dock",
                initialdir=os.path.join(os.environ.get("ProgramData", "C:\\ProgramData"),
                                        "Microsoft", "Windows", "Start Menu", "Programs"),
                filetypes=[("Programmes et raccourcis", "*.exe *.lnk *.url *.bat *.cmd"),
                           ("Tous les fichiers", "*.*")])
        finally:
            self.busy = False
        if paths:
            self.add(list(paths))

    def paste(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text and os.path.exists(clean_path(text)):
            self.add([text])
        else:
            self.say("Aucun chemin valide copié.")

    def set_auto_hide(self):
        self.auto_hide = self.v_auto.get()
        self.save()
        if self.auto_hide:
            self.fold()
        else:
            self.open()

    def set_side(self):
        self.side = self.v_side.get()
        self.save()
        self.x = None
        self.layout(folded=self.auto_hide)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Dock().run()
