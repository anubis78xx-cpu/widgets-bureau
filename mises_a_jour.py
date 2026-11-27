"""Updates waiting on this PC: winget apps plus Ollama's own updater."""
import os
import re
import shutil
import subprocess
from pathlib import Path

LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home()))
OLLAMA_EXE = LOCAL / "Programs" / "Ollama" / "ollama.exe"
OLLAMA_UPDATES = LOCAL / "Ollama" / "updates_v2"
NO_WINDOW = 0x08000000


def _env() -> dict:
    """The current PATH from the registry: tools installed since start are found too."""
    import winreg
    parts = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    env = dict(os.environ)
    env["PATH"] = ";".join(parts + [env.get("PATH", "")])
    return env


def _which(name: str, env: dict) -> str | None:
    return shutil.which(name, path=env["PATH"])


def _version(cmd: list, env: dict) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20, env=env,
                             creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""
    text = (out.stdout or out.stderr).strip()
    found = re.search(r"\d+\.\d+(\.\d+)?", text)  # anywhere: Ollama prints a warning line first when stopped
    return found.group(0) if found else text[:40]




def _upgrades() -> dict:
    env = _env()
    winget = _which("winget", env)
    if not winget:
        return {"ok": False, "error": "winget n'est pas disponible sur ce PC."}
    out = subprocess.run([winget, "upgrade", "--accept-source-agreements", "--disable-interactivity"],
                         capture_output=True, text=True, timeout=120, env=env, creationflags=NO_WINDOW,
                         encoding="utf-8", errors="replace").stdout
    # Columns are cut at the header's word positions: winget leaves a single space when a
    # name fills its column, so splitting on blanks would shift the columns.
    rows, cuts, lines = [], None, out.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("---"):
            head = lines[i - 1] if i else ""
            cuts = [m.start() for m in re.finditer(r"\S+", head)]
            continue
        if not cuts or len(cuts) < 4 or not line.strip() or len(line) < cuts[3]:
            if not line.strip():
                cuts = None  # end of a table
            continue
        cols = [line[a:b].strip() for a, b in zip(cuts, cuts[1:] + [len(line)])]
        if "." in cols[1] and cols[3]:
            rows.append({"name": cols[0], "id": cols[1], "version": cols[2], "available": cols[3].split()[0]})
    if not rows:
        return {"ok": True, "upgrades": [], "speech": "Tout est à jour."}
    lines = [f"- {r['name']} ({r['id']}) : {r['version']} -> {r['available']}" for r in rows]
    return {"ok": True, "upgrades": rows,
            "speech": f"{len(rows)} mise{'s' if len(rows) > 1 else ''} à jour disponible{'s' if len(rows) > 1 else ''}.",
            "card": {"title": "Mises à jour disponibles", "content": "\n".join(lines)}}




def _ollama_setup() -> tuple[Path | None, str, str]:
    """(installer, offered version, installed version) when Ollama has a newer version waiting."""
    setups = sorted(OLLAMA_UPDATES.glob("*/OllamaSetup.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    # Ollama downloads its updates there and keeps them once installed: compare the versions
    if not setups:
        return None, "", ""
    script = f"(Get-Item -LiteralPath '{setups[0]}').VersionInfo.ProductVersion"
    offered = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                             text=True, timeout=20, creationflags=NO_WINDOW).stdout.strip()
    installed = _version([str(OLLAMA_EXE), "--version"], _env()) if OLLAMA_EXE.exists() else ""
    if offered and offered == installed:
        return None, offered, installed
    return setups[0], offered, installed


def _update_ollama() -> dict:
    setup, _, _ = _ollama_setup()
    if not setup:
        return {"ok": True, "speech": "Ollama est déjà à jour."}
    # The installer closes Ollama, updates it and starts it again (the mini brain waits a few seconds)
    subprocess.Popen([str(setup), "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"],
                     close_fds=True, creationflags=NO_WINDOW | DETACHED)
    return {"ok": True, "speech": "Mise à jour d'Ollama lancée, il redémarre tout seul dans une minute."}


def pending_updates() -> list:
    """Every update waiting on this PC: winget apps plus Ollama's own updater."""
    found = _upgrades()
    rows = list(found.get("upgrades", [])) if found.get("ok") else []
    setup, offered, installed = _ollama_setup()
    if setup and not any(r["id"].lower() == "ollama.ollama" for r in rows):
        rows.append({"name": "Ollama", "id": "ollama", "version": installed or "?", "available": offered or "?"})
    return rows
