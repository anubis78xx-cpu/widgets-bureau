"""Where the information cards take their data. Every function is safe to call from a
worker thread and returns plain Python data; a missing source raises RuntimeError with
a short French message that the card shows.

- organiseur_today(): tasks and appointments of the day (optional online organiser, ORGANISEUR_URL)
- outlook_*(): classic Outlook through COM (started in the background when closed, kept running)
- ping_ms(), vpn_status(), public_ip(): network card
- pending_updates() / upgrade(): winget updates (module mises_a_jour)
- temperatures(): CPU and drive temperatures from LibreHardwareMonitor's local web server
"""
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil

NO_WINDOW = 0x08000000


def organiseur_url():
    """No online organiser in this version: the day card shows the Outlook agenda only."""
    return ""


def organiseur_today():
    raise RuntimeError("Pas d'organiseur en ligne dans cette version")


def organiseur_done(title):
    raise RuntimeError("Pas d'organiseur en ligne dans cette version")


# ---------------------------------------------------------------- outlook

class _OutlookThread:
    """One thread owns Outlook through COM for the whole life of the card: it starts classic
    Outlook in the background (no window) when it is closed and keeps it running, so the
    mail counts and the agenda stay synchronised. Jobs run on that thread (COM objects
    belong to the thread that created them)."""

    def __init__(self):
        import queue
        import threading
        self.jobs = queue.Queue()
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        app = None
        while True:
            job, box, done = self.jobs.get()
            try:
                if app is None:
                    try:
                        app = win32com.client.GetActiveObject("Outlook.Application")
                    except Exception:
                        app = win32com.client.Dispatch("Outlook.Application")  # starts it hidden
                box.append(job(app))
            except Exception as exc:
                app = None  # Outlook was closed or broke: reconnect next time
                box.append(exc)
            done.set()

    def run(self, job, timeout=90):
        import threading
        box, done = [], threading.Event()
        self.jobs.put((job, box, done))
        if not done.wait(timeout):
            raise RuntimeError("Outlook ne répond pas")
        if isinstance(box[0], Exception):
            raise RuntimeError(f"Outlook : {box[0]}")
        return box[0]


_OL = None


def _outlook_run(job):
    global _OL
    if _OL is None:
        _OL = _OutlookThread()
    return _OL.run(job)


def _short_date_fmt():
    fmt = "%d/%m/%Y"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\International") as key:
            short = winreg.QueryValueEx(key, "sShortDate")[0]
        for a, b in (("yyyy", "%Y"), ("yy", "%y"), ("MM", "%m"), ("dd", "%d")):
            short = short.replace(a, b)
        short = short.replace("M", "%#m") if "%m" not in short else short
        short = short.replace("d", "%#d") if "%d" not in short else short
        fmt = short
    except Exception:
        pass
    return fmt


def _restrict_date(value):
    return value.strftime(_short_date_fmt() + " %H:%M")


def outlook_events_today():
    """[(start "HH:MM" or "", subject, store)] for today in every Outlook calendar."""
    start = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
    rule = f"[Start] < '{_restrict_date(end)}' AND [End] > '{_restrict_date(start)}'"

    def job(app):
        out = []
        for store in app.GetNamespace("MAPI").Stores:
            try:
                cal = store.GetDefaultFolder(9)
            except Exception:
                continue
            items = cal.Items
            items.Sort("[Start]")
            items.IncludeRecurrences = True
            for n, item in enumerate(items.Restrict(rule)):
                if n > 30:
                    break
                try:
                    st = item.Start
                    when = "" if item.AllDayEvent else f"{st.hour:02d}:{st.minute:02d}"
                    out.append((when, item.Subject or "(sans titre)", store.DisplayName))
                except Exception:
                    continue
        return sorted(out)
    return _outlook_run(job)


def outlook_unread():
    """[(store name, unread in inbox)] for every Outlook mailbox."""
    def job(app):
        out = []
        for store in app.GetNamespace("MAPI").Stores:
            try:
                out.append((store.DisplayName, int(store.GetDefaultFolder(6).UnReadItemCount)))
            except Exception:
                continue
        return out
    return _outlook_run(job)


