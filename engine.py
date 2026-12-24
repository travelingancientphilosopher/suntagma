"""engine.py --- the build tools (scripts/ and the Makefile) that ship with the app.

A project normally has no scripts/ of its own: everything it runs comes from engine/ here, so a fix to the tools reaches
every project at once. A project that does have scripts/ (an older volume, or one whose tools were frozen) runs its own.
The project's style/ (templates, filters, citation style) is always its own: that is its layout, and it lets the plain
pandoc commands in its README work without the app.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "engine"
STYLE_DEFAULT = ENGINE / "style-default"
MARK = "scripts/common/project.py"

STUB_MAKEFILE = """# Builds for this project come from the Suntagma app (its engine), so a fix to the tools reaches every project.
# `make help` lists the targets. "Include build tools" in the app replaces this file with a full copy that needs no app.
ENGINE ?= $(HOME)/.config/volume-editor/engine
include $(ENGINE)/Makefile
"""


def version() -> str:
    try:
        return (ENGINE / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def link_path() -> Path:
    import volume as V
    return V.CONFIG.parent / "engine"


def ensure_link() -> Path:
    """~/.config/volume-editor/engine -> this app's engine/ (a path without spaces, for the projects' Makefiles)."""
    lp = link_path()
    if os.name == "nt":
        return _ensure_junction(lp)
    try:
        if lp.is_symlink() and Path(os.readlink(lp)) == ENGINE:
            return lp
        lp.parent.mkdir(parents=True, exist_ok=True)
        if lp.is_symlink():
            lp.unlink()
        if not lp.exists():
            lp.symlink_to(ENGINE, target_is_directory=True)
    except OSError:
        return ENGINE
    return lp if lp.exists() else ENGINE


def _ensure_junction(lp: Path) -> Path:
    """Windows: a symbolic link needs Developer Mode or an administrator, a directory junction does not."""
    import subprocess
    try:
        if lp.exists() and os.path.samefile(lp / "Makefile", ENGINE / "Makefile"):
            return lp
        lp.parent.mkdir(parents=True, exist_ok=True)
        if lp.is_symlink() or getattr(lp, "is_junction", lambda: False)():
            os.rmdir(lp)                      # removes the link only, not what it points to
        if not lp.exists():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(lp), str(ENGINE)], capture_output=True, check=False)
    except OSError:
        return ENGINE
    return lp if (lp / "Makefile").exists() else ENGINE


def own_tools(root: Path) -> bool:
    return (Path(root) / MARK).exists()


def tools(root: Path) -> Path:
    """The folder whose scripts/ this project runs."""
    return Path(root) if own_tools(root) else ENGINE


def script(root: Path, rel: str) -> Path:
    return tools(root) / rel


def fix_cmd(root: Path, cmd: list[str]) -> list[str]:
    """Point every `scripts/...` argument at the scripts this project uses (its own, or the engine's)."""
    if own_tools(root):
        return list(cmd)
    return [str(ENGINE / a) if isinstance(a, str) and a.startswith("scripts/") else a for a in cmd]


def is_stub(makefile: Path) -> bool:
    try:
        return "include $(ENGINE)/Makefile" in makefile.read_text(encoding="utf-8")
    except OSError:
        return False


def freeze(root: Path) -> list[str]:
    """Copy the engine's scripts/ and Makefile into the project, so it builds without the app. Records the version."""
    root = Path(root)
    if own_tools(root):
        raise ValueError("this project already has its own scripts/")
    shutil.copytree(ENGINE / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    mk = root / "Makefile"
    if not mk.exists() or is_stub(mk):
        shutil.copy2(ENGINE / "Makefile", mk)
    if not (root / "local.mk.example").exists():
        shutil.copy2(ENGINE / "local.mk.example", root / "local.mk.example")
    set_engine_line(root, f"frozen at {version()}")
    return ["scripts", "Makefile", "local.mk.example"]


def set_engine_line(root: Path, value: str) -> None:
    """`engine:` in project.yaml: the engine version the project was made with or frozen at."""
    p = Path(root) / "project.yaml"
    if not p.exists():
        return
    txt = p.read_text(encoding="utf-8")
    line = f"engine: {value}"
    if re.search(r"^engine:.*$", txt, re.M):
        txt = re.sub(r"^engine:.*$", line, txt, count=1, flags=re.M)
    else:
        txt = txt.rstrip("\n") + "\n" + line + "                      # version of the app's build tools\n"
    p.write_text(txt, encoding="utf-8")


def recorded(root: Path) -> str:
    p = Path(root) / "project.yaml"
    if not p.exists():
        return ""
    m = re.search(r"^engine:\s*([^#\n]+?)\s*(?:#.*)?$", p.read_text(encoding="utf-8"), re.M)
    return m.group(1).strip() if m else ""
