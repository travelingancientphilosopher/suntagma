"""overview.py --- the volume's Overview: what needs you, what came in from others, and every chapter at a glance.

    /overview         the page (the workspace's home for a volume; a paper opens on its text instead)

The chapter table shows the stage in plain words (the `status:` values stay as they are in the files), the length
against the volume's word target, open comments and items, and who last changed it. The stage chips filter the table.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import paths as P

# the colors a stage can have: name -> (dot, pill background, pill text)
COLORS = {
    "gray": ("#BDB6A6", "#F1EEE7", "#4A5158"), "amber": ("#D9A520", "#FBF0CF", "#6B4E00"), "orange": ("#D9773F", "#FBE3D4", "#7A3410"),
    "rose": ("#C25B7A", "#F7E0E7", "#6B2238"), "purple": ("#8A6FB3", "#ECE5F5", "#47306B"), "blue": ("#4F84B3", "#E1ECF6", "#1D4569"),
    "teal": ("#3E9A9A", "#DDF1F0", "#1C5555"), "green": ("#5EA06A", "#E2F1E4", "#245C2F"), "dark-green": ("#2F7A3D", "#D5EBD8", "#1C4A25"),
    "olive": ("#7A8A3A", "#ECF0DA", "#3C4718"), "brown": ("#B07A3E", "#F5E8D8", "#5E3D14"),
}
WAITS = ("me", "other", "nobody")          # who a stage waits on: To do lists "me" under Needs you, "other" under Waiting on others

# status value -> (label, color, who it waits on): every value the app knows, whatever the kind of project
STAGES = {
    "stub": ("Not started", "gray", "nobody"),
    "missing": ("No file yet", "gray", "nobody"),
    "ingested": ("Taken in", "amber", "nobody"),
    "in-progress": ("Editing", "amber", "nobody"),
    "editor-review-needed": ("Editor review", "orange", "me"),
    "author-review": ("With author", "blue", "other"),
    "editor-final": ("Final check", "green", "nobody"),
    "done": ("Done", "dark-green", "nobody"),
    "revising": ("Revising", "orange", "nobody"),
    "submitted": ("Submitted", "purple", "other"),
    "revisions": ("Revisions", "rose", "me"),
    "accepted": ("Accepted", "dark-green", "nobody"),
}
# the stages a project starts with, by its type: (status value, the label when it is another one than above). The values
# older projects already have in their files (in-progress, author-review ...) are kept and only read differently.
DEFAULTS = {
    "volume": [("stub", ""), ("ingested", ""), ("in-progress", ""), ("editor-review-needed", ""), ("author-review", ""), ("editor-final", ""), ("done", "")],
    "paper": [("in-progress", "Drafting"), ("revising", ""), ("author-review", "With co-author"), ("submitted", ""), ("revisions", ""), ("accepted", "")],
    "facing": [("stub", ""), ("in-progress", "Translating"), ("revising", ""), ("editor-final", "Checking"), ("done", "")],
}


# A project can rename, recolor, add, remove or reorder the stages in stages.yaml at its top (one line each, in order:
# `status-value: {label: "Label", color: blue, waits: other}`, or just `status-value: Label`). The status values in the
# chapter files stay as they are; a value the file does not list still shows.
STAGES_FILE = "stages.yaml"
_EXTRA = ("purple", "teal", "rose", "olive", "brown")
_SCACHE: dict = {}
_VAL = r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,}#]*?)"""


def _entry(k: str, label: str, color: str, waits: str) -> dict:
    dot, bg, fg = COLORS[color]
    return {"id": k, "label": label, "color": color, "waits": waits, "dot": dot, "bg": bg, "fg": fg}


def kind_of(root) -> str:
    t = P.config(root).get("type") if root else ""
    return t if t in DEFAULTS else "volume"


def default_stages(kind: str = "volume") -> list[dict]:
    return [_entry(k, lab or STAGES[k][0], STAGES[k][1], STAGES[k][2]) for k, lab in DEFAULTS[kind]]


def _plain(v: str) -> str:
    v = v.strip()
    if v[:1] == '"' and len(v) > 1:
        try:
            return str(json.loads(v))
        except ValueError:
            return v[1:-1]
    return v[1:-1].replace("''", "'") if v[:1] == "'" and len(v) > 1 else v


