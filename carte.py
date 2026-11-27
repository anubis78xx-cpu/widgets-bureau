"""Shared base for the information cards (Ma journée, Mails, Réseau, Mises à jour,
Pense-bête): the same look as the Moniteur and Disques cards.

A card is a rounded window with a title and rows. Each row has an icon, a small
label, a main value, an optional text on the right, an optional bar and an
optional action on click. The data is fetched in a background thread every
EVERY seconds, so a slow source (Outlook, winget, the internet) never freezes it.
Theme, size (P / M / G), wallpaper colors, drag, saved position and the
right-click menu work like on the other cards.
"""
import json
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from commun import (DEFAULT_PALETTE, KEY, LABEL, LW, S, SAMPLE_EVERY, VALUE, alpha,  # noqa: E402
                    data_dir, glide, hexc, palette_from, rounded, sample_wallpaper, zoom)

RED, ORANGE, GREEN = "#e5484d", "#f5a524", "#30a46c"


# ---------------------------------------------------------------- icons (centred on cx, cy)

def icon_dot(cv, cx, cy, c):
    cv.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=c, outline=c)


def icon_clock(cv, cx, cy, c):
    cv.create_oval(cx - 8, cy - 8, cx + 8, cy + 8, outline=c, width=LW)
    cv.create_line(cx, cy - 5, cx, cy, cx + 4, cy + 2, fill=c, width=LW)


def icon_check(cv, cx, cy, c):
    cv.create_rectangle(cx - 7, cy - 7, cx + 7, cy + 7, outline=c, width=LW)
    cv.create_line(cx - 4, cy, cx - 1, cy + 3, cx + 4, cy - 3, fill=c, width=LW)


def icon_mail(cv, cx, cy, c):
    cv.create_rectangle(cx - 9, cy - 6, cx + 9, cy + 6, outline=c, width=LW)
    cv.create_line(cx - 9, cy - 6, cx, cy + 1, cx + 9, cy - 6, fill=c, width=LW)


def icon_calendar(cv, cx, cy, c):
    cv.create_rectangle(cx - 8, cy - 6, cx + 8, cy + 8, outline=c, width=LW)
    cv.create_line(cx - 8, cy - 2, cx + 8, cy - 2, fill=c, width=LW)
    cv.create_line(cx - 4, cy - 9, cx - 4, cy - 5, fill=c, width=LW)
    cv.create_line(cx + 4, cy - 9, cx + 4, cy - 5, fill=c, width=LW)


def icon_down(cv, cx, cy, c):
    cv.create_line(cx, cy - 7, cx, cy + 7, fill=c, width=LW)
    cv.create_line(cx - 5, cy + 2, cx, cy + 7, cx + 5, cy + 2, fill=c, width=LW)


def icon_up(cv, cx, cy, c):
    cv.create_line(cx, cy + 7, cx, cy - 7, fill=c, width=LW)
    cv.create_line(cx - 5, cy - 2, cx, cy - 7, cx + 5, cy - 2, fill=c, width=LW)


def icon_ping(cv, cx, cy, c):
    for i, r in enumerate((3, 7, 11)):
        cv.create_arc(cx - r, cy - r + 4, cx + r, cy + r + 4, start=45, extent=90, style="arc",
                      outline=c, width=LW)
    cv.create_oval(cx - 1.5, cy + 2.5, cx + 1.5, cy + 5.5, fill=c, outline=c)


def icon_shield(cv, cx, cy, c):
    cv.create_line(cx, cy - 9, cx + 8, cy - 6, cx + 7, cy + 2, cx, cy + 9, cx - 7, cy + 2,
                   cx - 8, cy - 6, cx, cy - 9, fill=c, width=LW, joinstyle="round")


def icon_globe(cv, cx, cy, c):
    cv.create_oval(cx - 8, cy - 8, cx + 8, cy + 8, outline=c, width=LW)
    cv.create_oval(cx - 3.5, cy - 8, cx + 3.5, cy + 8, outline=c)
    cv.create_line(cx - 8, cy, cx + 8, cy, fill=c)


