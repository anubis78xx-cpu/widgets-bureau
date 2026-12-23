"""Control centre and Claude Code activity for the desktop bubble (ile).

- Volume: Windows master volume and mute (pycaw / Core Audio).
- Brightness: the screens' own brightness over DDC/CI (dxva2), every monitor at once.
- Radios: Wi-Fi and Bluetooth on/off (WinRT Windows.Devices.Radios).
- Claude: the Claude Code sessions reported by ile/claude_hook.py, and bringing the
  window of a session to the front.

Slow calls (DDC/CI, radios) run in background threads: the bubble never waits on them.
"""
import asyncio
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

CLAUDE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WidgetsBureau" / "claude"
STALE = 6 * 3600  # a session silent for this long is forgotten (closed without SessionEnd)
IDLE = 15 * 60  # "working" with no news for this long: the session was closed mid-work

user32 = ctypes.windll.user32


# ---------------------------------------------------------------- volume

class Volume:
    def __init__(self):
        self.ep = None

    def endpoint(self):
        if self.ep is None:
            from pycaw.pycaw import AudioUtilities
            self.ep = AudioUtilities.GetSpeakers().EndpointVolume
        return self.ep

    def get(self):
        """(percent, muted), or None when no output device answers."""
        try:
            ep = self.endpoint()
            return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())
        except Exception:
            self.ep = None  # the default device changed (headset plugged): look again next time
            return None

    def set(self, percent):
        try:
            ep = self.endpoint()
            ep.SetMasterVolumeLevelScalar(max(0, min(100, percent)) / 100, None)
            if percent > 0 and ep.GetMute():
                ep.SetMute(0, None)
        except Exception:
            self.ep = None

    def toggle_mute(self):
        try:
            ep = self.endpoint()
            ep.SetMute(0 if ep.GetMute() else 1, None)
        except Exception:
            self.ep = None


# ---------------------------------------------------------------- brightness (DDC/CI)

class _PhysMonitor(ctypes.Structure):
    _fields_ = [("handle", wintypes.HANDLE), ("desc", wintypes.WCHAR * 128)]


_MONITOR_CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                 ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)


