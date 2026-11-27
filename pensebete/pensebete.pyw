"""Desktop card "Pense-bête": a note you type straight on the desktop. Saved by itself
(pensebete.txt), read again when another program adds a line ("note sur le pense-bête : ...").
Click in the text to write, drag the title to move the card.
"""
import sys
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from carte import Carte  # noqa: E402
from commun import VALUE, data_dir  # noqa: E402

NOTE_FILE = data_dir(__file__) / "pensebete.txt"
TEXT_H = 190


class PenseBete(Carte):
    NAME = "pensebete"
    TITLE = "Pense-bête"
    W = 300
    EVERY = 2  # look for a change made by another program
    DEFAULT_POS = (1130, 330)

    def __init__(self):
        self.text = None
        self.mtime = 0.0
        self.save_job = None
        super().__init__()

    def menu_items(self):
        return [("Tout effacer", self.clear)]

    def extra_height(self):
        return TEXT_H

    def fetch(self):
        return [], self.note or "enregistré tout seul"

    def draw_extra(self, y, p):
        if self.text is None:
            self.text = tk.Text(self.root, wrap="word", relief="flat", bd=0, highlightthickness=0,
                                font=("Segoe UI", 10), fg=VALUE, insertbackground=VALUE, padx=10, pady=8,
                                undo=True)
            self.text.bind("<KeyRelease>", lambda e: self.schedule_save())
            self.text.bind("<Button-1>", lambda e: self.text.focus_force())
            self.load()
        # the canvas is scaled after drawing: give the position in layout units, the size in pixels
        self.cv.create_window(self.X0, y - 2, window=self.text, anchor="nw",
                              width=round((self.W - 2 * self.X0) * self.S), height=round((TEXT_H - 4) * self.S))

    def paint_extra(self, p):
        if self.text is not None:
            self.text.config(bg=p["tile"], selectbackground=p["accent"])

    def load(self):
        try:
            txt = NOTE_FILE.read_text(encoding="utf-8")
            self.mtime = NOTE_FILE.stat().st_mtime
        except OSError:
            txt = ""
        self.text.delete("1.0", "end")
        self.text.insert("1.0", txt)
        self.text.edit_reset()

    def loop(self):
        try:  # a line added by another program: reload, unless the user is typing
            if NOTE_FILE.stat().st_mtime > self.mtime + 0.5 and self.save_job is None:
                self.load()
        except OSError:
            pass
        super().loop()

    def schedule_save(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(800, self.save)

    def save(self):
        self.save_job = None
        try:
            NOTE_FILE.write_text(self.text.get("1.0", "end-1c"), encoding="utf-8")
            self.mtime = NOTE_FILE.stat().st_mtime
            self.note = time.strftime("enregistré à %Hh%M")
        except OSError:
            self.note = "impossible d'enregistrer"
        self.cv.itemconfig("note", text=self.note)

    def clear(self):
        self.text.delete("1.0", "end")
        self.save()


if __name__ == "__main__":
    PenseBete().run()
