"""Claude Code hook: tells the desktop bubble what each Claude Code session is doing.

Configured in ~/.claude/settings.json (async, for every event below). Reads the hook
event on stdin and writes one small file per session in
%LOCALAPPDATA%\\WidgetsBureau\\claude\\<session>.json:

    {"project": "mon-projet", "cwd": "...", "kind": "working", "activity": "editing", "at": 1797...}

kind: working (activity thinking, reading, editing, running), attention (a permission
prompt or a question waits for the user), ready (the answer is finished), error.
SessionEnd removes the file. Never blocks Claude Code: any error is ignored and
nothing is printed.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WidgetsBureau" / "claude"

TOOLS = (("editing", r"^(Edit|Write|MultiEdit|NotebookEdit)$"),
         ("reading", r"^(Read|Glob|Grep|WebFetch|WebSearch)$"),
         ("running", r"^(Bash|PowerShell)$"))


def classify(ev):
    """(kind, activity) for this event, or (None, None) to ignore it."""
    name = ev.get("hook_event_name", "")
    if name == "UserPromptSubmit":
        return "working", "thinking"
    if name == "PreToolUse":
        tool = str(ev.get("tool_name", ""))
        if tool == "AskUserQuestion":
            return "attention", "question"
        for activity, pattern in TOOLS:
            if re.match(pattern, tool):
                return "working", activity
        return "working", "thinking"
    if name in ("PostToolUse", "PostToolUseFailure", "SubagentStop"):
        return "working", "thinking"
    if name == "Notification":
        if ev.get("notification_type") in ("permission_prompt", "elicitation_dialog"):
            return "attention", "permission"
        return None, None
    if name == "Stop":
        return "ready", None
    if name == "StopFailure":
        return "error", None
    return None, None


def main():
    at = time.time()
    ev = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    session = str(ev.get("session_id") or "")
    if not re.fullmatch(r"[\w-]{1,80}", session):
        return
    path = DIR / f"{session}.json"
    if ev.get("hook_event_name") == "SessionEnd":
        path.unlink(missing_ok=True)
        return
    kind, activity = classify(ev)
    if kind is None:
        return
    try:  # async hooks can finish out of order: keep the newest event
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("at", 0) > at:
            return
        since = old.get("since", at) if old.get("kind") == kind else at
    except (OSError, ValueError):
        since = at
    cwd = str(ev.get("cwd") or "")
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"project": Path(cwd.rstrip("\\/")).name or "Claude", "cwd": cwd,
                               "kind": kind, "activity": activity, "at": at, "since": since}),
                   encoding="utf-8")
    os.replace(tmp, path)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