def stages_of(root) -> list[dict]:
    """The project's stages in order: [{id, label, color, waits, dot, bg, fg}]."""
    p = Path(root) / STAGES_FILE if root else None
    try:
        st = p.stat() if p else None
        mt = (st.st_mtime_ns, st.st_size) if st else None
    except OSError:
        mt = None
    if mt is None:
        return default_stages(kind_of(root))
    hit = _SCACHE.get(str(p))
    if hit and hit[0] == mt:
        return hit[1]
    out, n = [], 0
    for ln in p.read_text(encoding="utf-8").split("\n"):
        m = re.match(r"^\s*-?\s*([A-Za-z][\w-]*)\s*:\s*(.*)$", ln)
        if not m:
            continue
        k, rest = m.group(1), m.group(2).strip()
        if rest.startswith("{"):
            got = {x.group(1): _plain(x.group(2)) for x in re.finditer(r"[{,]\s*(label|color|waits)\s*:\s*" + _VAL + r"\s*(?=[,}])", rest)}
        else:
            got = {"label": _plain(re.match(_VAL.replace(",}", "") + r"\s*(?:#.*)?$", rest).group(1)) if re.match(_VAL.replace(",}", "") + r"\s*(?:#.*)?$", rest) else rest}
        base = STAGES.get(k)
        color = got.get("color") if got.get("color") in COLORS else ""
        if not color:
            color = base[1] if base else _EXTRA[n % len(_EXTRA)]
            n += 0 if base else 1
        waits = got.get("waits") if got.get("waits") in WAITS else (base[2] if base else "nobody")
        out.append(_entry(k, got.get("label") or k.replace("-", " ").capitalize(), color, waits))
    out = out or default_stages(kind_of(root))
    _SCACHE[str(p)] = (mt, out)
    return out


def _stage_files(root: Path) -> list[tuple[str, Path]]:
    """The files that carry a stage: every chapter, and a facing part's translation. The importer's _reviewed copies do not count."""
    out = [(p.stem, p) for p in P.chapter_files(root) if not p.name.startswith("_") and not p.stem.endswith(("_reviewed", "_merged"))]
    if P.is_facing(root):
        import facing as FC
        st = FC.FM.settings(root)
        out += [(e.stem, FC.FM.part_files(root, e.target, st)[1]) for e in FC.FM.read_contents(root) if e.kind == "facing"]
    return [(c, p) for c, p in out if p.exists()]


def _front_status(text: str) -> tuple[list[str], str, int]:
    """(the front matter's lines, its status, where the text after it starts)."""
    import volmeta as VM
    import yamledit as Y
    m = VM.FM.match(text)
    if not m:
        return [], "", 0
    lines = m.group(1).split("\n") if m.group(1) else []
    e = next((x for x in Y.entries(lines) if x["key"] == "status"), None)
    return lines, (Y.value_of(lines, e) or "").strip() if e else "", m.end()


def stage_counts(root) -> dict:
    """status value -> how many files are at it (a file that names none counts as not started)."""
    out: dict = {}
    for _, p in _stage_files(Path(root)):
        st = _front_status(p.read_text(encoding="utf-8"))[1] or "stub"
        out[st] = out.get(st, 0) + 1
    return out


def stages_info(root) -> dict:
    """What the stages editor needs: the stages with how many files are at each, and the colors."""
    n = stage_counts(root)
    return {"ok": True, "kind": kind_of(root), "stages": [{**s, "n": n.get(s["id"], 0)} for s in stages_of(root)],
            "colors": {k: v[0] for k, v in COLORS.items()}}


