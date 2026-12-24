#!/usr/bin/env python3
"""server.py --- the volume's dashboard in your browser, served from this computer only.

    python3 app/volume.py app                  # opens http://127.0.0.1:8765
    python3 app/server.py --root /path/to/volume --port 8765 --no-browser

Shows every chapter's status, length, open items and who last changed it; opens the "what changed" view of a chapter
(against its baseline or against what was last sent); and syncs with the Git remote. It calls the volume's own
scripts (scripts/checks/status_report.py, scripts/roundtrip/changes_since.py), so it always matches the version of
the pipeline that came with the volume. Standard library only; listens on 127.0.0.1, and every action that changes
something needs the one-time token the page was served with, so another website cannot trigger a sync.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import html
import json
import os
import re
import glob
import secrets
import shutil
import signal
import threading
import traceback
import subprocess
import sys
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, parse_qs, urlparse

import wording as WD

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bibpages as B  # noqa: E402
import appfolder as AF  # noqa: E402
import engine as E  # noqa: E402
import chapterpage as CP  # noqa: E402
import seen as SN  # noqa: E402
import checks as CK  # noqa: E402
import conflicts as CF  # noqa: E402
import extras as EX  # noqa: E402
import exports as X  # noqa: E402
import imports as IM  # noqa: E402
import reader as RD
import issues as IS
import spellpages as SPL  # noqa: E402
import versions as VS  # noqa: E402
import setup_pages as SP  # noqa: E402
import volume as V  # noqa: E402  (setup/sync/status helpers, shared with the command line)

TOKEN = secrets.token_urlsafe(16)
_WARMED: set[str] = set()      # volumes whose chapters were drawn ahead of time (see /shell/data)
ROOT_OVERRIDE: Path | None = None
PORT = 8765
ID_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")

CSS = """
:root{--bg:#FCFBF8;--fg:#1B1F23;--mut:#5B636B;--line:#E4DFD5;--card:#fff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,'Inter',system-ui,sans-serif}
main{max-width:1080px;margin:0 auto;padding:36px 24px 64px}
h1{font:600 28px/1.2 'Source Serif 4',Georgia,serif;margin:0 0 4px}
.sub{color:var(--mut);margin:0 0 22px}
a{color:#1F5C73}
.panel{display:flex;flex-wrap:wrap;gap:12px 28px;align-items:center;justify-content:space-between;padding:12px 16px;background:var(--card);border:1px solid var(--line);border-radius:10px;margin-bottom:26px}
.panel .st b{font-weight:600}
form.sync{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
input[type=text]{font:inherit;padding:6px 9px;border:1px solid #CFC8B8;border-radius:7px;min-width:220px}
button{font:inherit;font-weight:600;padding:7px 14px;border-radius:8px;border:0;background:#1F5C73;color:#fff;cursor:pointer}
:where(button:not(.flt):not(.alt)):hover{filter:brightness(.9)}  /* a darker shade of its own colors: never dark on dark */
button.alt:hover{background:#EAF2F5}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 20px}
.chip{font-size:13px;padding:3px 10px;border-radius:999px;border:1px solid var(--line);background:var(--card)}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th{font-size:12.5px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);background:#F6F3EC}
td{padding:10px 12px;border-bottom:1px solid #EFEBE2;vertical-align:top}
tr:last-child td{border-bottom:0}
.num{color:var(--mut);width:34px;text-align:right}
.t{font-weight:600}a.t:hover{color:#1F5C73!important;text-decoration:underline!important}
.by{color:var(--mut);font-size:13px}
.st{font-size:12.5px;font-weight:600;padding:2px 9px;border-radius:999px;white-space:nowrap}
.s-stub,.s-missing{background:#ECEAE4;color:#5B636B}
.s-ingested,.s-in-progress{background:#FBF0D3;color:#6B4E08}
.s-editor-review-needed{background:#FBE6DA;color:#7A3410}
.s-author-review{background:#DDE9F5;color:#1D4468}
.s-editor-final{background:#DDEEDD;color:#1B4F26}
.s-done{background:#C9E3CC;color:#123D1B}
.w{white-space:nowrap}.under,.over{color:#8A3B12;font-weight:600}.within{color:#1B4F26}
.b{display:inline-block;font-size:12.5px;padding:1px 8px;border-radius:6px;background:#EFEBE2;margin:0 4px 4px 0;white-space:nowrap}
.b.hot{background:#FBE6DA;color:#7A3410}
.b.warm{background:#FFF1BF;color:#6B5200}
.act a{margin-right:10px;white-space:nowrap;font-size:14px}
.part td{background:#F6F3EC;font-weight:600;font-size:13px;color:var(--mut);padding:7px 12px}
pre.log{background:#1B1F23;color:#EDEAE2;padding:16px;border-radius:10px;overflow:auto;white-space:pre-wrap;font:13px/1.5 ui-monospace,Menlo,monospace}
.err{color:#8A3B12}
.flt{cursor:pointer;font:inherit;font-size:13px;font-weight:600;border:1px solid transparent;padding:3px 10px}
.flt.on{box-shadow:0 0 0 2px #1F5C73}.flt.dim{opacity:.45}.flt:hover{filter:brightness(.97)}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:10px 0}
button.alt{background:#fff;color:#1F5C73;border:1px solid #1F5C73}button.alt:hover{background:#EAF2F5}
button.danger{background:#fff;color:#A33B0E;border:1px solid #A33B0E}button.danger:hover{background:#FBE6DA}
#working{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:#1B1F23;color:#fff;padding:9px 18px;border-radius:999px;font-size:14px;display:none;z-index:99;box-shadow:0 4px 18px rgba(0,0,0,.3)}#working.on{display:flex;gap:10px;align-items:center}
#working i{width:14px;height:14px;border:2px solid #fff;border-top-color:transparent;border-radius:50%;display:inline-block;animation:spin .8s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
button[disabled]{opacity:.45;cursor:not-allowed}
.warn{background:#FBF0D3;color:#6B4E08;padding:8px 12px;border-radius:8px;font-size:14px}
.ok{background:#DDEEDD;color:#1B4F26;padding:8px 12px;border-radius:8px}
.mono{font-family:ui-monospace,Menlo,monospace;font-size:13px}
html.emb .topnav{display:none!important}html.emb main{padding:20px 28px 56px;max-width:1040px}html.emb h1{font:600 20px/1.3 -apple-system,system-ui,sans-serif;margin:0 0 4px}html.emb main>h1+.sub,html.emb main>h1+p.sub{font-size:14px;margin-bottom:16px}html.emb h2{font:600 15px/1.3 -apple-system,system-ui,sans-serif;margin:24px 0 8px}html.emb.onechap .chap>h2{display:none}html.emb.onechap #kbbar{display:none}
h2{font:600 19px/1.3 'Source Serif 4',Georgia,serif;margin:30px 0 8px}
"""


def e(s) -> str:
    return html.escape(str(s if s is not None else ""))


def volumes() -> list[dict]:
    if ROOT_OVERRIDE:
        found = V.detect(ROOT_OVERRIDE)
        return [dict(found or {"name": ROOT_OVERRIDE.name, "path": str(ROOT_OVERRIDE), "branch": "", "remote": ""},
                     path=str(ROOT_OVERRIDE), git=bool(found))]
    return [dict(v, git=(Path(v["path"]) / ".git").exists()) for v in V.load_cfg()["volumes"]]


# what works before there is a project: starting the first one, and the app's own settings
ANYTIME = {"/new", "/new/create", "/github/status", "/github/start", "/github/poll", "/github/signout", "/app-settings", "/app-settings/csl-fetch",
           "/prefs", "/prefs/save", "/prefs/ui", "/libraries", "/libraries/add", "/libraries/remove"}


def pick(query: dict) -> dict | None:
    vols = volumes()
    want = (query.get("v") or [V.load_cfg().get("default") if not ROOT_OVERRIDE else None])[0]
    return next((v for v in vols if v["name"] == want), vols[0] if vols else None)


def tool_env(root: Path | None) -> dict:
    """The environment for the volume's tools. A program started by double-click gets a bare PATH, without Homebrew, MacTeX or
    the volume's own virtualenv, so the usual places are added; the user's own PATH (when started from Terminal) stays first."""
    extra = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/Library/TeX/texbin", "/usr/texbin",
             *sorted(glob.glob("/usr/local/texlive/*/bin/*")), *sorted(glob.glob(os.path.expanduser("~/Library/TinyTeX/bin/*")))]
    if root:
        extra.insert(0, str(root / ".venv" / "bin"))
    path = os.environ.get("PATH", "").split(os.pathsep)
    here = os.path.dirname(sys.executable)              # `python3` in make recipes = the Python the app runs with (its packages)
    if here and here not in path:
        path.insert(0, here)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", GIT_TERMINAL_PROMPT="0",
               PATH=os.pathsep.join(path + [p for p in extra if p not in path and os.path.isdir(p)]))
    if root:
        env["VOLUME_ROOT"] = str(root)
        AF.old_name_for(root)
    env["ENGINE"] = str(E.ensure_link())
    return env


def nav(v: dict | None, here: str) -> str:
    q = ("?v=" + e(v["name"])) if v and not ROOT_OVERRIDE else ""
    main = [("chapters", "Chapters", "/"), ("todo", "To do and comments", "/todo"), ("bib", "Bibliography", "/bib")]
    more = [("import", "Import (Word or PDF)", "/import"), ("layout", "Layout", "/layout"), ("asks", "Asks for an author", "/asks"), ("spelling", "Spelling and style", "/spelling"), ("volumes", "Academic projects", "/volumes"), ("history", "Saved versions", "/history"),
            ("settings", "Settings", "/settings"), ("setup", "Setup and updates", "/setup"), ("help", "Help", "/help")]
    nconf = 0
    if v is not None:
        try:
            nconf = sum(CF.counts(Path(v["path"])).values())
        except OSError:
            nconf = 0
        if nconf:
            main.insert(1, ("conflicts", f"⚠ Changes to settle ({nconf})", "/conflicts"))
    if v is None:
        main, more = [], [("help", "Help", "/help")]
    parts = []
    for key, label, href in main:
        parts.append(f"<b style='border-bottom:2px solid #1F5C73'>{label}</b>" if key == here else f"<a href='{href}{q}' style='text-decoration:none'>{label}</a>")
    inside = any(k == here for k, _, _ in more)
    items = "".join((f"<b style='display:block;padding:5px 14px'>{l}</b>" if k == here else f"<a href='{h}{q}' style='display:block;padding:5px 14px;text-decoration:none;white-space:nowrap'>{l}</a>") for k, l, h in more)
    parts.append(f"<details class=nvmore style='position:relative'><summary style='cursor:pointer;list-style:none{';border-bottom:2px solid #1F5C73;font-weight:600' if inside else ''}'>More ▾</summary>"
                 f"<div style='position:absolute;z-index:30;top:24px;left:-10px;background:#fff;border:1px solid #CFC8B8;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.18);padding:6px 0'>{items}</div></details>")
    if here == "setup":
        parts.append("<b style='border-bottom:2px solid #1F5C73'>Setup</b>")
    return (f"<div class=topnav style='display:flex;gap:18px;font-size:14px;margin-bottom:16px;align-items:center'>{''.join(parts)}"
            f"<form method=post action='/quit' style='margin:0 0 0 auto'><input type=hidden name=token value='{TOKEN}'>"
            "<button style='background:none;color:#5B636B;font-weight:400;padding:2px 6px;border:1px solid #CFC8B8' title='Stop the app'>Quit</button></form></div>"
            "<style>.nvmore summary::-webkit-details-marker{display:none}</style>")


def run_script(root: Path, args: list[str], timeout: int = 300, input: str | None = None) -> subprocess.CompletedProcess:
    env = tool_env(root)
    return subprocess.run([sys.executable] + E.fix_cmd(root, args), cwd=root, env=env, capture_output=True, text=True, timeout=timeout, input=input)


WORKING_JS = ("<div id=working><i></i><span>Working… this can take a few seconds</span></div><script>(function(){const w=document.getElementById('working');"
              "const on=t=>{w.querySelector('span').textContent=t||'Working… this can take a few seconds';w.classList.add('on')};"
              "document.addEventListener('click',e=>{const a=e.target.closest('a[href]');if(!a||e.defaultPrevented||e.metaKey||e.ctrlKey||a.target==='_blank')return;"
              "const h=a.getAttribute('href');if(/^\\/(read|changes|versions|chapter|issues|conflicts|export|bib)\\b/.test(h))on('Opening… the first time this takes a few seconds')});"
              "document.addEventListener('submit',e=>{if(!e.defaultPrevented)on(e.target.action&&/sync/.test(e.target.action)?'Syncing with the others…':'Working…')});"
              "window.addEventListener('pageshow',()=>w.classList.remove('on'))})()</script>")


def page(title: str, body: str) -> bytes:
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{e(title)}</title><style>{CSS}</style><main>{body}</main><script src=/static/ui.js></script>{WORKING_JS}").encode("utf-8")


def chips_for(row: dict) -> str:
    out = []
    if row.get("_conflicts"):
        n = row["_conflicts"]
        out.append(f"<span class='b hot' style='background:#F3C9C0;color:#7A1F12'>{n} to settle</span>")
    if row.get("_checks"):
        out.append(f"<span class='b hot' style='background:#F3C9C0;color:#7A1F12'>{row['_checks']} to fix</span>")
    if row.get("_warns"):
        out.append(f"<span class=b style='background:#FFF1BF;color:#6B5200'>{row['_warns']} to check</span>")
    if row.get("_priority"):
        out.append(f"<span class='b hot' style='background:#F3C9C0;color:#7A1F12'>{row['_priority']} priority</span>")
    for key, label, hot in (("review_comments", "comment", False), ("highlights", "highlight", "warm"),
                            ("todos", "TODO", "warm"), ("unlinked_citations", "unlinked citation", True)):
        n = row.get(key) or 0
        if n:
            out.append(f"<span class='b{' ' + hot if isinstance(hot, str) else ' hot' if hot else ''}'>{n} {label}{'s' if n != 1 and label != 'TODO' else ''}</span>")
    return "".join(out) or "<span class=by>none</span>"


def dashboard(v: dict) -> bytes:
    root = Path(v["path"])
    q = "?v=" + v["name"]
    r = run_script(root, ["scripts/checks/status_report.py", "--json"])
    if r.returncode:
        return page("Volume", f"<h1>Could not read the volume</h1><p class=err>{e(r.stderr.strip() or r.stdout.strip())}</p>"
                              "<p>Run <code>python3 app/volume.py doctor</code> to see what is missing.</p>")
    rep = json.loads(r.stdout)
    ab = V.ahead_behind(root) if v["git"] else None
    dirty = len([1 for c, _ in V.porcelain(root) if not c.startswith("?")])
    branch = V.git(["rev-parse", "--abbrev-ref", "HEAD"], root).stdout.strip()
    vols = [] if ROOT_OVERRIDE else volumes()
    switch = ("" if len(vols) < 2 else " &nbsp;·&nbsp; " + " ".join(
        f"<a href='/?v={e(x['name'])}'>{e(x['name'])}</a>" if x["name"] != v["name"] else f"<b>{e(x['name'])}</b>" for x in vols))
    bits = ([f"<b>{dirty} changed file{'s' if dirty != 1 else ''}</b> not yet saved to the shared history"] if dirty else ["everything you did is saved"])
    if ab and ab[0]:
        bits.append(f"{ab[0]} saved version{'s' if ab[0] != 1 else ''} to share")
    if ab and ab[1]:
        bits.append(f"{ab[1]} from others to bring in")
    state = " &nbsp;·&nbsp; ".join(bits)
    sync = (f"<form class=sync method=post action='/sync{q}'><input type=hidden name=token value='{TOKEN}'>"
            "<input type=text name=note placeholder='what you did (optional)'>"
            f"<label><input type=checkbox name=commit value=1 {'checked' if dirty else ''}> save my changes first</label>"
            "<button>Sync</button></form>") if v["git"] else "<span class=by>sync needs a Git checkout of the volume</span>"
    s = rep["summary"]
    cf = CF.counts(root)
    sev = IS.severity(root)
    for c in rep["chapters"]:
        x = sev.get(c["id"], {})
        c["_conflicts"], c["_checks"], c["_warns"], c["_priority"] = cf.get(c["id"], 0), x.get("errors", 0), x.get("warn", 0), x.get("priority", 0)
    new = SN.all_new(root) if v["git"] else {}
    for c in rep["chapters"]:
        c["_new"] = new.get(c["id"])
    attn, notice = [], []
    if cf or CF.state(root):
        n = sum(cf.values())
        attn.append(f"<a href='/conflicts{q}' style='color:#7A1F12'><b>{n} place{'s' if n != 1 else ''} in {len(cf)} chapter{'s' if len(cf) != 1 else ''} {'hold' if n != 1 else 'holds'} two versions of the same passage</b> — settle them →</a>"
                    if cf else f"<a href='/conflicts{q}' style='color:#7A1F12'><b>A sync is half-done</b> — see what is left →</a>")
    red = {k: x for k, x in sev.items() if x["red"]}
    note = {k: x for k, x in sev.items() if x["notice"]}
    if red:
        m = sum(x["red"] for x in red.values())
        parts = []
        ne, npri = sum(x["errors"] for x in red.values()), sum(x["priority"] for x in red.values())
        if ne:
            parts.append(f"{ne} to fix (citations, footnote marks, file structure)")
        if npri:
            parts.append(f"{npri} marked priority")
        attn.append(f"<a href='/issues{q}' style='color:#7A1F12'><b>{m} item{'s' if m != 1 else ''} need{'' if m != 1 else 's'} attention in {len(red)} chapter{'s' if len(red) != 1 else ''}</b> — {', '.join(parts)} →</a>")
    if note:
        m = sum(x["notice"] for x in note.values())
        bits_ = []
        for key, word in (("comments", "comment"), ("highlights", "highlight"), ("todos", "TODO")):
            n_ = sum(x[key] for x in note.values())
            if n_:
                bits_.append(f"{n_} {word}{'s' if n_ != 1 else ''}")
        w = sum(x["warn"] for x in note.values())
        if w:
            bits_.append(f"{w} small thing{'s' if w != 1 else ''} to check")
        notice.append(f"<a href='/issues{q}'>{m} open item{'s' if m != 1 else ''} in {len(note)} chapter{'s' if len(note) != 1 else ''}</a> <span class=by>({', '.join(bits_)})</span>")
    try:
        import updater as UP
        un = UP.notice(sys.modules[__name__], q)
        if un:
            notice.append(un)
    except Exception:  # noqa: BLE001
        pass
    newbox = ""
    if new:
        titles = {c["id"]: re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", c.get("short_title") or c.get("title") or c["id"])) for c in rep["chapters"]}
        lines = "".join(
            f"<div style='padding:5px 0;border-top:1px solid #C5DCE4'><a href='/chapter/{e(cid)}{q}'><b>{e(titles.get(cid, cid))}</b></a> "
            f"<span class=by>{e(SN.names(x['people']))}, {e(SN.ago(x['last']))}</span><br>{e(SN.words(x['count']))} "
            f"&nbsp;<a href='/changes/{e(cid)}?since=seen&v={e(v['name'])}'>See what changed</a></div>" for cid, x in new.items())
        newbox = ("<div class=panel style='background:#E8F1F4;border-color:#B9D3DC;flex-direction:column;align-items:stretch;gap:2px'>"
                  f"<div style='display:flex;align-items:center'><b>New from others since you last looked ({len(new)} chapter{'s' if len(new) != 1 else ''})</b><span style='flex:1'></span>"
                  f"<form method=post action='/seen/mark{q}' style='margin:0'><input type=hidden name=token value='{TOKEN}'><button class=alt style='font-size:12px;padding:2px 10px'>Mark all as seen</button></form></div>{lines}</div>")
    attention = ("<div class=panel style='background:#FBE6DA;border-color:#E9B9A5;flex-direction:column;align-items:flex-start;gap:6px'>" + "".join(f"<div>{a}</div>" for a in attn) + "</div>") if attn else ""
    noticebox = ("<div class=panel style='background:#FFF6D6;border-color:#EBD98C;flex-direction:column;align-items:flex-start;gap:6px'>" + "".join(f"<div>{a}</div>" for a in notice) + "</div>") if notice else ""
    order = ["stub", "ingested", "in-progress", "editor-review-needed", "author-review", "editor-final", "done"]
    chips = "".join(f"<button type=button class='chip st s-{k} flt' data-st='{k}' title='Show only these chapters'>{s['statuses'][k]} {k.replace('-', ' ')}</button>" for k in order if k in s["statuses"])
    lo, hi = rep["volume"]["target"]
    rows, part = [], object()
    for c in rep["chapters"]:
        if c.get("part") != part and c.get("part"):
            part = c["part"]
            rows.append(f"<tr class=part><td colspan=7>{e(part)}</td></tr>")
        elif c.get("kind") == "back":
            part = None
        cid = c["id"]
        if c.get("status") == "missing":
            rows.append(f"<tr data-st='missing'><td class=num>{e(c['number'] or '')}</td><td><span class=t>{e(c.get('short_title') or c.get('title') or cid)}</span>"
                        f"<div class=by>{e(', '.join(c.get('authors') or []))} · no file yet</div></td><td><span class='st s-missing'>no file</span></td><td></td><td></td><td></td><td></td></tr>")
            continue
        lc = c.get("last_change")
        who = f"{e(lc['by'])}, {e(lc['ago'])}" if lc else "<span class=by>not committed</span>"
        links = []
        if c.get("baseline"):
            links.append(f"<a href='/changes/{e(cid)}?since=baseline&v={e(v['name'])}'>since last recorded</a>")
        if c.get("snapshots"):
            links.append(f"<a href='/changes/{e(cid)}?since=sent&v={e(v['name'])}'>since last sent out{' ' + e(c['last_sent']) if c.get('last_sent') else ''}</a>")
        links.insert(0, f"<a href='/read/{e(cid)}?v={e(v['name'])}'><b>Read</b></a>")
        if c.get("_new"):
            links.insert(1, f"<a href='/changes/{e(cid)}?since=seen&v={e(v['name'])}' style='color:#1F5C73'><b>new from others</b></a>")
        title = re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", c.get("short_title") or c.get("title") or cid))
        full = re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", c.get("title") or ""))
        sub = f" <span class=by>— {e(full)}</span>" if c.get("short_title") and full and full.lower() != title.lower() else ""
        rows.append(
            f"<tr data-st='{e(c.get('status') or 'stub')}'><td class=num>{e(c['number'] or '')}</td>"
            f"<td><a class=t href='/chapter/{e(cid)}?v={e(v['name'])}' title='Open this chapter' style='color:inherit;text-decoration:none'>{e(title)}</a>{sub}<div class=by>{e(', '.join(c.get('authors') or []))}</div></td>"
            f"<td><span class='st s-{e(c.get('status') or 'stub')}'>{e((c.get('status') or '–').replace('-', ' '))}</span></td>"
            f"<td class=w>{c['words_total']:,}<div class='by {c.get('length') or ''}'>{e({'under': 'under ' + format(lo, ',') if lo else '', 'over': 'over ' + format(hi, ',') if hi else '', 'within': 'in range'}.get(c.get('length') or '', ''))}</div></td>"
            f"<td><a href='/issues?chapter={e(cid)}&v={e(v['name'])}' style='text-decoration:none;color:inherit'>{chips_for(c)}</a></td><td class=by>{who}</td><td class=act>{' '.join(links) or '<span class=by>no earlier version</span>'}</td></tr>")
    body = (nav(v, "chapters") +
            f"<h1>{e(rep['volume']['name'] or v['name'])}</h1>"
            f"<p class=sub>{e(rep['volume'].get('subtitle') or '')}{switch}</p>"
            f"<div class=panel><span class=st-line>{state}</span>{sync}</div>{newbox}{attention}{noticebox}"
            f"<div class=chips>{chips}<span class=chip>{s['words_total']:,} words in all</span><a class=chip href='/issues{q}' style='text-decoration:none;color:inherit'>{s['open_items']} open items →</a>"
            "<button type=button class='chip' id=fltclear style='display:none;cursor:pointer;font:inherit;font-size:13px;color:#1F5C73'>show all chapters</button></div>"
            "<p class=by id=fltmsg style='display:none;margin:-8px 0 12px'></p>"
            "<table><thead><tr><th></th><th>Chapter</th><th>Status</th><th>Words</th><th>Open items</th><th>Last change</th><th>Open</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
            "<p class=by style='margin-top:18px'>Words count the running text and the footnotes, not the bibliography. "
            "Open items: review comments, ==highlights==, TODO marks, citations the linker could not resolve.</p>"
            "<script>(function(){const $=s=>[...document.querySelectorAll(s)];const rows=$('tbody tr[data-st]'),parts=$('tr.part'),chips=$('.flt');"
            "let on=new Set();try{on=new Set(JSON.parse(localStorage.getItem('chapterFilter')||'[]'))}catch(e){}"
            "function apply(){const any=on.size>0;let shown=0;rows.forEach(r=>{const ok=!any||on.has(r.dataset.st);r.style.display=ok?'':'none';if(ok)shown++});"
            "parts.forEach(p=>{let n=p.nextElementSibling,vis=false;while(n&&!n.classList.contains('part')){if(n.style.display!=='none')vis=true;n=n.nextElementSibling}p.style.display=(!any||vis)?'':'none'});"
            "chips.forEach(c=>{c.classList.toggle('on',on.has(c.dataset.st));c.classList.toggle('dim',any&&!on.has(c.dataset.st))});"
            "document.getElementById('fltclear').style.display=any?'':'none';const m=document.getElementById('fltmsg');m.style.display=any?'':'none';"
            "m.textContent='Showing '+shown+' of '+rows.length+' chapters';"
            "try{localStorage.setItem('chapterFilter',JSON.stringify([...on]))}catch(e){}}"
            "chips.forEach(c=>c.onclick=()=>{on.has(c.dataset.st)?on.delete(c.dataset.st):on.add(c.dataset.st);apply()});"
            "document.getElementById('fltclear').onclick=()=>{on.clear();apply()};"
            "const have=new Set(chips.map(c=>c.dataset.st));on=new Set([...on].filter(x=>have.has(x)));apply()})()</script>")
    return page(rep["volume"]["name"] or v["name"], body)


def _last_saved(v: dict, cid: str) -> str:
    """The comparison Changes opens with: the newest saved (synced) version whose text differs from the chapter now;
    without saved versions, what was last sent or the last recorded version."""
    import paths as P
    root, saved = Path(v["path"]), ""
    try:
        import seen as SN
        if SN.is_git(root):
            now = P.chapter_file(root, cid).read_bytes()
            rel = P.chapter_rel(root, cid)
            for h in SN._git(root, ["log", "-12", "--format=%h", "--", rel]).stdout.split():
                r = subprocess.run(["git", "show", f"{h}:{rel}"], cwd=root, capture_output=True)
                if r.returncode == 0 and r.stdout != now:
                    return "git:" + h
                saved = saved or ("git:" + h if r.returncode == 0 else "")
    except Exception:                                                    # noqa: BLE001 --- fall back below
        pass
    if (root / "sent" / cid).exists():
        return "sent"
    return "baseline" if (P.baselines_dir(root) / f"{cid}.md").exists() or not saved else saved      # saved: nothing changed since


def changes(v: dict, cid: str, since: str) -> tuple[int, bytes]:
    if since == "last":
        since = _last_saved(v, cid)
    if since not in ("baseline", "sent", "seen") and not re.fullmatch(r"git:[0-9a-f]{4,40}", since):
        return 404, page("Not found", "<h1>Not found</h1>")
    me = sys.modules[__name__]
    code, body = RD.changes_page(me, v, cid, since)
    if code == 200 and ID_RE.match(cid):
        import changesbar as CB
        body = CB.inject(body, CB.bar(me, v, cid, "now", since))
    return code, body


def do_sync(v: dict, form: dict) -> bytes:
    note = (form.get("note") or [""])[0].strip()
    args = [str(HERE / "volume.py"), "-C", v["path"], "sync"]
    if note:
        args += ["-m", note]
    elif form.get("commit"):
        args += ["--commit"]
    root = Path(v["path"])
    before = SN.head(root) if v["git"] else ""
    r = subprocess.run([sys.executable] + args, capture_output=True, text=True, timeout=300)
    after = SN.head(root) if v["git"] else ""
    log = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip() or "(nothing to report)"
    ok = r.returncode == 0
    hint = ""
    if not ok and re.search(r"could not read (Username|Password)|Authentication failed|terminal prompts disabled|Permission denied \(publickey\)", log):
        hint = "<p class=warn>GitHub did not accept the saved login. <a href='/settings#github'>Save an access token in Project settings</a> and try the sync again.</p>"
    if not ok and (CF.counts(Path(v["path"])) or CF.state(Path(v["path"]))):
        hint += (f"<p class=warn>Some passages were changed by someone else and by you. <a href='/conflicts?v={e(v['name'])}'><b>Settle them here</b></a>; "
                 "the sync carries on afterwards.</p>")
    came = ""
    items = SN.came_in(root, before, after) if v["git"] and before != after else []
    items = [x for x in items if x["who"]]
    if items:
        lis = "".join(f"<li><a href='/chapter/{e(x['cid'])}?v={e(v['name'])}'><b>{e(x['cid'])}</b></a>: {e(SN.names([{'name': w} for w in x['who']]))}"
                      f"{' — ' + e(SN.words(x['count'])) if x['count'] else ''} &nbsp;<a href='/changes/{e(x['cid'])}?since=seen&v={e(v['name'])}'>See what changed</a></li>" for x in items)
        came = f"<h2>Brought in from others</h2><ul style='line-height:1.7'>{lis}</ul>"
    elif ok:
        came = "<p>Nothing new from others.</p>"
    return page("Sync", f"<p><a href='/?v={e(v['name'])}'>← back to the volume</a></p>"
                        f"<h1>{'Synced' if ok else 'Sync stopped'}</h1>{hint}{came}<details style='margin-top:18px'><summary class=by style='cursor:pointer'>Technical details</summary><pre class=log>{e(log)}</pre></details>")


MIME = {".pdf": "application/pdf", ".html": "text/html; charset=utf-8", ".md": "text/plain; charset=utf-8",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".odt": "application/vnd.oasis.opendocument.text", ".epub": "application/epub+zip",
        ".tex": "text/plain; charset=utf-8", ".xml": "text/plain; charset=utf-8"}
SRV: ThreadingHTTPServer | None = None



# Every page keeps its place when it reloads itself (after a dialog's Save, an Undo, a copy into the .bib, ...): the
# browser's own restoring runs before a page that draws itself from fetched data is tall enough, so it lands at the top.
KEEP_SCROLL = (b"<script>(()=>{const k='ve-scroll:'+location.pathname+location.search;"
               b"addEventListener('pagehide',()=>{try{sessionStorage.setItem(k,JSON.stringify({y:scrollY,t:Date.now()}))}catch(e){}});"
               b"let s=null;try{s=JSON.parse(sessionStorage.getItem(k)||'null');sessionStorage.removeItem(k)}catch(e){}"
               b"if(!s||!(s.y>0)||Date.now()-s.t>20000||location.hash.length>1)return;try{history.scrollRestoration='manual'}catch(e){}"
               b"let n=0,stop=false;const quit=()=>{stop=true};addEventListener('wheel',quit,{once:true,passive:true});addEventListener('keydown',quit,{once:true});addEventListener('touchstart',quit,{once:true,passive:true});"
               b"const go=()=>{if(stop)return;if(document.documentElement.scrollHeight-innerHeight>=s.y-2){scrollTo(0,s.y);if(Math.abs(scrollY-s.y)<3&&n>3)return}if(++n<40)setTimeout(go,100)};go()})()</script>")


# The widths of the left sidebar, the right panel and the Side by side text: CSS variables --sw, --rpw and --sbw (--sbx: the
# width in use, never over 70% of the window), set before the page draws from the copies
# kept above, and veGrip(panel, key, side, min, max, part of the window it may take, .45), a strip on the panel's edge that drags its width (double-click: the
# usual width again). A cover over the window while dragging, so a framed page under the pointer does not take the moves.
GRIP = (b"const W={'ve-sw':'--sw','ve-rpw':'--rpw','ve-sbw':'--sbw'},R=document.documentElement;"
        b"R.style.setProperty('--sbx','min(var(--sbw,48vw),70vw)');"
        b"try{for(const k in W){const v=+localStorage.getItem(k);if(v)R.style.setProperty(W[k],v+'px')}}catch(e){}"
        b"window.veGrip=(P,key,side,min,max,part)=>{if(!P||P.querySelector(':scope>.vegrip'))return;const g=document.createElement('div');g.className='vegrip';"
        b"g.title='Drag to resize. Double-click for the usual width.';"
        b"g.style.cssText='position:absolute;top:0;bottom:0;width:6px;cursor:col-resize;z-index:40;touch-action:none;'+(side==='right'?'right:-3px':'left:0');P.append(g);"
        b"const v=W[key],fire=()=>window.dispatchEvent(new Event('resize'));let last=0;"
        b"g.addEventListener('pointerdown',e=>{if(e.button)return;e.preventDefault();"
        b"if(e.timeStamp-last<400){last=0;R.style.removeProperty(v);localStorage.setItem(key,'');fire();return}last=e.timeStamp;const x0=e.clientX,w0=P.getBoundingClientRect().width;"
        b"const c=document.createElement('div');c.style.cssText='position:fixed;inset:0;z-index:2147483647;cursor:col-resize';document.body.append(c);"
        b"const mv=ev=>{const d=ev.clientX-x0;R.style.setProperty(v,Math.round(Math.max(min,Math.min(max,innerWidth*(part||.45),side==='right'?w0+d:w0-d)))+'px');fire()};"
        b"const up=()=>{c.remove();removeEventListener('pointermove',mv);removeEventListener('pointerup',up);"
        b"const w=parseInt(R.style.getPropertyValue(v));if(w)localStorage.setItem(key,String(w))};"
        b"addEventListener('pointermove',mv);addEventListener('pointerup',up)})}")


# The windows over a page (settings, Sync, an entry, ...) drag larger by their edges: veWin, in winsize.js.
WINSIZE = (Path(__file__).parent / "winsize.js").read_bytes()


def _keep_view() -> bytes:
    """Settings pages keep in localStorage (the View's text size, line length and margin; Layout's export choices) are
    lost by the desktop app between launches (a new port each time). Every page starts from the copies kept in
    ui.json and sends each change back to it."""
    import prefs as PF
    ui = PF.ui_get()
    keep = {"ve-review": "view", "layout-opts": "layout", "ve-mdplain": "mdplain", "ve-mdlines": "mdlines", "ve-sw": "sidebar", "ve-secfold": "secfold", "ve-rpw": "panel", "ve-sbw": "sidebyside", "ve-win": "windows"}                  # localStorage key -> ui.json key
    seed = {k: ui.get(u, "") for k, u in keep.items()}
    return (b"<script>(()=>{const M=" + json.dumps(keep).encode() + b",S=" + json.dumps(seed).replace("</", "<\\/").encode() +
            b";try{for(const k in S)if(S[k])localStorage.setItem(k,S[k])}catch(e){}"
            b"const set=Storage.prototype.setItem,T={};Storage.prototype.setItem=function(k,v){set.call(this,k,v);if(M[k]&&this===window.localStorage){clearTimeout(T[k]);"
            b"T[k]=setTimeout(()=>{const f=new URLSearchParams({token:" + json.dumps(TOKEN).encode() + b",key:M[k],value:String(v)});"
            b"fetch('/prefs/ui',{method:'POST',body:f}).catch(()=>{})},300)}};" + GRIP + b"})();" + WINSIZE + b"</script>")


def _keep_scroll(body: bytes) -> bytes:
    if b"ve-scroll:" in body or not body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        return body
    h = body.find(b"<head>")                                  # first, so the page's own scripts read the kept View
    h = h + 6 if h >= 0 else body.find(b">") + 1                 # no <head>: right after <!doctype html>
    body = body[:h] + _keep_view() + body[h:]
    i = body.rfind(b"</body>")
    return body[:i] + KEEP_SCROLL + body[i:] if i >= 0 else body + KEEP_SCROLL


_POSTS, _POSTS_LOCK = [0], threading.Lock()


@contextlib.contextmanager
def _writing():
    """Counts the requests that may be writing a file, so that quitting lets them finish (finish_writing)."""
    with _POSTS_LOCK:
        _POSTS[0] += 1
    try:
        yield
    finally:
        with _POSTS_LOCK:
            _POSTS[0] -= 1


def finish_writing(seconds: float = 3) -> None:
    end = time.monotonic() + seconds
    while _POSTS[0] and time.monotonic() < end:
        time.sleep(0.02)


def _caught(method):
    """A page that fails answers with a message instead of a dropped connection; the traceback goes to the log."""
    @functools.wraps(method)
    def run(self) -> None:
        self._answered = False
        try:
            with _writing() if self.command == "POST" else contextlib.nullcontext():
                return method(self)
        except (BrokenPipeError, ConnectionResetError, SystemExit):
            raise
        except Exception as err:  # noqa: BLE001
            traceback.print_exc()
            if self._answered:                                    # half an answer is out already
                self.close_connection = True
                return None
            said = f"{type(err).__name__}: {err}"[:300]
            if "text/html" not in (self.headers.get("Accept") or ""):
                return self._json({"ok": False, "error": "Something went wrong in the app: " + said}, 500)
            return self._send(500, page("Something went wrong", "<h1>Something went wrong</h1><p>The app could not do this. "
                              "Nothing you wrote is lost; the last saved text is in the project.</p><p><a href='javascript:history.back()'>← Go back</a></p>"
                              f"<details><summary>What to report</summary><pre>{e(said)}\n{e(self.path)}</pre></details>"))
    return run


class Handler(BaseHTTPRequestHandler):
    server_version = "VolumeApp/0.2"

    def log_message(self, *a):  # quiet
        pass

    def _ok_host(self) -> bool:
        return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", extra: dict | None = None) -> None:
        if code == 200 and ctype.startswith("text/html") and body:
            body = _keep_scroll(body)
            import wording as WD                          # "Show in Finder", "this Mac": as the place it runs on says it
            body = WD.fix(body)
        self._answered = True
        self.send_response(code)
        if code in (301, 302, 303):
            self.send_header("Location", body.decode())
            body = b""
        else:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, val in (extra or {}).items():
            self.send_header(k, val)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json")

    # ---------------------------------------------------------------------------------------------- GET
    @_caught
    def do_GET(self) -> None:
        if not self._ok_host():
            return self._send(403, b"forbidden")
        u = urlparse(self.path)
        q = parse_qs(u.query)
        me = sys.modules[__name__]
        v = pick(q)
        try:
            if u.path.startswith("/static/docxodus/"):         # the comparison behind tracked changes (tracked.py)
                import tracked as TK
                got = TK.static(u.path[len("/static/docxodus/"):])
                return self._send(200, *got) if got else self._send(404, b"not found", "text/plain")
            if u.path == "/static/sections.js":
                return self._send(200, (Path(__file__).parent / "sections.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/bibedit.js":
                return self._send(200, (Path(__file__).parent / "bibedit.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/stages.js":
                return self._send(200, (Path(__file__).parent / "stages.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/details.js":
                return self._send(200, (Path(__file__).parent / "details.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/workspace" and v is not None:
                import shell as SH
                return self._send(200, SH.page(me, v))
            if u.path == "/shell/data" and v is not None:
                import shell as SH
                d = SH.data(me, v, (q.get("fresh") or [""])[0] == "1")
                if v["path"] not in _WARMED:
                    _WARMED.add(v["path"])
                    threading.Thread(target=RD.warm, args=(me, v, [c["id"] for c in d.get("chapters", [])]), daemon=True).start()
                return self._json(d)
            if u.path == "/words/bibliography" and v is not None:
                import refcount as RC
                return self._json(RC.counts(Path(v["path"]), tool_env(Path(v["path"]))))
            if u.path == "/warm" and v is not None:
                cid, since = (q.get("chapter") or [""])[0], (q.get("since") or [""])[0]
                if ID_RE.match(cid) and since in ("", "seen", "sent", "baseline", "last"):
                    if since == "last":
                        since = _last_saved(v, cid)
                    threading.Thread(target=RD.warm, args=(me, v, [cid], since), daemon=True).start()
                return self._json({"ok": True})
            if u.path == "/open-url":
                target = (q.get("u") or [""])[0]
                if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin" or not re.match(r"https?://", target):
                    return self._send(400, b"no")
                webbrowser.open(target)
                return self._json({"ok": True})
            if u.path == "/static/ui.js":
                return self._send(200, (Path(__file__).parent / "ui.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/nocite.js":
                return self._send(200, (Path(__file__).parent / "nocite.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/chapter/nocite":
                import nocite as NC
                cid = (q.get("chapter") or [""])[0]
                return self._json(NC.read(Path(v["path"]), cid) if ID_RE.match(cid) else {"ok": False, "error": "no such chapter"})
            if u.path == "/chapter/details":
                import volmeta as VM
                cid = (q.get("chapter") or [""])[0]
                return self._json(VM.read_chapter(Path(v["path"]), cid) if ID_RE.match(cid) else {"ok": False, "error": "no such chapter"})
            if u.path == "/toc":
                import toced as TC
                return self._send(*TC.page(sys.modules[__name__], v))
            if u.path == "/toc/data":
                import toced as TC
                return self._json(TC.read(Path(v["path"])))
            if u.path == "/stages":
                import overview as OV
                return self._json(OV.stages_info(Path(v["path"])) if q.get("n") else {"ok": True, "stages": OV.stages_of(Path(v["path"]))})
            if u.path == "/volume/meta":
                import volmeta as VM
                return self._json(VM.read_volume(Path(v["path"])))
            if u.path == "/static/xref.js":
                return self._send(200, (Path(__file__).parent / "xref.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/xpeek.js":
                return self._send(200, (Path(__file__).parent / "xpeek.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/tabled.js":
                return self._send(200, (Path(__file__).parent / "tabled.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/mdedit.js":
                return self._send(200, (Path(__file__).parent / "mdedit.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/static/richedit.js":
                return self._send(200, (Path(__file__).parent / "richedit.js").read_bytes(), "application/javascript; charset=utf-8")
            if u.path == "/api/ping":
                return self._json({"app": "suntagma", "pid": os.getpid()})
            if u.path == "/new/open":                     # after a New project job: open what it made
                import newproject as NP
                return self._send(302, NP.opened((q.get("job") or [""])[0]).encode())
            if u.path == "/setup":
                return self._send(200, SP.setup_page(me, v))
            if u.path == "/volumes":
                import volumes as VOLS
                return self._send(200, VOLS.page(me, v, (q.get("msg") or [""])[0], (q.get("err") or [""])[0]))
            if u.path == "/pick-folder":
                import platform
                return self._json({"ok": platform.system() == "Darwin" and bool(shutil.which("osascript"))})
            if u.path in ("/help", "/help/guides"):              # one page: the first steps and the list of guides
                import helppages as HP
                return self._send(200, HP.help_page(me, v))
            if u.path == "/help/markdown":
                import welcome as WL
                return self._send(200, WL.markdown_page(me, v))
            if u.path.startswith("/help/"):
                import helppages as HP
                if u.path[6:] in HP.PAGES:
                    return self._send(200, HP.guide_page(me, v, u.path[6:]))
            if u.path == "/welcome" and v is not None:
                import welcome as WL
                return self._send(200, WL.welcome_page(me, v))
            m = re.match(r"^/api/job/([0-9a-f]+)$", u.path)
            if m:
                j = X.job_json(m.group(1), int((q.get("since") or ["0"])[0] or 0), Path(v["path"]) if v and q.get("v") else None)
                return self._json(j or {"status": "failed", "rc": -1, "lines": ["unknown job"], "next": 0, "secs": 0}, 200 if j else 404)
            m = re.match(r"^/job/([0-9a-f]+)$", u.path)
            if m:
                body = X.job_page(me, v, m.group(1), Path(v["path"]) if v and q.get("v") else None)
                return self._send(200 if body else 404, body or page("Not found", "<h1>No such job</h1>"))
            if v is None and u.path not in ANYTIME:          # nothing here yet: start a project, or open one
                return self._send(302, b"/volumes")
            root = Path(v["path"]) if v else None
            if u.path == "/":
                import welcome as WL
                if not WL.shown(root) and (q.get("skip") or [""])[0] != "1":
                    return self._send(302, ("/welcome?v=" + quote(v["name"])).encode())
                return self._send(200, dashboard(v))
            if u.path == "/asks":
                import asks as AK
                return self._send(200, AK.page(me, v, q))
            if u.path == "/asks/data":
                import asks as AK
                return self._json(AK.data_json(me, v, q))
            if u.path == "/asks/text":
                import asks as AK
                return self._json(AK.text_json(me, v, q))
            if u.path in ("/layout", "/export"):             # /export: the page Layout replaced (Dec 24 2026)
                import layout as LY
                return self._send(302, LY.landing(me, v, q).encode())
            m = re.match(r"^/chapter/([^/]+)$", u.path)
            if m:
                code, body = CP.page(me, v, m.group(1))
                return self._send(code, body)
            if u.path == "/conflicts":
                code, body = CF.page(me, v, q)
                return self._send(code, body)
            if u.path == "/history":
                import history as HI
                return self._send(200, HI.page(me, v, q))
            if u.path == "/history/entry":
                import history as HI
                code, body = HI.entry(me, v, q)
                return self._send(code, body)
            if u.path == "/history/rows":
                import history as HI
                return self._json(HI.facing_rows(me, v, q))
            if v is not None and u.path.startswith("/xref/"):
                import xrefs as XR
                got = XR.route_get(me, v, u.path, q)
                if got is not None:
                    return self._json(got)
            if v is not None and u.path.startswith("/commentary/"):
                import commentary as CM
                got = CM.route_get(me, v, u.path, q)
                if got is not None:
                    return self._json(got)
            if v is not None and (u.path.startswith("/facing") ):
                import facing as FC
                if u.path == "/facing/block":
                    return self._json(FC.block_get(me, v, q))
                if u.path == "/facing/data":
                    return self._json(FC.data(me, v, q))
                if u.path == "/facing/sections":
                    import sections as SEC
                    return self._json(SEC.route_get(v, q))
                if u.path == "/facing/details":
                    return self._json(FC.details(me, v, q))
                if u.path == "/facing-contents":
                    return self._send(200, FC.contents_page(me, v))
                if u.path == "/facing-contents/data":
                    return self._json(FC.contents_data(me, v))
                if u.path == "/facing/changes":
                    return self._json(FC.changes(me, v, (q.get("part") or [""])[0], (q.get("since") or [""])[0]))
                m = re.match(r"^/facing-changes/([^/]+)$", u.path)
                if m:
                    code, body = FC.changes_page(me, v, m.group(1), q)
                    return self._send(code, body)
                if u.path == "/facing-layout":
                    return self._send(200, FC.layout_page(me, v))
                if u.path == "/facing-generated":
                    return self._send(200, FC.generated_page(me, v, q))
                m = re.match(r"^/facing-import/([^/]+)$", u.path)
                if m:
                    code, body = FC.import_page(me, v, m.group(1), q)
                    return self._send(code, body)
                m = re.match(r"^/facing/([^/]+)$", u.path)
                if m:
                    code, body = FC.page(me, v, m.group(1), q)
                    return self._send(code, body)
            if u.path == "/read/block":
                return self._json(RD.block_get(me, v, q))
            if u.path == "/read/cite-search":
                import richapi as RA
                import libraries as LIB
                qq = (q.get("q") or [""])[0]
                hits = RA.cite_search(root, qq)
                if len(hits) < 12 and qq.strip():                 # then the reference libraries: picking one copies it in
                    hits += LIB.search(root, qq, {e["key"] for e in RA._bib_entries(root)}, 12 - len(hits))
                return self._json({"hits": hits})
            if u.path == "/libraries":
                import libraries as LIB
                return self._json(LIB.route_list(me, v))
            if u.path == "/bib/lib-find" and v:
                import libraries as LIB
                return self._json(LIB.find_keys(Path(v["path"]), re.split(r"[\s,;]+", (q.get("keys") or [""])[0])))
            if u.path == "/new":
                import newproject as NP
                return self._send(200, NP.page(me, v))
            if u.path == "/github/status":
                import github as GH
                return self._json(GH.whoami())
            if u.path == "/setup-folder":
                import setupfolder as SF
                return self._send(200, SF.page(me, v))
            if u.path == "/overview":
                import setupfolder as SF
                if not SF.is_set_up(Path(v["path"])) and not (Path(v["path"]) / "chapters").exists():
                    return self._send(200, SF.page(me, v))            # a plain folder: set it up first
                import overview as OV
                return self._send(200, OV.page(me, v))
            if u.path == "/overview/data":
                import overview as OV
                return self._json(OV.data(me, v))
            if u.path == "/todo":
                import todo as TD
                return self._send(200, TD.page(me, v))
            if u.path == "/todo/data":
                import todo as TD
                return self._json(TD.items(me, v, (q.get("fresh") or [""])[0] == "1", everyone=True))
            if u.path == "/issues" and (q.get("kind") or [""])[0] == "todo":      # TODO marks are on the To do tab
                import todo as TD
                return self._send(200, TD.page(me, v))
            if u.path == "/issues":
                code, body = IS.page(me, v, q)
                return self._send(code, body)
            if u.path == "/spelling":
                return self._send(200, SPL.page(me, v, q))
            if u.path == "/spelling/goto":
                try:
                    ln = int((q.get("line") or ["1"])[0])
                except ValueError:
                    ln = 1
                cid = (q.get("chapter") or [""])[0]
                if not re.fullmatch(r"[\w.-]+", cid):
                    return self._send(404, page("Not found", "<h1>Not found</h1>"))
                return self._send(302, SPL.goto(me, Path(v["path"]), cid, ln, (q.get("w") or [""])[0][:80], (q.get("edit") or [""])[0] == "1",
                                                ("?v=" + quote(v["name"])) if v and not ROOT_OVERRIDE else "").encode())
            if u.path == "/spelling/status":
                return self._json(SPL.status((q.get("id") or [""])[0]))
            m = re.match(r"^/versions/([^/]+)$", u.path)
            if m:
                code, body = VS.page(me, v, m.group(1), q)
                return self._send(code, body)
            if u.path == "/relpath":                       # a chosen file or folder, written relative to the project when it is inside
                pp = Path((q.get("p") or [""])[0]).expanduser()
                try:
                    return self._json({"path": pp.resolve().relative_to(root.resolve()).as_posix(), "inside": True})
                except ValueError:
                    return self._json({"path": str(pp), "inside": False})
            if u.path == "/sync/state":
                import sync as SY
                return self._json(SY.route_state(me, v, q))
            if u.path == "/people":
                import people as PP
                return self._json(PP.route(me, v, q))
            if u.path == "/looks":
                import looks as LKS
                return self._send(200, LKS.page(me, v, q))
            if u.path == "/project-file" and v is not None:      # a picture of the project, for the text views
                import writer as WR
                got = WR.picture(v, (q.get("path") or [""])[0])
                if not got:
                    return self._send(404, b"no such picture", "text/plain")
                return self._send(200, got[0], got[1], {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", "X-Content-Type-Options": "nosniff"})
            if u.path == "/looks/img":
                import looks as LKS
                data = LKS.image(me, v, q)
                if data is None:
                    return self._send(404, b"no preview")
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/templates":
                import templates as TP
                return self._json(TP.route_state(me, v, q))
            if u.path == "/layout/state":
                import layout as LY
                return self._json(LY.state(me, v, q))
            if u.path == "/layout/page":
                import layout as LY
                return self._json(LY.page_state(me, v, q))
            if u.path == "/layout/fonts":
                import fonts as FO
                return self._json({"ok": True, **FO.families()})
            if u.path == "/layout/pages":
                import layout as LY
                return self._json(LY.pages_pdf(me, v, q))
            if u.path == "/send/data":
                import send as SD
                return self._json(SD.data(me, v, q))
            m = re.match(r"^/send/([^/]+)$", u.path)
            if m:
                import send as SD
                if not ID_RE.match(m.group(1)):
                    return self._send(404, page("Not found", "<h1>No such chapter</h1>"))
                return self._send(302, (f"/layout/{m.group(1)}?send=1" + ("&v=" + quote(v["name"]) if not ROOT_OVERRIDE else "")).encode())
            m = re.match(r"^/layout/([^/]+)$", u.path)
            if m:
                import layout as LY
                code, body = LY.page(me, v, m.group(1))
                return self._send(code, body)
            if u.path in ("/write/data", "/write/raw"):
                import writer as WR
                return self._json((WR.data if u.path == "/write/data" else WR.raw)(me, v, q))
            m = re.match(r"^/write/([^/]+)$", u.path)
            if m:
                import writer as WR
                code, body = WR.page(me, v, m.group(1))
                return self._send(code, body)
            m = re.match(r"^/read/([^/]+)$", u.path)
            if m:
                code, body = RD.read_page(me, v, m.group(1), (q.get("back") or [None])[0], (q.get("rev") or [""])[0], (q.get("force") or [""])[0] == "1")
                return self._send(code, body)
            if u.path == "/import":
                return self._send(200, IM.import_page(me, v))
            if u.path == "/import/paper":
                code, body = IM.paper_page(me, v, q)
                return self._send(code, body)
            if u.path == "/import/prepare":
                code, body = IM.prepare_page(me, v, q)
                return self._send(code, body)
            m = re.match(r"^/import/(review|changes)/([0-9a-f]+)$", u.path)
            if m:
                code, body = (IM.review_page(me, v, m.group(2), (q.get("view") or [""])[0]) if m.group(1) == "review" else IM.changes_view(me, v, m.group(2)))
                ent = IM.entry(Path(v["path"]), m.group(2)) if code == 200 and m.group(1) == "review" else None
                if ent and ent.get("state") in ("ready", "running"):
                    import changesbar as CB
                    body = CB.inject(body, CB.bar(me, v, ent["chapter"], "imp:" + m.group(2), ""))
                return self._send(code, body)
            if u.path == "/settings":
                return self._send(200, SP.settings_page(me, v))
            if u.path == "/app-settings":
                return self._send(200, SP.app_settings_page(me, v))
            if u.path == "/prefs":
                import prefs as PF
                return self._json(PF.route_get(me, v, q))
            if u.path == "/file":
                p = X.safe_build_path(root, (q.get("p") or [""])[0])
                if not p:
                    return self._send(404, page("Not found", "<h1>No such file</h1>"))
                disp = "inline" if p.suffix in (".pdf", ".html", ".md", ".tex", ".xml") else "attachment"
                return self._send(200, p.read_bytes(), MIME[p.suffix.lower()], {"Content-Disposition": f'{disp}; filename="{p.name}"'})
            if u.path == "/bib/lookup":
                return self._json(B.api_lookup(me, v, q))
            if u.path == "/bib/list":
                return self._json(B.list_json(me, v, q))
            if u.path == "/bib/typed-ref":
                return self._json(B.typed_ref_json(me, v, q))
            if u.path == "/bib/show-json":
                return self._json(B.show_json(me, v, q))
            if u.path == "/bib":
                return self._send(200, B.overview(me, v))
            if u.path in ("/bib/new", "/bib/entry"):
                code, body = B.editor(me, v, q)
                return self._send(code, body)
            if u.path == "/api/status":
                r = run_script(root, ["scripts/checks/status_report.py", "--json"])
                return self._send(200 if r.returncode == 0 else 500, (r.stdout or r.stderr).encode("utf-8"), "application/json")
            m = re.match(r"^/changes/([^/]+)$", u.path)
            if m:
                code, body = changes(v, m.group(1), (q.get("since") or ["baseline"])[0])
                return self._send(code, body)
        except subprocess.TimeoutExpired:
            return self._send(504, page("Timed out", "<h1>That took too long</h1>"))
        self._send(404, page("Not found", "<h1>Not found</h1>"))

    # --------------------------------------------------------------------------------------------- POST
    def _upload(self, u) -> None:
        """A returned .docx sent as the raw request body (the page's drop zone); the token travels in a header."""
        n = int(self.headers.get("Content-Length") or 0)
        v = pick(parse_qs(u.query))
        if self.headers.get("X-Token") != TOKEN or v is None:
            return self._json({"ok": False, "error": "refused"}, 403)
        if n <= 0 or n > 300 * 1024 * 1024:
            return self._json({"ok": False, "error": "the file is empty or larger than 300 MB"}, 413)
        root = Path(v["path"])
        paper = (parse_qs(u.query).get("kind") or [""])[0] == "paper"
        src = IM.save_upload(root, (parse_qs(u.query).get("name") or ["returned.docx"])[0], self.rfile, n)
        if not paper and src.lower().endswith(IM.OTHER):           # another format: made into a .docx first
            raw = IM.base(root) / "_inbox" / src.partition("/")[2]
            conv, how = IM.to_docx(root, raw, tool_env(root))
            if not conv:
                raw.unlink(missing_ok=True)
                return self._json({"ok": False, "error": how}, 400)
            src = "inbox/" + conv.name
        p = IM.resolve_src(root, src, (".docx", ".pdf") if paper else (".docx",))
        import zipfile
        is_pdf = bool(p) and p.suffix.lower() == ".pdf" and p.read_bytes()[:5] == b"%PDF-"
        if not p or not (zipfile.is_zipfile(p) or (paper and is_pdf)):
            if p:
                p.unlink(missing_ok=True)
            else:
                (IM.base(root) / "_inbox" / src.partition("/")[2]).unlink(missing_ok=True)
            return self._json({"ok": False, "error": "that is not a Word (.docx) or PDF file" if paper else "that is not a Word (.docx) file"}, 400)
        self._json({"ok": True, "src": src})

    @_caught
    def do_POST(self) -> None:
        if not self._ok_host():
            return self._send(403, b"forbidden")
        u = urlparse(self.path)
        if u.path == "/import/upload":
            return self._upload(u)
        if u.path == "/facing/upload":
            import facing as FC
            n = int(self.headers.get("Content-Length") or 0)
            qq = parse_qs(u.query)
            v = pick(qq)
            if self.headers.get("X-Token") != TOKEN or v is None:
                return self._json({"ok": False, "error": "refused"}, 403)
            if n <= 0 or n > 300 * 1024 * 1024:
                return self._json({"ok": False, "error": "the file is empty or larger than 300 MB"}, 413)
            return self._json(FC.upload(sys.modules[__name__], v, qq, self.rfile, n))
        if u.path == "/send/tracked":
            import send as SD
            n, qq = int(self.headers.get("Content-Length") or 0), parse_qs(u.query)
            v = pick(qq)
            if self.headers.get("X-Token") != TOKEN or v is None:
                return self._json({"ok": False, "error": "refused"}, 403)
            if n <= 0 or n > SD.MAX_TRACKED:
                return self._json({"ok": False, "error": "the compared file is empty or too large"}, 413)
            return self._json(SD.tracked_in(sys.modules[__name__], v, qq, self.rfile, n))
        if u.path == "/new/upload":
            import newproject as NP
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("X-Token") != TOKEN:
                return self._json({"ok": False, "error": "refused"}, 403)
            if n <= 0 or n > 300 * 1024 * 1024:
                return self._json({"ok": False, "error": "the file is empty or larger than 300 MB"}, 413)
            qq = parse_qs(u.query)
            try:
                name = NP.save_upload((qq.get("session") or [""])[0], (qq.get("name") or [""])[0], self.rfile, n)
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)}, 400)
            return self._json({"ok": True, "name": name})
        n = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(n).decode("utf-8")) if n else {}
        if (form.get("token") or [""])[0] != TOKEN:
            return self._send(403, page("Refused", "<h1>Refused</h1><p>Open the page again from the dashboard.</p>"))
        v = pick(parse_qs(u.query))
        me = sys.modules[__name__]
        try:
            if u.path == "/quit":
                self._send(200, page("Stopped", "<h1>The app has stopped</h1><p>You can close this tab. Open the app again whenever you need it.</p>"))
                threading.Thread(target=lambda: SRV and SRV.shutdown(), daemon=True).start()
                return
            if u.path in ("/volumes/open", "/volumes/create", "/volumes/forget", "/volumes/repair", "/volumes/freeze", "/volumes/default", "/volumes/to-volume"):
                import volumes as VOLS
                g = lambda k: (form.get(k) or [""])[0].strip()       # noqa: E731
                try:
                    if u.path == "/volumes/open":
                        nv = VOLS.adopt(g("folder"))
                        me.ROOT_OVERRIDE = None
                        return self._send(303, f"/workspace?v={quote(nv['name'])}".encode())
                    if u.path == "/volumes/create":
                        nv = VOLS.create(g("parent") or "~/Documents/Volumes", g("title"), g("kind") or "volume")
                        me.ROOT_OVERRIDE = None
                        return self._send(303, f"/workspace?v={quote(nv['name'])}".encode())
                    if u.path == "/volumes/to-volume":
                        r = VOLS.to_volume(g("folder"))
                        import shell as SH
                        SH._CACHE.clear()
                        nv = next((x for x in V.load_cfg()["volumes"] if Path(x["path"]).resolve() == Path(g("folder")).expanduser().resolve()), None)
                        return self._send(303, (f"/workspace?v={quote(nv['name'])}" if nv else "/volumes?msg=" + quote("Now a volume: " + r["chapter"])).encode())
                    if u.path == "/volumes/forget":
                        VOLS.forget(g("name"))
                        msg = "Removed from the list. Its files were not touched."
                    elif u.path == "/volumes/repair":
                        msg = "Added: " + (", ".join(VOLS.add_tools(g("folder"))) or "nothing was missing")
                    elif u.path == "/volumes/freeze":
                        msg = "Copied into the folder: " + ", ".join(VOLS.freeze(g("folder"))) + ". It now builds without the app."
                    else:
                        VOLS.set_default(g("name"))
                        msg = "Done."
                    return self._send(303, f"/volumes?msg={quote(msg)}".encode())
                except (ValueError, OSError) as ex:
                    return self._send(303, f"/volumes?err={quote(str(ex))}".encode())
            if u.path == "/setup/init":
                code, body = SP.run_init(me, form)
                return self._send(code, body)
            if u.path == "/pick-file":                     # the Mac's Open dialog for one file (a browser has no path)
                exts = [x for x in re.split(r"[,\s]+", (form.get("ext") or [""])[0]) if re.fullmatch(r"[A-Za-z0-9]{1,8}", x)]
                prompt = re.sub(r'["\\]', "", (form.get("prompt") or ["Choose a file"])[0])[:120]
                start = (form.get("start") or [""])[0]
                script = f'POSIX path of (choose file with prompt "{prompt}"'
                if exts:
                    script += " of type {" + ", ".join(f'"{x}"' for x in exts) + "}"
                if start and Path(start).is_dir():
                    script += ' default location (POSIX file "' + start.replace('"', "") + '")'
                r = subprocess.run(["osascript", "-e", script + ")"], capture_output=True, text=True, timeout=300)
                return self._json({"path": r.stdout.strip()} if r.returncode == 0 else {"path": ""})
            if u.path == "/pick-folder":
                r = subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt "Choose the folder for the volume")'],
                                   capture_output=True, text=True, timeout=300)
                return self._json({"path": r.stdout.strip().rstrip("/")} if r.returncode == 0 else {"path": ""})
            if u.path == "/setup/install":
                import toolcheck as TC
                root = Path(v["path"]) if v else None
                job = TC.install_job(me, root, (form.get("tool") or [""])[0])
                if not job:
                    return self._send(400, page("Not possible", "<h1>That cannot be installed from here</h1><p><a href='/setup'>Back to Setup</a></p>"))
                jid = X.start_job(job[0], job[1], root or Path.home(), job[2], project=root, back=("/setup" + (("?v=" + quote(v["name"])) if v else ""), "Setup"))
                return self._send(303, f"/job/{jid}{('?v=' + quote(v['name'])) if v else ''}".encode())
            if u.path == "/update/check":
                import updater as UP
                return self._json(UP.check())
            if u.path == "/update/apply":
                import updater as UP
                return self._json(UP.apply_git())
            if u.path == "/setup/token":
                return self._send(200, SP.save_token(me, v, form))
            m = re.match(r"^/job/([0-9a-f]+)/cancel$", u.path)
            if m:
                X.cancel(m.group(1), Path(v["path"]) if v and parse_qs(u.query).get("v") else None)
                return self._json({"ok": True})
            if v is None and u.path not in ANYTIME:
                return self._send(404, page("Not found", "<h1>No project yet</h1><p><a href='/volumes'>Start one, or open one you have</a></p>"))
            if u.path == "/prefs/save":
                import prefs as PF
                return self._json(PF.route_save(me, v, form))
            if u.path == "/prefs/ui":
                import prefs as PF
                return self._json(PF.route_ui(me, v, form))
            if u.path == "/setup-folder/run":
                import setupfolder as SF
                return self._json(SF.route_run(me, v, form))
            if u.path in ("/sync/in", "/sync/share"):
                import sync as SY
                return self._json((SY.route_in if u.path == "/sync/in" else SY.route_share)(me, v, form))
            if u.path == "/sync" and v["git"]:
                return self._send(200, do_sync(v, form))
            if u.path == "/import/paper-run":
                code, body = IM.paper_run(me, v, form)
                return self._send(code, body)
            if u.path == "/import/folder":
                return self._send(200, IM.set_folder(me, v, form))
            if u.path == "/import/run":
                code, body = IM.run_import(me, v, form)
                return self._send(code, body)
            if u.path == "/import/apply":
                return self._send(200, IM.apply_import(me, v, form))
            if u.path == "/import/dismiss":
                return self._json(IM.dismiss(me, v, form))
            if u.path == "/import/discard":
                return self._send(200, IM.discard_import(me, v, form))
            if u.path == "/import/undo":
                return self._send(200, IM.undo_import(me, v, form))
            if u.path == "/import/baseline":
                code, body = IM.reset_baseline(me, v, form)
                return self._send(code, body)
            if u.path == "/reveal":
                p = X.safe_build_path(Path(v["path"]), (form.get("p") or [""])[0])
                if p:
                    if (form.get("open") or [""])[0] == "1":
                        X.open_file(p)
                    else:
                        X.reveal(p)
                return self._json({"ok": bool(p)})
            if u.path == "/settings/send-name":
                return self._json(SP.save_send_name(me, v, form))
            if u.path == "/settings/csl":
                return self._send(200, SP.apply_csl(me, v, form))
            if u.path == "/settings/csl-fetch":
                return self._send(200, SP.fetch_csl(me, v, form))
            if u.path == "/app-settings/csl-fetch":
                return self._send(200, SP.fetch_shelf_csl(me, v, form))
            if u.path == "/spelling/run":
                ch = (form.get("chapter") or [""])[0]
                if ch and not re.fullmatch(r"[\w.-]+", ch):
                    return self._json({"ok": False, "error": "bad chapter"})
                return self._json({"ok": True, "id": SPL.start(me, Path(v["path"]), "check", ch, (form.get("lt") or [""])[0] == "1", (form.get("lang") or [""])[0])})
            if u.path == "/spelling/terms":
                return self._json({"ok": True, "id": SPL.start(me, Path(v["path"]), "terms")})
            if u.path == "/spelling/accept":
                return self._json(SPL.accept(me, Path(v["path"]), [w.strip() for w in (form.get("words") or [""])[0].split("\n")]))
            if u.path == "/spelling/forget":
                return self._json(SPL.forget(Path(v["path"]), [w.strip() for w in (form.get("words") or [""])[0].split("\n") if w.strip()]))
            if u.path == "/spelling/ignore" or u.path == "/spelling/unignore":
                g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
                fn = SPL.ignore if u.path.endswith("/ignore") else SPL.unignore
                return self._json(fn(Path(v["path"]), g("chapter"), g("rule"), g("match"), g("context")))
            if u.path == "/spelling/rule":
                return self._json(SPL.set_rule(Path(v["path"]), (form.get("rule") or [""])[0], (form.get("off") or [""])[0] == "1"))
            if u.path == "/spelling/seed":
                return self._json(SPL.seed(me, Path(v["path"])))
            if u.path == "/bib/save":
                return self._send(200, B.save(me, v, form))
            if u.path == "/bib/delete":
                return self._send(200, B.delete(me, v, form))
            if u.path == "/bib/relink":
                return self._send(200, B.relink(me, v, form))
            if u.path in ("/facing/save", "/facing/fill", "/facing-contents/save", "/facing-layout/save", "/facing/export", "/facing/import",
                          "/facing/align", "/facing/rename", "/facing/bring", "/facing/resection", "/facing/comment",
                          "/facing/details-save") and v is not None:
                import facing as FC
                fn = {"/facing/save": FC.save, "/facing/fill": FC.fill, "/facing-contents/save": FC.contents_save,
                      "/facing-layout/save": FC.layout_save, "/facing/export": FC.export, "/facing/import": FC.import_apply,
                      "/facing/align": FC.align_action, "/facing/rename": FC.rename_part, "/facing/bring": FC.bring,
                      "/facing/resection": FC.resection, "/facing/comment": FC.comment, "/facing/details-save": FC.details_save}[u.path]
                return self._json(fn(me, v, form))
            if u.path in ("/commentary/add", "/commentary/save", "/commentary/remove") and v is not None:
                import commentary as CM
                return self._json(CM.route_post(me, v, u.path, form))
            if u.path == "/read/comment":
                return self._json(RD.comment_action(me, v, form))
            if u.path == "/conflicts/resolve":
                return self._send(200, CF.resolve(me, v, form))
            if u.path == "/seen/mark":
                cid = (form.get("chapter") or [""])[0]
                SN.mark(Path(v["path"]), [cid] if cid and ID_RE.match(cid) else None)
                back = (form.get("back") or ["/"])[0]
                back = back if re.fullmatch(r"/(chapter/[\w.-]+)?", back) else "/"
                return self._send(302, (back + ("?v=" + v["name"] if not ROOT_OVERRIDE else "")).encode())
            if u.path == "/conflicts/abort":
                return self._send(200, CF.abort(me, v, form))
            if u.path == "/history/restore":
                import history as HI
                return self._json(HI.restore(me, v, form))
            if u.path == "/undo/do":
                return self._send(200, EX.undo_do(me, v, form))
            if u.path == "/undo/act":
                return self._json(EX.undo_act(me, v, form))
            if u.path == "/new/create":
                import newproject as NP
                code, body = NP.start(me, form)
                return self._send(code, body)
            if u.path in ("/github/start", "/github/poll", "/github/signout"):
                import github as GH
                if u.path == "/github/start":
                    return self._json(GH.device_start())
                if u.path == "/github/poll":
                    return self._json(GH.device_poll((form.get("flow") or [""])[0]))
                GH.sign_out()
                return self._json({"ok": True})
            if u.path == "/todo/act":
                import todo as TD
                return self._json(TD.act(me, v, form))
            if u.path == "/issues/act":
                return self._json(IS.act(me, v, form))
            if u.path == "/read/comment-new":
                return self._json(RD.comment_new(me, v, form))
            if u.path == "/read/highlight":
                return self._json(RD.highlight_save(me, v, form))
            if u.path == "/versions/restore":
                return self._send(200, VS.restore(me, v, form))
            if u.path == "/versions/save":
                return self._json(VS.save(me, v, form))
            if u.path == "/versions/export":
                return self._json(VS.export(me, v, form))
            if u.path == "/read/block-save":
                return self._json(RD.block_save(me, v, form))
            if u.path in ("/people/invite", "/people/save", "/people/remove"):
                import people as PP
                return self._json({"invite": PP.invite, "save": PP.save, "remove": PP.remove}[u.path.rsplit("/", 1)[1]](me, v, form))
            if u.path in ("/libraries/add", "/libraries/remove", "/bib/adopt", "/bib/adopt-many"):
                import libraries as LIB
                return self._json(LIB.route(me, v, u.path, form))
            if u.path == "/history/turn-on":
                import remotes as RM
                return self._json(RM.turn_on_history(Path(v["path"])))
            if u.path in ("/remote/connect", "/remote/forget"):
                import remotes as RM
                return self._json(RM.route_connect(me, v, form) if u.path == "/remote/connect" else RM.forget(Path(v["path"])))
            if u.path in ("/looks/preview", "/looks/use"):
                import looks as LKS
                return self._json((LKS.route_preview if u.path == "/looks/preview" else LKS.route_use)(me, v, form))
            if u.path == "/templates/set":
                import templates as TP
                return self._json(TP.route_set(me, v, form))
            if u.path in ("/send/build", "/send/draft", "/send/reveal", "/send/done", "/send/name", "/send/pair", "/send/changes"):
                import send as SD
                return self._json({"/send/build": SD.build, "/send/draft": SD.draft, "/send/reveal": SD.reveal, "/send/done": SD.done, "/send/name": SD.name, "/send/pair": SD.pair, "/send/changes": SD.changes}[u.path](me, v, form))
            if u.path == "/layout/page-save":
                import layout as LY
                return self._json(LY.page_save(me, v, form))
            if u.path in ("/layout/run", "/layout/open"):
                import layout as LY
                return self._json((LY.run if u.path == "/layout/run" else LY.open_file)(me, v, form))
            if u.path in ("/write/split", "/write/delete", "/write/all", "/write/comment", "/write/doc", "/write/suggestion", "/write/tidy-notes", "/write/render"):
                import writer as WR
                return self._json({"/write/split": WR.split, "/write/delete": WR.delete, "/write/all": WR.save_all, "/write/comment": WR.add_comment, "/write/doc": WR.save_doc, "/write/suggestion": WR.decide_suggestion, "/write/tidy-notes": WR.tidy_notes, "/write/render": WR.render_blocks}[u.path](me, v, form))
            if u.path == "/read/block-preview":
                return self._json(RD.block_preview(me, v, form))
            if u.path == "/bib/save-json":
                return self._json(B.save_json(me, v, form))
            if u.path == "/chapter/nocite-save":
                import nocite as NC
                cid = (form.get("chapter") or [""])[0]
                def _l(k):
                    try:
                        return [str(x) for x in json.loads((form.get(k) or ["[]"])[0])]
                    except ValueError:
                        return []
                return self._json(NC.change(Path(v["path"]), cid, _l("add"), _l("remove"), (form.get("sig") or [""])[0]) if ID_RE.match(cid) else {"ok": False, "error": "no such chapter"})
            if u.path == "/chapter/details-save":
                import volmeta as VM
                cid = (form.get("chapter") or [""])[0]
                try:
                    data = json.loads((form.get("data") or ["{}"])[0])
                except ValueError:
                    data = {}
                return self._json(VM.save_chapter(Path(v["path"]), cid, data) if ID_RE.match(cid) else {"ok": False, "error": "no such chapter"})
            if u.path == "/changes/restore":
                cid = (form.get("chapter") or [""])[0]
                since = (form.get("since") or [""])[0]
                try:
                    ids = json.loads((form.get("ids") or ["[]"])[0])
                except ValueError:
                    ids = []
                if not ID_RE.match(cid) or not (since in ("baseline", "sent", "seen") or re.fullmatch(r"git:[0-9a-f]{4,40}", since)):
                    return self._json({"ok": False, "error": "no such chapter"})
                return self._json(RD.restore_changes(Path(v["path"]), cid, since, [str(i) for i in ids if isinstance(i, str)], (form.get("sig") or [""])[0]))
            if u.path == "/toc/save":
                import toced as TC
                try:
                    data = json.loads((form.get("data") or ["{}"])[0])
                except ValueError:
                    data = {}
                return self._json(TC.save(Path(v["path"]), data if isinstance(data, dict) else {}))
            if u.path == "/stages-save":
                import overview as OV
                try:
                    data, moves = json.loads((form.get("data") or ["[]"])[0]), json.loads((form.get("moves") or ["{}"])[0])
                except ValueError:
                    data, moves = [], {}
                return self._json(OV.save_stages(Path(v["path"]), data if isinstance(data, list) else [], moves if isinstance(moves, dict) else {}))
            if u.path == "/volume/meta-save":
                import volmeta as VM
                try:
                    data = json.loads((form.get("data") or ["{}"])[0])
                except ValueError:
                    data = {}
                return self._json(VM.save_volume(Path(v["path"]), data))
            if u.path == "/bib/check-one":
                return self._json(B.api_check_one(me, v, form))
            if u.path in ("/bib/draft", "/bib/preview"):
                out = (B.api_draft if u.path.endswith("draft") else B.api_preview)(me, v, form)
                return self._json(out)
        except subprocess.TimeoutExpired:
            return self._send(504, page("Timed out", "<h1>That took too long</h1>"))
        self._send(404, page("Not found", "<h1>Not found</h1>"))


def _is_ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return json.loads(r.read()).get("app") in ("suntagma", "volume-editor")      # the second: an app from before the change of name
    except Exception:  # noqa: BLE001
        return False


def serve(port: int = 8765, root: str | None = None, open_browser: bool = True, window: bool = False) -> None:
    global ROOT_OVERRIDE, PORT, SRV
    AF.move()
    ROOT_OVERRIDE = Path(root).expanduser().resolve() if root else None
    try:
        import updater as _UP
        _UP.kick()
    except Exception:  # noqa: BLE001
        pass
    srv = None
    for p in range(port, port + 10):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            PORT = p
            break
        except OSError:
            if _is_ours(p):                                   # already running: just show it
                print(f"The app is already running on http://127.0.0.1:{p}/")
                if open_browser:
                    webbrowser.open(f"http://127.0.0.1:{p}/workspace")
                return
    if srv is None:
        print(f"no free port between {port} and {port + 9}", file=sys.stderr)
        sys.exit(1)
    SRV = srv
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    url = f"http://127.0.0.1:{PORT}/"
    print(f"{WD.APP} on {url}   (Ctrl-C or the Quit button stops it)", flush=True)
    if window:
        import window as WIN
        if WIN.available():
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                WIN.run(url + "workspace", srv)
            finally:
                srv.shutdown()
                srv.server_close()
            return
        print("pywebview is not installed (pip3 install pywebview); opening the browser instead", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url + "workspace")).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        finish_writing()
        srv.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--root", help="a volume folder (default: the volumes set up with `volume init`)")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    serve(a.port, a.root, not a.no_browser)
