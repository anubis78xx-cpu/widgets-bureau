"""Desktop bubble at the top center of the screen, in the Dynamic Island style.

Collapsed it is a pill with the time and the date. While music or a video
plays (Deezer, a browser, any app that reports to the Windows media
controls) the pill shows the cover and a moving wave instead of the time.
Hover to open it, use the mouse wheel to switch page: Lecteur, Calendrier,
Météo, Minuteur (5 to 45 minutes, the countdown shows in the pill, a beep at the end;
another program can start it through minuteur.json), Contrôles (volume, screen brightness over DDC/CI,
Wi-Fi, Bluetooth, screen capture, lock), Claude (the Claude Code sessions reported by
claude_hook.py: the pill shows when Claude works, waits for an answer or has finished),
then one page per information card placed
"dans la bulle" in Widgets Bureau (Ma journée, Mails, Réseau, Mises à jour, Pense-bête). Sizes follow the Dynamic Island Windhawk mod. Colors follow the
wallpaper seen around the bubble. Right-click for the menu.
"""
import asyncio
import calendar
import io
import json
import math
import os
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

import win32api
import win32gui
from PIL import Image, ImageDraw, ImageTk
from winrt.windows.media.control import \
    GlobalSystemMediaTransportControlsSessionManager as MediaManager
from winrt.windows.media.control import \
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status
from winrt.windows.storage.streams import Buffer, InputStreamOptions

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "widgets"))
from commun import (DEFAULT_PALETTE, DESKTOP_CLASSES, KEY, alpha, LABEL, S,  # noqa: E402
                    SAMPLE_EVERY, VALUE, data_dir, glide, hexc, palette_from, rounded,
                    sample_wallpaper)
import infos  # noqa: E402
import controles  # noqa: E402
from commun import bubble_cards, get_bubble_front, taskbar_guard  # noqa: E402

DATA = data_dir(__file__)
# the installed .exe keeps every widget's files in one folder: the monitor already uses position.json
POS_FILE = DATA / ("position_bulle.json" if getattr(sys, "frozen", False) else "position.json")
CONFIG_FILE = DATA / "config.json"  # {"ville": "..."} for the weather
TIMER_FILE = DATA / "minuteur.json"  # written by another program: {"minutes": 10, "at": time} or {"stop": true, "at": time}
TOP = 10  # default gap between the screen top and the bubble
IDLE_H, IDLE_PAD = 36, 16
MEDIA_W, MEDIA_H = 150, 44
OPEN_W, OPEN_H = 380, 184
PAGES = ["Lecteur", "Calendrier", "Météo", "Minuteur", "Contrôles", "Claude"]
TIMER_PAGE, CONTROL_PAGE, CLAUDE_PAGE = 3, 4, 5
CLAUDE = "#D97757"  # Claude's orange
READY_SHOW = 20  # seconds "Claude a fini" stays in the pill
SLIDER_X0, SLIDER_X1 = 64, OPEN_W - 72  # volume and brightness bars
SLIDERS = {"vol": 58, "lum": 96}  # slider -> row centre y
TILE_Y0, TILE_Y1 = 120, 166
TILES = (("wifi", "\ue701", "Wi-Fi"), ("bluetooth", "\ue702", "Bluetooth"),
         ("capture", "\ue722", "Capture"), ("lock", "\ue72e", "Verrouiller"))
PRESETS = (5, 15, 25, 45)  # minutes
DONE_SHOW = 12  # seconds the "Terminé" message stays
CARD_ROWS = 5  # rows shown on a card page
CARD_ROW_H, CARD_GAP, CARD_Y0 = 34, 6, 40
FAST_MS, SLOW_MS = 16, 100  # frame delay while resizing / at rest
COLLAPSE_DELAY_MS = 450
WEATHER_EVERY = 15 * 60

DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]
APPS = {"deezer": "Deezer", "spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge",
        "firefox": "Firefox", "vlc": "VLC", "zunevideo": "Films et TV", "zunemusic": "Musique"}


