"""Customise the Explorer "Ce PC" (This PC) window, for the current Windows user only.

    python widgets/cepc/ce_pc.py apply      icons + Network connections + Printers in Ce PC
    python widgets/cepc/ce_pc.py restore    put Windows back as it was
    python widgets/cepc/ce_pc.py preview    draw the icons into one PNG (no change to Windows)
    python widgets/cepc/ce_pc.py refresh    redo the icons only if the wallpaper colors changed
                                            (run at every logon by widgets_bureau.py --demarrage)

Icon colors come from the wallpaper the desktop really shows (the desktop window is
captured, so a picture, a slideshow or a theme all work; the Windows wallpaper file is
the fallback): its most vivid colors, one per kind of icon, each as a two-step gradient.

What apply does (HKCU only, no admin rights, nothing outside the user's profile):
  * draws icons in the Widgets Bureau style (squircle in the wallpaper colors, white glyph)
    into %LOCALAPPDATA%\\WidgetsBureau\\icones: SSD, HDD, USB, CD, network, printer
    (file names carry a color stamp, so Explorer never shows a cached old color);
  * gives each drive letter its icon (SSD / HDD inside the PC, USB for USB drives,
    CD for the optical drive), via HKCU\\Software\\Classes\\Applications\\Explorer.exe\\Drives;
  * adds "Connexions réseau" (Ethernet, Wi-Fi) and "Imprimantes" to Ce PC as network
    locations (folder shortcuts in %APPDATA%\\Microsoft\\Windows\\Network Shortcuts), with
    the same style of icon. Windows lists network locations after the drives, so Ce PC
    reads: hard disks (C, D), USB drives, the CD/DVD drive, then network and printers
    (drives come in letter order, Windows does not let an app reorder them).
Everything it writes is listed in applied.json next to the icons, so restore removes
exactly that. Prints one JSON line.
"""
import colorsys
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import winreg
from pathlib import Path

from PIL import Image, ImageDraw

ICONS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WidgetsBureau" / "icones"
STATE = ICONS / "applied.json"
DRIVES_KEY = r"Software\Classes\Applications\Explorer.exe\Drives"
NS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\MyComputer\NameSpace"
CLSID_KEY = r"Software\Classes\CLSID"
NETWORK_SHORTCUTS = Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / "Network Shortcuts"
EXTRAS = {  # name: (shell parsing path, icon)
    "Connexions réseau": ("::{26EE0668-A00A-44D7-9371-BEB064C98683}\\3\\"
                          "::{7007ACC7-3202-11D1-AAD2-00805FC1270E}", "reseau"),
    "Imprimantes": ("::{21EC2020-3AEA-1069-A2DD-08002B30309D}\\::{2227A280-3AEA-1069-A2DE-08002B30309D}",
                    "imprimante"),
}
FOLDER_SHORTCUT = "{0AFACED1-E828-11D1-9187-B532F1E9575D}"
NO_WINDOW = 0x08000000

N = 1024
VIOLET, INDIGO, WHITE = (124, 92, 255), (67, 56, 202), (250, 250, 255)
TINTS = {  # each kind keeps the logo's violet, with its own second color so they read apart
    "ssd": (VIOLET, INDIGO), "hdd": ((96, 112, 255), (52, 64, 190)), "usb": ((168, 85, 247), (110, 40, 200)),
    "cd": ((236, 72, 153), (150, 40, 160)), "reseau": ((56, 189, 248), (37, 99, 235)),
    "imprimante": ((52, 211, 153), (13, 148, 136)),
}


# ---------------------------------------------------------------- wallpaper colors

KINDS = ("ssd", "hdd", "usb", "cd", "reseau", "imprimante")


