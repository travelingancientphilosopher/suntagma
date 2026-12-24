"""versions.py --- compare any two versions of a chapter: the baseline, what was sent out, Git commits, and now.

The timeline is read from the volume itself: chapters/.baselines/<id>.md, sent/<id>/*.md (the snapshots taken when a
file went out) and `git log` of the chapter file. Two chosen points are shown with the Changes layout of reader.py.
A version can be read as it was (read-only) or restored (the current text is kept in build/restore-backups/ first).
"""
from __future__ import annotations

import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

import paths as P

import friendly as FR
import reader as RD
import undo as UN


def _git(root: Path, args: list[str]):
    import volume as V
    return V.git(args, root)


def timeline(root: Path, cid: str, all_commits: bool = False) -> list[dict]:
    root = Path(root)
    rel = P.chapter_rel(root, cid)
    out = []
    f = root / rel
    if f.exists():
        out.append({"id": "now", "kind": "now", "when": f.stat().st_mtime, "title": "Now (the file as it is on your computer)", "who": "", "label": "now"})
    b = P.baselines_dir(root) / f"{cid}.md"
    if b.exists():
        d = datetime.fromtimestamp(b.stat().st_mtime).strftime("%Y-%m-%d")
        out.append({"id": "baseline", "kind": "baseline", "when": b.stat().st_mtime, "title": "Last recorded version", "who": "", "label": f"recorded version of {d}"})
    sd = root / "sent" / cid
    for sf in sorted(sd.glob("*.md")) if sd.exists() else []:
        p = sf.stem.split("-")
        try:
            ts = time.mktime(time.strptime(p[0] + "-" + p[1][:4], "%Y%m%d-%H%M")) if len(p) >= 2 and p[0].isdigit() else sf.stat().st_mtime
        except ValueError:
            ts = sf.stat().st_mtime
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
        out.append({"id": "sent:" + sf.name, "kind": "sent", "when": ts, "title": "Sent out", "who": "", "label": f"version sent {when}"})
    if (root / ".git").exists():
        r = _git(root, ["log", "--format=%H%x1f%an%x1f%at%x1f%s", "-n", "400" if all_commits else "60", "--", rel])
        for ln in (r.stdout or "").splitlines():
            parts = ln.split("\x1f")
            if len(parts) < 4:
                continue
            sha, who, at, subj = parts[:4]
            d = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(at)))
            out.append({"id": "git:" + sha, "kind": "git", "when": int(at), "title": subj, "who": who, "label": f"commit {sha[:7]} ({d}, {who})"})
    out.sort(key=lambda x: -x["when"])
    return out


def load(root: Path, cid: str, vid: str) -> tuple[str, str]:
    root = Path(root)
    rel = P.chapter_rel(root, cid)
    if vid == "now":
        return (root / rel).read_bytes().decode("utf-8"), "now"
    if vid == "baseline":
        f = P.baselines_dir(root) / f"{cid}.md"
        if f.exists():
            return f.read_bytes().decode("utf-8"), "the last recorded version of " + datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
    if vid.startswith("sent:"):
        name = vid[5:]
        f = root / "sent" / cid / name
        if "/" not in name and f.exists():
            return f.read_bytes().decode("utf-8"), "the version sent " + re.sub(r"^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d).*", r"\1-\2-\3 \4:\5", name.split(".")[0])
    if vid.startswith("git:") and re.fullmatch(r"[0-9a-f]{7,40}", vid[4:]):
        r = _git(root, ["show", f"{vid[4:]}:{rel}"])
        if r.returncode == 0:
            return r.stdout, f"commit {vid[4:11]}"
    if vid.startswith("edit:"):                             # edit:<id>:before | after, a change in the journal (undo.py)
        uid, _, side = vid[5:].rpartition(":")
        ent = next((x for x in UN.recent(root, UN.KEEP) if x["id"] == uid and x["file"] == rel), None)
        b = None if not ent else UN.text_before(root, ent) if side == "before" else UN.text_after(root, ent)[0]
        if b is not None:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(ent["ts"]))
            return b.decode("utf-8"), f"the text just {'before' if side == 'before' else 'after'} the change of {when}"
    raise LookupError("that version is not available")


def _opts(tl: list[dict], sel: str, e) -> str:
    return "".join(f"<option value='{e(t['id'])}'{' selected' if t['id'] == sel else ''}>{e(_label(t))}</option>" for t in tl)


def _label(t: dict) -> str:
    when = time.strftime("%d %b %Y %H:%M", time.localtime(t["when"]))
    if t["kind"] == "now":
        return "Now"
    if t["kind"] == "git":
        s = t["title"] if len(t["title"]) <= 50 else t["title"][:49] + "…"
        return f"{when} · {t['who']} · {s}"
    return f"{when} · {t['title']}"


