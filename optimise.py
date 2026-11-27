"""PC boost for the hardware monitor : CPU, GPU and RAM.

boost() does three reversible things:
  * CPU/GPU: switches Windows to the most powerful power plan found
    ("Performances maximales", else "Haute performance"). The plan in use
    before is remembered.
  * CPU/GPU: background apps that eat CPU or GPU (not the window in front, not
    Windows itself) go to "below normal" priority, so the app in front gets
    the processor and the graphics card first.
  * RAM: trims the working set of every app except the one in front, so idle
    memory goes back to Windows.
restore() puts the old power plan and priorities back. The state lives in
%LOCALAPPDATA%\\OptimiseurPC\\optimise.json, shared by the widgets and the
Optimiseur PC app, so the boost survives a restart and both show the same state.
"""
import ctypes
import json
import os
import re
import subprocess
import time
from pathlib import Path

import psutil

try:
    import win32gui
    import win32process
except ImportError:
    win32gui = win32process = None
try:
    import win32pdh
except ImportError:
    win32pdh = None

STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "OptimiseurPC" / "optimise.json"
NO_WINDOW = 0x08000000
HIGH_PERF = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"  # same GUID on every Windows
GUID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\s*\((.*)\)", re.I)
CPU_MIN = 5.0  # % of the whole processor, to count as a heavy background app
GPU_MIN = 10.0  # % of the 3D engine
# Never touched: Windows itself, sound, and apps that stutter when slowed.
PROTECTED = {"system", "idle", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
             "lsass.exe", "winlogon.exe", "dwm.exe", "svchost.exe", "audiodg.exe", "explorer.exe",
             "fontdrvhost.exe", "memcompression", "msmpeng.exe", "searchhost.exe", "startmenuexperiencehost.exe",
             "shellexperiencehost.exe", "textinputhost.exe", "ctfmon.exe", "obs64.exe", "obs32.exe"}


def _powercfg(*args):
    oem = f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    out = subprocess.run(["powercfg", *args], capture_output=True, timeout=15,
                         creationflags=NO_WINDOW).stdout
    return out.decode(oem, errors="replace")


def plans():
    """{guid: name} of the power plans on this PC."""
    return {g.lower(): n.strip() for g, n in GUID.findall(_powercfg("/l"))}


def active_plan():
    found = GUID.findall(_powercfg("/getactivescheme"))
    return found[0][0].lower() if found else None


def performance_plan():
    all_plans = plans()
    for guid, name in all_plans.items():
        low = name.lower()
        if "performances maximales" in low or "ultimate performance" in low:
            return guid, name
    if HIGH_PERF in all_plans:
        return HIGH_PERF, all_plans[HIGH_PERF]
    return None, None


def foreground_pid():
    if win32gui is None:
        return None
    try:
        return win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[1]
    except Exception:
        return None


def trim_ram(skip=()):
    """Empty the working set of every process we may touch. Returns bytes freed."""
    before = psutil.virtual_memory().available
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    for pid in psutil.pids():
        if pid in skip or pid < 8:
            continue
        h = k32.OpenProcess(0x1000 | 0x0100, False, pid)  # QUERY_LIMITED_INFORMATION | SET_QUOTA
        if h:
            psapi.EmptyWorkingSet(h)
            k32.CloseHandle(h)
    time.sleep(0.5)
    return max(0, psutil.virtual_memory().available - before)


def _gpu_by_pid(seconds):
    """{pid: % of the 3D engine} measured over `seconds`, empty if unavailable."""
    if win32pdh is None:
        time.sleep(seconds)
        return {}
    try:
        q = win32pdh.OpenQuery()
        c = win32pdh.AddEnglishCounter(q, r"\GPU Engine(*engtype_3D)\Utilization Percentage")
        win32pdh.CollectQueryData(q)
        time.sleep(seconds)
        win32pdh.CollectQueryData(q)
        vals = win32pdh.GetFormattedCounterArray(c, win32pdh.PDH_FMT_DOUBLE)
        win32pdh.CloseQuery(q)
    except Exception:
        return {}
    usage = {}
    for inst, v in vals.items():
        m = re.match(r"pid_(\d+)_", inst)
        if m:
            usage[int(m.group(1))] = usage.get(int(m.group(1)), 0.0) + v
    return usage


