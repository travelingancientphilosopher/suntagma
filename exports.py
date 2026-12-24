"""exports.py --- the builds: run one in the background, watch its log, open the result; and the finished files Layout lists.

Builds are the volume's own `make` targets (chapter-pdf, chapter-docx-author, volume-pdf, ...), so the app and the
command line always produce the same files. Layout (layout.py) starts them.
The same small job runner serves the first-run setup page (cloning a volume can take a while).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import paths as P
import who as WHO

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()

# the whole volume: kind -> (label, make target, scope, output path)
KINDS = {
    "v-pdf":     ("Whole volume, PDF", "volume-pdf", "volume", "build/pdf/volume.pdf"),
    "v-author":  ("Whole volume, Word (author)", "volume-docx-author", "volume", "build/docx/volume-author.docx"),
    "v-internal": ("Whole volume, Word (internal)", "volume-docx-internal", "volume", "build/docx/volume-internal.docx"),
}


def to_exports(root: Path, rel: str, name: str = "", sub: str = "") -> str:
    """A finished file is also put in the project's exports/ folder, where it is easy to find (build/ is the app's
    working folder). Returns its path there, or "" when it could not be copied. exports/ is not synced.
    `name`: another name than the file's own; `sub`: a folder in exports/, where a file is never replaced."""
    import shutil
    try:
        src = (Path(root) / rel).resolve()
        if not src.is_file() or src.suffix.lower() not in (".pdf", ".docx", ".odt", ".epub", ".html", ".tex", ".xml", ".md"):
            return ""
        d = Path(root) / "exports" / sub
        d.mkdir(parents=True, exist_ok=True)
        to, n = d / (name or src.name), 2
        while sub and to.exists():
            to, n = to.with_name(f"{Path(name or src.name).stem} ({n}){src.suffix}"), n + 1
        shutil.copy2(src, to)
        gi = Path(root) / ".gitignore"
        if gi.exists() and "exports/" not in gi.read_text(encoding="utf-8").split():
            with gi.open("a", encoding="utf-8") as f:
                f.write("\nexports/\n")
        return to.relative_to(Path(root)).as_posix()
    except OSError:
        return ""


def start_job(title: str, cmd: list[str], cwd: Path, env: dict, output: str | None = None, stdin: str | None = None,
              back: tuple[str, str] | None = None, project: Path | str | None = "", keep: bool = True) -> str:
    """`project`: whose job it is, so where its status is shown (not said: the folder it runs in; None: no project's).
    `keep`: a finished file, put in exports/ (a preview is not one, and must not replace the file that was saved)."""
    import engine as E
    try:
        P.sync_csl(cwd)                                       # the style project.yaml names is the one the build uses
    except Exception:
        pass
    cmd = E.fix_cmd(cwd, cmd)
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "title": title, "cmd": " ".join(cmd), "lines": [], "status": "running", "rc": None, "output": output,
           "started": time.time(), "ended": None, "proc": None, "back": back,
           "user": WHO.user(), "root": None if project is None else str(Path(project or cwd).resolve())}
    with LOCK:
        JOBS[jid] = job

    def work():
        try:
            p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            job["proc"] = p
            if stdin:
                p.stdin.write(stdin); p.stdin.close()
            for ln in p.stdout:
                job["lines"].append(ln.rstrip("\n"))
                if len(job["lines"]) > 6000:
                    del job["lines"][:1000]
            job["rc"] = p.wait()
            job["status"] = "done" if job["rc"] == 0 else ("stopped" if job["rc"] < 0 else "failed")
            if job["status"] == "done" and output and keep:
                job["exported"] = to_exports(cwd, output)
        except Exception as e:  # noqa: BLE001
            job["lines"].append(f"could not start: {e}")
            job["status"], job["rc"] = "failed", -1
        job["ended"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return jid


def jobs_of(root: Path) -> list[dict]:
    """One project's jobs, the newest first. The app serves every open window: another project's are never shown there."""
    r = str(Path(root).resolve())
    return sorted((j for j in list(JOBS.values()) if j["root"] == r), key=lambda j: -j["started"])


def _when(t: float) -> str:
    return time.strftime("%-d %b, %H:%M", time.localtime(t))


def recent(root: Path, n: int = 12) -> list[dict]:
    """The files in exports/ (each once: saving again replaces it) and the builds that failed since the app was opened,
    unless the same one was made again after. The newest first."""
    import looks as LK
    out, seen = [], set()
    try:
        for p in (Path(root) / "exports").iterdir():
            if p.is_file() and safe_build_path(Path(root), f"exports/{p.name}") and p.stem not in LK.BY_ID and not p.name.startswith((".", "~$")):   # BY_ID: previews of looks, copied here until Dec 24
                m = p.stat().st_mtime
                out.append({"t": m, "name": p.name, "path": f"exports/{p.name}", "when": _when(m)})
    except OSError:
        pass
    for j in jobs_of(root):
        if j["title"] in seen:
            continue
        seen.add(j["title"])
        if j["status"] == "failed" and (j["output"] or (j.get("back") or ("", ""))[1] in ("Layout", "Changes")):
            out.append({"t": j["started"], "name": j["title"], "job": j["id"], "when": _when(j["started"])})
    return sorted(out, key=lambda x: -x["t"])[:n]


def find(jid: str, root: Path | None = None) -> dict | None:
    """The job, unless it is another project's than `root` (None: not said)."""
    j = JOBS.get(jid)
    if j and j.get("user", "") != WHO.user():                 # the web version: another person's
        return None
    return None if j and root and j["root"] and j["root"] != str(Path(root).resolve()) else j


def job_json(jid: str, since: int = 0, root: Path | None = None) -> dict | None:
    j = find(jid, root)
    if not j:
        return None
    out_ok = bool(j["output"]) and j["status"] == "done"
    return {"status": j["status"], "rc": j["rc"], "lines": j["lines"][since:], "next": len(j["lines"]),
            "output": (j.get("exported") or j["output"]) if out_ok else None, "secs": round((j["ended"] or time.time()) - j["started"])}


def cancel(jid: str, root: Path | None = None) -> None:
    j = find(jid, root)
    if j and j["status"] == "running" and j.get("proc"):
        j["proc"].terminate()


# ------------------------------------------------------------------------------------------------ pages ---

CSS = """
.opt{display:grid;grid-template-columns:minmax(220px,300px) 1fr;gap:10px 18px;align-items:center;max-width:760px}
select{font:inherit;padding:6px 9px;border:1px solid #CFC8B8;border-radius:7px;background:#fff;max-width:100%}
details.adv{margin:16px 0;padding:10px 14px;background:#fff;border:1px solid #E4DFD5;border-radius:10px;max-width:760px}
details.adv summary{cursor:pointer;font-weight:600}
pre#log{max-height:62vh}
"""


def page(S, v, title, body, here="layout"):
    return S.page(title, f"<style>{CSS}</style>" + S.nav(v, here) + body)


def _styles(S, root: Path) -> dict:
    r = S.run_script(root, ["scripts/common/csl.py", "list"])
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"current": "style/harvard-cite-them-right.csl", "styles": []}


