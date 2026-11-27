"""Desktop widget: live hardware monitor (CPU, RAM, GPU, network) and a PC boost.

Styled after the "Moniteur matériel" view of the Dynamic Island Windhawk mod:
a dark rounded card with five tiles, icons and load bars, and an "Optimiser" tile.
The drives have their own card (widgets/disques). The card, tiles and
accent color follow the wallpaper colors seen around the widget.
Drag with the left mouse button, right-click for the menu.
The "Optimiser" tile (bottom right) boosts CPU, GPU and RAM (see
widgets/optimise.py); a second click puts the old settings back.
Bottom row: CPU and SSD temperatures, read from LibreHardwareMonitor (started hidden
with Windows) in a background thread.
The window position is saved in position.json next to this file.
"""
import json
import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from commun import (DEFAULT_PALETTE, KEY, alpha, LABEL, LW, S, SAMPLE_EVERY, VALUE,  # noqa: E402
                    data_dir, glide, hexc, palette_from, rounded, zoom, sample_wallpaper)
import optimise  # noqa: E402
import sources  # noqa: E402

try:
    import win32pdh
except ImportError:
    win32pdh = None

ZOOM = zoom("moniteur")  # Petit, Moyen or Grand, chosen on the card in the centre
S = S * ZOOM  # every size of the layout is multiplied by S
POS_FILE = data_dir(__file__) / "position.json"
REFRESH_MS = 1000

W, H = 406, 266
TILE_W, TILE_H, GAP = 172, 44, 8
COL_X = (26, 26 + TILE_W + 10)
ROW_Y = tuple(46 + i * (TILE_H + GAP) for i in range(4))
TITLE = "Moniteur matériel"


def bar_color(pct, accent):
    if pct >= 90:
        return "#e5484d"
    if pct >= 75:
        return "#f5a524"
    return accent


class Gpu:
    """Sum of the 3D engine load over all processes, like Task Manager."""

    def __init__(self):
        self.query = self.counter = None
        if win32pdh is None:
            return
        try:
            self.query = win32pdh.OpenQuery()
            self.counter = win32pdh.AddEnglishCounter(
                self.query, r"\GPU Engine(*engtype_3D)\Utilization Percentage")
            win32pdh.CollectQueryData(self.query)
        except Exception:
            self.query = None

    def percent(self):
        if self.query is None:
            return None
        try:
            win32pdh.CollectQueryData(self.query)
            vals = win32pdh.GetFormattedCounterArray(self.counter, win32pdh.PDH_FMT_DOUBLE)
            return min(100.0, sum(vals.values()))
        except Exception:
            return 0.0


# Small line icons drawn on the canvas, centred on (cx, cy).
def icon_cpu(cv, cx, cy, c):
    cv.create_rectangle(cx - 6, cy - 6, cx + 6, cy + 6, outline=c, width=LW)
    cv.create_rectangle(cx - 2, cy - 2, cx + 2, cy + 2, outline=c)
    for d in (-3, 0, 3):
        cv.create_line(cx + d, cy - 9, cx + d, cy - 6, fill=c)
        cv.create_line(cx + d, cy + 6, cx + d, cy + 9, fill=c)
        cv.create_line(cx - 9, cy + d, cx - 6, cy + d, fill=c)
        cv.create_line(cx + 6, cy + d, cx + 9, cy + d, fill=c)


def icon_ram(cv, cx, cy, c):
    cv.create_rectangle(cx - 9, cy - 5, cx + 9, cy + 3, outline=c, width=LW)
    for d in (-5, -2, 1, 4):
        cv.create_line(cx + d, cy - 2, cx + d, cy + 1, fill=c)
    cv.create_line(cx - 6, cy + 3, cx - 6, cy + 6, fill=c)
    cv.create_line(cx + 6, cy + 3, cx + 6, cy + 6, fill=c)


def icon_gpu(cv, cx, cy, c):
    cv.create_rectangle(cx - 9, cy - 5, cx + 9, cy + 5, outline=c, width=LW)
    cv.create_oval(cx - 6, cy - 3, cx, cy + 3, outline=c)
    cv.create_line(cx + 2, cy - 2, cx + 6, cy - 2, fill=c)
    cv.create_line(cx + 2, cy + 1, cx + 6, cy + 1, fill=c)