def heavy_background(skip=()):
    """Background processes using a lot of CPU or GPU right now (1 s sample)."""
    procs = []
    for p in psutil.process_iter(["name"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except psutil.Error:
            pass
    gpu = _gpu_by_pid(1.0)
    ncpu = psutil.cpu_count() or 1
    heavy = []
    for p in procs:
        name = (p.info["name"] or "").lower()
        if p.pid in skip or name in PROTECTED or p.pid < 8:
            continue
        try:
            cpu = p.cpu_percent(None) / ncpu
        except psutil.Error:
            continue
        g = gpu.get(p.pid, 0.0)
        if cpu >= CPU_MIN or g >= GPU_MIN:
            heavy.append((p, cpu, g))
    return heavy


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state):
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def is_active():
    return bool(load_state().get("active"))


def boost(fg=None):
    """Optimise CPU, GPU and RAM. `fg` is the pid of the app the user works in
    (default: the window in front). Returns a summary dict with a short French `text`."""
    state = load_state()
    skip = {psutil.Process().pid}
    fg = fg or foreground_pid()
    if fg:  # the app in front and its helpers (browser tabs, game launchers)
        skip.add(fg)
        try:
            skip |= {c.pid for c in psutil.Process(fg).children(True)}
        except psutil.Error:
            pass

    # 1. power plan
    plan_name = None
    try:
        guid, plan_name = performance_plan()
        current = active_plan()
        if guid and current != guid:
            if not state.get("active"):
                state["old_plan"] = current
            _powercfg("/setactive", guid)
        elif guid and not state.get("active"):
            state["old_plan"] = None  # was already on it, nothing to undo
    except (OSError, subprocess.SubprocessError):
        plan_name = None

    # 2. slow down heavy background apps
    lowered = state.get("lowered", [])
    known = {(x["pid"], x["created"]) for x in lowered}
    names = []
    for p, cpu, gpu in heavy_background(skip):
        try:
            old = p.nice()
            if old != psutil.NORMAL_PRIORITY_CLASS:
                continue
            key = (p.pid, p.create_time())
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            if key not in known:
                lowered.append({"pid": p.pid, "created": key[1], "name": p.info["name"], "old": old})
            names.append(p.info["name"])
        except psutil.Error:
            continue

    # 3. RAM
    freed = trim_ram(skip)

    state.update(active=True, lowered=lowered, since=time.strftime("%Y-%m-%d %H:%M"))
    save_state(state)
    parts = [f"RAM +{freed / 1024**3:.1f} Go libre"]
    if plan_name:
        parts.append("perf. max" if "maximales" in plan_name.lower() else "haute perf.")
    if names:
        parts.append(f"{len(names)} appli{'s' if len(names) > 1 else ''} freinée{'s' if len(names) > 1 else ''}")
    return {"ok": True, "freed_gb": round(freed / 1024**3, 2), "plan": plan_name,
            "slowed": sorted(set(names)), "text": " · ".join(parts)}


def restore():
    """Undo boost(): old power plan, old priorities."""
    state = load_state()
    if not state.get("active"):
        return {"ok": True, "text": "Aucune optimisation en cours"}
    old = state.get("old_plan")
    if old:
        try:
            _powercfg("/setactive", old)
        except (OSError, subprocess.SubprocessError):
            pass
    back = 0
    for x in state.get("lowered", []):
        try:
            p = psutil.Process(x["pid"])
            if abs(p.create_time() - x["created"]) < 1:
                p.nice(x["old"])
                back += 1
        except psutil.Error:
            pass
    save_state({"active": False})
    plan = plans().get(old, "") if old else ""
    return {"ok": True, "text": f"Réglages remis{f' (mode {plan})' if plan else ''}", "restored": back}


if __name__ == "__main__":
    import sys
    print(json.dumps(restore() if "--restore" in sys.argv else boost(), ensure_ascii=False))