def save_stages(root, stages: list, moves: dict | None = None) -> dict:
    """Write stages.yaml, and move the files at a removed stage to the one `moves` names ({old: new}). All through the
    undo journal. A removed stage still in use without a move is refused, and nothing is written."""
    import undo as UN
    import yamledit as Y
    root, moves = Path(root), {str(k): str(v) for k, v in (moves or {}).items()}
    lines, seen, names = ["# The stages, in order: the status value used in the files, then its label, color and who it waits on (me, other, nobody)."], set(), set()
    known = {s["id"]: s for s in stages_of(root)}
    for s in stages or []:
        k = str(s.get("id") or "").strip()
        lab = re.sub(r"\s+", " ", str(s.get("label") or "")).strip()
        if not k:
            continue
        if not re.match(r"^[A-Za-z][\w-]*$", k):
            return {"ok": False, "error": f"“{k}” cannot be a status value (letters, digits, - and _ only, starting with a letter)"}
        lab = lab or (known.get(k) or {}).get("label") or k.replace("-", " ").capitalize()
        if k in seen or lab.lower() in names:
            return {"ok": False, "error": f"“{lab}” is listed twice"}
        seen.add(k)
        names.add(lab.lower())
        base = known.get(k) or {}
        color = s.get("color") if s.get("color") in COLORS else base.get("color") or STAGES.get(k, ("", _EXTRA[len(seen) % len(_EXTRA)]))[1]
        waits = s.get("waits") if s.get("waits") in WAITS else base.get("waits") or STAGES.get(k, ("", "", "nobody"))[2]
        lines.append(f"{k}: {{label: {json.dumps(lab, ensure_ascii=False)}, color: {color}, waits: {waits}}}")
    if len(lines) == 1:
        return {"ok": False, "error": "Keep at least one stage"}
    gone = [k for k in known if k not in seen]
    n = stage_counts(root) if gone else {}
    left = [k for k in gone if n.get(k) and moves.get(k) not in seen]
    if left:
        return {"ok": False, "error": f"Something is still at “{known[left[0]]['label']}”: choose the stage to move it to",
                "inuse": [{"id": k, "label": known[k]["label"], "n": n[k]} for k in left]}
    moved = []
    for cid, p in _stage_files(root) if any(n.get(k) for k in gone) else []:
        text = p.read_text(encoding="utf-8")
        fm, st, end = _front_status(text)
        if (st or "stub") not in gone:
            continue
        head = "---\n" + "\n".join(Y.set_value(fm, "status", moves[st or "stub"])) + "\n---\n" + ("" if end else "\n")
        UN.write(root, p, (head + text[end:]).encode("utf-8"), "moved to another stage (its stage was removed)", cid)
        moved.append(cid)
    if moved:
        import reader as RD
        RD._CACHE.clear()
    uid = UN.write(root, root / STAGES_FILE, ("\n".join(lines) + "\n").encode("utf-8"), "edited the stages", "")
    return {"ok": True, "undo": uid, "moved": moved, "stages": stages_of(root)}


def stage_of(status: str | None, root=None) -> dict:
    """One status value as a stage, also when the project does not list it (an older value keeps its usual name)."""
    k = status or "stub"
    for s in stages_of(root) if root is not None else []:
        if s["id"] == k:
            return s
    b = STAGES.get(k)
    return _entry(k, *b) if b else _entry(k, k.replace("-", " ").capitalize(), "gray", "nobody")


def stage(status: str | None, root=None) -> tuple:
    s = stage_of(status, root)
    return (s["label"], s["dot"], s["bg"], s["fg"])


def _publisher(root: Path) -> str:
    try:
        import yamledit as Y
        tp = P.toc_file(root)
        lines = tp.read_text(encoding="utf-8").split("\n")
        vb = next((x for x in Y.entries(lines) if x["key"] == "volume"), None)
        if vb:
            t = next((x for x in Y.entries(lines, 2, vb["start"] + 1, vb["end"]) if x["key"] == "publisher"), None)
            return (t["value"] or "").strip().strip("\"'") if t else ""
    except Exception:                                      # noqa: BLE001
        pass
    return ""


def data(S, v: dict) -> dict:
    import todo as TD
    root = Path(v["path"])
    rep = TD.report(S, root)
    vol = rep.get("volume") or {}
    td = TD.items(S, v)
    try:
        import seen as SN
        new = SN.all_new(root)
    except Exception:                                      # noqa: BLE001
        new = {}
    rows = []
    for c in rep.get("chapters") or []:
        lab, dot, bg, fg = stage(c.get("status"), root)
        lc = c.get("last_change") or {}
        open_ = sum((c.get(k) or 0) for k in ("review_comments", "highlights", "todos", "unlinked_citations"))
        rows.append({"id": c["id"], "n": c.get("number") or "", "title": TD.dashes(TD._title(c)).split(" · ", 1)[-1], "author": ", ".join(str(a) for a in (c.get("authors") or [])),
                     "status": c.get("status") or "stub", "stage": lab, "dot": dot, "bg": bg, "fg": fg, "words": c.get("words_total") or 0,
                     "length": c.get("length") or "", "kind": c.get("kind") or "", "comments": c.get("review_comments") or 0, "open": open_,
                     "last": (lc.get("by", "").split(" ")[0] + ", " + lc.get("ago", "")) if lc else ("No file yet" if c.get("status") == "missing" else ""),
                     "part": c.get("part") or "", "missing": c.get("status") == "missing", "new": bool(new.get(c["id"]))})
    xs = exchanges(root, rows)
    for r in rows:
        r["x"] = xs.get(r["id"])
    return {"title": vol.get("name") or v["name"], "subtitle": vol.get("subtitle") or "", "publisher": _publisher(root),
            "target": vol.get("target") or [], "rows": rows, "todo": td["items"], "count": td["count"],
            "new": [{"id": cid, "who": ", ".join(p.get("name", "") for p in s.get("people", [])), "count": s.get("count", {})} for cid, s in new.items()],
            "words": sum(r["words"] for r in rows)}


