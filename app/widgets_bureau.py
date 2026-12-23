"""Widgets Bureau: one .exe that installs itself and runs the desktop widgets.

Run from anywhere else than its install folder, the .exe installs itself:
asks the city for the weather, copies itself to %LOCALAPPDATA%\\Programs\\WidgetsBureau,
starts with Windows, adds Start menu shortcuts and an entry in Windows'
installed apps (to uninstall it), then opens the control centre.

Modes:
    (none)          open the control centre (centre.py): choose the widgets, optimisation
    --demarrage     at logon: start the widgets switched on in the centre, no window
    --ile           the bubble at the top of the screen
    --moniteur      the hardware monitor card
    --disques       the drives and USB card
    --barre         the taskbar tweaks (auto-hide, volume wheel, Explorer titles)
    --alttab        the Alt+Tab switcher
    --dock          the quick launch dock on the screen edge
    --flottante     the floating taskbar at the bottom (hides the Windows taskbar while it runs)
    --arreter       stop every widget
    --desinstaller  remove everything
"""
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import winreg
from pathlib import Path

import psutil

APP = "WidgetsBureau"
TITLE = "Widgets Bureau"
VERSION = "2.7.6"
MODES = ("ile", "moniteur", "disques", "barre", "alttab", "dock", "flottante", "journee", "mails", "reseau",
         "majs", "pensebete")
FROZEN = getattr(sys, "frozen", False)
WIDGETS = Path(__file__).resolve().parent.parent  # source folders when not frozen

LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home()))
INSTALL_DIR = LOCAL / "Programs" / APP
INSTALLED_EXE = INSTALL_DIR / f"{APP}.exe"
DATA_DIR = LOCAL / APP
MENU_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / \
    "Start Menu" / "Programs" / TITLE
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_LNK = Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / "Start Menu" / \
    "Programs" / "Startup" / f"{TITLE}.lnk"  # used when running from the sources
APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}"


CARD_CLASSES = {"journee": "Journee", "mails": "Mails", "reseau": "Reseau", "majs": "Majs",
                "pensebete": "PenseBete"}


def load(name):
    """A widget module: bundled in the .exe, or the .pyw file next door."""
    if FROZEN:
        return importlib.import_module(name)
    spec = importlib.util.spec_from_file_location(name, WIDGETS / name / f"{name}.pyw")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_mode(name):
    mod = load(name)
    if name == "ile":
        mod.Ile().run()
    elif name == "moniteur":
        mod.Moniteur().run()
    elif name == "disques":
        mod.Disques().run()
    elif name == "barre":
        mod.main()
    elif name == "alttab":
        threading.Thread(target=mod.watch_windhawk, daemon=True).start()
        mod.Switcher().run()
    elif name == "dock":
        mod.Dock().run()
    elif name == "flottante":
        mod.crash_log()
        mod.Flottante().run()
    elif name in CARD_CLASSES:  # the information cards (carte.py)
        from commun import get_place
        if get_place(name) == "bulle":
            return  # shown as a page of the bubble instead of a desktop card
        getattr(mod, CARD_CLASSES[name])().run()


def command(mode=None):
    if FROZEN:
        cmd = [sys.executable]
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        cmd = [str(pythonw if pythonw.exists() else sys.executable), str(Path(__file__).resolve())]
    return cmd + ([f"--{mode}"] if mode else [])


def stop_all():
    me = {os.getpid(), os.getppid()}  # a one-file .exe runs as two processes
    # The installer is named WidgetsBureau-<version>.exe, the installed copy WidgetsBureau.exe.
    names = {psutil.Process().name().lower(), f"{APP}.exe".lower()}
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if p.pid in me:
                continue
            same_exe = FROZEN and (p.info["name"] or "").lower() in names
            same_script = not FROZEN and any("widgets_bureau.py" in a for a in p.info["cmdline"] or [])
            if same_exe or same_script:
                p.terminate()
        except psutil.Error:
            pass
    try:
        load("barre").set_autohide(False)  # never leave the taskbar hidden
    except Exception:
        pass
    try:
        from commun import show_taskbar
        show_taskbar()  # the floating bar hides it while it runs
    except Exception:
        pass


def config_file():
    return (DATA_DIR if FROZEN else Path(__file__).resolve().parent) / "centre.json"


def enabled():
    """{mode: on/off} chosen in the centre. Default: every widget on."""
    try:
        saved = json.loads(config_file().read_text(encoding="utf-8")).get("enabled", {})
    except (OSError, ValueError):
        saved = {}
    return {m: bool(saved.get(m, True)) for m in MODES}


def save_enabled(state):
    f = config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"enabled": state}, indent=1), encoding="utf-8")


def start_all():
    """Start the widgets switched on (stops running copies first)."""
    stop_all()
    on = enabled()
    for mode in MODES:
        if on[mode]:
            subprocess.Popen(command(mode), close_fds=True)


def city_file():
    return (DATA_DIR if FROZEN else WIDGETS / "ile") / "config.json"


def get_city():
    try:
        return json.loads(city_file().read_text(encoding="utf-8")).get("ville", "")
    except (OSError, ValueError):
        return ""


def set_city(name):
    f = city_file()
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data["ville"] = name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def autostart():
    if not FROZEN:
        return STARTUP_LNK.exists()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP)
        return True
    except OSError:
        return False


