"""What the information cards show, without any window: each Source returns the rows of
its card. The same sources feed the desktop cards (journee, mails, reseau, majs,
pensebete) and the pages of the top bubble when a card is placed "dans la bulle".

A row is a dict: icon (carte.icon_*), color (icon color, None = accent), label (small
text above), value (main text), value_color, right (small text on the right), action
(callable run on click, in a thread) and confirm (question asked before the action).
"""
import subprocess
import time
import webbrowser
from pathlib import Path

import psutil

import sources
from carte import (GREEN, ORANGE, RED, icon_box, icon_calendar, icon_check, icon_clock, icon_down,
                   icon_globe, icon_mail, icon_note, icon_ping, icon_shield, icon_up)
from commun import data_dir

NOTE_FILE = data_dir(__file__) / ("pensebete.txt" if data_dir(__file__) != Path(__file__).resolve().parent
                                  else "pensebete/pensebete.txt")
CYBERGHOST = Path(r"C:\Program Files\CyberGhost 8\Dashboard.exe")


def hm(t):
    if not t:
        return ""
    h, m = t.split(":")[:2]
    return f"{int(h)}h{m if m != '00' else ''}"


class Source:
    NAME, TITLE, EVERY, FIRST_DELAY = "", "", 60, 0.5

    def fetch(self):
        return [], ""

    def menu_items(self):
        return []


class Journee(Source):
    NAME, TITLE, EVERY = "journee", "Ma journée", 300

    def menu_items(self):
        return [("Ouvrir l'organiseur", lambda: webbrowser.open(sources.organiseur_url())),
                ("Ouvrir l'agenda Outlook", lambda: sources.outlook_show(calendar=True))]

    def fetch(self):
        rows, problems, note = [], [], ""
        try:
            d = sources.organiseur_today()
            note = f"{d.get('weekday', '').capitalize()} {d.get('today', '')[8:10].lstrip('0')}"
            for e in d.get("events", []):
                rows.append({"icon": icon_calendar, "label": hm(e.get("start_time")) or "Journée",
                             "value": e["title"], "right": e.get("location") or "",
                             "action": lambda: webbrowser.open(sources.organiseur_url())})
            for t in d.get("overdue", []):
                rows.append({"icon": icon_check, "color": RED, "label": "EN RETARD", "value": t["title"],
                             "right": "clic = fait", "confirm": f"« {t['title']} » est fait ?",
                             "action": lambda title=t["title"]: sources.organiseur_done(title)})
            for t in d.get("tasks_today", []):
                rows.append({"icon": icon_check, "label": hm(t.get("due_time")) or "À faire",
                             "value": t["title"], "right": "clic = fait", "confirm": f"« {t['title']} » est fait ?",
                             "action": lambda title=t["title"]: sources.organiseur_done(title)})
            for e in d.get("tomorrow", [])[:2]:
                rows.append({"icon": icon_clock, "color": ORANGE, "label": "DEMAIN " + (hm(e.get("start_time")) or ""),
                             "value": e["title"]})
        except Exception as exc:
            problems.append(f"Organiseur : {exc}")
        try:
            for when, subject, _store in sources.outlook_events_today():
                rows.append({"icon": icon_mail, "label": f"OUTLOOK {hm(when) or 'journée'}", "value": subject,
                             "action": lambda: sources.outlook_show(calendar=True)})
        except Exception as exc:
            problems.append(f"Outlook : {exc}")
        if not rows:
            rows.append({"icon": icon_check, "label": "", "value": "Rien de prévu aujourd'hui"})
        rows += [{"label": "", "value": p, "value_color": "#8e9198"} for p in problems]
        return rows, note


class Mails(Source):
    NAME, TITLE, EVERY = "mails", "Mails non lus", 60

    def menu_items(self):
        return [("Ouvrir Outlook", lambda: sources.outlook_show())]

    def fetch(self):
        try:
            boxes = sources.outlook_unread()
        except RuntimeError as exc:
            return [{"icon": icon_mail, "color": RED, "label": "OUTLOOK", "value": str(exc)}], ""
        rows = [{"icon": icon_mail, "color": None if n else GREEN, "label": name.upper(),
                 "value": f"{n} non lu{'s' if n > 1 else ''}" if n else "Rien de neuf",
                 "action": lambda s=name: sources.outlook_show(s)} for name, n in boxes]
        total = sum(n for _, n in boxes)
        return rows, f"{total} au total" if total else "Tout est lu"


