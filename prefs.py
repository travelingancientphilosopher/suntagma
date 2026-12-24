"""prefs.py --- settings for the whole app on this computer, not one project: who you are, and where new projects go.

Kept in ~/.config/volume-editor/prefs.json. Used when a paper or volume is made (New, or "Set up this folder"):
the paper's first author (name, affiliation, email, ORCID), a volume's first editor, the Git name and email of a new
history, and the folder the New window suggests. Shown at the top of Settings (⌘,).

    GET /prefs   POST /prefs/save
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import who as WHO

FILE = Path.home() / ".config" / "volume-editor" / "prefs.json"
AUTHOR = ("name", "affiliation", "email", "orcid")
DEFAULTS = {"name": "", "affiliation": "", "email": "", "orcid": "", "parent": "~/Documents/Volumes"}


def _git(key: str) -> str:
    try:
        r = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def load() -> dict:
    try:
        d = json.loads(WHO.own(FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {k: str(d.get(k) or v) for k, v in DEFAULTS.items()}


def get() -> dict:
    """The saved preferences, with your Git name and email filling in what is not set."""
    d = load()
    if WHO.user():                                         # the web version: the server's Git name is nobody's own
        return d
    d["name"] = d["name"] or _git("user.name")
    d["email"] = d["email"] or _git("user.email")
    return d


def save(values: dict) -> dict:
    d = load()
    for k in DEFAULTS:
        if k in values:
            d[k] = re.sub(r"[\r\n]+", " ", str(values[k] or "")).strip()
    o = d["orcid"]
    if o:
        m = re.search(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])", o)
        if not m:
            return {"ok": False, "error": "an ORCID looks like 0000-0002-1825-0097"}
        d["orcid"] = m.group(1)
    if d["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", d["email"]):
        return {"ok": False, "error": "that email address does not look right"}
    f = WHO.own(FILE)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "prefs": get()}


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def author_yaml(indent: str = "  ") -> str:
    """The `author:` list item for the person, only with the fields that are known."""
    p = get()
    lines = [f"{indent}- name: {_q(p['name'])}"]
    for k in ("affiliation", "email", "orcid"):
        if p[k]:
            lines.append(f"{indent}  {k}: {_q(p[k])}")
    if not p["affiliation"]:
        lines.append(f'{indent}  affiliation: ""')
    return "\n".join(lines)


def fill_front_matter(path: Path, title: str = "") -> bool:
    """Replace the importer's "[fill in]" placeholders (title, first author) with the title and the person."""
    path = Path(path)
    try:
        t = path.read_text(encoding="utf-8")
    except OSError:
        return False
    m = re.match(r"---\n(.*?)\n---\n", t, re.S)
    if not m:
        return False
    fm = m.group(1)
    new = fm
    if title:
        new = new.replace('title: "[fill in]"', "title: " + _q(title), 1)
    p = get()
    m2 = re.search(r'(?m)^  - name: "\[fill in\]"\n((?:    .*\n?)*)', new + "\n")
    if p["name"] and m2:
        rest = [ln for ln in m2.group(1).split("\n") if ln.strip()]
        keep, have = [], set()
        for ln in rest:                                   # the other fields of that author, placeholders replaced
            k = ln.strip().split(":", 1)[0]
            if '"[fill in]"' in ln:
                if p.get(k):
                    ln = f"    {k}: {_q(p[k])}"
                elif k in AUTHOR:
                    ln = f'    {k}: ""'
            keep.append((k, ln))
            have.add(k)
        for k in ("affiliation", "email", "orcid"):
            if p[k] and k not in have:
                keep.append((k, f"    {k}: {_q(p[k])}"))
        order = {k: n for n, k in enumerate(AUTHOR)}
        keep.sort(key=lambda kl: order.get(kl[0], 99))
        block = "\n".join([f"  - name: {_q(p['name'])}"] + [ln for _k, ln in keep])
        new = (new + "\n")[:m2.start()] + block + "\n" + (new + "\n")[m2.end():]
        new = new.rstrip("\n")
    if new == fm:
        return False
    path.write_text("---\n" + new + "\n---\n" + t[m.end():], encoding="utf-8")
    return True


# ---- routes ---------------------------------------------------------------------------------------------------------

def route_get(S, v, q) -> dict:
    return {"ok": True, "prefs": get(), "saved": load()}


def route_save(S, v, form) -> dict:
    return save({k: (form.get(k) or [""])[0] for k in DEFAULTS if k in form})


# ---- small view settings remembered across windows and launches (the page's port, and so its localStorage, changes)
UI_FILE = FILE.parent / "ui.json"
UI_KEYS = {"aa", "view", "layout", "mdplain", "mdlines", "sidebar", "panel", "sidebyside", "secfold", "windows"}                            # aa: the Aa bar in Edit; sidebar, panel: the left sidebar's and right panel's widths (px); windows: the sizes of the windows over a page (JSON, winsize.js); view: text size, line length, margin; layout: export choices (JSON)


def ui_get() -> dict:
    try:
        d = json.loads(WHO.own(UI_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {k: str(v) for k, v in d.items() if k in UI_KEYS} if isinstance(d, dict) else {}


def route_ui(S, v, form) -> dict:
    k, val = (form.get("key") or [""])[0], (form.get("value") or [""])[0]
    if k not in UI_KEYS or len(val) > 2000:
        return {"ok": False, "error": "unknown setting"}
    d = ui_get()
    d[k] = val
    f = WHO.own(UI_FILE)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, indent=1), encoding="utf-8")
    return {"ok": True}