def icon_bolt(cv, cx, cy, c):
    cv.create_line(cx + 2, cy - 9, cx - 5, cy + 1, cx, cy + 1, cx - 2, cy + 9, cx + 5, cy - 1,
                   cx, cy - 1, cx + 2, cy - 9, fill=c, width=LW, joinstyle="round", tags=("btn", "bolt"))


def icon_temp(cv, cx, cy, c):
    cv.create_line(cx, cy - 8, cx, cy + 3, fill=c, width=LW * 2, capstyle="round")
    cv.create_oval(cx - 4, cy + 1, cx + 4, cy + 9, outline=c, width=LW)
    cv.create_line(cx + 4, cy - 6, cx + 7, cy - 6, fill=c)
    cv.create_line(cx + 4, cy - 2, cx + 7, cy - 2, fill=c)


def icon_up(cv, cx, cy, c):
    cv.create_line(cx, cy + 7, cx, cy - 7, fill=c, width=LW)
    cv.create_line(cx - 5, cy - 2, cx, cy - 7, cx + 5, cy - 2, fill=c, width=LW)


def icon_down(cv, cx, cy, c):
    cv.create_line(cx, cy - 7, cx, cy + 7, fill=c, width=LW)
    cv.create_line(cx - 5, cy + 2, cx, cy + 7, cx + 5, cy + 2, fill=c, width=LW)