def _day(ts: float) -> str:
    import time
    lt = time.localtime(ts)
    return time.strftime("%-d %b", lt) + ("" if lt.tm_year == time.localtime().tm_year else time.strftime(" %Y", lt))


def exchanges(root: Path, rows: list[dict]) -> dict:
    """Per chapter: who has it, what waits for you, the last exchange, and the one thing to do next."""
    import time
    from datetime import datetime
    try:
        import imports as IM
        log = IM.load_log(root)
    except Exception:                                      # noqa: BLE001
        log = []
    try:
        import send as SD
        slog = SD.load_log(root)
    except Exception:                                      # noqa: BLE001
        slog = []
    out = {}
    for r in rows:
        cid, st = r["id"], r["status"]
        if r["missing"]:
            continue
        ready = [e for e in log if e.get("chapter") == cid and e.get("state") == "ready"]
        came = max((e.get("ts") or 0 for e in log if e.get("chapter") == cid and e.get("state") in ("ready", "applied")), default=0)
        sent = [e for e in slog if e.get("chapter") == cid]
        sent_ts = sent[-1]["ts"] if sent else 0
        snap = root / "sent" / cid
        if not sent_ts and snap.exists():
            names = sorted(f.stem for f in snap.glob("*.md"))
            try:
                sent_ts = datetime.strptime("-".join(names[-1].split("-")[:2]), "%Y%m%d-%H%M%S").timestamp() if names else 0
            except ValueError:
                sent_ts = 0
        sg = stage_of(st, root)
        waits, final = sg["waits"], st == "done" or st == stages_of(root)[-1]["id"]
        who = ("The author" if st == "author-review" else sg["label"] if waits == "other" or (waits == "nobody" and (final or st == "stub")) else "You")
        if waits == "other" and sent_ts:
            who += ", since " + _day(sent_ts)
        wait, act, href = "", "", ""
        if ready:
            wait = "Their file to bring in" if len(ready) == 1 else f"{len(ready)} returned files to bring in"
            act, href = "Bring in", f"/import/review/{ready[-1]['id']}"
        elif waits == "me" or (waits == "nobody" and st in ("in-progress", "ingested")):
            wait = "Your edit pass"
            act, href = "Send to…", f"/layout/{cid}?send=1"
        elif waits == "nobody" and not final and st != "stub":                     # in hand, nothing owed to anyone: not listed unless something waits
            act, href = "Send to…", f"/layout/{cid}?send=1"
        elif waits == "other":
            act, href = "Remind", f"/asks?chapter={cid}"
            if sent_ts and time.time() - sent_ts > 86400 * 21:
                wait = f"No answer for {int((time.time() - sent_ts) // 86400)} days"
        if r.get("new") and not wait:
            wait = "New changes from others"
        last = ""
        if came and came >= sent_ts:
            last = "Came back " + _day(came)
        elif sent_ts:
            last = "Sent " + _day(sent_ts) + (f" (round {sent[-1]['round']})" if sent and sent[-1].get("round") and sent[-1].get("to") == "author" else "")
        out[cid] = {"who": who, "wait": wait, "last": last, "act": act, "href": href, "ready": len(ready)}
    return out


