"""Optimisation page of the Widgets Bureau control centre (centre.py):
the PC boost and the drives tools. Also holds the shared look (colors, Bar, Button).

Left, Performances: live CPU, GPU and RAM, the power plan in use, the boost
(widgets/optimise.py: max performance plan, heavy background apps slowed, idle
RAM freed; a second click puts everything back) and the apps using the most.
Right, Disques et USB: every drive with its space and live speed, safe eject
for USB drives, and the drive optimisation (widgets/stockage.py: old temp files,
Windows TRIM / defrag) with its options. Bottom: a log of what was done.

The boost state is shared with the desktop widgets (same file), so the
monitor card and this app always agree.

Light on the PC: measures run in one background thread (CPU, GPU, RAM every
second; apps list, drive space and boost state every 3 s; power plan every 30 s),
only while the page is shown and the window not minimised, and the screen only
redraws what changed.

    python widgets/app/optimisation.py      (the page alone, for tests)
"""
import ctypes
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psutil  # noqa: E402

import optimise  # noqa: E402
import sources  # noqa: E402
import stockage  # noqa: E402

try:
    import win32pdh
except ImportError:
    win32pdh = None

FAST, SLOW, PLAN = 1.0, 3.0, 30.0  # seconds between measures (see the docstring)

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    S = ctypes.windll.user32.GetDpiForSystem() / 96
except (AttributeError, OSError):
    S = 1.0

BG = "#0e0f13"
SIDE = "#13141a"
CARD = "#17181e"
TILE = "#202128"
TRACK = "#32343d"
ACCENT = "#7c5cff"
ACCENT_HI = "#9479ff"
VALUE = "#f2f3f5"
LABEL = "#8e9198"
GREEN = "#30a46c"
ORANGE = "#f5a524"
RED = "#e5484d"
FONT = "Segoe UI"


def px(n):
    return round(n * S)


def level_color(pct):
    return RED if pct >= 90 else ORANGE if pct >= 75 else ACCENT


def size(n):
    g = n / 1024**3
    return f"{g / 1024:.2f} To" if g >= 1000 else f"{g:.0f} Go" if g >= 10 else f"{g:.1f} Go"


def speed(n):
    m = n / 1024**2
    return f"{m:.0f}" if m >= 10 else f"{m:.1f}"


class Gpu:
    """Sum of the 3D engine load over all processes, like Task Manager."""

    def __init__(self):
        self.query = None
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


class TopApps:
    """CPU and private RAM of every process in one cheap call (Windows "Process V2"
    counters, about 6 ms), grouped by app name. Reading each process through psutil
    would cost over a second of CPU each time."""

    def __init__(self):
        self.query = None
        self.ncpu = psutil.cpu_count() or 1
        if win32pdh is None:
            return
        try:
            self.query = win32pdh.OpenQuery()
            self.cpu = win32pdh.AddEnglishCounter(self.query, r"\Process V2(*)\% Processor Time")
            self.ram = win32pdh.AddEnglishCounter(self.query, r"\Process V2(*)\Working Set - Private")
            win32pdh.CollectQueryData(self.query)
        except Exception:
            self.query = None

    def top(self, n=6):
        """[(name, (cpu %, ram bytes)), ...] sorted by CPU then RAM."""
        if self.query is None:
            return []
        try:
            win32pdh.CollectQueryData(self.query)
            cpu = win32pdh.GetFormattedCounterArray(self.cpu, win32pdh.PDH_FMT_DOUBLE | win32pdh.PDH_FMT_NOCAP100)
            ram = win32pdh.GetFormattedCounterArray(self.ram, win32pdh.PDH_FMT_LARGE)
        except Exception:
            return []
        usage = {}
        for inst, v in cpu.items():
            name = inst.rsplit(":", 1)[0]
            if name.lower() in ("_total", "idle", "system", "memory compression"):
                continue
            u = usage.setdefault(name, [0.0, 0])
            u[0] += v / self.ncpu
            u[1] += ram.get(inst, 0)
        return sorted(usage.items(), key=lambda kv: (round(kv[1][0], 1), kv[1][1]), reverse=True)[:n]


