"""Shared look for the desktop widgets: crisp rendering, rounded shapes and a
palette that follows the wallpaper colors seen around a widget."""
import colorsys
import ctypes
import json
import os
import sys
from pathlib import Path

import win32api
import win32gui

# Render at the screen's real resolution (crisp text), then scale the layout.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    S = ctypes.windll.user32.GetDpiForSystem() / 96
except (AttributeError, OSError):
    S = 1.0
LW = 1.5 * S  # icon stroke width


# Windows that make up the desktop, wallpaper video included. Colors are only
# sampled on these, never on an app window lying next to the widget.
DESKTOP_CLASSES = {"WorkerW", "Progman", "SHELLDLL_DefView", "SysListView32",
                   "VideoWallpaperEngine_WorkerWindow"}
SAMPLE_EVERY = 3  # seconds
SAMPLE_GAP = 14  # pixels outside the widget edge


def data_dir(script_file):
    """Where a widget keeps what it saves: next to the script, or in
    %LOCALAPPDATA%\\WidgetsBureau when it runs from the installed .exe."""
    if getattr(sys, "frozen", False):
        d = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WidgetsBureau"
        d.mkdir(parents=True, exist_ok=True)
        return d
    return Path(script_file).resolve().parent


# ---------------------------------------------------------------- theme
# Chosen in the control centre (Reglages > Theme des widgets), read once when a
# widget starts: the centre restarts the running widgets after a change.
#   auto        dark card tinted with the wallpaper colors (the original look)
#   noir        plain black card
#   blanc       light card, dark text
#   transparent the wallpaper shows through the whole widget
THEMES = {"auto": "Fond d'écran", "noir": "Noir", "blanc": "Blanc", "transparent": "Transparent"}
GLASS = 0.62  # window opacity of the transparent theme


def theme_file():
    return data_dir(__file__) / "theme.json"


def get_theme():
    try:
        name = json.loads(theme_file().read_text(encoding="utf-8")).get("theme", "auto")
    except (OSError, ValueError):
        name = "auto"
    return name if name in THEMES else "auto"


def set_theme(name):
    if name not in THEMES:
        raise ValueError(f"unknown theme: {name}")
    theme_file().write_text(json.dumps({"theme": name}), encoding="utf-8")



# Taskbar widget options, each switched on or off on its own in the centre.
BARRE_OPTIONS = {"masquer": ("Masquer quand une fenêtre la touche",
                             "La barre se cache quand une fenêtre est agrandie ou la touche."),
                 "volume": ("Volume à la molette",
                            "Molette sur la barre pour le volume, clic molette sur les icônes pour couper le son."),
                 "titres": ("Titres de l'Explorateur plus courts",
                            "Enlève \" - Explorateur de fichiers\" du titre des fenêtres.")}


def barre_file():
    return data_dir(__file__) / "barre.json"


