"""updater.py --- "is there a newer version of the app?"

Two sources, whichever applies:

  * the app is a Git checkout with a remote  ->  `git fetch`, count the new commits; "Update now" runs `git pull --ff-only`
  * the app is the double-click bundle (no Git) ->  an update address: ~/.config/volume-editor/config.json  "update_url": "https://..."
    (or the VOLUME_UPDATE_URL environment variable). It may be a GitHub "latest release" API address
    (https://api.github.com/repos/OWNER/REPO/releases/latest) or any small JSON file {"version": "0.2.0", "url": "https://...", "notes": "..."}.
    "Download" then opens the release page / download address; replace the app with the new one.

The check runs in the background at most once a day (and on "Check now"); page loads never wait for the network.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import wording as WD

HERE = Path(__file__).resolve().parent
_LOCK = threading.Lock()
_STATE: dict = {"state": "unknown", "at": 0}


def _cfg_path() -> Path:
    return Path(os.environ.get("VOLUME_APP_CONFIG") or Path.home() / ".config/volume-editor/config.json")


def _cfg() -> dict:
    try:
        return json.loads(_cfg_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def version() -> str:
    try:
        return (HERE / "VERSION").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


def _git(*a: str, timeout: int = 40) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(HERE), *a], capture_output=True, text=True, timeout=timeout,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))


def is_checkout() -> bool:
    try:
        return (HERE / ".git").exists() and _git("rev-parse", "--is-inside-work-tree").stdout.strip() == "true"
    except (OSError, subprocess.TimeoutExpired):
        return False


def has_remote() -> bool:
    try:
        return bool(_git("remote").stdout.split())
    except (OSError, subprocess.TimeoutExpired):
        return False


def update_url() -> str:
    return os.environ.get("VOLUME_UPDATE_URL") or str(_cfg().get("update_url") or "")


def _vt(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s)[:4]) or (0,)


def current_label() -> str:
    v = version()
    if is_checkout():
        h = _git("rev-parse", "--short", "HEAD").stdout.strip()
        return f"{v} ({h})" if h else v
    return v


def check() -> dict:
    """Ask the source; never raises. Updates the cached state."""
    res: dict = {"state": "unknown", "current": version(), "at": time.time()}
    try:
        if is_checkout() and has_remote():
            f = _git("fetch", "--quiet", timeout=60)
            if f.returncode != 0:
                res.update(state="error", error=(f.stderr.strip() or "git fetch failed")[-300:])
            else:
                up = _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").stdout.strip()
                n = int(_git("rev-list", "--count", f"HEAD..{up}").stdout.strip() or 0) if up else 0
                log = _git("log", "--format=%s", "-n", "8", f"HEAD..{up}").stdout.strip().splitlines() if n else []
                res.update(state="available" if n else "uptodate", how="git", n=n, notes="\n".join(log))
        elif update_url():
            req = urllib.request.Request(update_url(), headers={"User-Agent": WD.APP, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.load(r)
            latest = str(d.get("version") or d.get("tag_name") or "")
            url = d.get("url") or d.get("html_url") or ""
            if not latest:
                res.update(state="error", error="the update address gave no version")
            else:
                res.update(state="available" if _vt(latest) > _vt(version()) else "uptodate", how="url", latest=latest.lstrip("v"),
                           url=url, notes=str(d.get("notes") or d.get("body") or "")[:600])
        else:
            res.update(state="none")
    except Exception as ex:  # noqa: BLE001
        res.update(state="error", error=str(ex)[:300])
    with _LOCK:
        _STATE.clear()
        _STATE.update(res)
    try:
        p = _cfg_path().with_name("update-check.json")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res), encoding="utf-8")
    except OSError:
        pass
    return res


def cached() -> dict:
    with _LOCK:
        if _STATE.get("at"):
            return dict(_STATE)
    try:
        d = json.loads(_cfg_path().with_name("update-check.json").read_text(encoding="utf-8"))
        if d.get("current") == version():
            return d
    except (OSError, ValueError):
        pass
    return {"state": "unknown", "at": 0}


def kick(force: bool = False) -> None:
    """Background check, at most once a day."""
    c = cached()
    if not force and time.time() - c.get("at", 0) < 86400:
        return
    if not (update_url() or (is_checkout() and has_remote())):
        return
    threading.Thread(target=check, daemon=True).start()


def apply_git() -> dict:
    if not (is_checkout() and has_remote()):
        return {"ok": False, "error": "this copy of the app is not a Git checkout"}
    if _git("status", "--porcelain").stdout.strip():
        return {"ok": False, "error": "the app folder has changes of its own; commit or discard them first"}
    r = _git("pull", "--ff-only", timeout=120)
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr.strip() or r.stdout.strip())[-300:]}
    check()
    return {"ok": True, "message": (r.stdout.strip().splitlines() or ["updated"])[-1], "restart": True}


def html(S, token: str, q: str) -> str:
    e = S.e
    c = cached()
    st = c.get("state")
    how = "git" if (is_checkout() and has_remote()) else ("url" if update_url() else "none")
    lines = []
    if st == "available":
        if c.get("how") == "git":
            lines.append(f"<p class=ok><b>{c['n']} newer change{'s' if c['n'] != 1 else ''} available.</b></p>")
            if c.get("notes"):
                lines.append("<ul>" + "".join(f"<li>{e(x)}</li>" for x in c["notes"].splitlines()) + "</ul>")
            lines.append("<button class=go id=upd type=button>Update now</button> <span class=by>(then quit and open the app again)</span>")
        else:
            lines.append(f"<p class=ok><b>Version {e(c.get('latest', ''))} is available</b> (you have {e(version())}).</p>")
            if c.get("notes"):
                lines.append(f"<p class=by style='white-space:pre-wrap;max-width:700px'>{e(c['notes'])}</p>")
            if c.get("url"):
                lines.append(f"<a class=btn href='{e(c['url'])}' target=_blank><b>Download</b></a> <span class=by>Replace the app with the new one, then open it.</span>")
    elif st == "uptodate":
        lines.append("<p class=by>You have the newest version.</p>")
    elif st == "error":
        lines.append(f"<p class=warn>Could not check: {e(c.get('error', ''))}</p>")
    elif how == "none":
        lines.append("<p class=by>No update source is set. For a Git copy of the app, add a remote (<span class=mono>git remote add origin &lt;address&gt;</span>); "
                     "for the double-click app, put <span class=mono>\"update_url\"</span> in <span class=mono>~/.config/volume-editor/config.json</span> "
                     "(a GitHub releases address or a small JSON file).</p>")
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(c["at"])) if c.get("at") else "never"
    js = ("<script>(function(){const T=%s,Q=%s;const post=(p,o)=>fetch(p+Q,{method:'POST',body:new URLSearchParams(Object.assign({token:T},o)),headers:{'Content-Type':'application/x-www-form-urlencoded'}}).then(r=>r.json());"
          "const m=document.getElementById('updmsg');document.getElementById('updchk').onclick=async()=>{m.textContent='Checking…';const r=await post('/update/check',{});location.reload()};"
          "const u=document.getElementById('upd');if(u)u.onclick=async()=>{m.textContent='Updating…';const r=await post('/update/apply',{});m.textContent=r.ok?(r.message+' — quit the app and open it again.'):(r.error||'failed')}})()</script>"
          ) % (json.dumps(token), json.dumps(q))
    return (f"<h2>Updates</h2><p class=by>This is version <b>{e(current_label())}</b>. Last checked: {when}.</p>{''.join(lines)}"
            f"<p><button class=alt id=updchk type=button{' disabled' if how == 'none' else ''}>Check now</button> <span id=updmsg class=by></span></p>{js}")


def notice(S, q: str) -> str:
    c = cached()
    if c.get("state") != "available":
        return ""
    what = f"{c['n']} newer change{'s' if c['n'] != 1 else ''}" if c.get("how") == "git" else f"version {S.e(c.get('latest', ''))}"
    return f"A newer version of the app is available ({what}). <a href='/setup{q}#updates'>See Setup</a>"