CSS = """
main{max-width:1120px}html.emb .ovh h1{font:600 26px/1.2 'Source Serif 4',Georgia,serif}
.ovh p{margin:4px 0 22px;color:#5E656C}
.sec{display:flex;align-items:baseline;gap:12px;margin:0 0 10px}.sec h2{margin:0;font:600 13px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C}.sec a{margin-left:auto;font-weight:600;text-decoration:none}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;margin-bottom:28px}
.cards a{display:block;text-decoration:none;color:#23272B;background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px}.cards a:hover{border-color:#B9D3DC;box-shadow:0 2px 10px rgba(31,92,115,.08)}
.cards .k{font-size:12px;color:#7A3410;font-weight:600}.cards .k.w{color:#5E656C}.cards .k.n{color:#1D4569}.cards .t1{font-weight:600;margin:2px 0}.cards .d{color:#5E656C}.cards .go{margin-top:8px;color:#1F5C73;font-weight:600}
.chips2{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:12px}
.chips2 button{display:inline-flex;align-items:center;gap:6px;min-height:30px;padding:3px 11px;border-radius:99px;border:1px solid var(--line);background:#fff;color:#23272B;font-weight:400}
main .chips2 button:hover{background:#F6F3EC}main .chips2 button.on{border-color:#1F5C73;background:#DCE9EE}
.dt{width:8px;height:8px;border-radius:50%;display:inline-block;flex:none}
table.ov{min-width:720px}table.ov td{padding:9px 8px;vertical-align:top}table.ov tr.r:hover td{background:#FAF8F3;cursor:pointer}
table.ov .nn{color:#5E656C;text-align:right;width:28px}table.ov .tt{font-weight:600;color:#23272B;text-decoration:none}table.ov .au{font-size:12.5px;color:#5E656C}
.pill{display:inline-flex;font-size:12.5px;padding:1px 9px;border-radius:99px;white-space:nowrap}
.bar{flex:1;height:5px;background:#EEEAE1;border-radius:3px;overflow:hidden;min-width:60px}.bar span{display:block;height:100%}
.rng{font-size:12px;color:#8A4B12}table.ov .wt{color:#7A3410;font-weight:600;white-space:nowrap}table.ov .xa{white-space:nowrap;font-weight:600;text-decoration:none}
table.ov .xd{margin-top:3px;padding:0;border:0;background:none;color:#5E656C;font:400 12px system-ui;text-decoration:underline;cursor:pointer}main table.ov .xd:hover{background:none;color:#23272B}
.xtoast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#23272B;color:#fff;border-radius:8px;padding:8px 12px;display:flex;gap:10px;align-items:center;z-index:50}.xtoast button{background:none;border:0;color:#9FD0E0;font-weight:600;padding:0}.newdot{display:inline-block;font-size:11px;background:#DCE9EE;color:#123E4F;border-radius:99px;padding:0 7px;margin-left:6px;font-weight:400}
"""