class Moniteur:
    def __init__(self):
        self.root = tk.Tk()
        if ZOOM != 1:  # fonts are in points: shrink the point size with the layout
            self.root.tk.call("tk", "scaling", float(self.root.tk.call("tk", "scaling")) * ZOOM)
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", alpha(0.96))
        self.on_top = tk.BooleanVar(value=False)

        cv = self.cv = tk.Canvas(self.root, width=round(W * S), height=round(H * S), bg=KEY,
                                 highlightthickness=0)
        cv.pack()
        self.pal = dict(DEFAULT_PALETTE)
        self.target = dict(DEFAULT_PALETTE)
        self.last_sample = 0.0
        rounded(cv, 1, 1, W - 1, H - 1, 52, tags="card")
        self.title = cv.create_text(28, 27, text=TITLE, anchor="w", fill=VALUE,
                                    font=("Segoe UI Semibold", 10))
        cv.tag_bind("btn", "<Enter>", lambda e: cv.config(cursor="hand2"))
        cv.tag_bind("btn", "<Leave>", lambda e: cv.config(cursor=""))
        self.boosted = optimise.is_active()
        self.busy = False
        self.result = None  # set by the worker thread, shown by refresh()
        self.title_until = 0.0
        self.last_fg = None  # the app the user works in; clicking the widget brings the widget in front

        self.tiles = {}
        self.add_tile("cpu", "CPU", 0, 0, icon_cpu, bar=True)
        self.add_tile("ram", "RAM", 0, 1, icon_ram, bar=True)
        self.add_tile("gpu", "GPU", 0, 2, icon_gpu, bar=True)
        self.add_tile("up", "NET UP", 1, 0, icon_up)
        self.add_tile("down", "NET DOWN", 1, 1, icon_down)
        self.add_button(1, 2)
        self.add_tile("tcpu", "TEMP CPU", 0, 3, icon_temp, bar=True)
        self.add_tile("tdisk", "TEMP SSD", 1, 3, icon_temp, bar=True)
        self.temps = None  # from the background thread
        threading.Thread(target=self.watch_temps, daemon=True).start()
        self.show_button()
        cv.scale("all", 0, 0, S, S)  # layout is drawn at 96 dpi, fonts already follow the dpi

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Optimiser le PC (CPU, GPU, RAM)", command=lambda: self.optimise(False))
        self.menu.add_command(label="Annuler l'optimisation", command=lambda: self.optimise(True))
        self.menu.add_separator()
        self.menu.add_checkbutton(label="Toujours au premier plan",
                                  variable=self.on_top, command=self.apply_on_top)
        self.menu.add_separator()
        self.menu.add_command(label="Fermer", command=self.root.destroy)
        cv.bind("<ButtonPress-1>", self.drag_start)
        cv.bind("<B1-Motion>", self.drag_move)
        cv.bind("<ButtonRelease-1>", self.release)
        cv.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))

        self.gpu = Gpu()
        psutil.cpu_percent(None)  # first call always returns 0, prime it
        self.net_prev = (psutil.net_io_counters(), time.monotonic())
        self.load_position()
        self.refresh()

    def add_tile(self, key, label, col, row, icon, bar=False):
        x, y, cv = COL_X[col], ROW_Y[row], self.cv
        rounded(cv, x, y, x + TILE_W, y + TILE_H, 14, tags="tile")
        before = set(cv.find_all())
        icon(cv, x + 18, y + 19, hexc(DEFAULT_PALETTE["accent"]))
        for item in set(cv.find_all()) - before:
            cv.addtag_withtag("icon", item)
        cv.create_text(x + 36, y + 10, text=label, anchor="w", fill=LABEL, font=("Segoe UI", 8))
        value = cv.create_text(x + 36, y + 24, text="", anchor="w", fill=VALUE,
                               font=("Segoe UI Semibold", 10))
        fill = None
        if bar:
            cv.create_line(x + 36, y + 37, x + TILE_W - 12, y + 37, width=3 * S, tags="track")
            fill = cv.create_line(x + 36, y + 37, x + 37, y + 37, width=3 * S)
        self.tiles[key] = [value, fill, x, 0]

    def add_button(self, col, row):
        """The "Optimiser" tile: every item carries the "btn" tag, so a click anywhere on it counts."""
        x, y, cv = COL_X[col], ROW_Y[row], self.cv
        rounded(cv, x, y, x + TILE_W, y + TILE_H, 14, tags=("btn", "btnbg"))
        icon_bolt(cv, x + 18, y + 22, hexc(DEFAULT_PALETTE["accent"]))
        self.btn_label = cv.create_text(x + 36, y + 10, text="", anchor="w", fill=LABEL,
                                        font=("Segoe UI", 8), tags="btn")
        self.btn_text = cv.create_text(x + 36, y + 26, text="", anchor="w", fill=VALUE,
                                       font=("Segoe UI Semibold", 10), tags="btn")

    def set_tile(self, key, text, pct=None):
        tile = self.tiles[key]
        value, fill, x, _ = tile
        self.cv.itemconfig(value, text=text)
        if fill is not None and pct is not None:
            tile[3] = pct
            y = self.cv.coords(fill)[1]
            end = x + 36 + max(1, (TILE_W - 48) * pct / 100)
            self.cv.coords(fill, (x + 36) * S, y, end * S, y)
            self.cv.itemconfig(fill, fill=bar_color(pct, hexc(self.pal["accent"])))

    def update_colors(self):
        """Sample the wallpaper now and then, and glide the palette toward it."""
        if time.monotonic() - self.last_sample >= SAMPLE_EVERY:
            self.last_sample = time.monotonic()
            try:
                rgb = sample_wallpaper(self.root.winfo_rootx(), self.root.winfo_rooty(),
                                       self.root.winfo_rootx() + self.root.winfo_width(),
                                       self.root.winfo_rooty() + self.root.winfo_height())
            except Exception:
                rgb = None
            if rgb is not None:  # desktop hidden: keep the current colors
                self.target = palette_from(rgb)
        glide(self.pal, self.target)
        self.paint()

    def paint(self):
        cv, p = self.cv, {k: hexc(v) for k, v in self.pal.items()}
        cv.itemconfig("card", fill=p["card"], outline=p["tile"])
        cv.itemconfig("tile", fill=p["tile"], outline=p["tile"])
        cv.itemconfig("track", fill=p["track"])
        on = self.boosted or self.busy
        cv.itemconfig("btnbg", fill=p["accent"] if on else p["tile"], outline=p["accent"])
        cv.itemconfig("bolt", fill=VALUE if on else p["accent"])
        cv.itemconfig(self.btn_label, fill=VALUE if on else LABEL)
        for item in cv.find_withtag("icon"):
            cv.itemconfig(item, **{"fill" if cv.type(item) == "line" else "outline": p["accent"]})
        for value, fill, _, pct in self.tiles.values():
            if fill is not None:
                cv.itemconfig(fill, fill=bar_color(pct, p["accent"]))

    def refresh(self):
        """Always schedules the next round, even when this one fails (a frozen card otherwise)."""
        try:
            self.step()
        except Exception:
            pass
        finally:
            self.root.after(REFRESH_MS, self.refresh)

    def step(self):
        cpu = psutil.cpu_percent(None)
        self.set_tile("cpu", f"{cpu:.0f}%", cpu)

        mem = psutil.virtual_memory()
        self.set_tile("ram", f"{mem.used / 1024**3:.1f} / {mem.total / 1024**3:.1f} GB", mem.percent)

        gpu = self.gpu.percent()
        self.set_tile("gpu", "n/d" if gpu is None else f"{gpu:.0f}%", gpu or 0)

        t = self.temps
        for key, name in (("tcpu", "cpu"), ("tdisk", "disk")):
            v = t.get(name) if t else None
            self.set_tile(key, "n/d" if v is None else f"{v:.0f} °C", v or 0)

        now_io, now_t = psutil.net_io_counters(), time.monotonic()
        prev_io, prev_t = self.net_prev
        dt = max(now_t - prev_t, 0.001)
        self.set_tile("up", mbps(now_io.bytes_sent - prev_io.bytes_sent, dt))
        self.set_tile("down", mbps(now_io.bytes_recv - prev_io.bytes_recv, dt))
        self.net_prev = (now_io, now_t)

        fg = optimise.foreground_pid()
        if fg and fg != os.getpid():
            self.last_fg = fg
        if self.result is not None:
            res, self.result = self.result, None
            self.busy = False
            self.show_button()
            self.say(res.get("text") or res.get("error") or "", 8)
        if self.title_until and time.monotonic() > self.title_until:
            self.title_until = 0.0
            self.cv.itemconfig(self.title, text=TITLE, font=("Segoe UI Semibold", 10))
        self.update_colors()

    def watch_temps(self):
        """LibreHardwareMonitor answers over HTTP: never in the UI thread."""
        while True:
            try:
                self.temps = sources.temperatures()
            except Exception:
                self.temps = None
            time.sleep(3)

    def show_button(self):
        if self.busy:
            label, text = "OPTIMISATION", "En cours…"
        elif self.boosted:
            label, text = "BOOST ACTIF", "Clic pour annuler"
        else:
            label, text = "OPTIMISER", "CPU · GPU · RAM"
        self.cv.itemconfig(self.btn_label, text=label)
        self.cv.itemconfig(self.btn_text, text=text)
        self.paint()

    def say(self, text, seconds):
        """Show a short message in place of the title for a few seconds."""
        self.cv.itemconfig(self.title, text=text, font=("Segoe UI", 8))
        self.title_until = time.monotonic() + seconds

    def optimise(self, undo=None):
        """Boost the PC, or undo the boost (default: toggle). Runs off the UI thread."""
        if self.busy:
            return
        undo = self.boosted if undo is None else undo
        self.busy = True
        self.show_button()
        self.say("Remise des réglages…" if undo else "Optimisation CPU, GPU, RAM…", 30)

        def work():
            try:
                res = optimise.restore() if undo else optimise.boost(self.last_fg)
            except Exception as exc:  # never let the widget die on it
                res = {"ok": False, "error": f"Échec : {exc}"}
            self.boosted = optimise.is_active()
            self.result = res
        threading.Thread(target=work, daemon=True).start()

    def apply_on_top(self):
        self.root.attributes("-topmost", self.on_top.get())
        self.save_position()

    def drag_start(self, e):
        self.dx, self.dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self.press = (e.x_root, e.y_root, "btn" in self.cv.gettags("current"))

    def release(self, e):
        x, y, on_btn = getattr(self, "press", (0, 0, False))
        if on_btn and abs(e.x_root - x) < 5 and abs(e.y_root - y) < 5:
            self.optimise()
        else:
            self.save_position()

    def drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self.dx}+{e.y_root - self.dy}")

    def load_position(self):
        w, h = round(W * S), round(H * S)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = sw - w - 24, 24
        try:
            saved = json.loads(POS_FILE.read_text(encoding="utf-8"))
            x, y = saved["x"], saved["y"]
            self.on_top.set(saved.get("on_top", False))
        except (OSError, ValueError, KeyError):
            pass
        x, y = min(max(0, x), sw - w), min(max(0, y), sh - h)  # keep it on screen
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.attributes("-topmost", self.on_top.get())

    def save_position(self, _e=None):
        try:
            POS_FILE.write_text(json.dumps({"x": self.root.winfo_x(), "y": self.root.winfo_y(),
                                            "on_top": self.on_top.get()}), encoding="utf-8")
        except OSError:
            pass

    def run(self):
        self.root.mainloop()


def mbps(nbytes, seconds):
    return f"{nbytes * 8 / seconds / 1_000_000:.1f} Mbps"


if __name__ == "__main__":
    Moniteur().run()
