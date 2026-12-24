"""trash.py --- move a project's file to the computer's Trash, where it can be got back.

macOS: through the Finder, so "Put Back" works (straight into ~/.Trash if the Finder may not be asked). Linux: `gio trash` when there is one. Otherwise (a server, Windows
without a helper) the file goes to build/trash/ in the project, with the time in its name. Never deletes."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path


def _finder(p: Path) -> bool:
    script = 'on run argv\ntell application "Finder" to delete (POSIX file (item 1 of argv) as alias)\nend run'
    try:
        r = subprocess.run(["osascript", "-e", script, str(p)], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and not p.exists()


def _gio(p: Path) -> bool:
    if not shutil.which("gio"):
        return False
    try:
        r = subprocess.run(["gio", "trash", str(p)], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and not p.exists()


def trash(root: Path, p: Path) -> str:
    """Move `p` (inside `root`) out of the project. Returns where it went: "Trash" or a path relative to root."""
    root, p = Path(root).resolve(), Path(p).resolve()
    if root not in p.parents or not p.is_file():
        raise ValueError(f"{p.name} is not a file of this project")
    if sys.platform == "darwin":
        if _finder(p):
            return "Trash"
        bin_ = Path.home() / ".Trash"          # the Finder said no (Automation not allowed): the Trash without "Put Back"
        if bin_.is_dir():
            dest = bin_ / p.name
            if dest.exists():
                dest = bin_ / f"{p.stem} {time.strftime('%H.%M.%S')}{p.suffix}"
            try:
                shutil.move(str(p), str(dest))
                return "Trash"
            except OSError:
                pass
    if sys.platform.startswith("linux") and _gio(p):
        return "Trash"
    d = root / "build" / "trash"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{p.stem}-{time.strftime('%Y%m%d-%H%M%S')}{p.suffix}"
    shutil.move(str(p), str(dest))
    return str(dest.relative_to(root))