JS = r"""
const $=s=>document.querySelector(s);let SEL=null;const VQ=V?('?v='+encodeURIComponent(V)):'';const A=u=>u+(V?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(V):'');
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function open_(id,mode){try{if(parent&&parent.openChapter){parent.openChapter(id,mode||'review');return}}catch(e){}location.href=A('/read/'+encodeURIComponent(id))}
function cards(){const C=$('#cards');C.innerHTML='';const it=D.todo.filter(x=>!x.done&&x.who==='me'&&x.group==='you');
 const pick=[];const kinds=['import','conflict','stage','comment'];kinds.forEach(k=>{const x=it.find(y=>y.kind===k&&!pick.includes(y));if(x&&pick.length<2)pick.push(x)});
 it.forEach(x=>{if(pick.length<2&&!pick.includes(x))pick.push(x)});
 const lab={import:'Returned Word file',conflict:'Changes to settle',stage:'Your turn',comment:'Comment for you',todo:'TODO in the text',citation:'Citations',highlight:'Highlights',manual:'Your to-do',check:'A problem'};
 pick.forEach(x=>{const a=el('a');a.href=x.href||A('/todo');a.target='_self';a.append(el('div','k',lab[x.kind]||'To do'),el('div','t1',x.ch||x.text),el('div','d',x.ch?x.text:x.src),el('div','go',x.action||'Open'));C.append(a)});
 const w=D.todo.filter(x=>x.group==='wait'&&!x.done);if(w.length){const a=el('a');a.href=A('/todo');a.append(el('div','k w','Waiting on others'),el('div','t1',w.map(x=>x.ch||x.text).slice(0,3).join(', ')+(w.length>3?' …':'')),el('div','d',w.length+' item'+(w.length>1?'s':'')+': '+[['author','author reviews'],['missing','missing chapters'],['manual','to-dos for others'],['todo','TODOs in the text']].filter(([k])=>w.some(x=>x.kind===k)).map(k=>k[1]).join(', ')),el('div','go',w.some(x=>x.kind==='author')?'Write a reminder':'Open'));C.append(a)}
 if(D.new.length){const a=el('a');a.href='#';a.onclick=e=>{e.preventDefault();open_(D.new[0].id,'changes')};const t=D.rows.filter(r=>D.new.some(n=>n.id===r.id)).map(r=>(r.n?r.n+' · ':'')+r.title);
  a.append(el('div','k n','New from others'),el('div','t1',t.slice(0,3).join(', ')+(t.length>3?' …':'')),el('div','d','Changed by '+[...new Set(D.new.map(n=>n.who).join(', ').split(', ').filter(Boolean))].join(', ')+' since you last looked'),el('div','go','See what changed'));C.append(a)}
 if(!C.children.length)C.append(el('p','by','Nothing needs you right now.'));
 $('#alltodo').textContent='All '+D.count+' to do'}
function chips(){const B=$('#chips');B.querySelectorAll('button').forEach(b=>b.remove());const seen={};D.rows.forEach(r=>{seen[r.stage]=seen[r.stage]||{n:0,dot:r.dot};seen[r.stage].n++});
 Object.entries(seen).forEach(([k,o])=>{const b=el('button',SEL===k?'on':'');b.type='button';b.setAttribute('aria-pressed',SEL===k);const d=el('span','dt');d.style.background=o.dot;b.append(d,k+' ');b.append(el('b',null,o.n));b.onclick=()=>{SEL=SEL===k?null:k;draw()};B.insertBefore(b,$('#words'))})}
function table(){const T=$('#rows');T.innerHTML='';const lo=(D.target||[])[0],hi=(D.target||[])[1];
 D.rows.filter(r=>!SEL||r.stage===SEL).forEach(r=>{const tr=el('tr','r');tr.onclick=e=>{if(!e.target.closest('a'))open_(r.id,'review')};
  const n=el('td','nn',r.n);const t=el('td');const a=el('a','tt',r.title);a.href='#';a.onclick=e=>{e.preventDefault();open_(r.id,'review')};t.append(a);if(r.new)t.append(el('span','newdot','new from others'));if(r.author)t.append(el('div','au',r.author));
  const s=el('td');const p=el('span','pill',r.stage);p.style.background=r.bg;p.style.color=r.fg;s.append(p);
  const w=el('td');const row=el('div');row.style.cssText='display:flex;align-items:center;gap:8px';const ww=el('span',null,r.words?r.words.toLocaleString('en-US'):'—');ww.style.cssText='font-variant-numeric:tabular-nums;width:52px';
  const bar=el('span','bar');const f=el('span');const off=r.length==='under'||r.length==='over';f.style.width=Math.min(100,Math.round(r.words/((hi||9000)*1.05)*100))+'%';f.style.background=off?'#D9A520':'#5E9CB0';bar.append(f);row.append(ww,bar);w.append(row);
  if(off)w.append(el('div','rng',r.length==='under'?'under '+(lo||0).toLocaleString('en-US'):'over '+(hi||0).toLocaleString('en-US')));
  const o=el('td',null,r.open?'':'—');if(r.open){const x=el('a','opn',r.open+' open'),n=r.comments,only=n===r.open;x.href=A(only?'/read/'+encodeURIComponent(r.id)+'?cm=1':'/issues?chapter='+encodeURIComponent(r.id));x.target='_self';
   x.title=only?(n===1?'Show the open comment in the text':'Show the open comments in the text'):'List them'+(n?': '+n+' comment'+(n>1?'s':'')+' and '+(r.open-n)+' other':'');o.append(x)}const l=el('td','au',r.last);
  tr.append(n,t,s,w,o,l);T.append(tr)})}
function xtable(){const T=$('#xrows');T.innerHTML='';const rs=D.rows.filter(r=>r.x&&(r.x.wait||r.x.who.startsWith('The author')));
 $('#xsec').style.display=rs.length?'':'none';
 rs.sort((a,b)=>(b.x.wait?1:0)-(a.x.wait?1:0)).forEach(r=>{const tr=el('tr','r');tr.onclick=e=>{if(!e.target.closest('a'))open_(r.id,'review')};
  const t=el('td');const a=el('a','tt',(r.n?r.n+' · ':'')+r.title);a.href='#';a.onclick=e=>{e.preventDefault();open_(r.id,'review')};t.append(a);if(r.author)t.append(el('div','au',r.author));
  const w=el('td',r.x.wait?'wt':'au',r.x.wait||'—');if(r.x.ready){const d=el('button','xd','No longer needed');d.type='button';d.title='Set the returned file aside: it stays in the Import list, and Undo brings it back';d.onclick=e=>{e.stopPropagation();dismiss(r)};w.append(el('br'),d)}const act=el('td');if(r.x.act){const b=el('a','xa',r.x.act+' →');b.href=A(r.x.href);b.target='_self';act.append(b)}
  tr.append(t,el('td',null,r.x.who),w,el('td','au',r.x.last||'—'),act);T.append(tr)})}
async function post(u,d){const b=new URLSearchParams(Object.assign({token:TK},d));return (await fetch(A(u),{method:'POST',body:b})).json()}
async function reload(){D=window.D=await (await fetch(A('/overview/data'))).json();cards();xtable();draw()}
async function dismiss(r){const j=await post('/import/dismiss',{chapter:r.id});if(!j.ok)return;await reload();
 const t=el('div','xtoast');t.append(el('span',null,'Set aside: '+r.title+' '));const u=el('button',null,'Undo');u.type='button';u.onclick=async()=>{await post('/import/dismiss',{undo:'1',ids:j.ids.join(',')});t.remove();reload()};t.append(u);
 document.body.append(t);setTimeout(()=>t.remove(),8000)}
function draw(){chips();table()}
fetch(A('/overview/data')).then(r=>r.json()).then(j=>{window.D=j;cards();xtable();draw()});
"""