def wallpaper_image():
    """What the desktop shows right now (desktop window capture), else the wallpaper file."""
    try:
        import win32gui
        import win32ui
        h = win32gui.FindWindow("Progman", None)
        l, t, r, b = win32gui.GetWindowRect(h)
        w, hh = r - l, b - t
        hdc = win32gui.GetWindowDC(h)
        dc = win32ui.CreateDCFromHandle(hdc)
        mem = dc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(dc, w, hh)
        mem.SelectObject(bmp)
        ctypes.windll.user32.PrintWindow(h, mem.GetSafeHdc(), 2)
        info = bmp.GetInfo()
        im = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bmp.GetBitmapBits(True),
                              "raw", "BGRX", 0, 1).copy()
        mem.DeleteDC()
        dc.DeleteDC()
        win32gui.ReleaseDC(h, hdc)
        win32gui.DeleteObject(bmp.GetHandle())
        if max(im.resize((8, 8)).getextrema()[c][1] for c in range(3)) > 20:  # not a blank capture
            return im
    except Exception:
        pass
    f = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Themes" / "TranscodedWallpaper"
    return Image.open(f).convert("RGB")


def _hsv(rgb):
    return colorsys.rgb_to_hsv(*(c / 255 for c in rgb))


def _rgb(h, s, v):
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h % 1.0, max(0, min(1, s)), max(0, min(1, v))))


