"""Desktop widget: drives and USB card, with an "Optimiser" tile.

Same look as the hardware monitor: one row per drive (letter, name, SSD/HDD/USB,
space used, live read/write speed), the card grows or shrinks when a USB drive
is plugged or removed. USB rows have an eject button (safe removal).
The "Optimiser" tile cleans old temporary files and runs Windows' drive
optimisation (TRIM on SSDs, defragmentation on hard disks), see widgets/stockage.py.
Drag with the left mouse button, right-click for the menu.
"""
import json
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from commun import (DEFAULT_PALETTE, KEY, alpha, LABEL, LW, S, SAMPLE_EVERY, VALUE,  # noqa: E402
                    data_dir, glide, hexc, palette_from, rounded, zoom, sample_wallpaper)
import stockage  # noqa: E402

ZOOM = zoom("disques")  # Petit, Moyen or Grand, chosen on the card in the centre
S = S * ZOOM  # every size of the layout is multiplied by S
POS_FILE = data_dir(__file__) / "position_disques.json"
REFRESH_MS = 1000
SCAN_EVERY = 3  # seconds between checks for a plugged or removed drive

W = 406
ROW_W, ROW_H, GAP = 354, 44, 8
X0, Y0 = 26, 46
TITLE = "Disques et USB"


def bar_color(pct, accent):
    if pct >= 90:
        return "#e5484d"
    if pct >= 75:
        return "#f5a524"
    return accent


def icon_disk(cv, cx, cy, c):
    for dy in (-5, 0, 5):
        cv.create_oval(cx - 7, cy + dy - 3, cx + 7, cy + dy + 3, outline=c, width=LW, tags="icon")


def icon_usb(cv, cx, cy, c):
    cv.create_rectangle(cx - 5, cy - 9, cx + 5, cy - 3, outline=c, width=LW, tags="icon")
    cv.create_rectangle(cx - 7, cy - 3, cx + 7, cy + 9, outline=c, width=LW, tags="icon")
    cv.create_line(cx - 2, cy - 7, cx - 2, cy - 5, fill=c, tags="icon")
    cv.create_line(cx + 2, cy - 7, cx + 2, cy - 5, fill=c, tags="icon")


def icon_eject(cv, cx, cy, c, tag):
    cv.create_oval(cx - 11, cy - 11, cx + 11, cy + 11, width=0, tags=(tag, "ejectbg"))
    cv.create_polygon(cx - 6, cy + 1, cx, cy - 6, cx + 6, cy + 1, fill=c, outline=c, tags=(tag, "ejecticon"))
    cv.create_line(cx - 6, cy + 5, cx + 6, cy + 5, fill=c, width=LW, tags=(tag, "ejecticon"))


def icon_bolt(cv, cx, cy, c):
    cv.create_line(cx + 2, cy - 9, cx - 5, cy + 1, cx, cy + 1, cx - 2, cy + 9, cx + 5, cy - 1,
                   cx, cy - 1, cx + 2, cy - 9, fill=c, width=LW, joinstyle="round", tags=("btn", "bolt"))


def size(n):
    g = n / 1024**3
    return f"{g / 1024:.2f} To" if g >= 1000 else f"{g:.0f} Go"


def speed(nbytes, dt):
    m = nbytes / dt / 1024**2
    return f"{m:.0f}" if m >= 10 else f"{m:.1f}"