def outlook_show(store_name=None, calendar=False):
    """Show an inbox (or the calendar) in an Outlook window."""
    def job(app):
        for store in app.GetNamespace("MAPI").Stores:
            if store_name is None or store.DisplayName == store_name:
                try:
                    store.GetDefaultFolder(9 if calendar else 6).Display()
                    return True
                except Exception:
                    continue
        return False
    _outlook_run(job)


# ---------------------------------------------------------------- network

def ping_ms(host="1.1.1.1", port=443):
    """Time to open a connection (like a ping, but needs no admin and no console)."""
    t = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=2):
            pass
    except OSError:
        return None
    return (time.perf_counter() - t) * 1000


VPN_WORDS = ("cyberghost", "wireguard", "openvpn", "tap-windows", "wintun", "nordlynx", "vpn")


def vpn_status():
    """(on, name): a VPN network adapter that is up, or the CyberGhost app connected."""
    for name, st in psutil.net_if_stats().items():
        if st.isup and any(w in name.lower() for w in VPN_WORDS):
            return True, name
    return False, ""


_ip_cache = {"at": 0.0, "key": None, "data": None}


def public_ip(vpn_key=None):
    """{"ip", "city", "country"} seen from the internet, cached 5 min (refreshed when the VPN changes)."""
    if _ip_cache["data"] and time.monotonic() - _ip_cache["at"] < 300 and _ip_cache["key"] == vpn_key:
        return _ip_cache["data"]
    req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "WidgetsBureau/2"})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            d = json.loads(r.read())
        data = {"ip": d.get("ip", "?"), "city": d.get("city", ""), "country": d.get("country", "")}
    except (OSError, ValueError):
        data = None
    _ip_cache.update(at=time.monotonic(), key=vpn_key, data=data)
    return data


# ---------------------------------------------------------------- updates

def pending_updates():
    """[{name, id, version, available}] waiting on this PC (winget + Ollama)."""
    import mises_a_jour
    return mises_a_jour.pending_updates()


def upgrade(app_id):
    """Run the update in a visible console, so the user sees it and Windows can ask for rights."""
    if app_id == "ollama":
        cmd = "winget upgrade --id Ollama.Ollama -e --accept-package-agreements --accept-source-agreements"
    else:
        cmd = f"winget upgrade --id {app_id} -e --accept-package-agreements --accept-source-agreements"
    subprocess.Popen(["cmd", "/c", f"{cmd} & echo. & pause"], creationflags=subprocess.CREATE_NEW_CONSOLE)


# ---------------------------------------------------------------- temperatures

LHM_URL = "http://127.0.0.1:8085/data.json"


def temperatures():
    """{"cpu": °C, "disk": °C} from LibreHardwareMonitor's web server (None for a missing sensor).
    None when LibreHardwareMonitor is not running. CPU: "CPU Package" (or the core average);
    disk: the NVMe "Composite Temperature" (the system SSD), else the first drive temperature."""
    try:
        with urllib.request.urlopen(LHM_URL, timeout=1.5) as r:
            tree = json.loads(r.read())
    except (OSError, ValueError):
        return None
    temps = {}  # sensor name -> [values]

    def num(v):
        try:
            return float(str(v).split()[0].replace(",", "."))
        except (ValueError, IndexError):
            return None

    def walk(node):
        for child in node.get("Children", []):
            if child.get("Type") == "Temperature":
                v = num(child.get("Value"))
                if v is not None and 0 < v < 115:
                    temps.setdefault(child.get("Text", ""), []).append(v)
            walk(child)
    walk(tree)

    def first(*names):
        for n in names:
            if temps.get(n):
                return temps[n][0]
        return None
    return {"cpu": first("CPU Package", "Core Average", "Core (Tctl/Tdie)", "CPU"),
            "disk": first("Composite Temperature", "Temperature")}