def speed(nbytes, seconds):
    mbps = nbytes * 8 / max(seconds, 0.001) / 1_000_000
    return f"{mbps:.1f} Mbit/s" if mbps < 100 else f"{mbps:.0f} Mbit/s"


class Reseau(Source):
    NAME, TITLE, EVERY, FIRST_DELAY = "reseau", "Réseau", 2, 0.2

    def __init__(self):
        self.prev = (psutil.net_io_counters(), time.monotonic())
        self.ping, self.ping_at = None, 0.0

    def menu_items(self):
        return [("Ouvrir CyberGhost", open_vpn)]

    def fetch(self):
        io, t = psutil.net_io_counters(), time.monotonic()
        pio, pt = self.prev
        self.prev = (io, t)
        if t - self.ping_at >= 6:
            self.ping, self.ping_at = sources.ping_ms(), t
        vpn, vpn_name = sources.vpn_status()
        ip = sources.public_ip(vpn_name)
        p = self.ping
        rows = [
            {"icon": icon_down, "label": "RÉCEPTION", "value": speed(io.bytes_recv - pio.bytes_recv, t - pt)},
            {"icon": icon_up, "label": "ENVOI", "value": speed(io.bytes_sent - pio.bytes_sent, t - pt)},
            {"icon": icon_ping, "color": RED if p is None else ORANGE if p > 120 else None, "label": "PING",
             "value": "Pas d'internet" if p is None else f"{p:.0f} ms"},
            {"icon": icon_shield, "color": GREEN if vpn else ORANGE, "label": "VPN",
             "value": "Activé" if vpn else "Désactivé", "right": vpn_name[:18] if vpn else "", "action": open_vpn},
        ]
        if ip:
            place = ", ".join(x for x in (ip["city"], ip["country"]) if x)
            rows.append({"icon": icon_globe, "label": "ADRESSE VUE D'INTERNET", "value": ip["ip"], "right": place})
        return rows, ""


def open_vpn():
    if CYBERGHOST.exists():
        subprocess.Popen([str(CYBERGHOST)])


class Majs(Source):
    NAME, TITLE, EVERY, FIRST_DELAY = "majs", "Mises à jour", 6 * 3600, 60

    def fetch(self):
        found = sources.pending_updates()
        if not found:
            return [{"icon": icon_check, "color": GREEN, "label": "", "value": "Tout est à jour"}], \
                time.strftime("vérifié à %Hh%M")
        rows = [{"icon": icon_box, "color": ORANGE, "label": r["name"].upper(),
                 "value": f"{r['version']} → {r['available']}", "right": "clic = mettre à jour",
                 "confirm": f"Mettre à jour {r['name']} ?\n\n{r['version']} → {r['available']}",
                 "action": lambda i=r["id"]: sources.upgrade(i)} for r in found]
        return rows, f"{len(found)} en attente"


def note_lines():
    try:
        return NOTE_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def note_add(text):
    text = " ".join(text.split())
    if not text:
        return
    lines = note_lines()
    while lines and not lines[-1].strip():
        lines.pop()
    NOTE_FILE.parent.mkdir(parents=True, exist_ok=True)
    NOTE_FILE.write_text("\n".join(lines + [text]) + "\n", encoding="utf-8")


def note_remove(text):
    lines = note_lines()
    for i, l in enumerate(lines):
        if l.strip() == text:
            del lines[i]
            NOTE_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            return


class Note(Source):
    """The pense-bête in the bubble: first row adds a note (the bubble asks the text, see
    row "ask"), a click on a note erases it. The desktop card has its own text box."""
    NAME, TITLE, EVERY = "pensebete", "Pense-bête", 3

    def fetch(self):
        lines = [l.strip() for l in note_lines() if l.strip()]
        add = {"icon": icon_note, "label": "", "value": "+ Ajouter une note", "ask": "Nouvelle note :",
               "action": note_add}
        rows = [{"icon": icon_note, "label": "", "value": l, "right": "clic = effacer",
                 "confirm": f"Effacer cette note ?\n\n{l}", "action": lambda t=l: note_remove(t)}
                for l in lines]
        return [add] + rows, f"{len(lines)} note{'s' if len(lines) > 1 else ''}" if lines else ""


SOURCES = {c.NAME: c for c in (Journee, Mails, Reseau, Majs, Note)}