class Disques:
    def __init__(self):
        self.root = tk.Tk()
        if ZOOM != 1:  # fonts are in points: shrink the point size with the layout
            self.root.tk.call("tk", "scaling", float(self.root.tk.call("tk", "scaling")) * ZOOM)
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", alpha(0.96))
        self.on_top = tk.BooleanVar(value=False)
        self.cv = tk.Canvas(self.root, bg=KEY, highlightthickness=0)
        self.cv.pack()
        self.pal = dict(DEFAULT_PALETTE)
        self.target = dict(DEFAULT_PALETTE)
        self.last_sample = 0.0
        self.drives = []
        self.rows = {}
        self.busy = False
        self.result = None  # set by worker threads, shown by refresh()
        self.status = None  # progress text from the optimise thread
        self.title_until = 0.0
        self.last_scan = 0.0
        self.scanning = False
        self.new_drives = None  # set by the scan thread when a drive was plugged or removed
        self.io_prev = (stockage.io_by_disk(), time.monotonic())

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Optimiser les disques", command=self.optimise)
        self.eject_menu = tk.Menu(self.menu, tearoff=0)
        self.menu.add_cascade(label="Éjecter une clé / un disque USB", menu=self.eject_menu)
        self.menu.add_separator()
        self.menu.add_checkbutton(label="Toujours au premier plan",
                                  variable=self.on_top, command=self.apply_on_top)
        self.menu.add_separator()
        self.menu.add_command(label="Fermer", command=self.root.destroy)
        cv = self.cv
        cv.bind("<ButtonPress-1>", self.drag_start)
        cv.bind("<B1-Motion>", self.drag_move)
        cv.bind("<ButtonRelease-1>", self.release)
        cv.bind("<Button-3>", self.popup)

        self.drives = stockage.drives()
        self.build()
        self.load_position()
        self.refresh()

    # ------------------------------------------------------------ layout

    def build(self):
        """Draw the whole card for the current list of drives."""
        cv = self.cv
        cv.delete("all")
        n = len(self.drives)
        h = Y0 + (n + 1) * (ROW_H + GAP) - GAP + 20
        self.h = h
        cv.config(width=round(W * S), height=round(h * S))
        rounded(cv, 1, 1, W - 1, h - 1, 52, tags="card")
        self.title = cv.create_text(28, 27, text=TITLE, anchor="w", fill=VALUE,
                                    font=("Segoe UI Semibold", 10))
        accent = hexc(DEFAULT_PALETTE["accent"])
        self.rows = {}
        for i, d in enumerate(self.drives):
            x, y = X0, Y0 + i * (ROW_H + GAP)
            rounded(cv, x, y, x + ROW_W, y + ROW_H, 14, tags="tile")
            (icon_usb if d["usb"] else icon_disk)(cv, x + 18, y + 22, accent)
            cv.create_text(x + 36, y + 10, text=f"{d['letter']}:  {d['name']}  ·  {d['kind']}".upper(),
                           anchor="w", fill=LABEL, font=("Segoe UI", 8))
            value = cv.create_text(x + 36, y + 24, text="", anchor="w", fill=VALUE,
                                   font=("Segoe UI Semibold", 10))
            right = x + ROW_W - (40 if d["usb"] else 12)
            io = cv.create_text(right, y + 24, text="", anchor="e", fill=LABEL, font=("Segoe UI", 8))
            cv.create_line(x + 36, y + 37, right, y + 37, width=3 * S, tags="track")
            fill = cv.create_line(x + 36, y + 37, x + 37, y + 37, width=3 * S)
            if d["usb"]:
                tag = f"eject_{d['letter']}"
                icon_eject(cv, x + ROW_W - 20, y + 22, accent, tag)
                cv.tag_bind(tag, "<Enter>", lambda e: cv.config(cursor="hand2"))
                cv.tag_bind(tag, "<Leave>", lambda e: cv.config(cursor=""))
            self.rows[d["letter"]] = {"value": value, "io": io, "fill": fill, "x": x, "end": right,
                                      "pct": d["percent"], "num": d["num"]}
        # the "Optimiser" tile, full width under the drives
        x, y = X0, Y0 + n * (ROW_H + GAP)
        rounded(cv, x, y, x + ROW_W, y + ROW_H, 14, tags=("btn", "btnbg"))
        icon_bolt(cv, x + 18, y + 22, accent)
        self.btn_label = cv.create_text(x + 36, y + 10, text="", anchor="w", fill=LABEL,
                                        font=("Segoe UI", 8), tags="btn")
        self.btn_text = cv.create_text(x + 36, y + 26, text="", anchor="w", fill=VALUE,
                                       font=("Segoe UI Semibold", 10), tags="btn")
        cv.tag_bind("btn", "<Enter>", lambda e: cv.config(cursor="hand2"))
        cv.tag_bind("btn", "<Leave>", lambda e: cv.config(cursor=""))
        cv.scale("all", 0, 0, S, S)  # layout is drawn at 96 dpi, fonts already follow the dpi

        self.eject_menu.delete(0, "end")
        usb = [d for d in self.drives if d["usb"]]
        for d in usb:
            self.eject_menu.add_command(label=f"{d['letter']}:  {d['name']}",
                                        command=lambda L=d["letter"]: self.eject(L))
        if not usb:
            self.eject_menu.add_command(label="Aucun disque USB", state="disabled")
        self.show_button()
        self.show_values()
        try:
            x0, y0 = self.root.winfo_x(), self.root.winfo_y()
            self.root.geometry(f"{round(W * S)}x{round(h * S)}+{x0}+{y0}")
        except tk.TclError:
            pass

    def show_values(self, io=None):
        for d in self.drives:
            row = self.rows.get(d["letter"])
            if not row:
                continue
            self.cv.itemconfig(row["value"], text=f"{size(d['used'])} / {size(d['total'])}")
            if io and d["num"] in io:
                r, w = io[d["num"]]
                self.cv.itemconfig(row["io"], text=f"L {r} · É {w} Mo/s")
            row["pct"] = d["percent"]
            y = self.cv.coords(row["fill"])[1]
            end = row["x"] + 36 + max(1, (row["end"] - row["x"] - 36) * d["percent"] / 100)
            self.cv.coords(row["fill"], (row["x"] + 36) * S, y, end * S, y)
        self.paint()

    def show_button(self):
        if self.busy:
            label, text = "OPTIMISATION", "En cours…"
        else:
            label, text = "OPTIMISER LES DISQUES", "Nettoyage + TRIM / défragmentation"
        self.cv.itemconfig(self.btn_label, text=label)
        self.cv.itemconfig(self.btn_text, text=text)
        self.paint()

    def say(self, text, seconds):
        """Show a short message in place of the title for a few seconds."""
        self.cv.itemconfig(self.title, text=text, font=("Segoe UI", 8))
        self.title_until = time.monotonic() + seconds

    # ------------------------------------------------------------ colors

    def update_colors(self):
        if time.monotonic() - self.last_sample >= SAMPLE_EVERY:
            self.last_sample = time.monotonic()
            try:
                rgb = sample_wallpaper(self.root.winfo_rootx(), self.root.winfo_rooty(),
                                       self.root.winfo_rootx() + self.root.winfo_width(),
                                       self.root.winfo_rooty() + self.root.winfo_height())
            except Exception:
                rgb = None
            if rgb is not None:
                self.target = palette_from(rgb)
        glide(self.pal, self.target)
        self.paint()

    def paint(self):
        cv, p = self.cv, {k: hexc(v) for k, v in self.pal.items()}
        cv.itemconfig("card", fill=p["card"], outline=p["tile"])
        cv.itemconfig("tile", fill=p["tile"], outline=p["tile"])
        cv.itemconfig("track", fill=p["track"])
        cv.itemconfig("ejectbg", fill=p["track"])
        for item in cv.find_withtag("ejecticon"):
            cv.itemconfig(item, fill=VALUE, **({"outline": VALUE} if cv.type(item) == "polygon" else {}))
        for item in cv.find_withtag("icon"):
            cv.itemconfig(item, **{"fill" if cv.type(item) == "line" else "outline": p["accent"]})
        for row in self.rows.values():
            cv.itemconfig(row["fill"], fill=bar_color(row["pct"], p["accent"]))
        cv.itemconfig("btnbg", fill=p["accent"] if self.busy else p["tile"], outline=p["accent"])
        cv.itemconfig("bolt", fill=VALUE if self.busy else p["accent"])
        cv.itemconfig(self.btn_label, fill=VALUE if self.busy else LABEL)

    # ------------------------------------------------------------ loop

    def refresh(self):
        """Always schedules the next round, even when this one fails (a frozen card otherwise)."""
        try:
            self.step()
        except Exception:
            pass
        finally:
            self.root.after(REFRESH_MS, self.refresh)

    def step(self):
        now = time.monotonic()
        io_now = stockage.io_by_disk()
        io_prev, t_prev = self.io_prev
        dt = max(now - t_prev, 0.001)
        io = {n: (speed(r - io_prev.get(n, (r, w))[0], dt), speed(w - io_prev.get(n, (r, w))[1], dt))
              for n, (r, w) in io_now.items()}
        self.io_prev = (io_now, now)

        if self.new_drives is not None:
            self.drives, self.new_drives = self.new_drives, None
            self.scanning = False
            self.build()
        elif now - self.last_scan >= SCAN_EVERY and not self.scanning:
            self.last_scan = now
            if stockage.letters() == [d["letter"] for d in self.drives]:
                self.drives = stockage.drives()  # same drives: fast, space only
            else:  # plugged or removed: the disk details take a second or two, off the UI thread
                self.scanning = True
                threading.Thread(target=lambda: setattr(self, "new_drives", stockage.drives()),
                                 daemon=True).start()
        self.show_values(io)

        if self.status is not None:
            text, self.status = self.status, None
            self.say(text, 3600)
        if self.result is not None:
            res, self.result = self.result, None
            self.busy = False
            self.show_button()
            self.say(res.get("text") or "", 10)
            self.last_scan = 0.0  # space and drives changed, look again now
        if self.title_until and time.monotonic() > self.title_until:
            self.title_until = 0.0
            self.cv.itemconfig(self.title, text=TITLE, font=("Segoe UI Semibold", 10))
        self.update_colors()

    # ------------------------------------------------------------ actions

    def run_bg(self, job, start_text):
        if self.busy:
            return
        self.busy = True
        self.show_button()
        self.say(start_text, 3600)

        def work():
            try:
                res = job()
            except Exception as exc:  # never let the widget die on it
                res = {"ok": False, "text": f"Échec : {exc}"}
            self.result = res
        threading.Thread(target=work, daemon=True).start()

    def optimise(self):
        self.run_bg(lambda: stockage.optimise(lambda t: setattr(self, "status", t)),
                    "Nettoyage des fichiers temporaires…")

    def eject(self, letter):
        self.run_bg(lambda: stockage.eject(letter), f"Éjection de {letter}:…")

    def popup(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def apply_on_top(self):
        self.root.attributes("-topmost", self.on_top.get())
        self.save_position()

    def drag_start(self, e):
        self.dx, self.dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self.press = (e.x_root, e.y_root, self.cv.gettags("current"))

    def drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self.dx}+{e.y_root - self.dy}")

    def release(self, e):
        x, y, tags = getattr(self, "press", (0, 0, ()))
        if abs(e.x_root - x) < 5 and abs(e.y_root - y) < 5:
            if "btn" in tags:
                return self.optimise()
            for t in tags:
                if t.startswith("eject_"):
                    return self.eject(t[6:])
        self.save_position()

    def load_position(self):
        w, h = round(W * S), round(self.h * S)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = sw - w - 24, 24 + round(240 * S)  # under the hardware monitor by default
        try:
            saved = json.loads(POS_FILE.read_text(encoding="utf-8"))
            x, y = saved["x"], saved["y"]
            self.on_top.set(saved.get("on_top", False))
        except (OSError, ValueError, KeyError):
            pass
        x, y = min(max(0, x), sw - w), min(max(0, y), sh - h)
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


if __name__ == "__main__":
    Disques().run()
