"""who.py --- whose request is being answered. Only the web version has more than one person: each signs in with an
account of their own, but there is one server with one Git identity, so everything would carry the server's name.

webmode.py says who signed in at the start of each request (`set_user`) and calls `install()` once. From then on every
program that request starts (git above all) gets that person's name and email through Git's GIT_CONFIG_* variables,
which win over the project's and the server's settings. So `git config user.name`, which is how the app finds the name
for a comment or a suggestion, and `git commit` both answer with the person, with nothing to change where they are
called. Work a request hands to a thread keeps its person.

The name and email are the person's own App settings (prefs.py, kept per account); the login name until they are filled in.
On the desktop there is no user, and nothing here does anything.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
from pathlib import Path

_HERE = threading.local()


def user() -> str:
    """The signed-in account of the request this runs for; "" on the desktop."""
    return getattr(_HERE, "user", "")


def set_user(name: str | None) -> None:
    _HERE.user = name or ""


def own(path: Path) -> Path:
    """The person's own copy of a settings file of the app (people/ACCOUNT/ beside it); the file itself on the desktop."""
    if not user():
        return path
    if os.environ.get("VE_PEOPLE_DIR"):                # the web version's own place for each person (webspace.people_dir)
        return Path(os.environ["VE_PEOPLE_DIR"]) / user() / path.name
    return path.parent / "people" / user() / path.name


def identity() -> tuple[str, str]:
    """(name, email) for comments and saved versions."""
    import prefs as PF
    d = PF.load()
    name = re.sub(r"[<>{}\r\n]", "", d["name"]).strip() or user()
    return name, d["email"] or f"{user()}@localhost"


def git_env(env: dict | None = None) -> dict:
    env = dict(os.environ if env is None else env)
    n = int(env.get("GIT_CONFIG_COUNT") or 0)
    for k, v in zip(("user.name", "user.email"), identity()):
        env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = k, v
        n += 1
    env["GIT_CONFIG_COUNT"] = str(n)
    return env


def install() -> None:
    """Programs and threads started for a request belong to its person. Once, by the web server only."""
    if getattr(subprocess.Popen, "of_person", False):
        return

    class Popen(subprocess.Popen):
        of_person = True

        def __init__(self, *args, env=None, **kw):
            super().__init__(*args, env=git_env(env) if user() else env, **kw)

    subprocess.Popen = Popen
    start = threading.Thread.start

    def start_for(self):
        name, run = user(), self.run
        if name:
            def run_as():
                set_user(name)
                run()
            self.run = run_as
        return start(self)

    threading.Thread.start = start_for