def _with_monitors(fn):
    """Calls fn(handle) for each physical monitor; returns the list of results."""
    dxva2 = ctypes.windll.dxva2
    hmons = []
    cb = _MONITOR_CB(lambda h, dc, r, l: hmons.append(h) or True)
    user32.EnumDisplayMonitors(None, None, cb, 0)
    out = []
    for hm in hmons:
        n = wintypes.DWORD()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hm, ctypes.byref(n)) or not n.value:
            continue
        arr = (_PhysMonitor * n.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(hm, n, arr):
            continue
        try:
            for m in arr:
                out.append(fn(dxva2, m.handle))
        finally:
            dxva2.DestroyPhysicalMonitors(n, arr)
    return out


class Brightness:
    """Value read once at start (DDC/CI is slow), then kept in step with what we set."""

    def __init__(self):
        self.value = None  # None = unknown yet, False = no screen answers DDC/CI
        self.want = None
        self.wake = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def read(self):
        def one(dxva2, h):
            lo, cur, hi = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
            if dxva2.GetMonitorBrightness(h, ctypes.byref(lo), ctypes.byref(cur), ctypes.byref(hi)) \
                    and hi.value > lo.value:
                return round((cur.value - lo.value) * 100 / (hi.value - lo.value))
            return None
        found = [v for v in _with_monitors(one) if v is not None]
        return found[0] if found else False

    def run(self):
        try:
            self.value = self.read()
        except Exception:
            self.value = False
        while True:
            self.wake.wait()
            self.wake.clear()
            time.sleep(0.15)  # a drag sends many values: only the last one is applied
            want = self.want
            if want is None:
                continue

            def one(dxva2, h):
                lo, cur, hi = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
                if dxva2.GetMonitorBrightness(h, ctypes.byref(lo), ctypes.byref(cur), ctypes.byref(hi)):
                    dxva2.SetMonitorBrightness(h, lo.value + round((hi.value - lo.value) * want / 100))
            try:
                _with_monitors(one)
            except Exception:
                pass

    def set(self, percent):
        if self.value is False:
            return
        self.value = self.want = max(0, min(100, round(percent)))
        self.wake.set()


# ---------------------------------------------------------------- radios

class Radios:
    """Wi-Fi and Bluetooth state, refreshed every few seconds while the page is shown."""

    def __init__(self):
        self.state = {}  # "wifi" / "bluetooth" -> True / False
        self.radios = {}
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.checked = 0.0
        self.refresh()

    async def _load(self):
        from winrt.windows.devices.radios import Radio, RadioKind, RadioState
        if not self.radios:
            await Radio.request_access_async()
        found = {}
        for r in await Radio.get_radios_async():
            if r.kind == RadioKind.WI_FI:
                found.setdefault("wifi", r)
            elif r.kind == RadioKind.BLUETOOTH:
                found.setdefault("bluetooth", r)
        self.radios = found
        self.state = {k: r.state == RadioState.ON for k, r in found.items()}

    def refresh(self, every=3.0):
        if time.monotonic() - self.checked < every:
            return
        self.checked = time.monotonic()
        asyncio.run_coroutine_threadsafe(self._safe(self._load()), self.loop)

    @staticmethod
    async def _safe(coro):
        try:
            await coro
        except Exception:
            pass

    def toggle(self, name):
        radio = self.radios.get(name)
        if radio is None:
            return
        on = not self.state.get(name)
        self.state[name] = on  # show it at once, corrected by the next refresh

        async def go():
            from winrt.windows.devices.radios import RadioState
            await radio.set_state_async(RadioState.ON if on else RadioState.OFF)
            self.checked = 0.0
            await self._load()
        asyncio.run_coroutine_threadsafe(self._safe(go()), self.loop)


# ---------------------------------------------------------------- quick actions

def screen_capture():
    os.startfile("ms-screenclip:")


def lock_pc():
    user32.LockWorkStation()


# ---------------------------------------------------------------- Claude Code

ACTIVITY = {"thinking": "réfléchit", "reading": "lit des fichiers", "editing": "modifie le code",
            "running": "lance une commande", "permission": "attend ton accord",
            "question": "te pose une question"}


def claude_sessions():
    """Live Claude Code sessions, newest first: dicts with project, kind, activity, at, since."""
    out = []
    now = time.time()
    try:
        files = list(CLAUDE_DIR.glob("*.json"))
    except OSError:
        return out
    for f in files:
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if now - s.get("at", 0) > STALE:
            try:
                f.unlink()
            except OSError:
                pass
            continue
        s["id"] = f.stem
        if s.get("kind") in ("working", "attention") and now - s.get("at", 0) > IDLE:
            s["kind"] = "idle"  # no turning mark nor alert for a session that went quiet
        out.append(s)
    out.sort(key=lambda s: s.get("at", 0), reverse=True)
    return out


def describe(s):
    kind = s.get("kind")
    if kind == "attention":
        return ACTIVITY.get(s.get("activity"), "attend ton accord")
    if kind == "ready":
        return "a fini"
    if kind == "error":
        return "s'est arrêté sur une erreur"
    if kind == "idle":
        return "inactif"
    return ACTIVITY.get(s.get("activity"), "travaille")


def since_text(t):
    sec = max(0, time.time() - t)
    if sec < 60:
        return "à l'instant"
    if sec < 3600:
        return f"{int(sec // 60)} min"
    return f"{int(sec // 3600)} h {int(sec % 3600 // 60):02d}"


def focus_session(s):
    """Brings the window of this session to the front: VS Code or a terminal whose title
    names the project, else any VS Code window. True when a window was found."""
    import win32con
    import win32gui
    import win32process
    import psutil

    project = (s.get("project") or "").lower()
    best = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return True
        try:
            exe = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
        except Exception:
            return True
        if exe not in ("code.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
                       "claude.exe", "conhost.exe"):
            return True
        score = (2 if project and project in title.lower() else 0) + (1 if exe == "code.exe" else 0)
        best.append((score, hwnd))
        return True

    win32gui.EnumWindows(visit, None)
    if not best:
        return False
    hwnd = max(best)[1]
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    user32.keybd_event(0x12, 0, 0, 0)  # a tap on Alt lets this process move the focus
    user32.keybd_event(0x12, 0, 2, 0)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    return True