def page(S, v: dict) -> bytes:
    import todo as TD
    root = Path(v["path"])
    rep = TD.report(S, root)
    vol = rep.get("volume") or {}
    pub = _publisher(root)
    tg = vol.get("target") or []
    sub = " · ".join(x for x in (pub, f"chapters aim for {tg[0]:,}–{tg[1]:,} words" if len(tg) == 2 and tg[0] and tg[1] else "") if x)
    vname = "" if S.ROOT_OVERRIDE else v["name"]
    facing = P.is_facing(root)
    if facing:
        import facing as FC
    body = (f"<style>{CSS}</style><div class=ovh><h1>{S.e(vol.get('name') or v['name'])}</h1><p>{S.e(vol.get('subtitle') or '')}{' · ' if vol.get('subtitle') and sub else ''}{S.e(sub)}</p></div>"
            "<div class=sec><h2>Needs you</h2><a href='/todo" + (f"?v={S.e(vname)}" if vname else "") + "' id=alltodo>To do</a></div><div class=cards id=cards><p class=by>Looking…</p></div>"
            "<div id=xsec style='display:none'><div class=sec><h2>Exchanges</h2></div><div style='overflow-x:auto;margin-bottom:28px'><table class=ov><thead><tr><th>Chapter</th><th>Who has it</th><th>Waiting for you</th><th>Last exchange</th><th></th></tr></thead><tbody id=xrows></tbody></table></div></div>"
            + (FC.overview_html(S, v) + "<table hidden><tbody id=rows></tbody></table><span id=chips hidden></span>" if facing else
            "<div class=chips2 id=chips><h2 style='margin:0 8px 0 0;font:600 13px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C'>Chapters</h2>"
            f"<span id=words style='margin-left:auto;color:#5E656C'>{sum(c.get('words_total') or 0 for c in rep.get('chapters') or []):,} words in all</span>"
            f"<a href='/toc{'?v=' + S.e(vname) if vname else ''}' style='margin-left:14px;font-size:13px;text-decoration:none' title='Parts, the order of the chapters, titles and short titles'>Edit contents</a></div>"
            "<div style='overflow-x:auto'><table class=ov><thead><tr><th></th><th>Chapter</th><th>Stage</th><th style='width:170px'>Words</th><th>Open</th><th>Last change</th></tr></thead><tbody id=rows></tbody></table></div>")
            + f"<script>const V={json.dumps(vname)},TK={json.dumps(S.TOKEN)};{JS}</script>")
    return S.page("Overview", body)
