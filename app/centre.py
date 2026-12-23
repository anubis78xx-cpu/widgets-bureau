"""Widgets Bureau control centre: one window to choose the desktop widgets.

Page "Widgets": a card per widget (preview, description, on/off switch). A widget
switched off is stopped and never started again, not even with Windows; a widget
switched on starts at once and at every logon. The choice lives in centre.json.
Page "Optimisation": the PC boost and the drives tools (optimisation.py).
Page "Réglages": start with Windows, weather city of the bubble, stop or restart.

Light on the PC: every widget is its own small process, so a widget switched off
costs nothing; this window only watches the widgets it started (no system scan
after the first one) and closing it ends it, the widgets keep running.
"""
import ctypes
import json
import math
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path

import psutil

from optimisation import (ACCENT, ACCENT_HI, BG, CARD, FONT, GREEN, LABEL, ORANGE, SIDE, TILE, TRACK,
                          VALUE, Button, OptimisationPage, px)
import optimise  # noqa: E402  (path set by optimisation)

NO_WINDOW = 0x08000000
MAX_W = px(1720)  # content width cap on big screens

# mode, name, description: the order of the cards
WIDGETS = [
    ("moniteur", "Moniteur matériel", "CPU, GPU, RAM et réseau en direct, avec le bouton Optimiser."),
    ("disques", "Disques et USB", "Place et vitesse de chaque disque, éjection des clés USB, optimisation."),
    ("ile", "La bulle", "En haut de l'écran : l'heure, la musique, le calendrier, la météo, les contrôles (volume, luminosité, Wi-Fi, Bluetooth) et ce que fait Claude Code."),
    ("dock", "Volet latéral", "Tes logiciels au bord de l'écran, le volet sort quand la souris le touche."),
    ("flottante", "Barre flottante", "À la place de la barre des tâches : tes applis dans un petit rectangle en bas, "
                                     "les logiciels en arrière-plan et les notifications à droite."),
    ("barre", "Barre des tâches", "Se cache toute seule, volume à la molette, titres de l'Explorateur plus courts."),
    ("alttab", "Alt+Tab", "Le sélecteur de fenêtres avec de vrais aperçus."),
    ("journee", "Ma journée", "Tâches et rendez-vous du jour (organiseur en ligne et Outlook)."),
    ("mails", "Mails non lus", "Le nombre de mails non lus de chaque boîte Outlook, clic pour l'ouvrir."),
    ("reseau", "Réseau", "Débit, ping, VPN activé ou non et l'adresse vue d'internet."),
    ("majs", "Mises à jour", "Les logiciels qui ont une mise à jour, clic pour la lancer."),
    ("pensebete", "Pense-bête", "Une note à taper sur le bureau, enregistrée toute seule. Un autre programme peut y ajouter une ligne."),
]

# The cards of the "Mes widgets" page: the taskbar process is shown as three cards, one per
# tweak, each switched on its own (barre.json); the process runs while one of them is on.
BARRE_CARDS = {  # card key: (taskbar option, name, description)
    "barre_masquer": ("masquer", "Barre qui se cache",
                      "La barre des tâches se cache quand une fenêtre l'agrandit ou la touche."),
    "barre_volume": ("volume", "Volume à la molette",
                     "La molette sur la barre des tâches règle le son, le clic molette le coupe."),
    "barre_titres": ("titres", "Titres courts",
                     "Enlève « - Explorateur de fichiers » du titre des dossiers ouverts."),
}
INFO = ("journee", "mails", "reseau", "majs", "pensebete")  # cards that can live in the bubble
CARDS = []  # (card key, process mode, taskbar option or None, name, description)
for _m, _n, _d in WIDGETS:
    if _m == "barre":
        CARDS += [(k, "barre", opt, name, desc) for k, (opt, name, desc) in BARRE_CARDS.items()]
    else:
        CARDS.append((_m, _m, None, _n, _d))


# ---------------------------------------------------------------- previews