def set_autostart(on):
    if not FROZEN:
        if on:
            cmd = command("demarrage")
            shortcut(STARTUP_LNK, cmd[0], " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]),
                     "Widgets au démarrage", workdir=Path(__file__).resolve().parent)
        else:
            STARTUP_LNK.unlink(missing_ok=True)
        return
    if on:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, f'"{INSTALLED_EXE}" --demarrage')
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, APP)
        except OSError:
            pass


def on_stop(mode):
    if mode == "barre":
        try:
            load("barre").set_autohide(False)  # never leave the taskbar hidden
        except Exception:
            pass


def refresh_ce_pc():
    """At logon: Ce PC icons follow the wallpaper colors (widgets/cepc/ce_pc.py refresh)."""
    if FROZEN:
        return  # the Ce PC customisation is a separate tool, run from the sources
    script = WIDGETS / "cepc" / "ce_pc.py"
    if script.exists():
        subprocess.Popen([sys.executable, str(script), "refresh"], close_fds=True,
                         creationflags=0x08000000)


def open_centre():
    import centre
    if not centre.single_instance(TITLE):
        return
    app = sys.modules[__name__]
    app.icon = APP_DIR / "centre.ico"
    app.city = get_city
    centre.Centre(app).run()


# ---------------------------------------------------------------- install

def ask_city(tk_root):
    from tkinter import simpledialog
    current = ""
    try:
        current = json.loads((DATA_DIR / "config.json").read_text(encoding="utf-8")).get("ville", "")
    except (OSError, ValueError):
        pass
    return simpledialog.askstring(TITLE, "Dans quelle ville veux-tu la météo ?",
                                  initialvalue=current or "Paris", parent=tk_root)


def shortcut(path, target, args="", description="", workdir=None):
    import win32com.client
    link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(path))
    link.TargetPath = str(target)
    link.Arguments = args
    link.WorkingDirectory = str(workdir or INSTALL_DIR)
    link.IconLocation = f"{target},0"
    link.Description = description
    link.Save()


def install():
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    if not messagebox.askyesno(TITLE, f"Installer {TITLE} {VERSION} sur ce PC ?\n\n"
                               "La bulle en haut de l'écran, le moniteur matériel, "
                               "la carte des disques et clés USB, "
                               "le masquage auto de la barre des tâches, le volume à la "
                               "molette, l'Alt+Tab avec aperçus et le dock de "
                               "lancement au bord de l'écran.", parent=root):
        return
    city = ask_city(root)
    if city is None:
        return

    stop_all()  # an older version may be running from the install folder
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sys.executable, INSTALLED_EXE)
    (DATA_DIR / "config.json").write_text(json.dumps({"ville": city.strip() or "Paris"},
                                                     ensure_ascii=False), encoding="utf-8")

    exe = f'"{INSTALLED_EXE}"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, f"{exe} --demarrage")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in (("DisplayName", TITLE), ("DisplayVersion", VERSION),
                            ("Publisher", TITLE), ("DisplayIcon", str(INSTALLED_EXE)),
                            ("InstallLocation", str(INSTALL_DIR)),
                            ("UninstallString", f"{exe} --desinstaller")):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)

    MENU_DIR.mkdir(parents=True, exist_ok=True)
    shortcut(MENU_DIR / f"{TITLE}.lnk", INSTALLED_EXE, "", "Choisir les widgets, optimiser le PC")
    shortcut(MENU_DIR / "Arrêter les widgets.lnk", INSTALLED_EXE, "--arreter", "Arrêter les widgets")
    shortcut(MENU_DIR / f"Désinstaller {TITLE}.lnk", INSTALLED_EXE, "--desinstaller",
             f"Désinstaller {TITLE}")

    subprocess.Popen([str(INSTALLED_EXE)], close_fds=True)
    messagebox.showinfo(TITLE, f"{TITLE} est installé.\n\n"
                        "Choisis tes widgets dans la fenêtre qui s'ouvre : ceux qui sont activés "
                        "se lanceront tout seuls avec Windows. Dans le menu Démarrer : "
                        f"« {TITLE} », « Arrêter les widgets » et « Désinstaller ».", parent=root)


def uninstall():
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    if not messagebox.askyesno(TITLE, f"Désinstaller {TITLE} de ce PC ?", parent=root):
        return
    stop_all()
    for key, value in ((RUN_KEY, APP), (UNINSTALL_KEY, None)):
        try:
            if value:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, value)
            else:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
    shutil.rmtree(MENU_DIR, ignore_errors=True)
    shutil.rmtree(DATA_DIR, ignore_errors=True)
    # The running .exe cannot delete itself: a short-lived cmd does it once we exit.
    subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 >nul & rmdir /s /q "{INSTALL_DIR}"',
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
    messagebox.showinfo(TITLE, f"{TITLE} est désinstallé.", parent=root)


def main():
    if FROZEN:
        # Every widget is started from this one-file .exe. Without this, PyInstaller lets the
        # child reuse the parent's unpacked files, which are deleted when the parent exits
        # (the --demarrage launcher closes at once): the widget then crashes on missing Tcl files.
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    args = sys.argv[1:]
    mode = args[0][2:] if args and args[0].startswith("--") else None
    if mode in MODES:
        run_mode(mode)
    elif mode == "demarrage":
        start_all()
        refresh_ce_pc()
    elif mode == "arreter":
        stop_all()
    elif mode == "desinstaller":
        uninstall()
    elif not FROZEN or Path(sys.executable).resolve() == INSTALLED_EXE.resolve():
        open_centre()
    else:
        install()


if __name__ == "__main__":
    main()