# ---------------------------------------------------------------- small widgets

class Bar(tk.Canvas):
    def __init__(self, parent, bg=TILE, height=6):
        super().__init__(parent, height=px(height), bg=bg, highlightthickness=0)
        self.pct, self.color = 0.0, ACCENT
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, pct, color=None):
        pct = max(0.0, min(100.0, pct or 0.0))
        color = color or level_color(pct)
        if abs(pct - self.pct) < 0.5 and color == self.color:
            return  # nothing visible changed, skip the redraw
        self.pct, self.color = pct, color
        self.draw()

    def draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("all")
        r = h / 2
        self.create_rectangle(r, 0, w - r, h, fill=TRACK, width=0)
        self.create_oval(0, 0, h, h, fill=TRACK, width=0)
        self.create_oval(w - h, 0, w, h, fill=TRACK, width=0)
        end = max(h, w * self.pct / 100)
        self.create_rectangle(r, 0, end - r, h, fill=self.color, width=0)
        self.create_oval(0, 0, h, h, fill=self.color, width=0)
        self.create_oval(end - h, 0, end, h, fill=self.color, width=0)


class Button(tk.Label):
    """Flat button with hover, that can be disabled."""

    def __init__(self, parent, text, command, bg=ACCENT, hover=ACCENT_HI, fg=VALUE, font_size=10,
                 padx=16, pady=8):
        super().__init__(parent, text=text, bg=bg, fg=fg, font=(FONT + " Semibold", font_size),
                         padx=px(padx), pady=px(pady), cursor="hand2")
        self.base, self.hover, self.command, self.enabled = bg, hover, command, True
        self.bind("<Enter>", lambda e: self.enabled and self.config(bg=self.hover))
        self.bind("<Leave>", lambda e: self.config(bg=self.base))
        self.bind("<Button-1>", lambda e: self.enabled and self.command())

    def style(self, text=None, bg=None, hover=None, enabled=True):
        if bg:
            self.base = bg
        if hover:
            self.hover = hover
        self.enabled = enabled
        self.config(text=text or self.cget("text"), bg=self.base, fg=VALUE if enabled else LABEL,
                    cursor="hand2" if enabled else "arrow")


def card(parent, title):
    frame = tk.Frame(parent, bg=CARD, padx=px(18), pady=px(14))
    tk.Label(frame, text=title, bg=CARD, fg=VALUE, font=(FONT + " Semibold", 13)).pack(anchor="w")
    return frame


def check(parent, text, var):
    return tk.Checkbutton(parent, text=text, variable=var, bg=CARD, fg=VALUE, selectcolor=TILE,
                          activebackground=CARD, activeforeground=VALUE, font=(FONT, 9),
                          highlightthickness=0, bd=0, cursor="hand2")


# ---------------------------------------------------------------- the app

