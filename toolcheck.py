"""toolcheck.py --- "Helpers on this computer": which programs the app can use, which are missing, and one-click installs.

Shown on the Setup page (under the doctor's list of must-haves). Nothing here is needed to read or edit chapters; each helper unlocks one feature:

    pandoc 3     Word and PDF output, the reading page       (bundled in the double-click app)
    Typst        PDFs of papers and chapters                 (bundled in the desktop app)
    Git          sync, saved versions, undo
    XeLaTeX      PDFs of facing translations and whole volumes (the others are made with Typst, bundled in the desktop app)
    Vale         spelling and house-style checks
    LanguageTool grammar hints (needs Java)
    PyMuPDF      importing a paper from a PDF               (bundled in the double-click app)

(pywebview, the window of the app when it is started with launch.sh and not as the desktop app, is not listed: the desktop app has its own window.)

Installs run as ordinary jobs (live log on the job page): Homebrew for pandoc / Vale / LanguageTool, the official TinyTeX installer for PDF output.
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

BREW = {"pandoc": "pandoc", "typst": "typst", "vale": "vale", "languagetool": "languagetool", "java": "openjdk"}


def _ver(cmd: list[str], pat: str, env: dict) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(pat, (r.stdout or "") + (r.stderr or ""))
    return m.group(1) if m else ""


def _has_module(*names: str) -> bool:
    return any(importlib.util.find_spec(n) is not None for n in names)


def rows(S, root: Path | None) -> list[dict]:
    env = S.tool_env(root)
    path = env.get("PATH", "")
    which = lambda n: shutil.which(n, path=path)  # noqa: E731
    out = []
    pv = _ver(["pandoc", "--version"], r"pandoc (\d+(?:\.\d+)*)", env) if which("pandoc") else None
    pok = bool(pv) and int(pv.split(".")[0]) >= 3
    out.append(dict(id="pandoc", name="pandoc 3", need="Word and PDF output, reading page", ok=pok,
                    detail=(f"version {pv}" + ("" if pok else " (too old, 3 or newer needed)")) if pv else "not found", how="brew"))
    tv = _ver(["typst", "--version"], r"typst (\S+)", env) if which("typst") else None
    out.append(dict(id="typst", name="Typst", need="PDFs of papers and chapters", ok=bool(tv), detail=f"version {tv}" if tv else "not found", how="brew"))
    gv = _ver(["git", "--version"], r"git version (\S+)", env) if which("git") else None
    out.append(dict(id="git", name="Git", need="sync, saved versions, undo", ok=bool(gv), detail=f"version {gv}" if gv else "not found",
                    how="manual", hint="In Terminal: xcode-select --install   (macOS then offers to install the developer tools, which include Git)"))
    xe = which("xelatex")
    out.append(dict(id="tex", name="XeLaTeX (TinyTeX)", need="PDFs of translations and whole volumes; other PDFs and Word files do not need it", ok=bool(xe), detail=xe or "not found", how="tinytex"))
    va = which("vale")
    out.append(dict(id="vale", name="Vale", need="spelling and house-style checks", ok=bool(va), detail=va or "not found", how="brew"))
    lt = which("languagetool-server") or which("languagetool")
    jv = which("java")
    out.append(dict(id="languagetool", name="LanguageTool", need="grammar hints (optional)", ok=bool(lt),
                    detail=(lt or "not found") + ("" if jv or not lt else "; Java is missing"), how="brew"))
    out.append(dict(id="pymupdf", name="PyMuPDF", need="importing a paper from a PDF", ok=_has_module("fitz", "pymupdf"),
                    detail="installed" if _has_module("fitz", "pymupdf") else "not installed", how="pip"))
    return out


def brew(S, root: Path | None) -> str | None:
    return shutil.which("brew", path=S.tool_env(root).get("PATH", ""))


def install_job(S, root: Path | None, tool: str):
    """(title, command, env) for the install of one helper, or None if that helper is not installable here."""
    env = S.tool_env(root)
    if tool in ("pandoc", "typst", "vale", "languagetool"):
        b = brew(S, root)
        if not b:
            return None
        return (f"Install {tool} with Homebrew", [b, "install", BREW[tool]], env)
    if tool == "tex":
        want: list[str] = []                               # what the project asks for, and what the app's own builds load
        for pk in ([root / "style" / "tex-packages.txt"] if root else []) + [Path(__file__).resolve().parent / "engine" / "style-default" / "tex-packages.txt"]:
            if pk.exists():
                want += [ln.strip() for ln in pk.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
        pkgs = " ".join(dict.fromkeys(want))
        script = ('set -e; curl -fsSL "https://yihui.org/tinytex/install-bin-unix.sh" | sh; '
                  'TL=$(ls -d "$HOME"/Library/TinyTeX/bin/* | head -1); export PATH="$TL:$PATH"; '
                  + (f'tlmgr install {pkgs}; ' if pkgs else '') + 'echo; echo "Done: XeLaTeX is at $TL"')
        return ("Install TinyTeX (XeLaTeX for PDF output)", ["/bin/sh", "-c", script], env)
    if tool == "pymupdf":
        return ("Install PyMuPDF", [sys.executable, "-m", "pip", "install", "pymupdf"], env)
    return None


def html(S, root: Path | None, token: str, q: str) -> str:
    e = S.e
    b = brew(S, root)
    items = []
    for r in rows(S, root):
        act = ""
        if not r["ok"]:
            can = (r["how"] == "brew" and b) or r["how"] in ("tinytex", "pip")
            if can:
                note = {"tinytex": " (several minutes, about 300 MB)", "brew": "", "pip": ""}[r["how"]]
                act = (f"<form method=post action='/setup/install{q}' style='margin:0'><input type=hidden name=token value='{e(token)}'>"
                       f"<input type=hidden name=tool value='{r['id']}'><button class=alt style='padding:3px 12px;font-size:13px'>Install</button>"
                       f"<span class=by>{note}</span></form>")
            elif r["how"] == "brew":
                act = f"<span class=by>needs Homebrew (brew.sh): then <span class=mono>brew install {BREW[r['id']]}</span></span>"
            else:
                act = f"<span class=by>{e(r.get('hint', ''))}</span>"
        items.append(f"<tr><td class={'tkok' if r['ok'] else 'tkno'}>{'✓' if r['ok'] else '✗'}</td><td><b>{e(r['name'])}</b><div class=by>{e(r['need'])}</div></td>"
                     f"<td class=by>{e(r['detail'])}</td><td>{act}</td></tr>")
    return ("<h2>Helpers</h2><p class=by style='max-width:760px'>Programs that switch on features. Missing ones only disable that feature; the app itself runs without them. "
            "Installing runs in the background and shows a log.</p>"
            "<style>table.tk{border-collapse:collapse;width:100%;max-width:900px;background:#fff;border:1px solid #E4DFD5;border-radius:10px}table.tk td{padding:8px 12px;border-top:1px solid #EFEBE2;vertical-align:top;font-size:14px}"
            "table.tk tr:first-child td{border-top:0}.tkok{color:#1B4F26;font-weight:700;width:24px}.tkno{color:#7A1F12;font-weight:700;width:24px}</style>"
            f"<table class=tk>{''.join(items)}</table>")