def job_page(S, v, jid: str, root: Path | None = None) -> bytes | None:
    j = find(jid, root)
    if not j:
        return None
    q = ("?v=" + S.e(v["name"])) if v else ""
    vn = v["name"] if v else ""
    bk = j.get("back") or (f"/layout{q}", "Layout")
    body = (f"<h1>{S.e(j['title'])}</h1><p class=sub id=state>running…</p>"
            "<div class=row><button class=alt id=stop type=button>Stop</button>"
            f"<span id=result></span></div><pre class=log id=log></pre>"
            + (f"<p><a target=_top href='/new/open?job={S.e(jid)}' id=openit>{S.e(bk[1])} →</a></p>" if bk[0] == "/new/open" else
               f"<p><a href='{S.e(bk[0])}'>← {S.e(bk[1])}</a></p>")
            +
            f"<script>const T={json.dumps(S.TOKEN)},J={json.dumps(jid)},V={json.dumps(vn)};let n=0,done=false;"
            "const $=i=>document.getElementById(i);"
            "async function tick(){const r=await fetch('/api/job/'+J+'?since='+n+'&v='+encodeURIComponent(V));const j=await r.json();"
            "const L=$('log');if(j.lines.length){const stick=L.scrollTop+L.clientHeight>=L.scrollHeight-30;L.textContent+=j.lines.join('\\n')+'\\n';if(stick)L.scrollTop=L.scrollHeight}n=j.next;"
            "$('state').textContent=j.status==='running'?'running… '+j.secs+' s':(j.status==='done'?'finished in '+j.secs+' s':(j.status==='stopped'?'stopped':'failed (exit '+j.rc+')'));"
            "if(j.status!=='running'){done=true;$('stop').style.display='none';if(j.status==='done'&&$('openit'))top.location.href=$('openit').href;"
            "if(j.output){const u='/file?p='+encodeURIComponent(j.output)+'&v='+encodeURIComponent(V);$('result').innerHTML=`<a href='${u}' target=_blank><b>Open ${j.output.split('/').pop()}</b></a> &nbsp; <button class=alt type=button id=rv>Show in Finder</button>`;"
            "$('rv').onclick=()=>fetch('/reveal?v='+encodeURIComponent(V),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({token:T,p:j.output})})}}}"
            "$('stop').onclick=()=>fetch('/job/'+J+'/cancel?v='+encodeURIComponent(V),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({token:T})});"
            "(async function loop(){while(!done){try{await tick()}catch(e){}await new Promise(r=>setTimeout(r,1000))}})();</script>")
    return page(S, v, j["title"], body)


def safe_build_path(root: Path, rel: str) -> Path | None:
    """A file under build/ that an export may have produced (pdf/docx/odt/epub/html/tex/xml/md), else None."""
    p = (root / rel).resolve()
    b = (root / "build").resolve()
    if (root / "exports").resolve() in p.parents:            # the copy in exports/, or the one kept when it was sent
        b = (root / "exports").resolve()
    if b not in p.parents or p.suffix.lower() not in (".pdf", ".docx", ".html", ".md", ".odt", ".epub", ".tex", ".xml") or not p.is_file():
        return None
    return p


def open_file(path: Path) -> bool:
    """Open a built file in its own app (Word, Preview, a text editor). False where the system has no way to."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path)])
    else:
        return False
    return True


def reveal(path: Path) -> None:
    """Show the file in Finder (Explorer on Windows; on Linux, its folder in the file manager)."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path.parent)])