class OptimisationPage:
    """Builds into `parent` (a frame). The centre sets `shown` when the page is on screen."""

    def __init__(self, parent):
        self.parent = parent
        self.root = parent.winfo_toplevel()
        self.shown = False

        self.events = queue.Queue()  # (kind, payload) from worker threads
        self.snap = {}  # latest measures from the sampler thread
        self.busy = set()  # "boost", "disks", "eject"
        self.last_fg = None
        self.drive_letters = []
        self.drive_rows = {}
        self.visible = True  # False while minimised: the sampler then sleeps

        self.build()
        if optimise.is_active():
            self.log("Le boost est déjà actif (lancé ici ou depuis le widget).")
        threading.Thread(target=self.sampler, daemon=True).start()
        self.root.after(300, self.tick)

    # ------------------------------------------------------------ layout

    def build(self):
        root = self.parent
        head = tk.Frame(root, bg=BG, padx=px(22), pady=px(14))
        head.pack(fill="x")
        tk.Label(head, text="Optimisation", bg=BG, fg=VALUE, font=(FONT + " Semibold", 18)).pack(side="left")
        self.plan_lbl = tk.Label(head, text="", bg=BG, fg=LABEL, font=(FONT, 9))
        self.plan_lbl.pack(side="right")

        # ---- bottom: log
        logf = tk.Frame(root, bg=BG, padx=px(22), pady=px(12))
        logf.pack(side="bottom", fill="x")
        tk.Label(logf, text="Journal", bg=BG, fg=LABEL, font=(FONT, 9)).pack(anchor="w")
        self.logbox = tk.Text(logf, height=4, bg=CARD, fg=VALUE, font=("Consolas", 9), bd=0,
                              padx=px(10), pady=px(6), highlightthickness=0, state="disabled", wrap="word")
        self.logbox.pack(fill="x")

        body = tk.Frame(root, bg=BG, padx=px(22))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, uniform="c")
        body.columnconfigure(1, weight=1, uniform="c")
        body.rowconfigure(0, weight=1)

        # ---- left: performances
        left = card(body, "Performances")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, px(10)))
        self.gauges = {}
        for key, name in (("cpu", "CPU"), ("gpu", "GPU"), ("ram", "RAM"), ("temp", "Températures")):
            box = tk.Frame(left, bg=TILE, padx=px(14), pady=px(10))
            box.pack(fill="x", pady=(px(10), 0))
            top = tk.Frame(box, bg=TILE)
            top.pack(fill="x")
            tk.Label(top, text=name, bg=TILE, fg=LABEL, font=(FONT, 9)).pack(side="left")
            detail = tk.Label(top, text="", bg=TILE, fg=LABEL, font=(FONT, 9))
            detail.pack(side="right")
            value = tk.Label(box, text="…", bg=TILE, fg=VALUE, font=(FONT + " Semibold", 16))
            value.pack(anchor="w")
            bar = Bar(box)
            bar.pack(fill="x", pady=(px(4), 0))
            self.gauges[key] = (value, detail, bar)

        row = tk.Frame(left, bg=CARD)
        row.pack(fill="x", pady=(px(14), 0))
        self.boost_btn = Button(row, "⚡  Optimiser CPU · GPU · RAM", self.toggle_boost, font_size=11)
        self.boost_btn.pack(side="left")
        self.boost_lbl = tk.Label(row, text="", bg=CARD, fg=LABEL, font=(FONT, 9), justify="left")
        self.boost_lbl.pack(side="left", padx=px(12))
        note = tk.Label(left, text="Mode performances maximales, applis lourdes en arrière-plan freinées, "
                                   "RAM des applis inactives libérée. Un second clic remet tout comme avant.",
                        bg=CARD, fg=LABEL, font=(FONT, 8), wraplength=px(360), justify="left")
        note.pack(anchor="w", fill="x", pady=(px(6), 0))
        note.bind("<Configure>", lambda e: note.config(wraplength=max(px(200), e.width - px(4))))

        tk.Label(left, text="Ce qui consomme le plus", bg=CARD, fg=VALUE,
                 font=(FONT + " Semibold", 10)).pack(anchor="w", pady=(px(14), px(4)))
        table = tk.Frame(left, bg=CARD)
        table.pack(fill="x")
        table.columnconfigure(0, weight=1)
        for c, t in enumerate(("Application", "CPU", "RAM")):
            tk.Label(table, text=t, bg=CARD, fg=LABEL, font=(FONT, 8),
                     anchor="w" if c == 0 else "e").grid(row=0, column=c, sticky="ew", padx=(0, px(10)))
        self.top_rows = []
        for r in range(6):
            cells = [tk.Label(table, text="", bg=CARD, fg=VALUE, font=(FONT, 9),
                              anchor="w" if c == 0 else "e", width=0 if c == 0 else 8)
                     for c in range(3)]
            for c, cell in enumerate(cells):
                cell.grid(row=r + 1, column=c, sticky="ew", padx=(0, px(10)))
            self.top_rows.append(cells)

        # ---- right: drives
        right = card(body, "Disques et USB")
        right.grid(row=0, column=1, sticky="nsew", padx=(px(10), 0))
        self.drives_box = tk.Frame(right, bg=CARD)
        self.drives_box.pack(fill="x")
        tk.Label(right, text="Optimiser les disques", bg=CARD, fg=VALUE,
                 font=(FONT + " Semibold", 10)).pack(anchor="w", pady=(px(14), px(2)))
        self.opt_clean = tk.BooleanVar(value=True)
        self.opt_trim = tk.BooleanVar(value=True)
        self.opt_usb = tk.BooleanVar(value=True)
        check(right, "Supprimer les fichiers temporaires de plus d'un jour", self.opt_clean).pack(anchor="w")
        check(right, "TRIM des SSD et défragmentation (outil Windows)",
              self.opt_trim).pack(anchor="w")
        check(right, "Inclure les disques USB (long sur les gros disques)", self.opt_usb).pack(anchor="w")
        row = tk.Frame(right, bg=CARD)
        row.pack(fill="x", pady=(px(10), 0))
        self.disk_btn = Button(row, "⚡  Optimiser les disques", self.optimise_disks, font_size=11)
        self.disk_btn.pack(side="left")
        self.disk_lbl = tk.Label(row, text="", bg=CARD, fg=LABEL, font=(FONT, 9),
                                 wraplength=px(260), justify="left")
        self.disk_lbl.pack(side="left", padx=px(12))

    def build_drives(self, drives):
        for w in self.drives_box.winfo_children():
            w.destroy()
        self.drive_rows = {}
        if not drives:
            tk.Label(self.drives_box, text="Aucun disque trouvé", bg=CARD, fg=LABEL).pack(anchor="w")
        for d in drives:
            box = tk.Frame(self.drives_box, bg=TILE, padx=px(14), pady=px(8))
            box.pack(fill="x", pady=(px(10), 0))
            top = tk.Frame(box, bg=TILE)
            top.pack(fill="x")
            chip = tk.Label(top, text=" USB " if d["usb"] else (" SSD " if "SSD" in d["kind"] else " HDD "),
                            bg=ACCENT if d["usb"] else TRACK, fg=VALUE, font=(FONT + " Semibold", 7))
            chip.pack(side="left")
            tk.Label(top, text=f"  {d['letter']}:  {d['name']}", bg=TILE, fg=VALUE,
                     font=(FONT + " Semibold", 10)).pack(side="left")
            tk.Label(top, text=f"  {d['kind']}", bg=TILE, fg=LABEL, font=(FONT, 8)).pack(side="left")
            if d["usb"]:
                Button(top, "⏏ Éjecter", lambda L=d["letter"]: self.eject(L), bg=TRACK, hover=ACCENT,
                       font_size=8, padx=8, pady=1).pack(side="right")
            mid = tk.Frame(box, bg=TILE)
            mid.pack(fill="x", pady=(px(4), 0))
            space = tk.Label(mid, text="", bg=TILE, fg=VALUE, font=(FONT, 9))
            space.pack(side="left")
            io = tk.Label(mid, text="", bg=TILE, fg=LABEL, font=(FONT, 8))
            io.pack(side="right")
            bar = Bar(box)
            bar.pack(fill="x", pady=(px(4), 0))
            self.drive_rows[d["letter"]] = (space, io, bar)

    # ------------------------------------------------------------ measures (thread)

    def sampler(self):
        gpu = Gpu()
        apps = TopApps()
        psutil.cpu_percent(None)
        io_prev, t_prev = stockage.io_by_disk(), time.monotonic()
        plan_at, slow_at = 0.0, 0.0
        me = psutil.Process().pid
        first = True
        while True:
            if not first:
                time.sleep(FAST)
            first = False
            if not self.visible:
                continue  # minimised: measure nothing
            snap = dict(self.snap)
            now = time.monotonic()
            slow = now - slow_at >= SLOW
            if slow:
                slow_at = now
            snap["cpu"] = psutil.cpu_percent(None)
            try:
                snap["freq"] = psutil.cpu_freq().current
            except Exception:
                snap["freq"] = None
            snap["gpu"] = gpu.percent()
            snap["ram"] = psutil.virtual_memory()
            try:  # LibreHardwareMonitor's local web server (started hidden with Windows)
                snap["temps"] = sources.temperatures()
            except Exception:
                snap["temps"] = None
            fg = optimise.foreground_pid()
            if fg and fg != me:
                self.last_fg = fg

            io_now = stockage.io_by_disk()
            dt = max(now - t_prev, 0.001)
            snap["io"] = {n: (speed((r - io_prev.get(n, (r, w))[0]) / dt),
                              speed((w - io_prev.get(n, (r, w))[1]) / dt)) for n, (r, w) in io_now.items()}
            io_prev, t_prev = io_now, now
            self.snap = dict(snap)  # fast measures on screen at once
            if slow:
                try:
                    snap["drives"] = stockage.drives()
                except Exception:
                    pass
                snap["boost"] = optimise.is_active()

            if slow:  # the apps using the most, grouped by name
                snap["top"] = apps.top()

            if now - plan_at >= PLAN:
                plan_at = now
                try:
                    plans = optimise.plans()
                    snap["plan"] = plans.get(optimise.active_plan(), "")
                except Exception:
                    pass
            self.snap = snap

    # ------------------------------------------------------------ UI loop

    def text(self, label, value, **kw):
        """Change a label only when its text changes (no needless redraw)."""
        if label.cget("text") != value:
            label.config(text=value, **kw)

    def tick(self):
        self.visible = self.shown and self.root.state() != "iconic"
        if not self.visible:
            self.root.after(1000, self.tick)
            return
        s = self.snap
        if "cpu" in s:
            v, d, b = self.gauges["cpu"]
            self.text(v, f"{s['cpu']:.0f} %")
            self.text(d, f"{s['freq'] / 1000:.2f} GHz · {psutil.cpu_count()} cœurs" if s.get("freq") else "")
            b.set(s["cpu"])
            v, d, b = self.gauges["gpu"]
            self.text(v, "n/d" if s["gpu"] is None else f"{s['gpu']:.0f} %")
            self.text(d, "moteur 3D")
            b.set(s["gpu"] or 0)
            m = s["ram"]
            v, d, b = self.gauges["ram"]
            self.text(v, f"{m.used / 1024**3:.1f} / {m.total / 1024**3:.1f} Go")
            self.text(d, f"{m.percent:.0f} % · {m.available / 1024**3:.1f} Go libres")
            b.set(m.percent)
            t = s.get("temps")
            v, d, b = self.gauges["temp"]
            if t and t.get("cpu") is not None:
                self.text(v, f"CPU {t['cpu']:.0f} °C")
                self.text(d, f"SSD {t['disk']:.0f} °C" if t.get("disk") is not None else "")
                b.set(t["cpu"], RED if t["cpu"] >= 90 else ORANGE if t["cpu"] >= 75 else None)
            else:
                self.text(v, "n/d")
                self.text(d, "LibreHardwareMonitor ne répond pas")
                b.set(0)
        for i, cells in enumerate(self.top_rows):
            item = (s.get("top") or [])[i:i + 1]
            if item:
                name, (cpu, rss) = item[0]
                vals = (name[:32], f"{cpu:.1f} %", f"{rss / 1024**2:.0f} Mo")
            else:
                vals = ("", "", "")
            for cell, val in zip(cells, vals):
                self.text(cell, val)
        if s.get("plan"):
            self.text(self.plan_lbl, f"Mode d'alimentation : {s['plan']}")

        drives = s.get("drives")
        if drives is not None:
            letters = [d["letter"] for d in drives]
            if letters != self.drive_letters:
                if self.drive_letters:
                    gone = set(self.drive_letters) - set(letters)
                    new = set(letters) - set(self.drive_letters)
                    if new:
                        self.log("Branché : " + ", ".join(f"{x}:" for x in sorted(new)))
                    if gone:
                        self.log("Débranché : " + ", ".join(f"{x}:" for x in sorted(gone)))
                self.drive_letters = letters
                self.build_drives(drives)
            for d in drives:
                space, io, bar = self.drive_rows.get(d["letter"], (None, None, None))
                if space is None:
                    continue
                self.text(space, f"{size(d['used'])} / {size(d['total'])}  ·  {size(d['free'])} libres")
                r_w = (s.get("io") or {}).get(d["num"])
                self.text(io, f"lecture {r_w[0]} · écriture {r_w[1]} Mo/s" if r_w else "")
                bar.set(d["percent"])

        self.show_buttons()
        while not self.events.empty():
            kind, payload = self.events.get()
            if kind == "log":
                self.log(payload)
            elif kind == "status":
                self.disk_lbl.config(text=payload)
            elif kind == "done":
                self.busy.discard(payload)
                if payload == "boost":  # show the new state now, not at the next slow measure
                    self.snap = {**self.snap, "boost": optimise.is_active()}
        self.root.after(1000, self.tick)

    def show_buttons(self):
        boosted = self.snap.get("boost", False)
        state = (boosted, frozenset(self.busy))
        if state == getattr(self, "_buttons", None):
            return
        self._buttons = state
        if "boost" in self.busy:
            self.boost_btn.style("En cours…", bg=TRACK, enabled=False)
        elif boosted:
            self.boost_btn.style("↺  Annuler l'optimisation", bg=GREEN, hover="#3fbf82")
            self.boost_lbl.config(text="Boost actif", fg=GREEN)
        else:
            self.boost_btn.style("⚡  Optimiser CPU · GPU · RAM", bg=ACCENT, hover=ACCENT_HI)
            self.boost_lbl.config(text="", fg=LABEL)
        if "disks" in self.busy or "eject" in self.busy:
            self.disk_btn.style("En cours…", bg=TRACK, enabled=False)
        else:
            self.disk_btn.style("⚡  Optimiser les disques", bg=ACCENT, hover=ACCENT_HI)

    def log(self, text):
        self.logbox.config(state="normal")
        self.logbox.insert("end", time.strftime("%H:%M:%S  ") + text + "\n")
        self.logbox.see("end")
        self.logbox.config(state="disabled")

    # ------------------------------------------------------------ actions

    def background(self, kind, job):
        """Run job() off the UI thread; its return text goes to the log."""
        if kind in self.busy:
            return
        self.busy.add(kind)
        self.show_buttons()

        def work():
            try:
                text = job()
            except Exception as exc:  # never let the app die on it
                text = f"Échec : {exc}"
            self.events.put(("log", text))
            self.events.put(("done", kind))
        threading.Thread(target=work, daemon=True).start()

    def toggle_boost(self):
        if optimise.is_active():
            self.log("Remise des réglages…")
            self.background("boost", lambda: optimise.restore()["text"] + ".")
        else:
            self.log("Optimisation CPU, GPU, RAM…")

            def job():
                res = optimise.boost(self.last_fg)
                slowed = f" Freinées : {', '.join(res['slowed'])}." if res["slowed"] else ""
                return res["text"] + "." + slowed
            self.background("boost", job)

    def optimise_disks(self):
        clean, trim, usb = self.opt_clean.get(), self.opt_trim.get(), self.opt_usb.get()
        if not clean and not trim:
            self.log("Coche au moins une option pour optimiser les disques.")
            return
        if trim:
            self.log("L'optimisation Windows demande les droits administrateur : accepte la fenêtre de Windows.")

        def job():
            res = stockage.optimise(lambda t: self.events.put(("status", t)), clean=clean, trim=trim, usb=usb)
            self.events.put(("status", ""))
            return res["text"][:1].upper() + res["text"][1:] + "."
        self.background("disks", job)

    def eject(self, letter):
        self.log(f"Éjection de {letter}:…")
        self.background("eject", lambda: stockage.eject(letter)["text"] + ".")



if __name__ == "__main__":
    win = tk.Tk()
    win.configure(bg=BG)
    win.geometry(f"{px(1060)}x{px(800)}")
    page = OptimisationPage(win)
    page.shown = True
    win.mainloop()
