"""history.py --- Saved versions: one timeline of the project's texts, for papers, volumes and translations alike.

The versions someone saved (Git commits, and copies sent out) are the bold rows; the single edits the app recorded
(undo.py) stand under the version they went into, and those since the last version at the top. A row opens to the text
at that point (/history/entry): what changed, before, after, and Restore. Chapters are drawn by reader.py and parts of a
translation by facing.py, as in Changes; settings, the contents and the bibliography as lists of old and new values.

Restoring writes through undo.py, so the text as it was is always the row on top, with Undo.
"""
from __future__ import annotations

import difflib
import json
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

import critic
import paths as P
import reader as RD
import safesave as SV
import undo as UN
from texchars import dashes

SETTINGS = {"project.yaml": "Project settings", "contents.yaml": "Contents", "_toc.yaml": "Contents", "stages.yaml": "Stages"}


# ------------------------------------------------------------------ which text a file is
class Names:
    """What the project's files are called on the page. key(rel): c:<chapter> | f:<part> (both sides) | r:<file>."""

    def __init__(self, root: Path):
        self.root, self.sides, self.parts, self.paper = root, {}, {}, P.is_paper(root)
        self._titles: dict[str, str] = {}
        import shell as SH                                  # the sidebar's titles, when it has been drawn
        for k, (_, base) in list(SH._CACHE.items()):
            if k.split("\n")[0] == str(root):
                self._titles = {c["id"]: c["title"] for c in base.get("chapters", [])}
        if P.is_facing(root):
            import facing as FC
            st = FC.FM.settings(root)
            for e in FC.FM.read_contents(root):
                if e.kind == "facing":
                    lf, rf = FC.FM.part_files(root, e.target, st)
                    self.parts[e.stem] = (dashes(FC.FM.part_title(root, e)), lf, rf, e)
                    for f, k in ((lf, "left"), (rf, "right")):
                        self.sides[f.relative_to(root).as_posix()] = (e.stem, k, st[k + "-name"])

    def key(self, rel: str) -> str:
        """'' for a file that is not one of the project's texts, settings or lists."""
        if rel in self.sides:
            return "f:" + self.sides[rel][0]
        cid = P.cid_of(self.root, rel)
        if cid and not cid.endswith("_reviewed") and not cid.startswith("_"):
            return "c:" + cid
        return "r:" + rel if rel == P.bib_rel(self.root) or Path(rel).name in SETTINGS and rel.count("/") <= 1 else ""

    def title(self, key: str) -> str:
        kind, _, x = key.partition(":")
        if kind == "f":
            return self.parts[x][0] if x in self.parts else x
        if kind == "r":
            return "References" if x == P.bib_rel(self.root) else SETTINGS.get(Path(x).name, x)
        if self.paper:
            return "Text"
        if x not in self._titles:
            try:
                f = P.chapter_file(self.root, x)
                head = f.read_text(encoding="utf-8", errors="replace")
                short = re.search(r"(?m)^short-title:\s*(.+)$", head[:4000])
                t = short.group(1).strip().strip("\"'") if short else RD._title_authors(head)[0]
            except OSError:
                t = ""
            self._titles[x] = dashes(re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", t))).strip() or x
        return self._titles[x]

    def file(self, rel: str) -> str:
        t = self.title(self.key(rel))
        return f"{t}, {self.sides[rel][2]}" if rel in self.sides else t

    def group(self, rels: list[str]) -> str:
        """The texts of a version in words: 'Book One (Greek and English), Commentary'."""
        by: dict[str, list[str]] = {}
        for r in rels:
            by.setdefault(self.key(r), []).append(r)
        out = []
        for k in sorted(by, key=order):
            sides = [s[2] for s in sorted((self.sides[r] for r in by[k] if r in self.sides), key=lambda s: s[1])]
            out.append(self.title(k) + (f" ({' and '.join(sides)})" if sides else ""))
        return ", ".join(out[:3]) + (f" and {len(out) - 3} more" if len(out) > 3 else "")


def order(key: str):
    return {"f": 0, "c": 0, "r": 1}.get(key[:1], 2), key[2:]


_SECS: dict[tuple, str] = {}


def sections(root: Path, rel: str, before: bytes | None, after: bytes | None, key: tuple) -> str:
    """'§ 4, 12' for a side of a translation: the sections whose words differ."""
    if key in _SECS:
        return _SECS[key]
    import facing as FC
    try:
        a, b = ({x.id: (x.text, x.classes) for x in FC.FM.parse_text((t or b"").decode("utf-8")).blocks} for t in (before, after))
    except (UnicodeDecodeError, ValueError):
        return ""
    ids = [i for i in b if a.get(i) != b[i]] + [i for i in a if i not in b]
    out = "" if not ids else f"§ {', '.join(ids)}" if len(ids) <= 4 else f"{len(ids)} sections"
    if len(_SECS) > 600:
        _SECS.clear()
    _SECS[key] = out
    return out


# ------------------------------------------------------------------ the words of a row
_WORDS = [(r"^edited (the )?project\.yaml$", "changed the settings"), (r"^page and type settings$", "changed page and type"),
          (r"^details of .*", "changed the details"), (r"^edited the chapter’s front matter$", "changed the details"),
          (r"^restored .+ to .*", "restored an earlier version"),
          (r"^edited .+ (in Write|as Markdown)$", "edited"), (r"^edited \S+\.md$", "edited"),
          (r"^(edited a paragraph|edited a note|highlighted text|added a paragraph|split a paragraph|removed a paragraph|added a comment) (of|in|to) .+", r"\1"),
          (r"^(new|replied|resolved|reopened|edited|deleted|\w+d):? a comment in .+", r"\1 a comment")]


def words(action: str, chapter: str = "") -> str:
    a, back = action, 0
    while a.startswith("undo: "):
        a, back = a[6:], back + 1
    for pat, to in _WORDS:
        a2 = re.sub(pat, to, a)
        if a2 != a:
            a = a2
            break
    else:
        if chapter:
            a = re.sub(rf" (?:in|of|to) {re.escape(chapter)}(?:\.md)?$", "", a)
        a = re.sub(r" (?:in|to|of) [\w.-]+\.md$", "", a)
    if a.startswith("new a "):
        a = "added a " + a[6:]
    if back:
        a = ("took back: " if back % 2 else "put back again: ") + a
    return a[:1].upper() + a[1:]


def when(ts: float, day: bool = True) -> str:
    t = time.localtime(ts)
    return (f"{t.tm_mday} " + time.strftime("%b %Y, %H:%M", t)) if day else time.strftime("%H:%M", t)


# ------------------------------------------------------------------ the timeline
def _git(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=root, capture_output=True)


def _at(root: Path, ref: str, rel: str) -> bytes | None:
    r = _git(root, "show", f"{ref}:./{rel}")
    return None if r.returncode else r.stdout


def commits(root: Path, names: Names, n: int = 80) -> list[dict]:
    """The saved versions that touched the project's texts, newest first: {sha, who, ts, msg, files: [(now, then, before)]}.
    A file renamed since goes under its name of today (now); `then` is its name in that version, `before` in the one before."""
    if not (root / ".git").exists():
        return []
    r = _git(root, "log", "-n", str(n), "--relative", "-M", "--name-status", "--format=%x1e%H%x1f%an%x1f%ct%x1f%s")
    out, alias = [], {}
    for rec in r.stdout.decode("utf-8", "replace").split("\x1e")[1:]:
        head, *lines = rec.split("\n")
        sha, who, ts, msg = (head.split("\x1f") + [""] * 4)[:4]
        files, moved = [], {}
        for ln in lines:
            c = ln.split("\t")
            if len(c) < 2:
                continue
            old, new = c[1], c[-1]
            now = alias.get(new, new)
            if c[0][:1] in "RC" and len(c) > 2:
                moved[old] = now
                if c[0] == "R100":
                    continue                               # only its name changed
            if names.key(now):
                files.append((now, None if c[0][:1] == "D" else new, None if c[0][:1] == "A" else old))
        alias.update(moved)
        if files:
            out.append({"sha": sha, "who": who, "ts": int(ts or 0), "msg": msg, "files": files})
    return out


def sent(root: Path, names: Names) -> list[dict]:
    out = []
    for f in sorted((root / "sent").glob("*/*.md")) if (root / "sent").is_dir() else []:
        m = re.match(r"(\d{8}-\d{4})", f.name)
        if not m or not P.chapter_file(root, f.parent.name).exists():
            continue
        try:
            ts = time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M"))
        except ValueError:
            continue
        out.append({"sent": f"{f.parent.name}/{f.name}", "cid": f.parent.name, "ts": ts})
    return sorted(out, key=lambda x: -x["ts"])


def timeline(root: Path, only: str = "", n: int = 80) -> dict:
    """{names, groups: [{version: {...} | None, edits: [...]}], more}: each version with the edits that went into it."""
    root = Path(root)
    names = Names(root)
    every = UN._load(root)
    have = {e["before"] for e in every if (UN._dir(root) / e["backup"]).exists()}
    kept = {f.name for f in (UN._dir(root) / "kept").iterdir()} if (UN._dir(root) / "kept").exists() else set()
    cur: dict[str, str] = {}
    edits, newest = [], set()
    for e in reversed(every):
        rel = e["file"]
        key = names.key(rel)
        if only and key != only:
            continue
        if rel not in cur:
            f = root / rel
            cur[rel] = UN._md5(f.read_bytes() if f.exists() else b"")
        first = rel not in newest
        newest.add(rel)
        secs = ""
        if rel in names.sides:
            b = UN.text_before(root, e)
            a, ok = UN.text_after(root, e, every) if (e["before"], e["after"]) not in _SECS else (None, True)
            secs = sections(root, rel, b, a, (e["before"], e["after"])) if ok else ""
        act = ("undone" if e.get("undone") else "undo" if first and cur[rel] == e["after"] else "now" if cur[rel] == e["after"]
               else "restore" if e["after"] in have or e["after"] in kept else "")
        edits.append({"id": e["id"], "ts": e["ts"], "text": "" if names.paper and key.startswith("c:") else names.file(rel) if key else Path(rel).name,
                      "secs": secs, "what": words(e["action"], e.get("chapter", "")), "act": act, "key": key})
    cs = commits(root, names, n + 1)
    more = len(cs) > n
    vers = [{"id": "git:" + c["sha"], "ts": c["ts"], "title": c["msg"], "who": c["who"],
             "keys": sorted({names.key(f[0]) for f in c["files"]}, key=order), "text": names.group([f[0] for f in c["files"]])}
            for c in cs[:n] if not only or any(names.key(f[0]) == only for f in c["files"])]
    floor = vers[-1]["ts"] if more and vers else 0
    vers += [{"id": "sent:" + s["sent"], "ts": s["ts"], "title": "Sent out", "who": "", "keys": ["c:" + s["cid"]], "text": names.title("c:" + s["cid"])}
             for s in sent(root, names) if (not only or only == "c:" + s["cid"]) and s["ts"] >= floor]
    vers.sort(key=lambda x: -x["ts"])
    groups = [{"version": None, "edits": []}] + [{"version": x, "edits": []} for x in vers]
    # an edit went into the oldest version saved after it. Git keeps whole seconds
    for e in edits:
        k = 0
        for i, x in enumerate(vers):
            if x["ts"] + 1 > e["ts"] and x["id"].startswith("git:"):
                k = i + 1
            elif x["ts"] + 1 <= e["ts"]:
                break
        groups[k]["edits"].append(e)
    return {"names": names, "groups": groups, "more": more}


CSS = """<style>
html.emb main,main{max-width:900px}.hv{margin:22px 0 0}.hv .ed,.hv .vr{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 16px;align-items:center;text-decoration:none;color:inherit;padding:9px 14px;border-radius:9px}
.hv a.go{position:absolute;inset:0;border-radius:9px}.hv .ed,.hv .vr{position:relative}.hv .ed:hover,.hv .vr:hover{background:#F1EEE6}.hv a.go:focus-visible{outline:2px solid #1F5C73}
.hv .vr{background:#fff;border:1px solid #E3DED3;margin-top:10px}.hv .vr b{font-weight:650}.hv .m{font-size:13px;color:#5E656C}.hv .t{font-weight:400;min-width:0;overflow-wrap:anywhere}
.hv .ed{padding:6px 14px;font-size:14.5px}.hv .ed .t .m{margin-left:8px}.hv .ed .tx{color:#3B434B}.hv .r{display:flex;gap:10px;align-items:center;font-size:13px;color:#5E656C;white-space:nowrap}
.hv .r button{position:relative;z-index:1;font-size:12.5px;padding:2px 11px;min-width:70px}.hv .r .tag{min-width:70px;text-align:center;font-size:12.5px;color:#6A7178}
.hv details{margin:2px 0 0 14px;border-left:2px solid #E9E4D9;padding-left:6px}.hv summary{cursor:pointer;font-size:13px;color:#5E656C;padding:4px 10px}.hv summary:hover{color:#1F5C73}.hv h2{margin:0 0 6px 14px;font:600 13px system-ui;color:#5E656C}
.hv .none{padding:4px 14px;color:#5E656C;font-size:14.5px}.hv .vr+.ed.sent,.hv details+.ed.sent,.hv .vr+details{margin-top:8px}.hv .undone .t{color:#8A9096}.htop{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-top:12px;font-size:14px}.htop select{font:14px system-ui;padding:4px 8px;border:1px solid #CFC8B8;border-radius:8px;background:#fff;max-width:340px}
#hmsg{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#1B1F23;color:#fff;padding:8px 18px;border-radius:99px;font-size:14px;z-index:60;display:none}#hmsg button{border:0;background:none;color:#9CD0E2;font-weight:600;padding:0 0 0 12px;min-width:0}
</style>"""

# Undo and Restore, on the list and on an open row; the message about it is shown by the page that comes next
ACT_JS = r"""
const HP=async(u,o)=>{try{const r=await fetch(u+(H.v?'?v='+encodeURIComponent(H.v):''),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:H.token},o))});return await r.json()}catch(e){return {ok:false,error:'The app did not answer; try again'}}};
function hsay(m,ids){let t=document.getElementById('hmsg');if(!t){t=document.createElement('div');t.id='hmsg';t.setAttribute('role','status');document.body.append(t)}t.textContent=m;t.style.display='block';
 if(ids){const b=document.createElement('button');b.type='button';b.textContent='Undo';b.onclick=()=>hundo(ids);t.append(b)}clearTimeout(hsay.t);hsay.t=setTimeout(()=>t.style.display='none',ids?9000:6000)}
function hnext(m,ids,url){try{sessionStorage.setItem('hmsg',JSON.stringify({m,ids}));parent.postMessage({refresh:true},location.origin)}catch(e){}if(url)location.href=url;else location.reload()}
async function hundo(ids){for(const id of ids.split(',')){const j=await HP('/undo/act',{id});if(!j.ok){hsay(j.error);return}}hnext('Undone: the text from before that change is back')}
async function hrestore(o,url){if(!(await ask(o.q,'Restore')))return;const j=await HP('/history/restore',{id:o.id,t:o.t||'',which:o.which||'after'});if(!j.ok){hsay(j.error);return}hnext(j.undo?'Restored':'Nothing to restore: the text is already like that',j.undo,url)}
"""

LIST_JS = r"""
document.querySelectorAll('.hv [data-undo]').forEach(b=>b.onclick=()=>{b.disabled=true;hundo(b.dataset.undo).finally(()=>b.disabled=false)});
document.querySelectorAll('.hv [data-restore]').forEach(b=>b.onclick=()=>hrestore({id:b.dataset.restore,q:b.dataset.q}));
document.querySelectorAll('.hv details').forEach(d=>{const k='hv-open:'+d.dataset.k;try{if(sessionStorage.getItem(k))d.open=true}catch(e){}d.ontoggle=()=>{try{d.open?sessionStorage.setItem(k,'1'):sessionStorage.removeItem(k)}catch(e){}}});
const hs=document.getElementById('hsel');if(hs)hs.onchange=()=>{location.href=hs.value};
try{const m=JSON.parse(sessionStorage.getItem('hmsg')||'null');sessionStorage.removeItem('hmsg');if(m)hsay(m.m,m.ids)}catch(e){}
"""


def _url(S, v: dict, path: str, **q) -> str:
    q = {k: x for k, x in q.items() if x}
    if not S.ROOT_OVERRIDE:
        q["v"] = v["name"]
    return path + ("?" + "&".join(f"{k}={quote(str(x), safe='')}" for k, x in q.items()) if q else "")


def _h(S, v: dict) -> str:
    return "const H=" + json.dumps({"token": S.TOKEN, "v": "" if S.ROOT_OVERRIDE else v["name"]}).replace("</", "<\\/") + ";"


def restore_question(names: Names, what: str, at: str, key: str = "") -> str:
    later = " Later changes to these settings go too." if key.startswith("r:") and key[2:] in SETTINGS else ""
    return f"Put {what} back as {'it was' if not at else 'it was ' + at}? What is there now is kept in this list, so you can come back to it.{later}"


def page(S, v: dict, q: dict, notice: str = "") -> bytes:
    root = Path(v["path"])
    e = S.e
    g = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    only, every = g("t"), g("all") == "1"
    T = timeline(root, only, 2000 if every else 80)
    names = T["names"]

    def row(x: dict) -> str:
        what = " · ".join(b for b in ("<span class=tx>" + e(x["text"]) + (", " + e(x["secs"]) if x["secs"] else "") + "</span>" if x["text"] or x["secs"] else "", e(x["what"])) if b)
        ask_ = restore_question(names, x["text"] or "the text", "after this change, " + when(x["ts"]), x["key"])
        act = {"undone": "<span class=tag>undone</span>", "now": "<span class=tag>as it is now</span>", "": "<span class=tag></span>",
               "undo": f"<button type=button class=alt data-undo='{e(x['id'])}'>Undo</button>",
               "restore": f"<button type=button class=alt data-restore='edit:{e(x['id'])}' data-q='{e(ask_)}'>Restore</button>"}[x["act"]]
        return (f"<div class='ed{' undone' if x['act'] == 'undone' else ''}'><a class=go href='{e(_url(S, v, '/history/entry', id='edit:' + x['id'], t0=only))}' aria-label='{e(x['what'])}, {e(when(x['ts']))}'></a>"
                f"<span class=t>{what}</span><span class=r><span>{e(when(x['ts']))}</span>{act}</span></div>")

    out, slim = [], []

    def flush() -> None:                                    # copies sent out one after another: folded when there are many
        if len(slim) > 3:
            out.append(f"<details data-k='sent{len(out)}'><summary>{len(slim)} copies sent out</summary>{''.join(slim)}</details>")
        else:
            out.extend(slim)
        slim.clear()

    for gr in T["groups"]:
        ver, eds = gr["version"], gr["edits"]
        if ver is None or not ver["id"].startswith("sent:"):
            flush()
        if ver is None:
            git = (root / ".git").exists()
            out.append(f"<h2>{'Since the last saved version' if git else 'Changes made in the app'}</h2>" + ("".join(map(row, eds[:12])) or "<div class=none>No changes since then.</div>"
                       if git else "".join(map(row, eds[:12])) or "<div class=none>Nothing yet.</div>"))
            if len(eds) > 12:
                out.append(f"<details data-k=top><summary>{len(eds) - 12} earlier changes</summary>{''.join(map(row, eds[12:]))}</details>")
            continue
        if ver["id"].startswith("sent:"):                    # a copy that went out: a slim row, not a version of the project
            slim.append(f"<div class='ed sent'><a class=go href='{e(_url(S, v, '/history/entry', id=ver['id'], t0=only))}' aria-label='{e(ver['text'])}, sent out, {e(when(ver['ts']))}'></a>"
                       f"<span class=t>{'' if names.paper else '<span class=tx>' + e(ver['text']) + '</span> · '}Sent out</span><span class=r><span>{e(when(ver['ts']))}</span><span class=tag></span></span></div>")
            continue
        sub = " · ".join(e(b) for b in (ver["text"] if not (names.paper and ver["text"] == "Text") else "", ver["who"]) if b)
        out.append(f"<div class=vr><a class=go href='{e(_url(S, v, '/history/entry', id=ver['id'], t=only, t0=only))}' aria-label='{e(ver['title'])}, {e(when(ver['ts']))}'></a>"
                   f"<span class=t><b>{e(dashes(ver['title']))}</b>{'<div class=m>' + sub + '</div>' if sub else ''}</span><span class=r>{e(when(ver['ts']))}</span></div>")
        if eds:
            out.append(f"<details data-k='{e(ver['id'])}'><summary>{len(eds)} edit{'s' if len(eds) != 1 else ''} that went into it</summary>{''.join(map(row, eds))}</details>")
    flush()
    keys = ([k for k in dict.fromkeys(["f:" + s for s in names.parts] + ["c:" + f.stem for f in P.chapter_files(root)])
             if not k.endswith("_reviewed") and names.key(P.chapter_rel(root, k[2:]) if k[0] == "c" else next(r for r, s in names.sides.items() if s[0] == k[2:]))] if not names.paper else [])
    top = ""
    if len(keys) > 1:
        top += (f"<select id=hsel aria-label='Which text'><option value='{e(_url(S, v, '/history'))}'>All texts</option>"
                + "".join(f"<option value='{e(_url(S, v, '/history', t=k))}'{' selected' if k == only else ''}>{e(names.title(k))}</option>" for k in keys) + "</select>")
    cid = P.PAPER_ID if names.paper else only[2:] if only.startswith("c:") else ""
    if cid:
        top += f"<a href='{e(_url(S, v, '/versions/' + quote(cid)))}'>Compare any two versions…</a>"
    if not (root / ".git").exists():
        top += f"<span class=by>This project does not save versions yet. <a href='{e(_url(S, v, '/settings'))}#sharing'>Turn it on…</a></span>"
    body = (S.nav(v, "history") + CSS + "<h1>Saved versions</h1>"
            "<p class=sub>Open a row to see the text as it was then and what changed. Restoring keeps what you have now, so you can always come back to it.</p>" + notice
            + (f"<div class=htop>{top}</div>" if top else "") + f"<div class=hv>{''.join(out)}</div>"
            + (f"<p style='margin:16px 14px'><a href='{e(_url(S, v, '/history', t=only, all='1'))}'>Show older versions</a></p>" if T["more"] else "")
            + f"<script>{_h(S, v)}{ACT_JS}{LIST_JS}</script>")
    return S.page("Saved versions", body)


# ------------------------------------------------------------------ one row, opened
def find(root: Path, id_: str, key: str = "") -> dict:
    """The texts behind a row: {title, ts, who, names, keys, key, files: {rel: (before, after)}, exact, note}. LookupError when gone."""
    root = Path(root)
    names = Names(root)
    kind, _, x = id_.partition(":")
    if kind == "edit":
        ents = UN._load(root)
        en = next((k for k in ents if k["id"] == x), None)
        if not en:
            raise LookupError("This change is no longer in the list: the app keeps the last 300.")
        b = UN.text_before(root, en)
        a, exact = UN.text_after(root, en, ents)
        if en.get("new"):
            b = None
        k = names.key(en["file"]) or "r:" + en["file"]
        return {"title": words(en["action"], en.get("chapter", "")), "ts": en["ts"], "who": "", "names": names, "keys": [k], "key": k,
                "files": {en["file"]: (b, a)}, "exact": exact, "id": id_}
    if kind == "git" and re.fullmatch(r"[0-9a-f]{7,40}", x):
        c = next((k for k in commits(root, names, 2000) if k["sha"].startswith(x)), None)
        if not c:
            raise LookupError("That version is not in this project.")
        keys = sorted({names.key(f[0]) for f in c["files"]}, key=order)
        k = key if key in keys else keys[0]
        files = {now: (_at(root, c["sha"] + "^", was) if was else None, _at(root, c["sha"], then) if then else None)
                 for now, then, was in c["files"] if names.key(now) == k}
        return {"title": dashes(c["msg"]), "ts": c["ts"], "who": c["who"], "names": names, "keys": keys, "key": k, "files": files, "exact": True,
                "id": "git:" + c["sha"]}
    if kind == "sent":
        all_ = sent(root, names)
        s = next((k for k in all_ if k["sent"] == x), None)
        if not s:
            raise LookupError("That copy is no longer there.")
        prev = next((k for k in all_ if k["cid"] == s["cid"] and k["ts"] < s["ts"]), None)
        rel = P.chapter_rel(root, s["cid"])
        rd = lambda k: (root / "sent" / k["sent"]).read_bytes() if k else None  # noqa: E731
        return {"title": "Sent out", "ts": s["ts"], "who": "", "names": names, "keys": ["c:" + s["cid"]], "key": "c:" + s["cid"], "files": {rel: (rd(prev), rd(s))},
                "exact": True, "id": id_, "since": "the copy sent before" if prev else ""}
    raise LookupError("That version is not available.")


STRIP_CSS = """<style>
#hstrip{display:flex;align-items:center;gap:8px 14px;flex:1 0 100%;flex-wrap:wrap;font:13.5px/1.35 system-ui,-apple-system,sans-serif;color:#23272B;min-width:0;padding:4px 0}#hstrip a{color:#1F5C73;text-decoration:none}
#hstrip .tt{min-width:0;flex:1 1 180px}#hstrip .tt b{font-weight:650;font-size:14.5px;display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#hstrip .tt span{color:#5E656C;font-size:12.5px;display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#hstrip .sg{display:flex;border:1px solid #CFC8B8;border-radius:8px;overflow:hidden;background:#fff}#hstrip .sg a{padding:4px 12px;color:#3B434B;white-space:nowrap}#hstrip .sg a+a{border-left:1px solid #E3DED3}#hstrip .sg a.on{background:#1F5C73;color:#fff}
#hstrip button{font:600 13px system-ui;padding:5px 13px;border-radius:8px;border:1px solid #1F5C73;background:#1F5C73;color:#fff;cursor:pointer;white-space:nowrap}#hstrip .nw{color:#5E656C}#hstrip select{font:13px system-ui;padding:4px 7px;border:1px solid #CFC8B8;border-radius:8px;background:#fff;max-width:230px}
#hstrip .nt{flex:1 0 100%;color:#6B4E08;background:#FBF0D3;border-radius:7px;padding:5px 10px;font-size:13px}#hstrip details{position:relative}#hstrip summary{list-style:none;cursor:pointer;border:1px solid #CFC8B8;background:#fff;border-radius:8px;padding:3px 10px;color:#3B434B}#hstrip summary::-webkit-details-marker{display:none}
#hstrip .mn2{position:absolute;right:0;top:calc(100% + 5px);background:#fff;border:1px solid #E3DED3;border-radius:10px;box-shadow:0 8px 26px rgba(0,0,0,.16);padding:5px;min-width:190px;z-index:50}#hstrip .mn2 a{display:block;padding:6px 10px;border-radius:6px;cursor:pointer}#hstrip .mn2 a:hover{background:#F1EEE6}#hstrip .mn2 span{display:block;color:#5E656C;font-size:12.5px;padding:3px 10px}
body.hist .bar{display:none!important}body.hist #rebar{padding:4px 18px}body.hist #rebar>:not(#hstrip),body.hist #chips,body.hist #verbar{display:none!important}body.hist #hstrip #chgnav{display:flex;margin:0}
#hmsg{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#1B1F23;color:#fff;padding:8px 18px;border-radius:99px;font:14px system-ui;z-index:60;display:none}
</style>"""

STRIP_JS = r"""
document.body.classList.add('hist');const hs=document.getElementById('hstrip'),hb=document.getElementById('rebar')||document.getElementById('cbar');if(hb)hb.prepend(hs);
const cn=document.getElementById('chgnav');if(cn&&H.view==='changes'&&hb&&hb.id==='rebar')hs.querySelector('.sg').after(cn);else if(cn)cn.remove();
const rb=document.getElementById('hrb');if(rb)rb.onclick=()=>hrestore(H.r,H.list);const ts=document.getElementById('htx');if(ts)ts.onchange=()=>{location.href=ts.value};
hs.querySelectorAll('[data-f]').forEach(a=>a.onclick=async()=>{const st=hs.querySelector('.st');st.textContent='Making it…';const r=await HP('/versions/export',{chapter:H.cid,vid:H.vid,fmt:a.dataset.f});if(!r.ok){st.textContent=r.error||'Could not make it';return}
 for(let i=0;r.job&&i<900;i++){await new Promise(z=>setTimeout(z,700));const j=await (await fetch('/api/job/'+r.job+(H.v?'?v='+encodeURIComponent(H.v):''))).json();if(j.status==='running')continue;if(j.status!=='done'){st.textContent='It could not be made';return}break}
 st.textContent='Saved as '+r.path;HP('/reveal',{p:r.path,open:'1'})});
document.addEventListener('click',e=>{const d=hs.querySelector('details');if(d&&!d.contains(e.target))d.open=false});
// what changed: start at the first change
if(H.view==='changes')addEventListener('load',()=>setTimeout(()=>{const n=document.getElementById('cnext');if(n&&scrollY<40)n.click()},250));
"""


def settled(before: str, after: str) -> str:
    """The older text for the comparison of one change. A suggestion decided in it stands as the words it had; when that
    shows nothing (it was rejected), as the words it proposed, so that what went is seen."""
    one = critic.settle_gone(before, after)
    if one.strip() != critic.split_paragraphs(after).strip():
        return one
    b, out, at = critic.split_paragraphs(before), [], 0
    for s in critic.suggestions(b):
        if b[s["start"]:s["end"]] not in after:
            out.append(b[at:s["start"]] + s["new"])
            at = s["end"]
    return "".join(out) + b[at:]


# ---- settings, contents, bibliography
LABELS = {"page": "Page and type", "pdf": "PDF", "word": "Word", "font": "Font", "size": "Text size", "paper": "Paper size", "line-spacing": "Line spacing", "margins": "Margins",
          "footnote-size": "Note size", "csl": "Citation style", "name": "Name", "short-name": "Short name", "bibliography": "Bibliography file", "send-name": "Names of sent files",
          "numbered-headings": "Numbered headings", "people": "People", "original-font": "Font of the original", "original-size": "Size of the original", "engine": "PDF made with",
          "facing-linenumbers": "Line numbers", "facing-pages": "Facing pages", "facing-ids": "Section numbers"}


def flat(text: str) -> dict[str, str]:
    """A settings file as {place: value}, by its indentation. Only for showing it: good enough for the files the app writes."""
    out, stack, count = {}, [], {}
    for ln in text.split("\n"):
        s = re.sub(r"(^|\s)#.*$", "", ln) if not re.search(r"[\"'].*#.*[\"']", ln) else ln
        if not s.strip():
            continue
        ind, s = len(s) - len(s.lstrip()), s.strip()
        while stack and stack[-1][0] >= ind:
            stack.pop()
        base = [k for _, k in stack]
        if s.startswith("- ") or s == "-":
            n = count[tuple(base)] = count.get(tuple(base), 0) + 1
            stack.append((ind, str(n)))
            base, s, ind = base + [str(n)], s[1:].strip(), ind + 1
        m = re.match(r"^([\w][\w -]*):(?:\s+(.*))?$", s)
        if m:
            stack.append((ind, m.group(1)))
            if m.group(2):
                out[" › ".join(LABELS.get(k, k.replace("-", " ").capitalize()) for k in base + [m.group(1)])] = m.group(2).strip().strip("\"'")
        elif s:
            out[" › ".join(LABELS.get(k, k.capitalize()) for k in base)] = s.strip("\"'")
    return out


def bib_entries(text: str) -> dict[str, str]:
    import bibtools as BT
    heads = [m for m in BT._HEAD.finditer(text) if m.group(1).lower() not in BT.SKIP]
    return {m.group(3): text[m.start():heads[i + 1].start() if i + 1 < len(heads) else len(text)].strip() for i, m in enumerate(heads)}


def listed(S, names: Names, rel: str, before: str, after: str) -> str:
    """The changes in a file that is not a text to read, as a table of old and new."""
    e, rows = S.e, []
    head = ("Setting", "Before", "After")
    if rel == P.bib_rel(names.root):
        import bibtools as BT
        head = ("Entry", "Before", "After")
        a, b = bib_entries(before), bib_entries(after)
        name = lambda f, k: " · ".join(x for x in (BT.plain(f.get("author") or f.get("editor") or ""), f.get("year") or (f.get("date") or "")[:4], BT.plain(f.get("title", ""))) if x) or k  # noqa: E731
        for k in list(b) + [x for x in a if x not in b]:
            if a.get(k) == b.get(k):
                continue
            fa, fb = (BT.fields_of(x[k])[0] if k in x else {} for x in (a, b))
            who = f"<b>{e(name(fb or fa, k))}</b><div class=by>@{e(k)}</div>"
            if k not in a or k not in b:
                rows.append((who, "" if k not in a else "<del>in the list</del>", "<ins>added</ins>" if k not in a else "<del>taken out</del>"))
                continue
            for x in list(dict.fromkeys([*fa, *fb])):
                if fa.get(x) != fb.get(x):
                    rows.append((who + f"<div>{e(x.capitalize())}</div>", e(BT.plain(fa.get(x, ""))), e(BT.plain(fb.get(x, "")))))
                    who = ""
    elif Path(rel).name in ("contents.yaml", "_toc.yaml"):
        def lines(t):
            out = []
            for ln in t.split("\n"):
                if not ln.strip() or ln.lstrip().startswith("#"):
                    continue
                m = re.match(r"^(\s*)-\s+(?:\w+:\s*)?[\"']?(.+?)[\"']?\s*$", ln)
                if m:
                    x = m.group(2)
                    k = ("f:" + Path(x).name if Path(x).name in names.parts else "c:" + Path(x).stem)
                    ln = m.group(1) + (names.title(k) if k[0] == "f" or P.chapter_file(names.root, k[2:]).exists() else {"index-locorum": "Index locorum", "bibliography": "Bibliography"}.get(x, x))
                out.append(ln)
            return out
        a, b = lines(before), lines(after)
        html = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op == "equal":
                html += [f"<div>{e(x)}</div>" for x in a[i1:i2]]
            else:
                html += [f"<div><del>{e(x)}</del></div>" for x in a[i1:i2]] + [f"<div><ins>{e(x)}</ins></div>" for x in b[j1:j2]]
        return f"<div class=hlist>{''.join(html)}</div>"
    elif Path(rel).name in SETTINGS:
        a, b = flat(before), flat(after)
        rows = [(e(k), e(a.get(k, "")) or "<span class=by>not set</span>", e(b.get(k, "")) or "<span class=by>not set</span>")
                for k in dict.fromkeys([*b, *a]) if a.get(k) != b.get(k)]
    else:
        d = [ln for ln in difflib.unified_diff(before.split("\n"), after.split("\n"), lineterm="", n=2) if not ln.startswith(("---", "+++"))]
        return "<div class=hlist>" + "".join(f"<div>{'<hr>' if x.startswith('@@') else f'<ins>{e(x[1:])}</ins>' if x[:1] == '+' else f'<del>{e(x[1:])}</del>' if x[:1] == '-' else e(x[1:])}</div>" for x in d) + "</div>"
    if not rows:
        return "<p>Only the layout of the file changed, not what it says.</p>"
    return f"<table><thead><tr>{''.join(f'<th>{h}</th>' for h in head)}</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>"


def _pair(root: Path, f: dict, view: str = "changes") -> tuple[dict, dict, str]:
    """For a part of a translation: ({left, right} before, {left, right} after, the one side touched or '')."""
    stem = f["key"][2:]
    _, lf, rf, _ = f["names"].parts[stem]
    old, new, got = {}, {}, []
    for k, p in (("left", lf), ("right", rf)):
        rel = p.relative_to(root).as_posix()
        if rel in f["files"]:
            b, a = f["files"][rel]
            old[k], new[k] = (x.decode("utf-8", "replace").replace("\r\n", "\n") if x else "" for x in (b, a))
            got.append(k)
        else:
            old[k] = new[k] = ""
    return ({"before": old, "after": new}.get(view, old), {"before": old, "after": new}.get(view, new), got[0] if len(got) == 1 else "")


def facing_rows(S, v: dict, q: dict) -> dict:
    """What the page of a translation's part draws (the same answer as /facing/changes)."""
    import facing as FC
    root = Path(v["path"])
    g = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    try:
        f = find(root, g("id"), g("t"))
    except LookupError as ex:
        return {"ok": False, "error": str(ex)}
    if not f["key"].startswith("f:") or f["key"][2:] not in f["names"].parts:
        return {"ok": False, "error": "This part is no longer in the contents."}
    title, lf, rf, _ = f["names"].parts[f["key"][2:]]
    old, new, one = _pair(root, f, g("view"))
    st = FC.FM.settings(root)
    rows, total = FC.compared(root, S.tool_env(root), old, new, (lf, rf))
    return {"ok": True, "rows": rows, "total": total, "title": "", "versions": [], "only": one,
            "names": {"left": st["left-name"], "right": st["right-name"]}, "langs": {"left": st["left"], "right": st["right"]}}


_DRAWN: dict[tuple, str] = {}


def _stamp(f: Path) -> float:
    return f.stat().st_mtime if f.exists() else 0


def entry(S, v: dict, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    e = S.e
    g = lambda k: (q.get(k) or [""])[0]  # noqa: E731
    back = _url(S, v, "/history", t=g("t0"))
    sorry = lambda code, h, t: (code, S.page("Saved versions", f"<p><a href='{e(back)}'>← Saved versions</a></p><h1>{h}</h1>{t}"))  # noqa: E731
    try:
        f = find(root, g("id"), g("t"))
    except LookupError as ex:
        return sorry(404, "Not in the list any more", f"<p>{e(str(ex))}</p>")
    names, key = f["names"], f["key"]
    rels = list(f["files"])
    has_b, has_a = (any(p[i] is not None for p in f["files"].values()) for i in (0, 1))
    reads = key.startswith("c:") or key.startswith("f:") and key[2:] in names.parts
    view = g("view") if g("view") in ("changes", "before", "after") else "changes" if has_b or not reads else "after"
    if view == "before" and not has_b or view == "after" and not has_a:
        view = "changes"
    here = lambda **k: _url(S, v, "/history/entry", **{"id": f["id"], "t": key if len(f["keys"]) > 1 else "", "t0": g("t0"), "view": view, **k})  # noqa: E731
    # --- the strip: what this is, the three views, Restore
    tabs = [("changes", "What changed"), ("before", "Before"), ("after", "After")]
    seg = "".join(f"<a href='{e(here(view=k))}'{' class=on aria-current=page' if k == view else ''}>{t}</a>" for k, t in tabs
                  if not (k == "before" and not has_b) and not (k == "after" and not has_a)) if reads else ""
    which = "before" if view == "before" or not has_a else "after"
    i = 0 if which == "before" else 1
    now = all((root / r).exists() and (root / r).read_bytes() == p[i] for r, p in f["files"].items() if p[i] is not None)
    one = names.group(rels) if len(rels) > 1 or key[0] == "f" else names.file(rels[0]) if names.key(rels[0]) else rels[0]
    label = "Restore this version" if which == "after" else "Restore the text from before"
    if not reads:
        label = "Restore these settings" if Path(rels[0]).name in SETTINGS else "Restore this version"
    if which == "after" and not f["exact"]:
        act = ""
    elif now:
        act = "<span class=nw>This is how it is now</span>"
    else:
        act = f"<button type=button id=hrb>{label}</button>"
    pick = ("<select id=htx aria-label='Which text'>" + "".join(f"<option value='{e(here(t=k, view=''))}'{' selected' if k == key else ''}>{e(names.title(k))}</option>" for k in f["keys"]) + "</select>"
            if len(f["keys"]) > 1 else "")
    cid = key[2:] if key.startswith("c:") else ""
    vid = f["id"] if not f["id"].startswith("edit:") else f"{f['id']}:{which}"
    if f["id"].startswith("git:") and which == "before":
        vid += "^"
    menu = ""
    if cid and view != "changes" and not vid.endswith("^"):
        menu = (f"<details><summary aria-label='More'>⋯</summary><div class=mn2><a href='{e(_url(S, v, '/versions/' + quote(cid), **{'from': vid, 'to': 'now'}))}'>Compare with the text now</a>"
                "<a data-f=docx>Make a Word file of it</a><a data-f=pdf>Make a PDF of it</a><a data-f=md>Save it as Markdown</a><span class=st role=status></span></div></details>")
    secs = ""
    if key.startswith("f:") and len(rels) == 1:
        b, a = f["files"][rels[0]]
        secs = sections(root, rels[0], b, a, (UN._md5(b or b""), UN._md5(a or b"")))
    where = "" if names.paper and cid else one + (", " + secs if secs else "")
    meta = " · ".join(x for x in (where, when(f["ts"]), f["who"], "compared with " + f["since"] if f.get("since") and view == "changes" else "") if x)
    note = "" if f["exact"] or view == "before" else ("<div class=nt>The text was changed outside the app soon after this, so its exact state was not kept. "
                                                    "This shows the next one the app knows, with those other changes in it.</div>")
    if view == "changes" and reads and not has_b:
        note = "<div class=nt>There is no earlier text to compare with: it starts here.</div>"
    cfg = {"token": S.TOKEN, "v": "" if S.ROOT_OVERRIDE else v["name"], "view": view, "cid": cid, "vid": vid, "list": back,
           "r": {"id": f["id"], "t": key, "which": which, "q": restore_question(names, one if where else "the text", ("before this change" if which == "before" else "") or "on " + when(f["ts"]), key)}}
    strip = (STRIP_CSS + f"<div id=hstrip><a href='{e(back)}'>← Saved versions</a><div class=tt><b>{e(f['title'])}</b><span>{e(meta)}</span></div>{pick}"
             f"<div class=sg>{seg}</div>{menu}{act}{note}</div>")
    if not seg:
        strip = strip.replace("<div class=sg></div>", "")
    script = f"<script>const H={json.dumps(cfg, ensure_ascii=False).replace('</', '<' + chr(92) + '/')};{ACT_JS}{STRIP_JS}</script>"
    # --- the text
    txt = lambda x: (x or b"").decode("utf-8", "replace")  # noqa: E731
    if cid:
        b, a = (txt(x) for x in f["files"][rels[0]])
        env = S.tool_env(root)
        ck = (str(root), cid, view, UN._md5(b.encode()), UN._md5(a.encode()), v["name"], RD._yaml_value(root, "csl"), _stamp(P.bib_file(root)))
        try:
            if ck in _DRAWN:
                h = _DRAWN[ck]
            elif view == "changes":
                h = RD.render_changes(root, cid, settled(b, a), a, label="Saved versions", env=env, cfg={"token": S.TOKEN, "v": v["name"]})
            else:
                raw = b if view == "before" else a
                md, comments = RD.parse_comments(raw)
                RD._comment_html(comments, root, env)
                h = RD._page(root, md, raw, comments, env, None, {"token": S.TOKEN, "v": v["name"], "edit": False, "chapter": cid, "mode": "read", "label": "Saved versions"})
        except subprocess.TimeoutExpired:
            return sorry(504, "That took too long", "")
        except (RuntimeError, OSError) as ex:
            import friendly as FR
            return sorry(500, "Could not draw this version", FR.explain(str(ex)))
        if len(_DRAWN) > 16:
            _DRAWN.pop(next(iter(_DRAWN)))
        _DRAWN[ck] = h
        h = re.sub(r"<title>.*?</title>", "<title>Saved versions</title>", h, count=1, flags=re.S)
        k = h.rindex("</body>")
        return 200, (h[:k] + strip + script + h[k:]).encode("utf-8")
    if reads:
        import facing as FC
        c = {"part": key[2:], "v": cfg["v"], "since": "", "whole": view != "changes",
             "src": "/history/rows?" + "&".join(f"{k}={quote(x, safe='')}" for k, x in (("id", f["id"]), ("t", key), ("view", view)))}
        body = FC.changes_body(c) + strip + script
        return 200, S.page("Saved versions", body)
    b, a = (txt(x) for x in f["files"][rels[0]])
    css = ("<style>html.emb main,main{max-width:900px}#hstrip{border-bottom:1px solid #E3DED3;margin-bottom:20px;padding-bottom:12px}.hlist{background:#fff;border:1px solid #E3DED3;border-radius:10px;padding:12px 16px;white-space:pre-wrap;overflow-wrap:anywhere}"
           "ins{background:#DDF2E1;color:#1B5E2E;text-decoration:none}del{background:#FBE3E0;color:#8A2A1B}td{overflow-wrap:anywhere}</style>")
    return 200, S.page("Saved versions", strip + css + listed(S, names, rels[0], b, a) + script)


def forget(root: Path) -> None:
    """The text on disk is another one now: pages drawn from the old one are not to be shown again."""
    import shell as SH
    RD._CACHE.clear()
    for k in [k for k in SH._CACHE if k.split("\n")[0] == str(root)]:
        SH._CACHE.pop(k, None)


def restore(S, v: dict, form: dict) -> dict:
    """Write the text of a row (as it was before or after that change) back to its file or files. -> {undo: ids}."""
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    try:
        f = find(root, g("id"), g("t"))
    except LookupError as ex:
        return {"ok": False, "error": str(ex)}
    i = 0 if g("which") == "before" else 1
    if i and not f["exact"]:
        return {"ok": False, "error": "The exact text after that change was not kept. Open the row to restore the one from before it."}
    todo = {rel: p[i] for rel, p in f["files"].items() if p[i] is not None}
    if not todo:
        return {"ok": False, "error": "There is no text to put back."}
    ids = []
    with SV.LOCK:                                           # a window that saves right now does so before or after this
        for rel in todo:
            p = root / rel
            if p.exists() and re.search(rb"(?m)^<{7} ", p.read_bytes()):
                return {"ok": False, "error": "This text has changes to settle first (two versions of the same passage)."}
        for rel, data in todo.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            ids.append(UN.write(root, p, data, f"restored the text of {when(f['ts'])}", P.cid_of(root, rel) or p.stem))
    forget(root)
    return {"ok": True, "undo": ",".join(x for x in ids if x)}