def icon_box(cv, cx, cy, c):
    cv.create_rectangle(cx - 8, cy - 5, cx + 8, cy + 8, outline=c, width=LW)
    cv.create_line(cx - 8, cy - 5, cx - 5, cy - 9, cx + 5, cy - 9, cx + 8, cy - 5, fill=c, width=LW)
    cv.create_line(cx, cy - 1, cx, cy + 5, fill=c, width=LW)
    cv.create_line(cx - 3, cy + 2, cx, cy + 5, cx + 3, cy + 2, fill=c, width=LW)


def icon_note(cv, cx, cy, c):
    cv.create_line(cx - 7, cy - 8, cx + 4, cy - 8, cx + 7, cy - 5, cx + 7, cy + 8, cx - 7, cy + 8,
                   cx - 7, cy - 8, fill=c, width=LW, joinstyle="round")
    for d in (-3, 0, 3):
        cv.create_line(cx - 4, cy + d + 1, cx + 4, cy + d + 1, fill=c)


# ---------------------------------------------------------------- the card

class Carte:
    SOURCE = None  # an infos.Source class: gives NAME, TITLE, EVERY and the rows
    NAME = "carte"  # size key (taille.json) and position file
    TITLE = "Carte"
    W = 330
    EVERY = 60  # seconds between two fetches
    FIRST_DELAY = 0.5  # seconds before the first fetch
    MAX_ROWS = 7
    ROW_H, GAP, X0, Y0 = 40, 6, 22, 46
    DEFAULT_POS = (24, 300)  # from the top right corner of the screen

    def __init__(self):
        if self.SOURCE is not None:
            self.source = self.SOURCE()
            self.NAME, self.TITLE = self.source.NAME, self.source.TITLE
            self.EVERY, self.FIRST_DELAY = self.source.EVERY, self.source.FIRST_DELAY
        self.zoom = zoom(self.NAME)
        self.S = S * self.zoom
        self.pos_file = data_dir(__file__) / f"position_{self.NAME}.json"
        self.root = tk.Tk()
        if self.zoom != 1:  # fonts are in points: shrink them with the layout
            self.root.tk.call("tk", "scaling", float(self.root.tk.call("tk", "scaling")) * self.zoom)
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", alpha(0.96))
        self.on_top = tk.BooleanVar(value=False)
        self.f_title = tkfont.Font(family="Segoe UI Semibold", size=10)
        self.f_label = tkfont.Font(family="Segoe UI", size=8)
        self.f_value = tkfont.Font(family="Segoe UI Semibold", size=10)
        self.cv = tk.Canvas(self.root, bg=KEY, highlightthickness=0)
        self.cv.pack()
        self.pal, self.target = dict(DEFAULT_PALETTE), dict(DEFAULT_PALETTE)
        self.last_sample = 0.0
        self.rows = [{"label": "", "value": "Chargement…"}]
        self.note = ""  # small text on the right of the title
        self.result = None  # (rows, note) from the worker
        self.fetching = False
        self.next_fetch = time.monotonic() + self.FIRST_DELAY
        self.hits = []  # (x0, y0, x1, y1, action) in layout units
        self.h = 0

        self.menu = tk.Menu(self.root, tearoff=0)
        for label, cmd in self.menu_items():
            self.menu.add_command(label=label, command=cmd)
        self.menu.add_command(label="Actualiser", command=self.refresh_now)
        self.menu.add_separator()
        self.menu.add_checkbutton(label="Toujours au premier plan", variable=self.on_top,
                                  command=self.apply_on_top)
        self.menu.add_separator()
        self.menu.add_command(label="Fermer", command=self.root.destroy)
        self.cv.bind("<ButtonPress-1>", self.press)
        self.cv.bind("<B1-Motion>", self.drag)
        self.cv.bind("<ButtonRelease-1>", self.release)
        self.cv.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.cv.bind("<Motion>", self.hover)
        self.render()
        self.load_position()
        self.loop()

    # ------------------------------------------------------------ to override

    def fetch(self):
        """Runs in a thread. Returns (rows, note). A row is a dict: icon, label, value,
        right, color (icon color), pct (bar), bar_color, action (callable, run on click)."""
        return self.source.fetch() if self.SOURCE is not None else ([], "")

    def menu_items(self):
        return self.source.menu_items() if self.SOURCE is not None else []

    def extra_height(self):
        """Room under the rows for a widget of the card (the note text)."""
        return 0

    def draw_extra(self, y, p):
        pass

    # ------------------------------------------------------------ loop

    def refresh_now(self):
        self.next_fetch = 0

    def loop(self):
        """Always schedules the next round, even when this one fails (a frozen card otherwise)."""
        try:
            if self.result is not None:
                (self.rows, self.note), self.result = self.result, None
                self.render()
            if not self.fetching and time.monotonic() >= self.next_fetch:
                self.fetching = True
                threading.Thread(target=self.work, daemon=True).start()
            self.update_colors()
        except Exception:
            pass
        finally:
            self.root.after(500, self.loop)

    def work(self):
        try:
            res = self.fetch()
        except Exception as exc:  # never let the card die on a source
            res = ([{"icon": icon_dot, "color": RED, "label": "ERREUR", "value": str(exc)[:80]}], "")
        self.result = res
        self.next_fetch = time.monotonic() + self.EVERY
        self.fetching = False

    # ------------------------------------------------------------ drawing

    def fit(self, text, font, width):
        if font.measure(text) <= width * self.S:
            return text
        while text and font.measure(text + "…") > width * self.S:
            text = text[:-1]
        return text.rstrip() + "…"

    def render(self):
        cv, p = self.cv, {k: hexc(v) for k, v in self.pal.items()}
        cv.delete("all")
        self.hits = []
        rows = self.rows[:self.MAX_ROWS]
        W = self.W
        h = self.Y0 + len(rows) * (self.ROW_H + self.GAP) + self.extra_height() + 16
        rounded(cv, 1, 1, W - 1, h - 1, 40, tags="card")
        cv.create_text(self.X0 + 4, 26, text=self.TITLE, anchor="w", fill=VALUE, font=self.f_title)
        if self.note:
            cv.create_text(W - self.X0 - 4, 26, text=self.fit(self.note, self.f_label, W / 2), anchor="e",
                           fill=LABEL, font=self.f_label, tags="note")
        x0, x1 = self.X0, W - self.X0
        for i, r in enumerate(rows):
            y = self.Y0 + i * (self.ROW_H + self.GAP)
            rounded(cv, x0, y, x1, y + self.ROW_H, 12, tags="tile")
            icon = r.get("icon")
            color = r.get("color")
            if icon:
                before = set(cv.find_all())
                icon(cv, x0 + 18, y + self.ROW_H / 2, color or p["accent"])
                if not color:
                    for item in set(cv.find_all()) - before:
                        cv.addtag_withtag("icon", item)
            tx = x0 + (36 if icon else 14)
            right = r.get("right") or ""
            rw = self.f_label.measure(right) / self.S + 8 if right else 0
            if right:
                cv.create_text(x1 - 12, y + self.ROW_H / 2, text=right, anchor="e", fill=LABEL, font=self.f_label)
            label = r.get("label") or ""
            if label:
                cv.create_text(tx, y + 11, text=self.fit(label, self.f_label, x1 - tx - 12 - rw), anchor="w",
                               fill=LABEL, font=self.f_label)
                vy = y + 26
            else:
                vy = y + self.ROW_H / 2
            cv.create_text(tx, vy, text=self.fit(r.get("value", ""), self.f_value, x1 - tx - 12 - rw), anchor="w",
                           fill=r.get("value_color") or VALUE, font=self.f_value)
            if r.get("pct") is not None:
                bx1 = x1 - 12 - rw
                cv.create_line(tx, y + 35, bx1, y + 35, width=3 * self.S, tags="track")
                end = tx + max(1, (bx1 - tx) * min(100, r["pct"]) / 100)
                cv.create_line(tx, y + 35, end, y + 35, width=3 * self.S, fill=r.get("bar_color") or p["accent"])
            if r.get("action"):
                self.hits.append((x0, y, x1, y + self.ROW_H, r))
        if len(self.rows) > self.MAX_ROWS:
            cv.create_text(W / 2, h - 10, text=f"+ {len(self.rows) - self.MAX_ROWS} autres", fill=LABEL,
                           font=self.f_label)
        self.draw_extra(self.Y0 + len(rows) * (self.ROW_H + self.GAP), p)
        cv.scale("all", 0, 0, self.S, self.S)
        self.paint()
        if h != self.h:
            self.h = h
            w, hh = round(W * self.S), round(h * self.S)
            cv.config(width=w, height=hh)
            if self.root.winfo_ismapped():
                self.root.geometry(f"{w}x{hh}+{self.root.winfo_x()}+{self.root.winfo_y()}")

    def paint(self):
        cv, p = self.cv, {k: hexc(v) for k, v in self.pal.items()}
        cv.itemconfig("card", fill=p["card"], outline=p["tile"])
        cv.itemconfig("tile", fill=p["tile"], outline=p["tile"])
        cv.itemconfig("track", fill=p["track"])
        for item in cv.find_withtag("icon"):
            cv.itemconfig(item, **{"fill" if cv.type(item) == "line" else "outline": p["accent"]})
        self.paint_extra(p)

    def paint_extra(self, p):
        pass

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
        before = dict(self.pal)
        glide(self.pal, self.target)
        if any(abs(a - b) > 0.5 for k in self.pal for a, b in zip(self.pal[k], before[k])):
            self.paint()

    # ------------------------------------------------------------ mouse

    def hit(self, e):
        x, y = e.x / self.S, e.y / self.S
        for x0, y0, x1, y1, action in self.hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return action
        return None

    def hover(self, e):
        self.cv.config(cursor="hand2" if self.hit(e) else "")

    def press(self, e):
        self.dx, self.dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self.pressed = (e.x_root, e.y_root, self.hit(e))

    def drag(self, e):
        self.root.geometry(f"+{e.x_root - self.dx}+{e.y_root - self.dy}")

    def release(self, e):
        x, y, row = getattr(self, "pressed", (0, 0, None))
        if row and abs(e.x_root - x) < 5 and abs(e.y_root - y) < 5:
            if row.get("confirm"):
                import tkinter.messagebox as mb
                if not mb.askyesno(self.TITLE, row["confirm"], parent=self.root):
                    return
            threading.Thread(target=self.run_action, args=(row["action"],), daemon=True).start()
        else:
            self.save_position()

    def run_action(self, action):
        try:
            action()
        except Exception:
            pass
        self.next_fetch = time.monotonic() + 1.5  # show the effect

    # ------------------------------------------------------------ position

    def apply_on_top(self):
        self.root.attributes("-topmost", self.on_top.get())
        self.save_position()

    def load_position(self):
        w, h = round(self.W * self.S), round(self.h * self.S)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = sw - w - round(self.DEFAULT_POS[0] * S), round(self.DEFAULT_POS[1] * S)
        try:
            saved = json.loads(self.pos_file.read_text(encoding="utf-8"))
            x, y = saved["x"], saved["y"]
            self.on_top.set(saved.get("on_top", False))
        except (OSError, ValueError, KeyError):
            pass
        x, y = min(max(0, x), sw - w), min(max(0, y), sh - 60)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.attributes("-topmost", self.on_top.get())

    def save_position(self):
        try:
            self.pos_file.write_text(json.dumps({"x": self.root.winfo_x(), "y": self.root.winfo_y(),
                                                 "on_top": self.on_top.get()}), encoding="utf-8")
        except OSError:
            pass

    def run(self):
        self.root.mainloop()