def _rr(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def _screen(cv, x, y, w, h):
    _rr(cv, x, y, x + w, y + h, px(10), fill="#231b42", outline="")  # a desktop, in small


def preview(cv, mode, x, y, w, h):
    a, v, t = ACCENT, VALUE, TRACK
    if mode == "moniteur":
        _rr(cv, x, y, x + w, y + h, px(12), fill=TILE, outline="")
        for i, pct in enumerate((0.55, 0.3, 0.7, 0.6)):
            yy = y + px(16) + i * px(19)
            if i == 3:  # temperature: a small thermometer
                cv.create_line(x + px(17), yy - px(7), x + px(17), yy + px(1), fill=a, width=px(2.5),
                               capstyle="round")
                cv.create_oval(x + px(14), yy, x + px(20), yy + px(6), outline=a, width=px(1.5))
            else:
                cv.create_rectangle(x + px(12), yy - px(6), x + px(22), yy + px(4), outline=a, width=px(1.5))
            cv.create_line(x + px(30), yy, x + w - px(12), yy, fill=t, width=px(4), capstyle="round")
            cv.create_line(x + px(30), yy, x + px(30) + (w - px(42)) * pct, yy, fill=a, width=px(4),
                           capstyle="round")
    elif mode == "disques":
        _rr(cv, x, y, x + w, y + h, px(12), fill=TILE, outline="")
        for i, pct in enumerate((0.7, 0.15, 0.4)):
            yy = y + px(18) + i * px(22)
            for dy in (-4, 0, 4):
                cv.create_oval(x + px(11), yy + px(dy) - px(2), x + px(23), yy + px(dy) + px(2), outline=a)
            cv.create_line(x + px(30), yy, x + w - px(12), yy, fill=t, width=px(4), capstyle="round")
            cv.create_line(x + px(30), yy, x + px(30) + (w - px(42)) * pct, yy, fill=a, width=px(4),
                           capstyle="round")
    elif mode == "ile":
        _screen(cv, x, y, w, h)
        cx = x + w / 2
        _rr(cv, cx - px(40), y + px(8), cx + px(40), y + px(28), px(10), fill="#0b0b10", outline="")
        cv.create_oval(cx - px(34), y + px(12), cx - px(22), y + px(24), fill=a, outline="")
        for i, hh in enumerate((4, 7, 5, 8, 4)):
            xx = cx + px(6) + i * px(6)
            cv.create_line(xx, y + px(18) - px(hh), xx, y + px(18) + px(hh), fill=v, width=px(2), capstyle="round")
    elif mode == "dock":
        _screen(cv, x, y, w, h)
        _rr(cv, x + w - px(26), y + px(10), x + w - px(6), y + h - px(10), px(8), fill="#0b0b10", outline="")
        for i, c in enumerate((a, "#30a46c", "#f5a524", "#e5484d")):
            yy = y + px(16) + i * px(16)
            _rr(cv, x + w - px(22), yy, x + w - px(10), yy + px(12), px(4), fill=c, outline="")
    elif mode == "flottante":
        _screen(cv, x, y, w, h)
        cx, by = x + w / 2, y + h - px(10)
        _rr(cv, cx - px(46), by - px(18), cx + px(46), by, px(8), fill="#0b0b10", outline="")
        for i, c in enumerate((a, "#f5a524", "#30a46c", "#3b82f6", "#e5484d")):
            xx = cx - px(38) + i * px(16)
            _rr(cv, xx, by - px(14), xx + px(11), by - px(4), px(3), fill=c, outline="")
        _rr(cv, x + w - px(34), by - px(18), x + w - px(6), by, px(8), fill="#0b0b10", outline="")
        cv.create_oval(x + w - px(26), by - px(12), x + w - px(19), by - px(5), fill=v, outline="")
    elif mode in ("journee", "mails", "reseau", "majs", "pensebete"):
        _rr(cv, x, y, x + w, y + h, px(12), fill=TILE, outline="")
        if mode == "pensebete":
            _rr(cv, x + px(12), y + px(14), x + w - px(12), y + h - px(14), px(8), fill="#2b2c34", outline="")
            for i, ww in enumerate((0.8, 0.6, 0.7, 0.4)):
                yy = y + px(28) + i * px(16)
                cv.create_line(x + px(22), yy, x + px(22) + (w - px(44)) * ww, yy, fill=t, width=px(3),
                               capstyle="round")
        else:
            for i in range(3):
                yy = y + px(14) + i * px(32)
                _rr(cv, x + px(10), yy, x + w - px(10), yy + px(26), px(7), fill="#2b2c34", outline="")
                c = a if mode != "majs" else "#f5a524"
                if mode == "journee" and i == 1:
                    c = "#e5484d"
                if mode == "reseau" and i == 2:
                    c = "#30a46c"
                cv.create_oval(x + px(18), yy + px(9), x + px(26), yy + px(17), fill=c, outline="")
                cv.create_line(x + px(34), yy + px(13), x + w - px(22) - i * px(10), yy + px(13), fill=t,
                               width=px(3), capstyle="round")
    elif mode == "barre_volume":
        _screen(cv, x, y, w, h)
        cv.create_rectangle(x, y + h - px(16), x + w, y + h, fill="#0b0b10", outline="")
        cx, cy = x + w / 2, y + h / 2 - px(8)
        cv.create_polygon(cx - px(22), cy - px(6), cx - px(14), cy - px(6), cx - px(4), cy - px(14),
                          cx - px(4), cy + px(14), cx - px(14), cy + px(6), cx - px(22), cy + px(6), fill=v)
        for i, r in enumerate((8, 15, 22)):
            cv.create_arc(cx - px(r) + px(2), cy - px(r), cx + px(r) + px(2), cy + px(r), start=-45, extent=90,
                          style="arc", outline=a if i < 2 else t, width=px(2))
    elif mode == "barre_titres":
        _screen(cv, x, y, w, h)
        _rr(cv, x + px(12), y + px(22), x + w - px(12), y + h - px(22), px(6), fill="#2b2c34", outline="")
        cv.create_rectangle(x + px(12), y + px(22), x + w - px(12), y + px(36), fill="#3a2f6b", outline="")
        cv.create_line(x + px(20), y + px(29), x + px(52), y + px(29), fill=v, width=px(3), capstyle="round")
        cv.create_line(x + px(58), y + px(29), x + w - px(36), y + px(29), fill=t, width=px(3),
                       dash=(px(3), px(3)))
        for i in range(3):
            yy = y + px(46) + i * px(12)
            cv.create_line(x + px(20), yy, x + w - px(30) - i * px(10), yy, fill=t, width=px(3), capstyle="round")
    elif mode in ("barre", "barre_masquer"):
        _screen(cv, x, y, w, h)
        cv.create_rectangle(x, y + h - px(16), x + w, y + h, fill="#0b0b10", outline="")
        for i in range(5):
            xx = x + w / 2 - px(30) + i * px(13)
            _rr(cv, xx, y + h - px(13), xx + px(10), y + h - px(3), px(3), fill=a if i == 2 else t, outline="")
        cv.create_line(x + w / 2, y + px(16), x + w / 2, y + h - px(24), fill=v, width=px(2), arrow="last",
                       arrowshape=(px(6), px(7), px(3)))
    elif mode == "alttab":
        _screen(cv, x, y, w, h)
        for i in range(3):
            xx = x + px(10) + i * (w - px(20)) / 3
            ww = (w - px(20)) / 3 - px(6)
            sel = i == 1
            _rr(cv, xx, y + px(22), xx + ww, y + h - px(22), px(6), fill="#2b2c34" if not sel else "#3a2f6b",
                outline=a if sel else "", width=px(2))
            cv.create_rectangle(xx + px(4), y + px(27), xx + ww - px(4), y + px(31), fill=t, outline="")


# ---------------------------------------------------------------- switch

class Switch:
    """On/off switch drawn on a canvas, with a short slide."""

    def __init__(self, cv, x, y, on, command):
        self.cv, self.x, self.y, self.on, self.command = cv, x, y, on, command
        self.w, self.h = px(46), px(26)
        self.tag = f"sw{id(self)}"
        self.pos = 1.0 if on else 0.0
        self.draw()
        cv.tag_bind(self.tag, "<Button-1>", lambda e: self.command())
        cv.tag_bind(self.tag, "<Enter>", lambda e: cv.config(cursor="hand2"))
        cv.tag_bind(self.tag, "<Leave>", lambda e: cv.config(cursor=""))

    def draw(self):
        cv, x, y, w, h = self.cv, self.x, self.y, self.w, self.h
        cv.delete(self.tag)
        fill = ACCENT if self.pos > 0.5 else TRACK
        r = h / 2
        cv.create_oval(x, y, x + h, y + h, fill=fill, outline="", tags=self.tag)
        cv.create_oval(x + w - h, y, x + w, y + h, fill=fill, outline="", tags=self.tag)
        cv.create_rectangle(x + r, y, x + w - r, y + h, fill=fill, outline="", tags=self.tag)
        kx = x + px(3) + (w - h) * self.pos
        cv.create_oval(kx, y + px(3), kx + h - px(6), y + h - px(3), fill=VALUE, outline="", tags=self.tag)

    def set(self, on):
        self.on = on
        target = 1.0 if on else 0.0

        def step():
            self.pos += (target - self.pos) * 0.5
            if abs(target - self.pos) < 0.03:
                self.pos = target
            self.draw()
            if self.pos != target:
                self.cv.after(16, step)
        step()


# ---------------------------------------------------------------- processes

class Runner:
    """Starts and stops the widgets. Only watches the processes it knows: one scan
    at startup adopts the widgets already running, then no more system scans."""

    def __init__(self, command, on_stop=None):
        self.command, self.on_stop = command, on_stop
        self.procs = {m: [] for m, _n, _d in WIDGETS}
        self.ready = threading.Event()
        threading.Thread(target=self.scan, daemon=True).start()

    def scan(self):
        for p in psutil.process_iter(["cmdline"]):
            try:
                args = [a.lower() for a in p.info["cmdline"] or []]
            except psutil.Error:
                continue
            line = " ".join(args)
            if p.pid == psutil.Process().pid or not ("widgets_bureau" in line or "widgetsbureau" in line
                                                     or "\\widgets\\" in line):
                continue
            for m in self.procs:
                if f"--{m}" in args or line.endswith(f"\\{m}\\{m}.pyw") or line.endswith(f"\\{m}.pyw"):
                    self.procs[m].append(p)
        self.ready.set()

    def running(self, mode):
        alive = []
        for p in self.procs[mode]:
            try:
                if p.is_running() and p.status() != psutil.STATUS_ZOMBIE:
                    alive.append(p)
            except psutil.Error:
                pass
        self.procs[mode] = alive
        return bool(alive)

    def start(self, mode):
        if self.running(mode):
            return
        p = subprocess.Popen(self.command(mode), close_fds=True)
        self.procs[mode] = [psutil.Process(p.pid)]

    def stop(self, mode):
        for p in self.procs[mode]:
            try:
                for c in p.children(recursive=True):  # the one-file .exe runs as two processes
                    c.terminate()
                p.terminate()
            except psutil.Error:
                pass
        self.procs[mode] = []
        if mode == "flottante":
            from commun import show_taskbar
            show_taskbar()  # it hid the Windows taskbar while it ran
        if self.on_stop:
            self.on_stop(mode)

    def memory(self):
        total = 0
        for m in self.procs:
            for p in self.procs[m]:
                try:
                    total += p.memory_info().private
                except psutil.Error:
                    pass
        return total


# ---------------------------------------------------------------- window

class Centre:
    def __init__(self, app):
        """`app` gives: TITLE, VERSION, command(mode), enabled() -> dict, save_enabled(dict),
        autostart() -> bool, set_autostart(bool), city() -> str, set_city(str), on_stop(mode), icon."""
        self.app = app
        try:  # its own taskbar identity, so the taskbar shows the logo, not Python's icon
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WidgetsBureau.Centre")
        except (AttributeError, OSError):
            pass
        self.root = tk.Tk()
        self.root.title(app.TITLE)
        self.root.configure(bg=BG)
        self.root.geometry(f"{px(1120)}x{px(780)}")
        self.root.minsize(px(1060), px(700))
        try:
            self.root.iconbitmap(default=str(app.icon))
        except (tk.TclError, AttributeError):
            pass
        try:  # big, sharp logo for the taskbar and Alt+Tab
            from PIL import Image, ImageTk
            logo = Image.open(Path(app.icon).with_name("logo.png"))
            self.window_icons = [ImageTk.PhotoImage(logo.resize((n, n), Image.LANCZOS)) for n in (256, 64, 32)]
            self.root.iconphoto(True, *self.window_icons)
        except Exception:
            pass
        self.enabled = app.enabled()
        self.runner = Runner(app.command, app.on_stop)
        self.cards = {}
        self.pages = {}
        self.nav = {}
        self.build()
        self.show("widgets")
        self.root.after(200, self.first_start)

    # ------------------------------------------------------------ layout

    def build(self):
        side = tk.Frame(self.root, bg=SIDE, width=px(220))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        logo = tk.Canvas(side, width=px(220), height=px(96), bg=SIDE, highlightthickness=0)
        logo.pack()
        try:  # the app logo (make_logo.py), scaled for the screen
            from PIL import Image, ImageTk
            img = Image.open(Path(self.app.icon).with_name("logo.png")).resize((px(44), px(44)), Image.LANCZOS)
            self.logo_img = ImageTk.PhotoImage(img)
            logo.create_image(px(20), px(48), image=self.logo_img, anchor="w")
        except Exception:
            _rr(logo, px(22), px(28), px(62), px(68), px(12), fill=ACCENT, outline="")
        logo.create_text(px(74), px(40), text="Widgets", anchor="w", fill=VALUE, font=(FONT + " Semibold", 14))
        logo.create_text(px(74), px(60), text="Bureau", anchor="w", fill=LABEL, font=(FONT, 10))

        for key, label, glyph in (("widgets", "Mes widgets", "◧"), ("optimisation", "Optimisation", "⚡"),
                                  ("reglages", "Réglages", "⚙")):
            item = tk.Label(side, text=f"  {glyph}   {label}", anchor="w", bg=SIDE, fg=LABEL,
                            font=(FONT + " Semibold", 11), padx=px(18), pady=px(10), cursor="hand2")
            item.pack(fill="x", padx=px(12), pady=px(2))
            item.bind("<Button-1>", lambda e, k=key: self.show(k))
            self.nav[key] = item
        tk.Label(side, text=f"Version {self.app.VERSION}", bg=SIDE, fg=TRACK, font=(FONT, 8)).pack(
            side="bottom", pady=px(14))

        self.content = tk.Frame(self.root, bg=BG)
        self.content.pack(side="left", fill="both", expand=True)
        self.pages["widgets"] = self.build_widgets()
        page, self.optim_inner = self.framed_page()
        self.optim = None  # built on first visit: nothing measured until then
        self.pages["optimisation"] = page
        self.pages["reglages"] = self.build_settings()

    def framed_page(self):
        """A page whose content keeps a comfortable width, centred, like Windows Settings:
        on a big screen nothing stretches across the whole window."""
        page = tk.Frame(self.content, bg=BG)
        inner = tk.Frame(page, bg=BG)

        def fit(e):
            inner.place(x=max(0, (e.width - min(e.width, MAX_W)) // 2), y=0,
                        width=min(e.width, MAX_W), height=e.height)
        page.bind("<Configure>", fit)
        return page, inner

    def build_widgets(self):
        page, inner = self.framed_page()
        head = tk.Frame(inner, bg=BG, padx=px(28), pady=px(18))
        head.pack(fill="x")
        tk.Label(head, text="Mes widgets", bg=BG, fg=VALUE, font=(FONT + " Semibold", 20)).pack(anchor="w")
        tk.Label(head, text="Active ceux que tu veux. Un widget désactivé ne se lance pas et ne consomme rien.",
                 bg=BG, fg=LABEL, font=(FONT, 10)).pack(anchor="w", pady=(px(2), 0))
        # hero banner: the essentials at a glance (NZXT CAM / PowerToys dashboard style)
        self.hero = tk.Canvas(inner, height=px(96), bg=BG, highlightthickness=0)
        self.hero.pack(fill="x", padx=px(28), pady=(0, px(14)))
        self.hero.bind("<Configure>", lambda e: self.draw_hero())
        self.hero_info = {}
        # the cards scroll with the mouse wheel when they do not all fit
        self.scroll = tk.Canvas(inner, bg=BG, highlightthickness=0)
        self.scroll.pack(fill="both", expand=True)
        self.grid = tk.Frame(self.scroll, bg=BG, padx=px(22))
        self.grid_win = self.scroll.create_window(0, 0, window=self.grid, anchor="nw")
        self.scroll.bind("<Configure>", self.on_grid_resize)
        self.grid.bind("<Configure>", lambda e: self.scroll.configure(scrollregion=self.scroll.bbox("all")))
        self.root.bind_all("<MouseWheel>", self.on_wheel, add="+")
        self.layout = None
        self.layout_job = None
        return page

    def draw_hero(self):
        cv = self.hero
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 10:
            return
        cv.delete("all")
        steps = 48  # soft violet glow from the left, drawn once per resize
        for i in range(steps):
            t = i / (steps - 1)
            c = tuple(round(a + (b - a) * t) for a, b in zip((58, 40, 140), (23, 24, 30)))
            x0 = w * i / steps
            cv.create_rectangle(x0, 0, w * (i + 1) / steps + 1, h, fill="#%02x%02x%02x" % c, width=0)
        r = px(18)  # round the corners: cover what lies outside each quarter circle
        for cx, cy, sx, sy in ((r, r, -1, -1), (w - r, r, 1, -1), (r, h - r, -1, 1), (w - r, h - r, 1, 1)):
            pts = [cx + sx * r, cy + sy * r]
            for j in range(13):
                a = math.pi / 2 * j / 12
                pts += [cx + sx * r * math.cos(a), cy + sy * r * math.sin(a)]
            cv.create_polygon(pts, fill=BG, outline=BG)
        info = self.hero_info
        chips = [("Widgets actifs", info.get("count", "…")), ("RAM utilisée", info.get("mem", "…")),
                 ("Boost", info.get("boost", "…")), ("Avec Windows", info.get("auto", "…"))]
        cw = (w - px(48)) / len(chips)
        for i, (label, value) in enumerate(chips):
            x = px(24) + i * cw
            cv.create_text(x, px(32), text=label.upper(), anchor="w", fill="#b8b0e8", font=(FONT, 8))
            cv.create_text(x, px(58), text=value, anchor="w", fill=VALUE, font=(FONT + " Semibold", 16))

    def on_wheel(self, e):
        if self.current == "widgets" and self.grid.winfo_height() > self.scroll.winfo_height():
            self.scroll.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def on_grid_resize(self, e):
        self.scroll.itemconfig(self.grid_win, width=e.width)
        if self.layout_job:
            self.root.after_cancel(self.layout_job)
        self.layout_job = self.root.after(60, lambda: self.layout_cards(e.width, e.height))

    def layout_cards(self, width, height):
        """2 columns in a normal window, 3 on a big one; cards grow in width and in
        height with the room, so a maximised window is filled, not left half empty."""
        avail = width - px(44)
        gap = px(12)
        cols = 3 if avail >= px(1230) else 2 if avail >= px(720) else 1
        rows = -(-len(CARDS) // cols)
        cw = int((avail - cols * gap) / cols)  # each card has gap/2 on both sides
        fill_h = (height - px(24)) / rows - gap
        ch = int(max(px(128), min(cw * 0.6, fill_h)))
        if self.layout and self.layout[0] == cols and abs(self.layout[1] - cw) < px(6) \
                and abs(self.layout[2] - ch) < px(6):
            return
        self.layout = (cols, cw, ch)
        for child in self.grid.winfo_children():
            child.destroy()
        area_w, area_h = min(cw * 0.45, (ch - px(32)) * 1.4), ch - px(32)  # the preview zone of a card
        k = min(area_w / px(120), area_h / px(116))  # previews are drawn for 120x116, then scaled
        opts = self.barre_opts()
        for i, (key, mode, opt, name, desc) in enumerate(CARDS):
            cv = tk.Canvas(self.grid, width=cw, height=ch, bg=BG, highlightthickness=0)
            cv.grid(row=i // cols, column=i % cols, padx=gap // 2, pady=gap // 2)
            _rr(cv, 1, 1, cw - 1, ch - 1, px(18), fill=CARD, outline="#22232c")
            # a frame fills the zone, the preview keeps its shape and sits in the middle
            _rr(cv, px(16), px(16), px(16) + area_w, px(16) + area_h, px(12), fill="#1c1d24", outline="")
            before = set(cv.find_all())
            ox = px(16) + (area_w - px(120) * k) / 2
            oy = px(16) + (area_h - px(116) * k) / 2
            preview(cv, key, ox, oy, px(120), px(116))
            for item in set(cv.find_all()) - before:
                cv.scale(item, ox, oy, k, k)
            tx = px(16) + area_w + px(18)
            big = ch > px(200)
            cv.create_text(tx, px(32), text=name, anchor="w", fill=VALUE,
                           font=(FONT + " Semibold", 15 if big else 12))
            cv.create_text(tx, px(64 if big else 54), text=desc, anchor="nw", fill=LABEL,
                           font=(FONT, 11 if big else 9), width=cw - tx - px(20))
            dot = cv.create_oval(tx, ch - px(30), tx + px(8), ch - px(22), fill=TRACK, outline="")
            status = cv.create_text(tx + px(14), ch - px(26), text="", anchor="w", fill=LABEL, font=(FONT, 9))
            on = self.enabled.get(mode, True) and (opt is None or opts[opt])
            sw = Switch(cv, cw - px(64), px(17), on, lambda k=key: self.toggle(k))
            self.cards[key] = (cv, dot, status, sw)
            if key in ("moniteur", "disques", "journee", "mails", "reseau", "majs", "pensebete"):
                self.size_buttons(cv, key, cw - px(20), ch - px(26))
            if key in INFO:  # where the card shows: on the desktop or in the top bubble
                self.place_buttons(cv, key, px(16) + px(8), px(16) + area_h - px(30), area_w - px(16))
        self.paint_status()

    def build_settings(self):
        outer, page = self.framed_page()
        page.config(padx=px(28), pady=px(20))
        tk.Label(page, text="Réglages", bg=BG, fg=VALUE, font=(FONT + " Semibold", 20)).pack(anchor="w")

        def block(title, text):
            f = tk.Frame(page, bg=CARD, padx=px(20), pady=px(16))
            f.pack(fill="x", pady=(px(16), 0))
            left = tk.Frame(f, bg=CARD)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=title, bg=CARD, fg=VALUE, font=(FONT + " Semibold", 11)).pack(anchor="w")
            tk.Label(left, text=text, bg=CARD, fg=LABEL, font=(FONT, 9), wraplength=px(520),
                     justify="left").pack(anchor="w")
            return f

        f = block("Lancer avec Windows", "Les widgets activés démarrent tout seuls à l'ouverture de ta session.")
        cv = tk.Canvas(f, width=px(52), height=px(30), bg=CARD, highlightthickness=0)
        cv.pack(side="right")
        self.auto_sw = Switch(cv, px(3), px(2), self.app.autostart(), self.toggle_autostart)

        import commun
        f = block("Bulle toujours au premier plan",
                  "La bulle reste devant toutes les fenêtres, même agrandies ou en plein écran. "
                  "Désactivé : elle se cache pendant une vidéo ou un jeu en plein écran.")
        cv = tk.Canvas(f, width=px(52), height=px(30), bg=CARD, highlightthickness=0)
        cv.pack(side="right")
        self.front_sw = Switch(cv, px(3), px(2), commun.get_bubble_front(), self.toggle_bubble_front)

        f = block("Ville de la météo", "La ville affichée dans la page Météo de la bulle.")
        self.city = tk.Entry(f, bg=TILE, fg=VALUE, insertbackground=VALUE, relief="flat", font=(FONT, 11),
                             width=18)
        self.city.insert(0, self.app.city())
        Button(f, "Enregistrer", self.save_city, font_size=9, padx=12, pady=5).pack(side="right")
        self.city.pack(side="right", padx=px(10), ipady=px(5))

        f = block("Thème des widgets", "Couleur des widgets : celle du fond d'écran, noir, blanc ou transparent.")
        import commun
        self.theme_btns = {}
        for key in reversed(list(commun.THEMES)):
            b = Button(f, commun.THEMES[key], lambda k=key: self.set_theme(k), font_size=9, padx=12, pady=5)
            b.pack(side="right", padx=(px(8), 0))
            self.theme_btns[key] = b
        self.paint_theme(commun.get_theme())

        f = block("Tous les widgets", "Arrêter tout de suite, ou relancer ceux qui sont activés.")
        Button(f, "Relancer", self.restart_enabled, font_size=9, padx=12, pady=5).pack(side="right")
        Button(f, "Tout arrêter", self.stop_all, bg=TRACK, hover="#454852", font_size=9, padx=12,
               pady=5).pack(side="right", padx=px(8))
        self.settings_msg = tk.Label(page, text="", bg=BG, fg=GREEN, font=(FONT, 9))
        self.settings_msg.pack(anchor="w", pady=(px(12), 0))
        return outer

    def show(self, key):
        for k, page in self.pages.items():
            page.pack_forget()
            self.nav[k].config(bg=SIDE, fg=LABEL)
        self.pages[key].pack(fill="both", expand=True)
        self.nav[key].config(bg=TILE, fg=VALUE)
        if key == "optimisation" and self.optim is None:
            self.optim = OptimisationPage(self.optim_inner)
        if self.optim is not None:
            self.optim.shown = key == "optimisation"
        self.current = key

    # ------------------------------------------------------------ widgets

    def first_start(self):
        """Once the scan is done: start the widgets that are on but not running."""
        if not self.runner.ready.is_set():
            self.root.after(200, self.first_start)
            return
        for mode, _n, _d in WIDGETS:
            if self.enabled.get(mode, True):
                self.runner.start(mode)
        self.refresh()

    def size_buttons(self, cv, key, right, cy):
        """Taille P / M / G at the bottom right of a card: the size of that widget on the desktop."""
        import commun
        cur = commun.get_size(key)
        tag = f"size_{key}"
        cv.delete(tag)
        x = right
        for name in reversed(list(commun.SIZES)):
            letter = commun.SIZES[name][0]
            on = name == cur
            w = px(26)
            _rr(cv, x - w, cy - px(11), x, cy + px(11), px(8), fill=ACCENT if on else TILE, outline="",
                tags=(tag, f"{tag}_{name}"))
            cv.create_text(x - w / 2, cy, text=letter, fill=VALUE if on else LABEL,
                           font=(FONT + " Semibold", 9), tags=(tag, f"{tag}_{name}"))
            cv.tag_bind(f"{tag}_{name}", "<Button-1>", lambda e, n=name: self.set_size(cv, key, right, cy, n))
            cv.tag_bind(f"{tag}_{name}", "<Enter>", lambda e: cv.config(cursor="hand2"))
            cv.tag_bind(f"{tag}_{name}", "<Leave>", lambda e: cv.config(cursor=""))
            x -= w + px(4)
        cv.create_text(x - px(4), cy, text="Taille", anchor="e", fill=LABEL, font=(FONT, 9), tags=tag)

    def place_buttons(self, cv, key, x, y, w):
        """Bureau | Bulle, over the bottom of the card's preview."""
        import commun
        cur = commun.get_place(key)
        tag = f"place_{key}"
        cv.delete(tag)
        half = w / 2
        for i, (where, label) in enumerate((("bureau", "Bureau"), ("bulle", "Bulle"))):
            on = where == cur
            x0 = x + i * half
            _rr(cv, x0 + px(1), y, x0 + half - px(1), y + px(22), px(8), fill=ACCENT if on else "#2b2c34",
                outline="", tags=(tag, f"{tag}_{where}"))
            cv.create_text(x0 + half / 2, y + px(11), text=label, fill=VALUE if on else LABEL,
                           font=(FONT + " Semibold", 9), tags=(tag, f"{tag}_{where}"))
            cv.tag_bind(f"{tag}_{where}", "<Button-1>", lambda e, wh=where: self.set_place(cv, key, x, y, w, wh))
            cv.tag_bind(f"{tag}_{where}", "<Enter>", lambda e: cv.config(cursor="hand2"))
            cv.tag_bind(f"{tag}_{where}", "<Leave>", lambda e: cv.config(cursor=""))

    def set_place(self, cv, key, x, y, w, where):
        import commun
        if commun.get_place(key) == where:
            return
        commun.set_place(key, where)  # the bubble reads it within 2 seconds
        self.place_buttons(cv, key, x, y, w)
        if where == "bulle":
            self.runner.stop(key)
        elif self.enabled.get(key, True):
            self.runner.start(key)
        self.root.after(300, self.paint_status)

    def set_size(self, cv, key, right, cy, name):
        import commun
        commun.set_size(key, name)
        self.size_buttons(cv, key, right, cy)
        if self.runner.running(key):  # the widget reads its size at start
            self.runner.stop(key)
            self.root.after(600, lambda: self.runner.start(key))

    @staticmethod
    def place_of(key):
        import commun
        return commun.get_place(key)

    @staticmethod
    def barre_opts():
        import commun
        return commun.get_barre_options()

    def toggle(self, key):
        sw = self.cards[key][3]
        on = not sw.on
        sw.set(on)
        mode = key
        if key in BARRE_CARDS:
            import commun
            mode = "barre"
            opts = commun.set_barre_option(BARRE_CARDS[key][0], on)  # read live by the taskbar widget
            if not self.enabled.get("barre", True):
                # the process was off: only the tweak just switched on runs
                for k, (opt, _n, _d) in BARRE_CARDS.items():
                    if k != key and opts[opt]:
                        commun.set_barre_option(opt, False)
                opts = commun.get_barre_options()
            on = any(opts.values())  # the process runs while one tweak is on
        if self.enabled.get(mode, True) != on:
            self.enabled[mode] = on
            self.app.save_enabled(self.enabled)
            (self.runner.start if on else self.runner.stop)(mode)
        self.root.after(300, self.paint_status)

    def paint_status(self):
        opts = self.barre_opts()
        for key, (cv, dot, status, _sw) in list(self.cards.items()):
            if not cv.winfo_exists():
                continue
            mode = "barre" if key in BARRE_CARDS else key
            opt_on = key not in BARRE_CARDS or opts[BARRE_CARDS[key][0]]
            on, run = self.enabled.get(mode, True) and opt_on, self.runner.running(mode) and opt_on
            if key in INFO and on and self.place_of(key) == "bulle":
                color, text = (GREEN, "Dans la bulle") if self.runner.running("ile") else \
                    (ORANGE, "Dans la bulle (bulle arrêtée)")
            elif run:
                color, text = GREEN, "En marche"
            elif on:
                color, text = ORANGE, "Arrêté, reclique deux fois pour relancer"
            else:
                color, text = TRACK, "Désactivé"
            cv.itemconfig(dot, fill=color)
            cv.itemconfig(status, text=text)
        mem = self.runner.memory() / 1024**2
        n = sum(1 for k in self.cards
                if (self.runner.running("barre" if k in BARRE_CARDS else k)
                    or (k in INFO and self.enabled.get(k, True) and self.place_of(k) == "bulle"
                        and self.runner.running("ile")))
                and (k not in BARRE_CARDS or opts[BARRE_CARDS[k][0]]))
        info = {"count": f"{n} sur {len(CARDS)}", "mem": f"{mem:.0f} Mo",
                "boost": "Actif" if optimise.is_active() else "Inactif",
                "auto": "Oui" if self.auto_sw.on else "Non"}
        if info != self.hero_info:  # redraw only when something changed
            self.hero_info = info
            self.draw_hero()

    def refresh(self):
        if self.current == "widgets" and self.root.state() != "iconic":
            self.paint_status()
        self.root.after(3000, self.refresh)

    def restart_enabled(self):
        for mode, _n, _d in WIDGETS:
            self.runner.stop(mode)
        self.root.after(600, lambda: [self.runner.start(m) for m, _n, _d in WIDGETS if self.enabled.get(m, True)])
        self.settings_msg.config(text="Widgets activés relancés.")

    def stop_all(self):
        for mode, _n, _d in WIDGETS:
            self.runner.stop(mode)
        self.settings_msg.config(text="Tous les widgets sont arrêtés (ils restent activés pour le prochain démarrage).")

    def toggle_autostart(self):
        on = not self.auto_sw.on
        self.app.set_autostart(on)
        self.auto_sw.set(on)
        self.settings_msg.config(text="Lancement avec Windows " + ("activé." if on else "désactivé."))
        self.paint_status()

    def toggle_bubble_front(self):
        import commun
        on = not self.front_sw.on
        commun.set_bubble_front(on)  # read live by the bubble
        self.front_sw.set(on)
        self.settings_msg.config(text="Bulle toujours au premier plan " + ("activée." if on else "désactivée."))

    def paint_theme(self, current):
        for key, b in self.theme_btns.items():
            on = key == current
            b.style(bg=ACCENT if on else TRACK, hover=ACCENT_HI if on else "#454852")

    def set_theme(self, key):
        import commun
        commun.set_theme(key)
        self.paint_theme(key)
        running = [m for m, _n, _d in WIDGETS if m != "barre" and self.runner.running(m)]
        for m in running:  # the widgets read their theme at start
            self.runner.stop(m)
        self.root.after(600, lambda: [self.runner.start(m) for m in running])
        self.settings_msg.config(text=f"Thème des widgets : {commun.THEMES[key]}.")

    def save_city(self):
        name = self.city.get().strip()
        if not name:
            return
        self.app.set_city(name)
        if self.runner.running("ile"):  # the bubble reads its city at start
            self.runner.stop("ile")
            self.root.after(600, lambda: self.runner.start("ile"))
        self.settings_msg.config(text=f"Météo de la bulle : {name}.")

    def run(self):
        self.root.mainloop()


def single_instance(title):
    """True if this is the only centre window; otherwise bring the open one to the front."""
    global _MUTEX
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _MUTEX = k32.CreateMutexW(None, False, "WidgetsBureauCentre")  # kept until the process ends
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return True
    hwnd = ctypes.windll.user32.FindWindowW(None, title)
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    return False


if __name__ == "__main__":
    sys.exit("Lance widgets_bureau.py (sans argument) pour ouvrir le centre.")