def wallpaper_tints(img=None):
    """{kind: (top, bottom)} from the wallpaper's most vivid colors, readable with white glyphs."""
    img = (img or wallpaper_image()).resize((160, 90))
    counts = img.quantize(colors=16, method=Image.Quantize.MEDIANCUT).convert("RGB").getcolors(160 * 90)
    scored = []
    for n, rgb in counts:
        h, s, v = _hsv(rgb)
        if s >= 0.25 and v >= 0.25:  # skip greys and near blacks
            scored.append((n * (s * v) ** 1.5, h, s, v))
    scored.sort(reverse=True)
    hues = []
    for _score, h, s, v in scored:  # distinct hues, most present and vivid first
        if all(min(abs(h - x), 1 - abs(h - x)) > 0.085 for x, _s, _v in hues):
            hues.append((h, s, v))
    if not hues:
        hues = [(0.72, 0.65, 0.9)]  # no color in the wallpaper: the logo's violet
    while len(hues) < len(KINDS):  # not enough colors: step around the ones found
        h, s, v = hues[len(hues) % max(1, len(hues))] if hues else (0.72, 0.65, 0.9)
        hues.append((h + 0.05 * (1 if len(hues) % 2 else -1) * (1 + len(hues) // 2), s, v))
    tints = {}
    for kind, (h, s, v) in zip(KINDS, hues):
        s = max(0.55, min(0.9, s))  # vivid enough to read as a color, never neon
        tints[kind] = (_rgb(h, s * 0.85, 0.95), _rgb(h + 0.02, min(1, s * 1.1), 0.62))
    return tints


def stamp(tints):
    return hashlib.sha1(json.dumps(tints, sort_keys=True).encode()).hexdigest()[:8]


# ---------------------------------------------------------------- drawing

def base(kind):
    top, bottom = TINTS[kind]
    g = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        g.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    g = g.resize((N, N), Image.BICUBIC)
    mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(mask).rounded_rectangle((40, 40, N - 40, N - 40), 230, fill=255)
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    img.paste(g, (0, 0), mask)
    return img, ImageDraw.Draw(img)


def glyph(kind, d):
    w = WHITE
    if kind == "ssd":  # a flat drive with chips
        d.rounded_rectangle((210, 330, 814, 694), 70, fill=w)
        for x in (290, 450, 610):
            d.rounded_rectangle((x, 410, x + 120, 530), 24, fill=TINTS[kind][1])
        d.rounded_rectangle((290, 580, 730, 620), 20, fill=TINTS[kind][0])
    elif kind == "hdd":  # a disk with its platter and arm
        d.rounded_rectangle((250, 200, 774, 824), 80, fill=w)
        c = TINTS[kind][1]
        d.ellipse((330, 260, 694, 624), outline=c, width=40)
        d.ellipse((480, 410, 544, 474), fill=c)
        d.line((512, 442, 650, 700), fill=c, width=44)
        d.ellipse((620, 670, 690, 740), fill=c)
    elif kind == "usb":  # a USB stick
        d.rounded_rectangle((382, 150, 642, 360), 30, fill=w)
        d.rectangle((440, 210, 490, 260), fill=TINTS[kind][1])
        d.rectangle((534, 210, 584, 260), fill=TINTS[kind][1])
        d.rounded_rectangle((322, 330, 702, 860), 90, fill=w)
        d.ellipse((462, 560, 562, 660), fill=TINTS[kind][0])
    elif kind == "cd":  # a disc
        d.ellipse((200, 200, 824, 824), fill=w)
        d.ellipse((290, 290, 734, 734), outline=TINTS[kind][0], width=22)
        d.ellipse((422, 422, 602, 602), fill=TINTS[kind][1])
        d.ellipse((472, 472, 552, 552), fill=w)
    elif kind == "reseau":  # an Ethernet plug
        d.rounded_rectangle((300, 260, 724, 640), 50, fill=w)
        d.rectangle((420, 640, 604, 740), fill=w)
        d.rectangle((470, 740, 554, 860), fill=w)
        for i in range(5):
            x = 352 + i * 68
            d.rounded_rectangle((x, 300, x + 36, 420), 14, fill=TINTS[kind][1])
    elif kind == "imprimante":  # a printer with its sheet
        d.rounded_rectangle((330, 180, 694, 400), 30, fill=w)
        d.rounded_rectangle((200, 360, 824, 700), 80, fill=w)
        d.rounded_rectangle((330, 600, 694, 850), 30, fill=w)
        d.rectangle((330, 600, 694, 640), fill=TINTS[kind][1])
        for y in (690, 750):
            d.rounded_rectangle((380, y, 644, y + 28), 14, fill=TINTS[kind][0])
        d.ellipse((690, 430, 750, 490), fill=TINTS[kind][1])


def draw(kind):
    img, d = base(kind)
    glyph(kind, d)
    return img


def write_icons(tag=""):
    ICONS.mkdir(parents=True, exist_ok=True)
    out = {}
    for kind in TINTS:
        f = ICONS / (f"{kind}-{tag}.ico" if tag else f"{kind}.ico")
        draw(kind).resize((256, 256), Image.LANCZOS).save(
            f, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        out[kind] = str(f)
    return out


# ---------------------------------------------------------------- drives

def drive_kinds():
    """{letter: kind} from Windows' storage info (USB bus, SSD/HDD media, CD drives)."""
    script = ("$pd=@{}; Get-PhysicalDisk | % { $pd[\"$($_.DeviceId)\"]=\"$($_.MediaType)\" }; "
              "$p = Get-Partition | ? DriveLetter | % { $d=Get-Disk -Number $_.DiskNumber; "
              "[pscustomobject]@{L=\"$($_.DriveLetter)\"; Bus=\"$($d.BusType)\"; M=$pd[\"$($_.DiskNumber)\"]} }; "
              "$c = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=5' | % { [pscustomobject]@{L=$_.DeviceID[0]; Bus='CD'; M=''} }; "
              "@($p) + @($c) | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                         timeout=30, creationflags=NO_WINDOW).stdout.strip()
    rows = json.loads(out or "[]")
    rows = [rows] if isinstance(rows, dict) else rows
    kinds = {}
    for r in rows:
        bus, media = (r.get("Bus") or "").upper(), (r.get("M") or "").upper()
        kinds[str(r["L"]).upper()] = ("cd" if bus == "CD" else "usb" if bus == "USB"
                                      else "hdd" if media == "HDD" else "ssd")
    return kinds


def set_value(path, value):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, value)


def delete_tree(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                delete_tree(f"{path}\\{sub}")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except OSError:
        pass


def folder_shortcut(folder, shell_path, icon):
    """A folder shortcut (opens inside the same Explorer window) to a shell folder."""
    import pythoncom
    from win32com.shell import shell
    folder.mkdir(parents=True, exist_ok=True)
    pidl, _ = shell.SHILCreateFromPath(shell_path, 0)
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                      shell.IID_IShellLink)
    link.SetIDList(pidl)
    link.SetIconLocation(icon, 0)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(folder / "target.lnk"), 0)
    ini = folder / "desktop.ini"
    if ini.exists():
        ctypes.windll.kernel32.SetFileAttributesW(str(ini), 0x80)  # normal, so it can be rewritten
    ini.write_text(f"[.ShellClassInfo]\nCLSID2={FOLDER_SHORTCUT}\nFlags=2\nIconResource={icon},0\n",
                   encoding="utf-16")
    ctypes.windll.kernel32.SetFileAttributesW(str(ini), 0x2 | 0x4)  # hidden + system
    ctypes.windll.kernel32.SetFileAttributesW(str(folder), 0x1)  # read-only: Windows reads desktop.ini


def remove_folder_shortcut(folder):
    for f in (folder / "desktop.ini", folder / "target.lnk"):
        try:
            ctypes.windll.kernel32.SetFileAttributesW(str(f), 0x80)
            f.unlink()
        except OSError:
            pass
    try:
        ctypes.windll.kernel32.SetFileAttributesW(str(folder), 0x80)
        folder.rmdir()
    except OSError:
        pass


def refresh_explorer():
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


# ---------------------------------------------------------------- actions

def apply(tints=None):
    tints = tints or wallpaper_tints()
    TINTS.update(tints)
    tag = stamp(tints)
    icons = write_icons(tag)
    kinds = drive_kinds()
    written = []
    for letter, kind in kinds.items():
        key = f"{DRIVES_KEY}\\{letter}\\DefaultIcon"
        set_value(key, icons[kind])
        written.append(f"{DRIVES_KEY}\\{letter}")
    for old in ("{7007ACC7-3202-11D1-AAD2-00805FC1270E}", "{2227A280-3AEA-1069-A2DE-08002B30309D}"):
        delete_tree(f"{NS_KEY}\\{old}")  # first version put them in front of the drives
        delete_tree(f"{CLSID_KEY}\\{old}")
    folders = []
    for name, (shell_path, kind) in EXTRAS.items():
        folder = NETWORK_SHORTCUTS / name
        folder_shortcut(folder, shell_path, icons[kind])
        folders.append(str(folder))
    STATE.write_text(json.dumps({"keys": written, "folders": folders, "drives": kinds, "stamp": tag,
                                 "tints": tints}, indent=1), encoding="utf-8")
    for old in ICONS.glob("*.ico"):  # icons of an older wallpaper, no longer used
        if old.stem.rsplit("-", 1)[-1] != tag:
            try:
                old.unlink()
            except OSError:
                pass
    refresh_explorer()
    return {"success": True, "drives": kinds, "added": list(EXTRAS), "colors": tints}


def refresh():
    """At logon: redo the icons only when the wallpaper colors (or the drives) changed."""
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"success": True, "skipped": "Ce PC pas personnalisé"}
    tints = wallpaper_tints()
    if stamp(tints) == state.get("stamp") and set(drive_kinds()) == set(state.get("drives", {})):
        return {"success": True, "skipped": "mêmes couleurs"}
    return apply(tints)


def restore():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    keys = state.get("keys", [])
    for path in keys:
        delete_tree(path)
    for folder in state.get("folders", []):
        remove_folder_shortcut(Path(folder))
    STATE.unlink(missing_ok=True)
    refresh_explorer()
    return {"success": True, "removed": len(keys)}


def preview(out):
    TINTS.update(wallpaper_tints())
    sheet = Image.new("RGB", (len(TINTS) * 200 + 20, 300), (30, 31, 36))
    light = Image.new("RGB", (sheet.width, 80), (243, 243, 247))
    sheet.paste(light, (0, 220))
    for i, kind in enumerate(TINTS):
        img = draw(kind)
        big = img.resize((160, 160), Image.LANCZOS)
        sheet.paste(big, (20 + i * 200, 20), big)
        for j, s in enumerate((48, 32, 16)):
            sm = img.resize((s, s), Image.LANCZOS)
            sheet.paste(sm, (20 + i * 200 + j * 58, 232), sm)
    sheet.save(out)
    return {"success": True, "preview": out}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "preview"
    if cmd == "apply":
        res = apply()
    elif cmd == "restore":
        res = restore()
    elif cmd == "refresh":
        res = refresh()
    else:
        res = preview(sys.argv[2] if len(sys.argv) > 2 else str(ICONS / "preview.png"))
    print(json.dumps(res, ensure_ascii=False))