def page(S, v: dict, cid: str, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    e = S.e
    qs = "?v=" + e(v["name"])
    if not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return 404, S.page("Not found", "<h1>No such chapter</h1>")
    g = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    tl = timeline(root, cid, g("all") == "1")
    frm, to = g("from"), g("to")
    if frm and to:
        try:
            b_txt, b_lab = load(root, cid, frm)
            a_txt, a_lab = load(root, cid, to)
            h = RD.render_changes(root, cid, b_txt, a_txt, label=f"Changes from {b_lab} to {a_lab}", env=S.tool_env(root),
                                  back=(f"/versions/{cid}{qs}", "Versions"), cfg={"token": S.TOKEN, "v": v["name"]})
            return 200, h.encode("utf-8")
        except LookupError as ex:
            return 200, S.page("Versions", f"<p><a href='/versions/{e(cid)}{qs}'>&larr; Versions</a></p><h1>Cannot compare</h1><p class=err>{e(str(ex))}</p>")
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as ex:
            return 500, S.page("Versions", f"<p><a href='/versions/{e(cid)}{qs}'>&larr; Versions</a></p><h1>Could not draw the changes</h1>{FR.explain(str(ex))}")
    ids = [t["id"] for t in tl]
    default_from = next((t["id"] for t in tl if t["kind"] == "sent"), next((t["id"] for t in tl if t["kind"] == "baseline"), ids[1] if len(ids) > 1 else "now"))
    rows, forms = [], []
    for k, t in enumerate(tl):
        older = tl[k + 1]["id"] if k + 1 < len(tl) else ""
        links = [f"<a href='/read/{e(cid)}{qs}&rev={e(t['id'])}' target=_blank>read</a>"]
        if older:
            links.append(f"<a href='/versions/{e(cid)}{qs}&from={e(older)}&to={e(t['id'])}'>changes from the one before</a>")
        if t["kind"] != "now":
            # the table sits in the Compare form, and a form inside a form is dropped by the browser: each of these stands
            # after the table, and its button points at it
            links.append(f"<button class=alt form=rs{k} style='font-size:12px;padding:1px 8px'>restore…</button>")
            forms.append(f"<form id=rs{k} method=post action='/versions/restore{qs}' onsubmit=\"return ask2(this,'Replace the chapter text with this version? The text as it is now is saved first.')\">"
                         f"<input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=chapter value='{e(cid)}'><input type=hidden name=vid value='{e(t['id'])}'></form>")
        kind = {"now": "now", "baseline": "recorded", "sent": "sent out", "git": "saved"}[t["kind"]]
        rows.append(f"<tr><td><input type=radio name=from value='{e(t['id'])}'{' checked' if t['id'] == default_from else ''}></td>"
                    f"<td><input type=radio name=to value='{e(t['id'])}'{' checked' if t['id'] == 'now' else ''}></td>"
                    f"<td class=by style='white-space:nowrap'>{time.strftime('%d %b %Y %H:%M', time.localtime(t['when']))}</td>"
                    f"<td><span class=b>{kind}</span> {e(t['title'] if t['kind'] != 'now' else 'Now')}"
                    f"{'<div class=by>' + e(t['who']) + '</div>' if t['who'] else ''}</td><td class=by>{' · '.join(links)}</td></tr>")
    name = re.sub(r"\s*//\s*|[*_]", " ", RD._title_authors(P.chapter_file(root, cid).read_text(encoding="utf-8", errors="replace"))[0]) or cid
    body = (S.nav(v, "chapters") + f"<h1>Compare two versions</h1><p class=by>{e(name)}</p>"
            "<p class=sub>Choose two points and compare them; “From” is the older one. “Recorded” is the chapter as it stood when its last Word file was taken in; “sent out” versions are what went to the authors; “saved” entries are earlier saves in Git.</p>"
            f"<form method=get action='/versions/{e(cid)}'><input type=hidden name=v value='{e(v['name'])}'>"
            "<div class=row style='margin:8px 0'><button>Compare the chosen two</button>"
            + (f"<a href='/versions/{e(cid)}{qs}&all=1' onclick=\"this.textContent='Loading older saves…';this.style.pointerEvents='none';try{{parent.postMessage({{busy:'nav'}},location.origin)}}catch(x){{}}\">show older saves</a>"
               if g("all") != "1" and sum(t["kind"] == "git" for t in tl) >= 60 else "")
            + f"<a href='/{qs}'>← {'Overview' if P.is_paper(root) else 'Chapters'}</a></div>"
            "<table><thead><tr><th>From</th><th>To</th><th>When</th><th>Version</th><th></th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></form>" + "".join(forms) +
            "<p class=by style='margin-top:14px'>Commits show only the saved states; changes not yet committed appear under “Now”.</p>")
    return 200, S.page("Versions", body)


def export(S, v: dict, form: dict) -> dict:
    """Write one saved version to build/versions/ as .md, or build it as .docx / .pdf with the volume's own pandoc
    settings (the chapter file, its baseline and sent copies are not touched). .md is written at once; the others start
    a job and return its id."""
    import exports as X
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid, vid, fmt = g("chapter"), g("vid"), g("fmt")
    if not S.ID_RE.match(cid) or fmt not in ("md", "docx", "pdf"):
        return {"ok": False, "error": "bad request"}
    try:
        txt, label = load(root, cid, vid)
    except LookupError as ex:
        return {"ok": False, "error": str(ex)}
    tag = vid.replace("git:", "")[:7] if vid.startswith("git:") else re.sub(r"[^0-9A-Za-z_-]+", "-", re.sub(r"\.md$", "", vid.replace("sent:", "sent-")))
    d = root / "build" / "versions"
    d.mkdir(parents=True, exist_ok=True)
    md = d / f"{cid}@{tag}.md"
    md.write_text(txt, encoding="utf-8")
    rel = md.relative_to(root).as_posix()
    if fmt == "md":
        return {"ok": True, "path": rel}
    out = md.with_suffix("." + fmt).relative_to(root).as_posix()
    import templates as TP
    defaults = TP.with_page(root, "style/defaults") + "/" + ("docx.yaml" if fmt == "docx" else "pdf.yaml")
    cmd = ["pandoc", rel, "--defaults", defaults] + (["-M", "commentmode=internal"] if fmt == "docx" else []) + ["-o", out]
    jid = X.start_job(f"{cid} ({label}) as {'Word' if fmt == 'docx' else 'PDF'}", cmd, root, S.tool_env(root), output=out)
    return {"ok": True, "job": jid, "path": out}


def save(S, v: dict, form: dict) -> dict:
    """Save a version: commit the volume's own content (chapters, .bib, TODO.md, project files; not build output or
    stray files) under a name the user gives, without syncing. It then shows in every chapter's Saved versions."""
    import volume as V
    root = Path(v["path"])
    if not (root / ".git").exists():
        return {"ok": False, "error": "This project has no version history yet. Turn it on in Setup first."}
    label = re.sub(r"\s+", " ", (form.get("label") or [""])[0]).strip()[:200] or "Saved version"
    extra = [P.chapter_rel(root, P.PAPER_ID), P.bib_rel(root), ".baselines", "media"] if P.is_paper(root) else []
    for rel in dict.fromkeys(V.CONTENT + extra):          # one at a time: a path the volume ignores is skipped, not fatal
        if (root / rel).exists():
            _git(root, ["add", "-A", "--", rel])
    staged = _git(root, ["diff", "--cached", "--name-only"]).stdout.split()
    if not staged:
        return {"ok": True, "nothing": True}
    r = _git(root, ["commit", "-q", "-m", label])
    if r.returncode:
        return {"ok": False, "error": (r.stderr or r.stdout).strip()[-300:]}
    return {"ok": True, "files": len(staged), "label": label}


def restore(S, v: dict, form: dict) -> bytes:
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid, vid = g("chapter"), g("vid")
    e = S.e
    qs = "?v=" + e(v["name"])
    try:
        if not S.ID_RE.match(cid):
            raise LookupError("no such chapter")
        text, label = load(root, cid, vid)
    except LookupError as ex:
        return S.page("Versions", f"<h1>Not restored</h1><p class=err>{e(str(ex))}</p>")
    cur = P.chapter_file(root, cid)
    uid = UN.write(root, cur, text.encode("utf-8"), f"restored {cid} to {label}", cid)
    RD._CACHE.clear()
    undo = (f"<form method=post action='/undo/do{qs}'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=id value='{e(uid)}'>"
            "<button class=alt>Undo this restore</button></form>") if uid else ""
    return S.page("Versions", f"<p><a href='/versions/{e(cid)}{qs}'>← Versions</a></p><h1>Restored</h1>"
                  f"<p class=ok>{e(cid)} is now {e(label)}. The text as it was is kept, and “Undo this restore” brings it back.</p>"
                  f"<p><a href='/read/{e(cid)}{qs}'>Read it</a> · <a href='/versions/{e(cid)}{qs}&from={e(vid)}&to=now'>changes</a>. Nothing is saved to Git yet; Sync does that.</p>{undo}")