def get_barre_options():
    try:
        saved = json.loads(barre_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {k: bool(saved.get(k, True)) for k in BARRE_OPTIONS}


def set_barre_option(key, on):
    if key not in BARRE_OPTIONS:
        raise ValueError(f"unknown taskbar option: {key}")
    opts = get_barre_options()
    opts[key] = bool(on)
    barre_file().write_text(json.dumps(opts), encoding="utf-8")
    return opts



# The bubble stays in front of every window, even maximized or full screen (Réglages).
def bulle_file():
    return data_dir(__file__) / "bulle.json"


def get_bubble_front():
    try:
        return bool(json.loads(bulle_file().read_text(encoding="utf-8")).get("devant", True))
    except (OSError, ValueError):
        return True


def set_bubble_front(on):
    bulle_file().write_text(json.dumps({"devant": bool(on)}), encoding="utf-8")


# Size of the monitor and drives cards (Mes widgets > Taille), read when the widget starts.
SIZES = {"petit": ("P", 0.7), "moyen": ("M", 0.85), "grand": ("G", 1.0)}


def size_file():
    return data_dir(__file__) / "taille.json"


def get_size(widget):
    try:
        name = json.loads(size_file().read_text(encoding="utf-8")).get(widget, "grand")
    except (OSError, ValueError):
        name = "grand"
    return name if name in SIZES else "grand"


def set_size(widget, name):
    if name not in SIZES:
        raise ValueError(f"unknown size: {name}")
    try:
        data = json.loads(size_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[widget] = name
    size_file().write_text(json.dumps(data), encoding="utf-8")


def zoom(widget):
    return SIZES[get_size(widget)][1]



# Information cards shown on the desktop or as pages of the top bubble (Mes widgets > Bureau / Bulle).
INFO_CARDS = ("journee", "mails", "reseau", "majs", "pensebete")


def place_file():
    return data_dir(__file__) / "place.json"


def get_place(widget):
    try:
        where = json.loads(place_file().read_text(encoding="utf-8")).get(widget, "bureau")
    except (OSError, ValueError):
        where = "bureau"
    return "bulle" if where == "bulle" else "bureau"


def set_place(widget, where):
    try:
        data = json.loads(place_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[widget] = "bulle" if where == "bulle" else "bureau"
    place_file().write_text(json.dumps(data), encoding="utf-8")


def is_enabled(widget):
    """The switch of the widget in the centre (centre.json), on by default."""
    f = data_dir(__file__) / "centre.json" if getattr(sys, "frozen", False)         else Path(__file__).resolve().parent / "app" / "centre.json"
    try:
        return bool(json.loads(f.read_text(encoding="utf-8")).get("enabled", {}).get(widget, True))
    except (OSError, ValueError):
        return True


def bubble_cards():
    """The information cards switched on and placed in the bubble, in their usual order."""
    return [n for n in INFO_CARDS if get_place(n) == "bulle" and is_enabled(n)]


THEME = get_theme()
KEY = "#010203"  # painted pixels of this color become see-through
if THEME == "blanc":
    LABEL, VALUE = "#6b6e76", "#17181c"
    FIXED_PALETTE = {"card": (246, 246, 248), "tile": (232, 233, 237),
                     "track": (206, 208, 214), "accent": (58, 123, 213)}
elif THEME == "noir":
    LABEL, VALUE = "#8e9198", "#f2f3f5"
    FIXED_PALETTE = {"card": (8, 8, 10), "tile": (26, 26, 30),
                     "track": (58, 60, 66), "accent": (58, 123, 213)}
else:
    LABEL, VALUE = "#8e9198", "#f2f3f5"
    FIXED_PALETTE = None  # follows the wallpaper
# Neutral look, used until the wallpaper gives a clear color.
DEFAULT_PALETTE = FIXED_PALETTE or {"card": (27, 28, 32), "tile": (42, 43, 48),
                                    "track": (69, 71, 77), "accent": (58, 123, 213)}


def alpha(normal=1.0, glass=GLASS):
    """Window opacity for the current theme."""
    return glass if THEME == "transparent" else normal


def hexc(rgb):
    return "#%02x%02x%02x" % tuple(round(c) for c in rgb)


def hls_rgb(h, l, s):
    return tuple(c * 255 for c in colorsys.hls_to_rgb(h, l, s))


def palette_from(rgb):
    """Dark card and tiles tinted with the wallpaper hue, plus a bright accent.
    The black and white themes keep their fixed colors."""
    if FIXED_PALETTE:
        return FIXED_PALETTE
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    if s < 0.15:
        return DEFAULT_PALETTE
    return {"card": hls_rgb(h, 0.10, 0.30), "tile": hls_rgb(h, 0.17, 0.22),
            "track": hls_rgb(h, 0.30, 0.18), "accent": hls_rgb(h, 0.62, 0.75)}


def sample_wallpaper(x0, y0, x1, y1):
    """Average color of the desktop around a screen rectangle, vivid pixels weighted most.

    Returns None when the desktop is not visible there (windows on top).
    """
    sw, sh = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
    g = SAMPLE_GAP
    pts = []
    for i in range(1, 9):
        fx, fy = x0 + (x1 - x0) * i / 9, y0 + (y1 - y0) * i / 9
        pts += [(fx, y0 - g), (fx, y1 + g), (x0 - g, fy), (x1 + g, fy)]
    dc = win32gui.GetDC(0)
    total, acc, seen = 0.0, [0.0, 0.0, 0.0], 0
    try:
        for x, y in pts:
            x, y = int(x), int(y)
            if not (0 <= x < sw and 0 <= y < sh):
                continue
            hwnd = win32gui.WindowFromPoint((x, y))
            if win32gui.GetClassName(win32gui.GetAncestor(hwnd, 2)) not in DESKTOP_CLASSES \
                    and win32gui.GetClassName(hwnd) not in DESKTOP_CLASSES:
                continue
            c = win32gui.GetPixel(dc, x, y)
            rgb = (c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF)
            _, l, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb))
            w = 0.05 + s * (1 - abs(2 * l - 1))  # vivid mid-tones count most
            total += w
            seen += 1
            for k in range(3):
                acc[k] += rgb[k] * w
    finally:
        win32gui.ReleaseDC(0, dc)
    if seen < 4:
        return None
    return tuple(v / total for v in acc)


def glide(pal, target, step=0.35):
    """Move each palette color a step toward its target, for smooth changes."""
    for k, goal in target.items():
        pal[k] = tuple(c + (g - c) * step for c, g in zip(pal[k], goal))


def rounded(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


# ---------------------------------------------------------------- Windows taskbar
# The floating bar (flottante) hides the Windows taskbar while it runs. Everything that stops
# it (the centre, --arreter) calls show_taskbar(), so the taskbar never stays hidden.

FLOTTANTE_MUTEX = "WidgetsBureau-Flottante"


def _tray_windows():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, buf, 64)
        if buf.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            found.append(hwnd)
        return True
    user32.EnumWindows(each, 0)
    return found


def taskbar_visible():
    import ctypes
    return any(ctypes.windll.user32.IsWindowVisible(h) for h in _tray_windows())


def show_taskbar():
    import ctypes
    for h in _tray_windows():
        ctypes.windll.user32.ShowWindow(h, 8)  # SW_SHOWNA


def hide_taskbar():
    import ctypes
    for h in _tray_windows():
        if ctypes.windll.user32.IsWindowVisible(h):
            ctypes.windll.user32.ShowWindow(h, 0)  # SW_HIDE


def flottante_running():
    """True while the floating bar runs (it holds a named mutex)."""
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenMutexW(0x00100000, False, FLOTTANTE_MUTEX)  # SYNCHRONIZE
    if h:
        k32.CloseHandle(h)
        return True
    return False


def taskbar_guard():
    """Safety net, run every few seconds by the bubble and the Barre widget: the Windows taskbar
    hidden while the floating bar is not running (killed, crashed) is shown again at once."""
    if taskbar_visible() or flottante_running():
        return
    try:
        import psutil
        if any((p.info["name"] or "").lower() == "bloom.exe" for p in psutil.process_iter(["name"])):
            return
    except Exception:
        pass
    show_taskbar()