def fmt_time(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 \
        else f"{sec // 60}:{sec % 60:02d}"


def app_name(aumid):
    low = aumid.lower()
    if "webview" in low:  # an app with an embedded browser, not Edge itself
        return ""
    return next((v for k, v in APPS.items() if k in low), "")


# ---------------------------------------------------------------- media

class Media:
    """Watches the Windows media controls in a background thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = None  # dict, or None when nothing is open
        self.art = None  # PIL image of the cover
        self.key = None
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_until_complete, args=(self.watch(),),
                         daemon=True).start()

    async def watch(self):
        self.manager = await MediaManager.request_async()
        while True:
            try:
                await self.poll()
            except Exception:
                pass
            await asyncio.sleep(0.5)

    def pick(self):
        sessions = list(self.manager.get_sessions())
        for s in sessions:
            if s.get_playback_info().playback_status == Status.PLAYING:
                return s
        return self.manager.get_current_session() or (sessions[0] if sessions else None)

    async def poll(self):
        s = self.pick()
        if s is None:
            with self.lock:
                self.state, self.art, self.key = None, None, None
            return
        props = await s.try_get_media_properties_async()
        key = (s.source_app_user_model_id, props.title, props.artist)
        if key != self.key:
            art = await read_cover(props.thumbnail)
            with self.lock:
                self.art, self.key = art, key
        tl = s.get_timeline_properties()
        pos, end = tl.position.total_seconds(), tl.end_time.total_seconds()
        playing = s.get_playback_info().playback_status == Status.PLAYING
        if playing and tl.last_updated_time.year > 1601:
            pos += (datetime.now(timezone.utc) - tl.last_updated_time).total_seconds()
        with self.lock:
            self.state = {"title": props.title or "Sans titre", "artist": props.artist or "",
                          "app": app_name(s.source_app_user_model_id), "playing": playing,
                          "pos": min(pos, end) if end > 0 else 0, "end": end,
                          "at": time.monotonic()}

    def snapshot(self):
        with self.lock:
            st = dict(self.state) if self.state else None
            art = self.art
        if st and st["playing"] and st["end"] > 0:  # advance the clock between polls
            st["pos"] = min(st["end"], st["pos"] + time.monotonic() - st["at"])
        return st, art

    def command(self, name):
        method = {"toggle": "try_toggle_play_pause_async", "next": "try_skip_next_async",
                  "prev": "try_skip_previous_async"}[name]

        async def run():
            s = self.pick()
            if s is not None:
                await getattr(s, method)()
        asyncio.run_coroutine_threadsafe(run(), self.loop)


async def read_cover(ref):
    if ref is None:
        return None
    try:
        stream = await ref.open_read_async()
        buf = Buffer(stream.size)
        await stream.read_async(buf, stream.size, InputStreamOptions.READ_AHEAD)
        im = Image.open(io.BytesIO(bytes(buf))).convert("RGB")
    except Exception:
        return None
    side = min(im.size)  # video thumbnails are wide: keep the centre square
    left, top = (im.width - side) // 2, (im.height - side) // 2
    return im.crop((left, top, left + side, top + side))


def rounded_photo(im, size, radius):
    """Cover image with soft rounded corners (alpha), ready for the canvas."""
    big = size * 4
    im = im.resize((big, big), Image.LANCZOS)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius * 4, fill=255)
    im.putalpha(mask)
    return ImageTk.PhotoImage(im.resize((size, size), Image.LANCZOS))


# ---------------------------------------------------------------- weather

# WMO weather codes -> French 
WMO = {0: "ciel dégagé", 1: "plutôt dégagé", 2: "partiellement nuageux", 3: "couvert",
       45: "brouillard", 48: "brouillard givrant", 51: "bruine légère", 53: "bruine",
       55: "forte bruine", 56: "bruine verglaçante", 57: "bruine verglaçante",
       61: "pluie faible", 63: "pluie", 65: "forte pluie", 66: "pluie verglaçante",
       67: "pluie verglaçante", 71: "neige faible", 73: "neige", 75: "forte neige",
       77: "grains de neige", 80: "averses", 81: "averses", 82: "fortes averses",
       85: "averses de neige", 86: "fortes averses de neige", 95: "orages",
       96: "orages avec grêle", 99: "orages avec grêle"}


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "WidgetsBureau/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def home_place():
    """City for the weather: config.json, else the WEATHER_PLACE variable, else Paris."""
    try:
        ville = json.loads(CONFIG_FILE.read_text(encoding="utf-8")).get("ville", "").strip()
        if ville:
            return ville
    except (OSError, ValueError, AttributeError):
        pass
    return os.environ.get("WEATHER_PLACE", "Paris")


def find_place(name):
    q = urllib.parse.urlencode({"name": name, "count": 1, "language": "fr"})
    found = get_json(f"https://geocoding-api.open-meteo.com/v1/search?{q}").get("results") or []
    if not found:
        found = get_json("https://geocoding-api.open-meteo.com/v1/search?name=Paris&count=1")["results"]
    r = found[0]
    return r["name"], r["latitude"], r["longitude"]


def sky_symbol(code, is_day=True):
    if code in (0, 1):
        return "☀" if is_day else "☾"
    if code == 2:
        return "⛅"
    if code in (3, 45, 48):
        return "☁"
    if 71 <= code <= 77 or code in (85, 86):
        return "❄"
    if code >= 95:
        return "⚡"
    return "☂"


class Weather:
    """Fetches Open-Meteo every 15 minutes in a background thread."""

    def __init__(self):
        self.data = None
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                self.data = self.fetch()
                time.sleep(WEATHER_EVERY)
            except Exception:
                time.sleep(60)

    def fetch(self):
        label, lat, lon = find_place(home_place())
        q = urllib.parse.urlencode({
            "latitude": lat, "longitude": lon, "timezone": "Europe/Paris", "forecast_days": 4,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                       "weather_code,is_day,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min"})
        d = get_json(f"https://api.open-meteo.com/v1/forecast?{q}")
        cur, daily = d["current"], d["daily"]
        days = []
        for i in range(1, 4):
            day = datetime.strptime(daily["time"][i], "%Y-%m-%d").date()
            days.append({"name": DAYS[day.weekday()][:3].capitalize() + ".",
                         "sym": sky_symbol(daily["weather_code"][i]),
                         "max": round(daily["temperature_2m_max"][i]),
                         "min": round(daily["temperature_2m_min"][i])})
        sky = WMO.get(cur["weather_code"], "temps variable")
        return {"place": label, "temp": round(cur["temperature_2m"]),
                "feels": round(cur["apparent_temperature"]), "hum": cur["relative_humidity_2m"],
                "wind": round(cur["wind_speed_10m"]), "sky": sky[0].upper() + sky[1:],
                "sym": sky_symbol(cur["weather_code"], cur["is_day"]),
                "max": round(daily["temperature_2m_max"][0]),
                "min": round(daily["temperature_2m_min"][0]), "days": days}


# ---------------------------------------------------------------- timer

class Timer:
    """Countdown of the Minuteur page. Times are time.monotonic() values."""

    def __init__(self):
        self.total = 0
        self.end = None  # running: when it ends
        self.left = 0.0  # paused: seconds left
        self.done_at = 0.0
        self.seen = time.time()  # outside orders older than this start are ignored
        self.checked = 0.0

    def start(self, seconds):
        self.total, self.end, self.left, self.done_at = seconds, time.monotonic() + seconds, 0.0, 0.0

    def toggle(self):
        if self.end is not None:
            self.left, self.end = max(0.0, self.end - time.monotonic()), None
        elif self.left > 0:
            self.end, self.left = time.monotonic() + self.left, 0.0
        elif self.total:
            self.start(self.total)

    def reset(self):
        self.total, self.end, self.left, self.done_at = 0, None, 0.0, 0.0

    def remaining(self):
        return max(0.0, self.end - time.monotonic()) if self.end is not None else self.left

    def active(self):
        return self.end is not None or self.left > 0

    def done_recently(self):
        return self.done_at and time.monotonic() - self.done_at < DONE_SHOW

    def poll(self):
        """True once, when the countdown reaches zero. Also reads orders from other programs."""
        now = time.monotonic()
        if now - self.checked >= 1:
            self.checked = now
            try:
                order = json.loads(TIMER_FILE.read_text(encoding="utf-8"))
                if order.get("at", 0) > self.seen:
                    self.seen = order["at"]
                    if order.get("stop"):
                        self.reset()
                    elif order.get("minutes"):
                        self.start(float(order["minutes"]) * 60)
            except (OSError, ValueError, TypeError):
                pass
        if self.end is not None and now >= self.end:
            self.end, self.left, self.done_at = None, 0.0, now
            return True
        return False


def ring():
    """Three short beeps, without blocking the bubble."""
    import winsound

    def beep():
        for _ in range(3):
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            time.sleep(0.7)
    threading.Thread(target=beep, daemon=True).start()


# ---------------------------------------------------------------- bubble

class Ile:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.root.attributes("-alpha", alpha())
        self.root.attributes("-topmost", True)
        self.cv = tk.Canvas(self.root, bg=KEY, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)

        self.f_pill = tkfont.Font(family="Segoe UI Semibold", size=10)
        self.f_pill_dim = tkfont.Font(family="Segoe UI", size=10)
        self.f_title = tkfont.Font(family="Segoe UI Semibold", size=11)
        self.f_small = tkfont.Font(family="Segoe UI", size=9)
        self.f_tiny = tkfont.Font(family="Segoe UI", size=8)
        self.f_big = tkfont.Font(family="Segoe UI Semibold", size=24)
        self.f_sym = tkfont.Font(family="Segoe UI Symbol", size=22)
        self.f_sym_small = tkfont.Font(family="Segoe UI Symbol", size=13)
        icons = "Segoe Fluent Icons" if "Segoe Fluent Icons" in tkfont.families() else "Segoe MDL2 Assets"
        self.f_icon = tkfont.Font(family=icons, size=13)
        self.f_icon_small = tkfont.Font(family=icons, size=10)

        self.media, self.weather = Media(), Weather()
        self.timer = Timer()
        self.volume, self.bright, self.radios = controles.Volume(), controles.Brightness(), controles.Radios()
        self.vol, self.vol_checked = None, 0.0  # (percent, muted)
        self.slider = None  # slider being dragged
        self.claude, self.claude_checked = [], 0.0  # Claude Code sessions
        self.cards, self.cards_checked = [], 0.0  # information cards placed in the bubble
        self.feeds = {}  # card name -> {"src", "rows", "note", "next", "busy"}
        self.pal, self.target = dict(DEFAULT_PALETTE), dict(DEFAULT_PALETTE)
        self.last_sample = 0.0
        self.open = False
        self.page = 0
        self.collapse_job = None
        self.hidden = False
        self.front, self.front_checked = get_bubble_front(), 0.0
        self.w, self.h = 120.0, float(IDLE_H)
        self.win_size = None
        self.hits = []
        self.photos = {}  # cover cache: (art id, size) -> PhotoImage

        self.anchor = self.load_anchor()  # top-centre point of the bubble, screen pixels
        self.unlocked = tk.BooleanVar(value=False)
        self.grab = (0, 0)
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_checkbutton(label="Déverrouiller pour déplacer", variable=self.unlocked,
                                  command=self.on_lock_toggle)
        self.menu.add_command(label="Remettre en haut au milieu", command=self.reset_anchor)
        self.menu.add_separator()
        self.menu.add_command(label="Fermer la bulle", command=self.root.destroy)
        self.cv.bind("<Enter>", self.on_enter)
        self.cv.bind("<Leave>", self.on_leave)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonRelease-1>", lambda e: setattr(self, "slider", None))
        self.cv.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.tick()

    # -------------------------------------------------------- events

    def load_anchor(self):
        try:
            saved = json.loads(POS_FILE.read_text(encoding="utf-8"))
            return int(saved["cx"]), int(saved["top"])
        except (OSError, ValueError, KeyError, TypeError):
            return win32api.GetSystemMetrics(0) // 2, round(TOP * S)

    def save_anchor(self):
        try:
            POS_FILE.write_text(json.dumps({"cx": self.anchor[0], "top": self.anchor[1]}),
                                encoding="utf-8")
        except OSError:
            pass

    def reset_anchor(self):
        self.anchor = (win32api.GetSystemMetrics(0) // 2, round(TOP * S))
        self.win_size = None
        self.save_anchor()

    def on_lock_toggle(self):
        if self.unlocked.get():
            self.open = False  # shrink back to the pill so it is easy to grab
        else:
            self.save_anchor()

    def on_drag(self, e):
        if self.slider and not self.unlocked.get():
            self.set_slider(self.slider, self.slider_percent(e.x / S))
            return
        if not self.unlocked.get():
            return
        sw, sh = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
        cx = min(max(e.x_root - self.grab[0], 0), sw)
        top = min(max(e.y_root - self.grab[1], 0), sh - 40)
        self.anchor = (cx, top)
        self.win_size = None

    def on_enter(self, _e):
        if self.unlocked.get():
            return
        if self.collapse_job:
            self.root.after_cancel(self.collapse_job)
            self.collapse_job = None
        if not self.open:
            st, _ = self.media.snapshot()
            agent = self.agent_pill()
            self.page = CLAUDE_PAGE if agent and agent[0] in ("attention", "ready") else \
                TIMER_PAGE if self.timer.active() or self.timer.done_recently() else 0 if st else 1
            self.open = True

    def on_leave(self, _e):
        if self.collapse_job is None:
            self.collapse_job = self.root.after(COLLAPSE_DELAY_MS, self.collapse)

    def collapse(self):
        self.collapse_job = None
        try:
            x, y = win32api.GetCursorPos()
        except win32api.error:  # secure desktop (UAC, lock screen): try again shortly
            self.collapse_job = self.root.after(COLLAPSE_DELAY_MS, self.collapse)
            return
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        if rx <= x < rx + self.root.winfo_width() and ry <= y < ry + self.root.winfo_height():
            return  # still over the bubble (Leave fired on a child edge)
        self.open = False

    def on_wheel(self, e):
        if self.open and self.page == CONTROL_PAGE:  # the wheel over a bar changes its value
            name = self.slider_at(e.y / S)
            if name:
                self.set_slider(name, self.slider_value(name) + (5 if e.delta > 0 else -5))
                return
        if self.open:
            self.page = (self.page + (-1 if e.delta > 0 else 1)) % (len(PAGES) + len(self.cards))

    def on_click(self, e):
        if self.unlocked.get():
            self.grab = (e.x_root - self.anchor[0], e.y_root - self.anchor[1])
            return
        x, y = e.x / S, e.y / S
        self.slider = None
        for x0, y0, x1, y1, action in self.hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                if action.startswith("slider:"):
                    self.slider = action[7:]
                    self.set_slider(self.slider, self.slider_percent(x))
                elif action.startswith("ctl:"):
                    self.control(action[4:])
                elif action.startswith("claude:"):
                    i = int(action[7:])
                    if i < len(self.claude):
                        threading.Thread(target=controles.focus_session, args=(self.claude[i],),
                                         daemon=True).start()
                elif action.startswith("page:"):
                    self.page = int(action[5:])
                elif action.startswith("card:"):
                    self.card_click(action)
                elif action.startswith("timer:"):
                    cmd = action[6:]
                    if cmd == "toggle":
                        self.timer.toggle()
                    elif cmd == "reset":
                        self.timer.reset()
                    else:
                        self.timer.start(int(cmd))
                else:
                    self.media.command(action)
                return

    # -------------------------------------------------------- loop

    def goal_size(self, st):
        if self.open and (self.page >= len(PAGES) or self.page == CLAUDE_PAGE):
            rows = self.card_rows()[0] if self.page >= len(PAGES) else self.claude_rows()
            return OPEN_W, max(OPEN_H, CARD_Y0 + len(rows[:CARD_ROWS]) * (CARD_ROW_H + CARD_GAP) + 14)
        if self.open:
            return OPEN_W, OPEN_H
        agent = self.agent_pill()
        if agent and agent[0] != "working":
            w = self.f_pill.measure(agent[1]) / S + 2 * IDLE_PAD + 26
            return max(120, round(w / 2) * 2), IDLE_H
        if st and st["playing"]:
            return MEDIA_W, MEDIA_H
        clock, day = self.clock_texts()
        w = (self.f_pill.measure(clock) + self.f_pill_dim.measure(day)) / S + 2 * IDLE_PAD + 19
        if agent:  # Claude works: a small turning mark before the time
            w += 22
        return max(120, round(w / 2) * 2), IDLE_H

    def clock_texts(self):
        now = datetime.now()
        if self.timer.active():
            return "⏱ " + fmt_time(self.timer.remaining()), now.strftime("%H:%M")
        if self.timer.done_recently():
            return "⏱ Terminé", now.strftime("%H:%M")
        return now.strftime("%H:%M"), f"{DAYS[now.weekday()][:3]}. {now.day} {MONTHS[now.month - 1]}"

    def update_cards(self):
        """Every 2 s: which cards are in the bubble; fetch their rows in the background."""
        now = time.monotonic()
        if now - self.cards_checked >= 2:
            self.cards_checked = now
            try:
                self.cards = bubble_cards()
            except Exception:
                self.cards = []
            if self.page >= len(PAGES) + len(self.cards):
                self.page = 0
        for name in self.cards:
            feed = self.feeds.get(name)
            if feed is None:
                src = infos.SOURCES[name]()
                feed = self.feeds[name] = {"src": src, "rows": [{"label": "", "value": "Chargement…"}],
                                           "note": "", "next": now + src.FIRST_DELAY, "busy": False}
            if not feed["busy"] and now >= feed["next"]:
                feed["busy"] = True
                threading.Thread(target=self.fetch_card, args=(feed,), daemon=True).start()

    @staticmethod
    def fetch_card(feed):
        try:
            feed["rows"], feed["note"] = feed["src"].fetch()
        except Exception as exc:
            feed["rows"], feed["note"] = [{"label": "ERREUR", "value": str(exc)[:80]}], ""
        feed["next"] = time.monotonic() + feed["src"].EVERY
        feed["busy"] = False

    def card_rows(self):
        """(rows, note, title) of the card page shown."""
        k = self.page - len(PAGES)
        if not (0 <= k < len(self.cards)):
            return [], "", ""
        name = self.cards[k]
        feed = self.feeds.get(name)
        if feed is None:
            return [{"label": "", "value": "Chargement…"}], "", infos.SOURCES[name].TITLE
        return feed["rows"], feed["note"], infos.SOURCES[name].TITLE

    def ask_text(self, title, prompt):
        """A small always-on-top box under the bubble to type a line (a standard dialog
        would open behind the bubble). Enter = OK, Escape = cancel. Returns the text or None."""
        win = tk.Toplevel(self.root)
        win.title(title)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        result = {"text": None}
        tk.Label(win, text=prompt, font=("Segoe UI", 10)).pack(anchor="w", padx=12, pady=(10, 4))
        entry = tk.Entry(win, width=42, font=("Segoe UI", 11))
        entry.pack(padx=12, fill="x")

        def ok(_e=None):
            result["text"] = entry.get()
            win.destroy()

        buttons = tk.Frame(win)
        buttons.pack(anchor="e", padx=12, pady=10)
        tk.Button(buttons, text="Annuler", width=9, command=win.destroy).pack(side="right", padx=(6, 0))
        tk.Button(buttons, text="Ajouter", width=9, command=ok).pack(side="right")
        win.bind("<Return>", ok)
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + self.root.winfo_height() + 12
        win.geometry(f"+{max(0, x)}+{y}")
        win.lift()
        win.focus_force()
        entry.focus_set()
        win.grab_set()
        self.root.wait_window(win)
        return result["text"]

    def card_click(self, action):
        rows, _note, title = self.card_rows()
        i = int(action[5:])
        if i >= len(rows) or not rows[i].get("action"):
            return
        row = rows[i]
        args = ()
        if row.get("ask"):  # the action needs a text typed by the user
            typed = self.ask_text(title, row["ask"])
            if not typed or not typed.strip():
                return
            args = (typed,)
        if row.get("confirm"):
            import tkinter.messagebox as mb
            if not mb.askyesno(title, row["confirm"], parent=self.root):
                return
        name = self.cards[self.page - len(PAGES)]

        def go():
            try:
                row["action"](*args)
            except Exception:
                pass
            self.feeds[name]["next"] = time.monotonic() + 1.5  # show the effect
        threading.Thread(target=go, daemon=True).start()

    def tick(self):
        """Always schedules the next frame, even when this one fails: an error here (a window
        closed mid-check, the secure desktop of a UAC prompt or the lock screen) used to end
        the loop for good and leave the bubble frozen."""
        fast = False
        try:
            fast = self.frame()
        except Exception:
            pass
        finally:
            self.root.after(FAST_MS if fast else SLOW_MS, self.tick)

    def frame(self):
        """One frame. True while the bubble is resizing or music plays (redraw fast)."""
        self.update_cards()
        self.update_claude()
        if self.open and self.page == CONTROL_PAGE:
            self.update_controls()
        if self.timer.poll():  # the countdown just ended: beep and show it
            ring()
            if not self.unlocked.get():
                self.page, self.open = TIMER_PAGE, True
                if self.collapse_job:
                    self.root.after_cancel(self.collapse_job)
                self.collapse_job = self.root.after(DONE_SHOW * 1000, self.collapse)
        st, art = self.media.snapshot()
        self.check_fullscreen()
        gw, gh = self.goal_size(st)
        self.w += (gw - self.w) * 0.28
        self.h += (gh - self.h) * 0.28
        moving = abs(gw - self.w) > 0.6 or abs(gh - self.h) > 0.6
        if not moving:
            self.w, self.h = float(gw), float(gh)
        self.update_colors()
        if not self.hidden:
            self.place()
            self.render(st, art, settled=not moving)
        return bool(moving or (st and st["playing"]))

    def place(self):
        w, h = math.ceil(self.w * S), math.ceil(self.h * S)
        if (w, h) != self.win_size:
            cx, top = self.anchor
            self.root.geometry(f"{w}x{h}+{cx - w // 2}+{top}")
            self.cv.config(width=w, height=h)
            self.win_size = (w, h)

    def keep_in_front(self):
        """'Toujours au premier plan' (Réglages): read every 2 s, and the bubble goes back on top
        of the other always-on-top windows (Windows can slip one above it)."""
        now = time.monotonic()
        if now - self.front_checked < 2:
            return
        self.front_checked = now
        try:
            taskbar_guard()  # never leave the screen without a taskbar
        except Exception:
            pass
        self.front = get_bubble_front()
        if self.front and not self.hidden:
            try:
                hwnd = win32gui.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                win32gui.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # TOPMOST, no size/move/activate
            except win32gui.error:
                pass

    def check_fullscreen(self):
        """Hide while a video or a game fills the screen, like the mod does. Never with
        'Toujours au premier plan', and never for a plain maximized window (with the taskbar
        hidden it fills the screen too)."""
        self.keep_in_front()
        hwnd = win32gui.GetForegroundWindow()
        full = False
        if not self.front and hwnd and win32gui.GetClassName(hwnd) not in DESKTOP_CLASSES \
                and not win32gui.IsZoomed(hwnd):
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            full = l <= 0 and t <= 0 and r >= win32api.GetSystemMetrics(0) \
                and b >= win32api.GetSystemMetrics(1)
        if full != self.hidden:
            self.hidden = full
            self.root.withdraw() if full else self.root.deiconify()
            self.win_size = None

    def update_colors(self):
        if time.monotonic() - self.last_sample >= SAMPLE_EVERY:
            self.last_sample = time.monotonic()
            try:
                rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
                rgb = sample_wallpaper(rx, ry, rx + self.root.winfo_width(),
                                       ry + self.root.winfo_height())
            except Exception:
                rgb = None
            if rgb is not None:
                self.target = palette_from(rgb)
        glide(self.pal, self.target, 0.08)

    # -------------------------------------------------------- drawing

    def render(self, st, art, settled):
        cv, w, h = self.cv, self.w, self.h
        p = {k: hexc(v) for k, v in self.pal.items()}
        cv.delete("all")
        self.hits = []
        radius = h / 2 if h < 60 else 38
        agent = self.agent_pill()
        if not self.open and agent and agent[0] == "attention" and int(time.monotonic() * 1.5) % 2:
            rounded(cv, 1, 1, w - 1, h - 1, radius, fill=p["card"], outline=CLAUDE, width=2 * S)
        elif self.unlocked.get() or (self.timer.done_recently() and int(time.monotonic() * 2) % 2):
            # coloured rim: the bubble can be dragged, or the timer just ended (blinks)
            rounded(cv, 1, 1, w - 1, h - 1, radius, fill=p["card"], outline=p["accent"], width=2 * S)
        else:
            rounded(cv, 0, 0, w, h, radius, fill=p["card"], outline=p["card"])
        if settled:
            if self.open:
                if self.page >= len(PAGES):
                    self.draw_card(p)
                else:
                    [self.draw_player, self.draw_calendar, self.draw_weather, self.draw_timer,
                     self.draw_controls, self.draw_claude][self.page](p, st, art)
            elif self.agent_pill() and self.agent_pill()[0] != "working":
                self.draw_agent_pill(p, *self.agent_pill())
            elif st and st["playing"]:
                self.draw_media_pill(p, st, art)
            else:
                self.draw_clock_pill(p)
        cv.scale("all", 0, 0, S, S)

    def text(self, x, y, s, font, fill, anchor="w"):
        self.cv.create_text(x, y, text=s, font=font, fill=fill, anchor=anchor)

    def fit(self, s, font, max_w):
        if font.measure(s) <= max_w * S:
            return s
        while s and font.measure(s + "…") > max_w * S:
            s = s[:-1]
        return s.rstrip() + "…"

    def cover(self, art, size, radius, x, y, p):
        if art is None:
            rounded(self.cv, x, y, x + size, y + size, radius, fill=p["tile"], outline=p["tile"])
            self.text(x + size / 2, y + size / 2, "♪", self.f_title, p["accent"], "center")
            return
        key = (id(art), size)
        if key not in self.photos:
            self.photos = {k: v for k, v in self.photos.items() if k[0] == id(art)}
            self.photos[key] = rounded_photo(art.copy(), round(size * S), radius * S)
        self.cv.create_image(x, y, image=self.photos[key], anchor="nw")

    def wave(self, x0, x1, cy, playing, p, bars=5):
        gap = (x1 - x0) / bars
        t = time.monotonic()
        for i in range(bars):
            x = x0 + gap * i + gap / 2
            if playing:
                hh = 3 + 7 * abs(math.sin(t * (3.1 + i * 0.7) + i * 1.3))
                self.cv.create_line(x, cy - hh, x, cy + hh, fill=p["accent"], width=3 * S,
                                    capstyle="round")
            else:
                self.cv.create_oval(x - 1.2, cy - 1.2, x + 1.2, cy + 1.2, fill=LABEL, width=0)

    def draw_clock_pill(self, p):
        clock, day = self.clock_texts()
        x = IDLE_PAD
        if self.agent_pill():  # Claude works: a turning arc in Claude's orange
            cy, r = IDLE_H / 2, 6
            self.cv.create_oval(x, cy - r, x + 2 * r, cy + r, outline=p["track"], width=2 * S)
            self.cv.create_arc(x, cy - r, x + 2 * r, cy + r, start=-(time.monotonic() * 300) % 360,
                               extent=110, style="arc", outline=CLAUDE, width=2 * S)
            x += 22
        self.text(x, IDLE_H / 2, clock, self.f_pill, VALUE)
        x += self.f_pill.measure(clock) / S + 9
        self.cv.create_line(x, 10, x, IDLE_H - 10, fill=p["track"])
        self.text(x + 10, IDLE_H / 2, day, self.f_pill_dim, LABEL)

    def draw_media_pill(self, p, st, art):
        size = MEDIA_H - 12
        self.cover(art, size, size / 2, 6, 6, p)
        self.wave(MEDIA_W - 46, MEDIA_W - 16, MEDIA_H / 2, st["playing"], p)

    def page_title(self, p, title):
        self.text(24, 18, title, self.f_tiny, LABEL)

    def draw_player(self, p, st, art):
        if not st:
            self.page_title(p, "LECTEUR")
            self.text(OPEN_W / 2, OPEN_H / 2, "Rien en lecture", self.f_title, LABEL, "center")
            return
        self.cover(art, 64, 16, 24, 20, p)
        left, right = 24 + 64 + 18, OPEN_W - 24 - 32 - 16
        self.text(left, 44, self.fit(st["title"], self.f_title, right - left), self.f_title, VALUE)
        sub = " · ".join(x for x in (st["artist"], st["app"]) if x)
        self.text(left, 66, self.fit(sub, self.f_small, right - left), self.f_small, LABEL)
        self.wave(OPEN_W - 24 - 32, OPEN_W - 24, 52, st["playing"], p)

        y, bl, br = 114, 24 + 48, OPEN_W - 24 - 48
        prog = st["pos"] / st["end"] if st["end"] > 0 else 0
        self.text(bl - 8, y, fmt_time(st["pos"]), self.f_tiny, LABEL, "e")
        self.text(br + 8, y, "-" + fmt_time(st["end"] - st["pos"]), self.f_tiny, LABEL)
        self.cv.create_line(bl, y, br, y, fill=p["track"], width=5 * S, capstyle="round")
        tx = bl + (br - bl) * prog
        if prog > 0:
            self.cv.create_line(bl, y, tx, y, fill=p["accent"], width=5 * S, capstyle="round")
        self.cv.create_oval(tx - 4.5, y - 4.5, tx + 4.5, y + 4.5, fill=VALUE,
                            outline=p["accent"], width=1.6 * S)

        cy, cx = 148, OPEN_W / 2
        for dx, r, action in ((-64, 16, "prev"), (0, 22, "toggle"), (64, 16, "next")):
            x = cx + dx
            self.cv.create_oval(x - r, cy - r, x + r, cy + r, fill=p["tile"], width=0)
            self.hits.append((x - r - 6, cy - r - 6, x + r + 6, cy + r + 6, action))
        self.draw_skip(cx - 64, cy, -1)
        self.draw_skip(cx + 64, cy, 1)
        if st["playing"]:
            for dx in (-4, 4):
                self.cv.create_rectangle(cx + dx - 2, cy - 8, cx + dx + 2, cy + 8,
                                         fill=VALUE, width=0)
        else:
            self.cv.create_polygon(cx - 5, cy - 9, cx - 5, cy + 9, cx + 9, cy, fill=VALUE)

    def draw_skip(self, x, y, d):
        """Skip arrow: a triangle and a bar, pointing left (d=-1) or right (d=1)."""
        self.cv.create_polygon(x - 5 * d, y - 6, x - 5 * d, y + 6, x + 4 * d, y, fill=VALUE)
        self.cv.create_rectangle(x + 4 * d - 1, y - 6, x + 4 * d + 1, y + 6, fill=VALUE, width=0)

    def draw_calendar(self, p, _st, _art):
        today = date.today()
        self.text(24, 24, f"{MONTHS[today.month - 1].capitalize()} {today.year}", self.f_title, VALUE)
        col, x0 = 29, 24
        for i, d in enumerate("LMMJVSD"):
            self.text(x0 + col * i + col / 2, 50, d, self.f_tiny, LABEL, "center")
        weeks = calendar.Calendar().monthdayscalendar(today.year, today.month)
        row = min(19, 112 / len(weeks))
        for r, week in enumerate(weeks):
            y = 70 + row * r
            for i, n in enumerate(week):
                if not n:
                    continue
                x = x0 + col * i + col / 2
                if n == today.day:
                    self.cv.create_oval(x - 9, y - 9, x + 9, y + 9, fill=p["accent"], width=0)
                self.text(x, y, str(n), self.f_small, VALUE if n == today.day or i < 5 else LABEL,
                          "center")
        cx = 24 + col * 7 + (OPEN_W - 24 - (24 + col * 7)) / 2
        self.text(cx, 74, str(today.day), self.f_big, VALUE, "center")
        self.text(cx, 108, DAYS[today.weekday()].capitalize(), self.f_title, p["accent"], "center")
        self.text(cx, 130, f"Semaine {today.isocalendar()[1]}", self.f_small, LABEL, "center")

    def draw_weather(self, p, _st, _art):
        d = self.weather.data
        if not d:
            self.page_title(p, "MÉTÉO")
            self.text(OPEN_W / 2, OPEN_H / 2, "Chargement…", self.f_title, LABEL, "center")
            return
        self.text(24, 24, d["place"], self.f_small, LABEL)
        self.text(24, 66, d["sym"], self.f_sym, p["accent"])
        self.text(68, 66, f"{d['temp']}°", self.f_big, VALUE)
        self.text(24, 106, self.fit(d["sky"], self.f_title, 190), self.f_title, VALUE)
        self.text(24, 130, f"Ressenti {d['feels']}°  ·  {d['max']}° / {d['min']}°",
                  self.f_small, LABEL)
        self.text(24, 150, f"Humidité {d['hum']} %  ·  Vent {d['wind']} km/h", self.f_small, LABEL)
        rounded(self.cv, 222, 22, OPEN_W - 24, OPEN_H - 22, 14, fill=p["tile"], outline=p["tile"])
        span = (OPEN_W - 24 - 222) / 3
        for i, day in enumerate(d["days"]):
            x = 222 + span * i + span / 2
            self.text(x, 46, day["name"], self.f_tiny, LABEL, "center")
            self.text(x, 80, day["sym"], self.f_sym_small, p["accent"], "center")
            self.text(x, 114, f"{day['max']}°", self.f_small, VALUE, "center")
            self.text(x, 134, f"{day['min']}°", self.f_small, LABEL, "center")

    def draw_card(self, p):
        rows, note, title = self.card_rows()
        self.draw_rows(p, rows, note, title, "card")

    def draw_rows(self, p, rows, note, title, prefix):
        self.page_title(p, title.upper())
        if note:
            self.text(OPEN_W - 24, 18, self.fit(note, self.f_tiny, 160), self.f_tiny, LABEL, "e")
        x0, x1 = 24, OPEN_W - 24
        for i, r in enumerate(rows[:CARD_ROWS]):
            y = CARD_Y0 + i * (CARD_ROW_H + CARD_GAP)
            rounded(self.cv, x0, y, x1, y + CARD_ROW_H, 10, fill=p["tile"], outline=p["tile"])
            if r.get("icon"):
                r["icon"](self.cv, x0 + 17, y + CARD_ROW_H / 2, r.get("color") or p["accent"])
            tx = x0 + (34 if r.get("icon") else 12)
            right = r.get("right") or ""
            rw = self.f_tiny.measure(right) / S + 8 if right else 0
            if right:
                self.text(x1 - 10, y + CARD_ROW_H / 2, right, self.f_tiny, LABEL, "e")
            if r.get("label"):
                self.text(tx, y + 10, self.fit(r["label"], self.f_tiny, x1 - tx - 10 - rw), self.f_tiny, LABEL)
                vy = y + 24
            else:
                vy = y + CARD_ROW_H / 2
            self.text(tx, vy, self.fit(r.get("value", ""), self.f_pill, x1 - tx - 10 - rw), self.f_pill,
                      r.get("value_color") or VALUE)
            if r.get("action"):
                self.hits.append((x0, y, x1, y + CARD_ROW_H, f"{prefix}:{i}"))
        if len(rows) > CARD_ROWS:
            self.text(OPEN_W / 2, CARD_Y0 + CARD_ROWS * (CARD_ROW_H + CARD_GAP) + 2,
                      f"+ {len(rows) - CARD_ROWS} autres", self.f_tiny, LABEL, "center")

    def draw_timer(self, p, _st, _art):
        t = self.timer
        self.page_title(p, "MINUTEUR")
        left = t.remaining() if t.active() else t.total
        big = "Terminé" if t.done_recently() and not t.active() else fmt_time(left)
        self.text(24, 64, big, self.f_big, p["accent"] if t.done_recently() else VALUE)
        state = "en cours" if t.end is not None else "en pause" if t.left > 0 else \
            "choisis une durée" if not t.total else "prêt"
        self.text(24, 94, state, self.f_small, LABEL)
        y = 112  # progress bar
        self.cv.create_line(24, y, OPEN_W - 24, y, fill=p["track"], width=5 * S, capstyle="round")
        if t.total and t.active():
            x = 24 + (OPEN_W - 48) * (1 - left / t.total)
            if x > 25:
                self.cv.create_line(24, y, x, y, fill=p["accent"], width=5 * S, capstyle="round")
        bw, gap = 64, 10  # presets
        for i, m in enumerate(PRESETS):
            x = 24 + i * (bw + gap)
            on = t.total == m * 60 and t.active()
            rounded(self.cv, x, 132, x + bw, 162, 12, fill=p["accent"] if on else p["tile"],
                    outline=p["accent"] if on else p["tile"])
            self.text(x + bw / 2, 147, f"{m} min", self.f_small, VALUE, "center")
            self.hits.append((x, 132, x + bw, 162, f"timer:{m * 60}"))
        cy = 64  # play / pause and reset
        for cx, r, action in ((OPEN_W - 88, 22, "toggle"), (OPEN_W - 40, 16, "reset")):
            self.cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=p["tile"], width=0)
            self.hits.append((cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6, f"timer:{action}"))
        cx = OPEN_W - 88
        if t.end is not None:
            for dx in (-4, 4):
                self.cv.create_rectangle(cx + dx - 2, cy - 8, cx + dx + 2, cy + 8, fill=VALUE, width=0)
        else:
            self.cv.create_polygon(cx - 5, cy - 9, cx - 5, cy + 9, cx + 9, cy, fill=VALUE)
        cx = OPEN_W - 40  # reset: a small square
        self.cv.create_rectangle(cx - 5, cy - 5, cx + 5, cy + 5, fill=VALUE, width=0)

    # -------------------------------------------------------- Claude Code

    def update_claude(self):
        now = time.monotonic()
        if now - self.claude_checked >= 0.5:
            self.claude_checked = now
            self.claude = controles.claude_sessions()

    def agent_pill(self):
        """(kind, text) the pill shows for Claude Code, or None. attention > working > ready."""
        waiting = [s for s in self.claude if s.get("kind") == "attention"]
        if waiting:
            return "attention", f"{waiting[0]['project']} : Claude {controles.describe(waiting[0])}"
        working = [s for s in self.claude if s.get("kind") == "working"]
        if working:
            return "working", working[0]["project"]
        now = time.time()
        done = [s for s in self.claude if s.get("kind") in ("ready", "error")
                and now - s.get("at", 0) < READY_SHOW]
        if done:
            return done[0]["kind"], f"{done[0]['project']} : Claude {controles.describe(done[0])}"
        return None

    def draw_agent_pill(self, p, kind, text):
        cy, x = IDLE_H / 2, IDLE_PAD
        color = {"attention": CLAUDE, "ready": "#4CC38A", "error": "#E5484D"}[kind]
        glyph = {"attention": "\ue7ba", "ready": "\ue73e", "error": "\ue711"}[kind]  # warning, check, cancel
        self.text(x + 7, cy, glyph, self.f_icon_small, color, "center")
        self.text(x + 22, cy, text, self.f_pill, VALUE)

    def claude_rows(self):
        colors = {"attention": CLAUDE, "working": CLAUDE, "ready": "#4CC38A", "error": "#E5484D"}
        rows = []
        for s in self.claude:
            color = colors.get(s.get("kind"))

            def dot(cv, x, y, c, spin=s.get("kind") == "working"):
                cv.create_oval(x - 5, y - 5, x + 5, y + 5, fill=c, width=0)
                if spin:
                    cv.create_arc(x - 9, y - 9, x + 9, y + 9, start=-(time.monotonic() * 300) % 360,
                                  extent=100, style="arc", outline=c, width=1.6 * S)
            rows.append({"icon": dot, "color": color, "label": f"Claude {controles.describe(s)}",
                         "value": s.get("project", "Claude"), "action": True,
                         "right": controles.since_text(s.get("since", s.get("at", 0)))})
        return rows

    def draw_claude(self, p, _st, _art):
        rows = self.claude_rows()
        if not rows:
            self.page_title(p, "CLAUDE CODE")
            self.text(OPEN_W / 2, OPEN_H / 2 - 8, "Aucune session en cours", self.f_title, LABEL, "center")
            self.text(OPEN_W / 2, OPEN_H / 2 + 16, "Le suivi commence à ta prochaine question",
                      self.f_small, LABEL, "center")
            return
        self.draw_rows(p, rows, "clic = ouvrir la fenêtre", "Claude Code", "claude")

    # -------------------------------------------------------- control centre

    def update_controls(self):
        now = time.monotonic()
        if now - self.vol_checked >= 0.5 and self.slider != "vol":
            self.vol_checked = now
            self.vol = self.volume.get()
        self.radios.refresh()

    def slider_at(self, y):
        return next((n for n, cy in SLIDERS.items() if abs(y - cy) <= 16), None)

    def slider_value(self, name):
        if name == "vol":
            return self.vol[0] if self.vol else 0
        return self.bright.value or 0

    @staticmethod
    def slider_percent(x):
        return max(0, min(100, round((x - SLIDER_X0) * 100 / (SLIDER_X1 - SLIDER_X0))))

    def set_slider(self, name, value):
        value = max(0, min(100, value))
        if name == "vol":
            self.volume.set(value)
            self.vol = (value, False if value > 0 else (self.vol[1] if self.vol else False))
            self.vol_checked = time.monotonic()
        else:
            self.bright.set(value)

    def control(self, name):
        if name == "mute":
            self.volume.toggle_mute()
            self.vol_checked = 0.0
        elif name in ("wifi", "bluetooth"):
            self.radios.toggle(name)
        elif name == "capture":
            self.open = False
            self.root.after(350, controles.screen_capture)  # let the bubble shrink first
        elif name == "lock":
            controles.lock_pc()

    def draw_slider(self, p, name, glyph, value, enabled, glyph_action=None):
        cy = SLIDERS[name]
        self.text(36, cy, glyph, self.f_icon, VALUE if enabled else LABEL, "center")
        if glyph_action:
            self.hits.append((20, cy - 16, 52, cy + 16, glyph_action))
        x0, x1 = SLIDER_X0, SLIDER_X1
        self.cv.create_line(x0, cy, x1, cy, fill=p["track"], width=8 * S, capstyle="round")
        if not enabled:
            return
        x = x0 + (x1 - x0) * value / 100
        if value > 0:
            self.cv.create_line(x0, cy, x, cy, fill=p["accent"], width=8 * S, capstyle="round")
        self.cv.create_oval(x - 7, cy - 7, x + 7, cy + 7, fill=VALUE, outline=p["accent"], width=1.6 * S)
        self.text(OPEN_W - 24, cy, f"{value} %", self.f_small, VALUE, "e")
        self.hits.append((x0 - 10, cy - 14, x1 + 10, cy + 14, f"slider:{name}"))

    def draw_controls(self, p, _st, _art):
        self.page_title(p, "CONTRÔLES")
        vol = self.vol
        muted = bool(vol and vol[1])
        glyph = "\ue74f" if muted else "\ue767"  # mute, volume
        self.draw_slider(p, "vol", glyph, 0 if muted else (vol[0] if vol else 0), vol is not None, "ctl:mute")
        lum = self.bright.value
        if lum is False:
            self.text(36, SLIDERS["lum"], "\ue706", self.f_icon, LABEL, "center")
            self.text(SLIDER_X0, SLIDERS["lum"], "Luminosité : écran non compatible", self.f_small, LABEL)
        else:
            self.draw_slider(p, "lum", "\ue706", lum or 0, lum is not None)
        gap = 8
        tw = (OPEN_W - 48 - gap * (len(TILES) - 1)) / len(TILES)
        for i, (name, glyph, label) in enumerate(TILES):
            x = 24 + i * (tw + gap)
            on = self.radios.state.get(name) if name in ("wifi", "bluetooth") else False
            missing = name in ("wifi", "bluetooth") and name not in self.radios.state
            fill = p["accent"] if on else p["tile"]
            rounded(self.cv, x, TILE_Y0, x + tw, TILE_Y1, 12, fill=fill, outline=fill)
            fg = LABEL if missing else VALUE
            self.text(x + tw / 2, TILE_Y0 + 16, glyph, self.f_icon_small, fg, "center")
            self.text(x + tw / 2, TILE_Y0 + 34, label, self.f_tiny, fg, "center")
            if not missing:
                self.hits.append((x, TILE_Y0, x + tw, TILE_Y1, f"ctl:{name}"))

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Ile().run()
