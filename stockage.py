"""Drives and USB keys for the "Disques et USB" card .

drives()   every drive letter with its disk (SSD, HDD, USB), space used, disk number.
optimise() frees space and optimises the drives:
             * deletes temporary files older than a day (%TEMP% of the user),
               files in use are skipped;
             * runs Windows' own "Optimize drives" (defrag /O) on every drive:
               TRIM on SSDs, defragmentation on hard disks. It needs the admin
               rights, so Windows asks once (UAC) and it runs at low priority.
eject(L)   safely removes the USB drive holding letter L (like the tray icon).
"""
import ctypes
import json
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

import psutil

NO_WINDOW = 0x08000000
DAY = 24 * 3600
MEDIA = {"SSD": "SSD", "HDD": "HDD"}

_ps_cache = {"letters": None, "info": {}}


def _powershell(script, timeout=30):
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                         timeout=timeout, creationflags=NO_WINDOW).stdout
    return out.decode("utf-8", errors="replace").strip()


def _disk_info():
    """{letter: {"bus", "media", "num", "model"}} from Windows' storage cmdlets (1 to 2 s)."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "$pd = @{}; Get-PhysicalDisk | % { $pd[\"$($_.DeviceId)\"] = \"$($_.MediaType)\" }; "
              "Get-Partition | ? DriveLetter | % { $d = Get-Disk -Number $_.DiskNumber; "
              "[pscustomobject]@{L=\"$($_.DriveLetter)\"; Bus=\"$($d.BusType)\"; "
              "Media=$pd[\"$($_.DiskNumber)\"]; Num=$_.DiskNumber; Model=$d.FriendlyName} } "
              "| ConvertTo-Json -Compress")
    try:
        rows = json.loads(_powershell(script) or "[]")
    except (ValueError, OSError, subprocess.SubprocessError):
        return {}
    rows = [rows] if isinstance(rows, dict) else rows
    return {r["L"].upper(): {"bus": r.get("Bus") or "", "media": MEDIA.get(r.get("Media") or "", ""),
                             "num": r.get("Num"), "model": (r.get("Model") or "").strip()} for r in rows}


def _label(letter):
    buf = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(f"{letter}:\\", buf, 261, None, None, None, None, 0)
    return buf.value if ok else ""


def letters():
    """Drive letters with a file system (no empty CD drive)."""
    out = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        out.append(part.mountpoint[0].upper())
    return sorted(set(out))


def drives():
    """List of drives: letter, name, kind ("SSD", "HDD", "USB" ...), usb, num, total, used, percent."""
    found = letters()
    if found != _ps_cache["letters"]:  # the PowerShell part is slow, only redo it on change
        _ps_cache.update(letters=found, info=_disk_info())
    out = []
    for letter in found:
        try:
            u = psutil.disk_usage(f"{letter}:\\")
        except OSError:
            continue
        info = _ps_cache["info"].get(letter, {})
        usb = info.get("bus", "").upper() == "USB"
        kind = " ".join(x for x in ("USB" if usb else info.get("bus", ""), info.get("media", "")) if x)
        out.append({"letter": letter, "name": _label(letter) or info.get("model") or "Disque local",
                    "kind": kind or "Disque", "usb": usb, "num": info.get("num"),
                    "total": u.total, "used": u.used, "free": u.free, "percent": u.percent})
    return out


# ---------------------------------------------------------------- optimise

def clean_temp(max_age=DAY):
    """Delete the user's temporary files older than max_age. Returns bytes freed."""
    freed, now = 0, time.time()
    root = Path(os.environ.get("TEMP", ""))
    if not root.is_dir():
        return 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            f = Path(dirpath) / name
            try:
                st = f.stat()
                if now - st.st_mtime > max_age:
                    f.unlink()
                    freed += st.st_size
            except OSError:
                pass  # in use or protected: leave it
        if Path(dirpath) != root:
            try:
                os.rmdir(dirpath)  # only succeeds when empty
            except OSError:
                pass
    return freed


class SHELLEXECUTEINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def defrag(drive_letters):
    """Windows "Optimize drives" (defrag /O) on these letters, with the admin prompt.
    Waits for the end. Returns "ok", "refused" (UAC said no) or "error"."""
    if not drive_letters:
        return "ok"
    args = " ".join(f"{d}:" for d in drive_letters) + " /O"
    info = SHELLEXECUTEINFO(cbSize=ctypes.sizeof(SHELLEXECUTEINFO), fMask=0x40,  # NOCLOSEPROCESS
                            lpVerb="runas", lpFile="defrag.exe", lpParameters=args, nShow=0)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return "refused" if ctypes.get_last_error() == 1223 else "error"  # 1223: UAC cancelled
    k32 = ctypes.WinDLL("kernel32")
    k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k32.CloseHandle(info.hProcess)
    return "ok" if code.value == 0 else "error"


def optimise(progress=None, clean=True, trim=True, usb=True, only=None):
    """Clean temp files, then optimise the drives. `progress(text)` gets short updates.
    clean: temp files; trim: Windows optimisation; usb: include USB drives;
    only: a list of letters to optimise instead of every drive."""
    say = progress or (lambda _t: None)
    freed, result, parts = 0, None, []
    if clean:
        say("Nettoyage des fichiers temporaires…")
        freed = clean_temp()
        parts.append(f"{freed / 1024**3:.1f} Go de fichiers temporaires supprimés" if freed >= 50 * 1024**2
                     else f"{freed / 1024**2:.0f} Mo de fichiers temporaires supprimés")
    wanted = [x.upper()[:1] for x in only or []]
    targets = [d["letter"] for d in drives()
               if (usb or not d["usb"]) and (not wanted or d["letter"] in wanted)]
    if trim and targets:
        say(f"Optimisation de {', '.join(t + ':' for t in targets)} (accepte la demande Windows)…")
        result = defrag(targets)
        parts.append({"ok": "disques optimisés", "refused": "optimisation refusée (droits admin)",
                      "error": "optimisation Windows en échec"}[result])
    if not parts:
        parts.append("rien à faire")
    return {"ok": result != "error", "freed_mb": round(freed / 1024**2), "defrag": result,
            "drives": targets, "text": " · ".join(parts)}


# ---------------------------------------------------------------- eject

def _disk_device_id(num):
    script = f"(Get-CimInstance Win32_DiskDrive -Filter 'Index={int(num)}').PNPDeviceID"
    return _powershell(script, timeout=15)


def eject(letter):
    """Safely remove the USB drive holding `letter`. Returns {"ok", "text"}."""
    letter = letter.strip(":\\ ").upper()[:1]
    drive = next((d for d in drives() if d["letter"] == letter), None)
    if drive is None:
        return {"ok": False, "text": f"Pas de lecteur {letter}:"}
    if not drive["usb"]:
        return {"ok": False, "text": f"{letter}: n'est pas un disque USB"}
    dev_id = _disk_device_id(drive["num"]) if drive["num"] is not None else ""
    if not dev_id:
        return {"ok": False, "text": f"Je ne trouve pas le périphérique de {letter}:"}
    cfg = ctypes.windll.cfgmgr32
    node = wintypes.DWORD()
    if cfg.CM_Locate_DevNodeW(ctypes.byref(node), dev_id, 0) != 0:
        return {"ok": False, "text": f"Je ne trouve pas le périphérique de {letter}:"}
    veto, name = ctypes.c_int(), ctypes.create_unicode_buffer(260)
    # The disk itself, then its parent (the USB adapter) if the disk alone cannot go.
    for _ in range(2):
        if cfg.CM_Request_Device_EjectW(node, ctypes.byref(veto), name, 260, 0) == 0 and veto.value == 0:
            return {"ok": True, "text": f"{letter}: peut être débranché en toute sécurité"}
        parent = wintypes.DWORD()
        if cfg.CM_Get_Parent(ctypes.byref(parent), node, 0) != 0:
            break
        node = parent
    return {"ok": False, "text": f"{letter}: est encore utilisé, ferme les fichiers ouverts dessus"}


def io_by_disk():
    """{disk number: (read bytes, write bytes)} since boot."""
    out = {}
    for key, c in (psutil.disk_io_counters(perdisk=True) or {}).items():
        if key.lower().startswith("physicaldrive"):
            out[int(key[13:])] = (c.read_bytes, c.write_bytes)
    return out


if __name__ == "__main__":
    import sys
    if "--optimise" in sys.argv:
        print(json.dumps(optimise(print), ensure_ascii=False))
    else:
        print(json.dumps(drives(), ensure_ascii=False))
