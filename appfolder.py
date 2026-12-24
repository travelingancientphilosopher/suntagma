"""appfolder.py --- the folder with the app's settings: ~/.config/suntagma.

Until December 2026 the app was "Volume Editor" and the folder ~/.config/volume-editor. Files made then name that folder:
the Makefile of every project, a full copy of the build tools, the Git history of a project in Dropbox or iCloud. So `move()`
(at every start of the app; it does something once) renames the folder and leaves a link under the old name. The projects
are not touched, and keep building. `folder()` says where the folder is, moved or not. main.rs and engine/Makefile look in
the same order. Tests: tests/test_appfolder.py.
"""
from __future__ import annotations

import os
from pathlib import Path

NAME, OLD = "suntagma", "volume-editor"


def _both() -> tuple[Path, Path]:
    base = Path.home() / ".config"
    return base / NAME, base / OLD


def folder() -> Path:
    new, old = _both()
    if (new / "config.json").exists() or not (old / "config.json").exists():
        return new if new.exists() or not old.exists() else old
    return old


def config_file() -> Path:
    """The list of projects and the app's own settings."""
    return Path(os.environ.get("VOLUME_APP_CONFIG") or folder() / "config.json")


def _link(old: Path, new: Path) -> None:
    if os.name == "nt":                                   # a symbolic link needs Developer Mode there, a junction does not
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J", str(old), str(new)], capture_output=True, check=False)
        if not old.exists():
            raise OSError("no link")
    else:
        old.symlink_to(new.name, target_is_directory=True)


def move() -> bool:
    """The old folder under the new name, with a link in its place. All or nothing; True when it was moved now."""
    new, old = _both()
    if os.path.lexists(new) or old.is_symlink() or not old.is_dir():
        return False
    try:
        old.rename(new)
    except OSError:
        return False
    try:
        _link(old, new)
    except OSError:
        new.rename(old)
        return False
    _python(new, old)
    return True


def _python(new: Path, old: Path) -> None:
    """The small script that starts the app's own Python names it by its full path."""
    p = new / "python"
    try:
        s = p.read_text(encoding="utf-8")
        if str(old) in s:
            tmp = p.with_name(".python.new")
            tmp.write_text(s.replace(str(old), str(new)), encoding="utf-8")
            tmp.chmod(p.stat().st_mode & 0o777)
            tmp.replace(p)
    except (OSError, UnicodeDecodeError):
        pass


def old_name_for(root: Path) -> None:
    """A project from before the change of name on a computer that never had the old folder (a co-editor's, say): the link
    its Makefile needs, so that `make` works in a terminal too."""
    new, old = _both()
    try:
        if new.is_dir() and not os.path.lexists(old) and f".config/{OLD}/" in (Path(root) / "Makefile").read_text(encoding="utf-8"):
            _link(old, new)
    except (OSError, UnicodeDecodeError):
        pass


if __name__ == "__main__":
    move()
