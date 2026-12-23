"""Builds widgets/dist/WidgetsBureau-<version>.exe (single file) with PyInstaller.

    python widgets/app/build_exe.py

Creates its own build venv the first time (in %LOCALAPPDATA%\\WidgetsBureau-build),
copies the widgets as plain modules, draws the logo (make_logo.py) and runs PyInstaller.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDGETS = HERE.parent
BUILD = Path(os.environ.get("LOCALAPPDATA", WIDGETS)) / "WidgetsBureau-build"
VENV = BUILD / "venv"
STAGE = BUILD / "src"
MODULES = ("ile", "moniteur", "disques", "barre", "alttab", "dock", "flottante", "journee", "mails", "reseau", "majs",
           "pensebete")
PACKAGES = ["pyinstaller", "psutil", "pywin32", "pillow", "winrt-runtime",
            "winrt-Windows.Media.Control", "winrt-Windows.Storage.Streams",
            "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections",
            "winrt-Windows.Devices.Radios", "pycaw", "comtypes"]


def version():
    for line in (HERE / "widgets_bureau.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("VERSION"):
            return line.split('"')[1]
    raise SystemExit("VERSION not found in widgets_bureau.py")


def venv_python():
    py = VENV / "Scripts" / "python.exe"
    if not py.exists():
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    # every time: adds the packages a newer widget needs to an older build venv (quick when present)
    subprocess.run([str(py), "-m", "pip", "install", "-q", *PACKAGES], check=True)
    return py


def main():
    ver = version()
    py = venv_python()
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    shutil.copy2(WIDGETS / "commun.py", STAGE / "commun.py")
    for helper in ("optimise", "stockage", "carte", "sources", "mises_a_jour", "infos", "controles", "icones"):
        shutil.copy2(WIDGETS / f"{helper}.py", STAGE / f"{helper}.py")
    for name in MODULES:
        shutil.copy2(WIDGETS / name / f"{name}.pyw", STAGE / f"{name}.py")
    for name in ("widgets_bureau", "centre", "optimisation"):
        shutil.copy2(HERE / f"{name}.py", STAGE / f"{name}.py")
    subprocess.run([sys.executable, str(HERE / "make_logo.py"), "1"], check=True)  # centre.ico + logo.png
    icon = HERE / "centre.ico"

    args = [str(py), "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
            "--name", f"WidgetsBureau-{ver}", "--icon", str(icon),
            "--paths", str(STAGE), "--collect-all", "winrt",
            "--distpath", str(WIDGETS / "dist"), "--workpath", str(BUILD / "work"),
            "--specpath", str(BUILD)]
    for asset in ("centre.ico", "logo.png"):
        args += ["--add-data", f"{HERE / asset}{os.pathsep}."]
    for name in (*MODULES, "commun", "optimise", "stockage", "carte", "sources", "mises_a_jour", "infos", "controles", "icones", "centre", "optimisation",
                 "pycaw.pycaw", "comtypes.stream", "win32pdh", "pythoncom", "win32com.client", "winsound"):
        args += ["--hidden-import", name]
    args.append(str(STAGE / "widgets_bureau.py"))
    subprocess.run(args, check=True)
    exe = WIDGETS / "dist" / f"WidgetsBureau-{ver}.exe"
    print(f'{{"success": true, "exe": "{exe.as_posix()}", "size": {exe.stat().st_size}}}')


if __name__ == "__main__":
    main()
