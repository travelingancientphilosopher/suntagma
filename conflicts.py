"""conflicts.py --- the page that settles what two people both changed.

Where two people changed the very same words (or one deleted what the other edited) the merge leaves
    <<<<<<< yours
    ...the paragraph as you have it...
    =======
    ...the paragraph as the other person has it...
    >>>>>>> others
in the chapter file (Git's own markers, `ours`/`theirs`/`HEAD`, are understood too). This page shows each such place with the
two versions side by side, the differing words marked, and lets you keep yours, keep theirs, keep both, or write the text
yourself. When the last conflict of a file is settled the file is marked as resolved for Git, and when that was the last
file of a half-done sync (rebase) or merge, the sync is continued. "Give up this sync" goes back to before it.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import re
from pathlib import Path

import paths as P

import reviewunits as RU
import undo as UN

MARK = re.compile(r"(?ms)^<{7}(?P<la>[^\n]*)\n(?P<a>.*?)^(?:\|{7}[^\n]*\n(?P<base>.*?))?={7}[ \t]*\n(?P<b>.*?)^>{7}(?P<lb>[^\n]*)(?:\n|\Z)")


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def find(raw: str) -> list[dict]:
    out = []
    for k, m in enumerate(MARK.finditer(raw)):
        out.append({"k": k, "start": m.start(), "end": m.end(), "la": m["la"].strip(), "lb": m["lb"].strip(),
                    "a": m["a"].strip("\n"), "b": m["b"].strip("\n"), "base": (m["base"] or "").strip("\n")})
    return out


def counts(root: Path) -> dict[str, int]:
    out = {}
    for p in P.chapter_files(Path(root)):
        try:
            t = p.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "<<<<<<<" in t:
            n = len(find(t))
            if n:
                out[p.stem] = n
    return out


# ------------------------------------------------------------------------------------------------ Git state ---

def _git(root: Path, args: list[str]):
    import volume as V
    return V.git(args, root)


def state(root: Path) -> str:
    """"rebase" | "merge" | "" -- a half-done sync, a half-done merge, or neither."""
    g = Path(root) / ".git"
    if (g / "rebase-merge").exists() or (g / "rebase-apply").exists():
        return "rebase"
    if (g / "MERGE_HEAD").exists():
        return "merge"
    return ""


def unmerged(root: Path) -> list[str]:
    if not (Path(root) / ".git").exists():
        return []
    return _git(root, ["diff", "--name-only", "--diff-filter=U"]).stdout.split()


def who_are_others(root: Path, cid: str) -> str:
    """The name of whoever last changed this chapter on the other side (best effort)."""
    g = Path(root) / ".git"
    try:
        if state(root) == "rebase":
            d = g / "rebase-merge" if (g / "rebase-merge").exists() else g / "rebase-apply"
            onto = (d / "onto").read_text().strip() if (d / "onto").exists() else ""
        else:
            onto = (g / "MERGE_HEAD").read_text().strip() if (g / "MERGE_HEAD").exists() else ""
        if onto:
            return _git(root, ["log", "-1", "--format=%an", onto, "--", P.chapter_rel(root, cid)]).stdout.strip()
    except OSError:
        pass
    return ""


def which_side(label: str, rebase: bool) -> str:
    """"yours" | "others" | "" for a marker label. During a sync (a rebase) Git's `ours` is the other people's text."""
    t = label.strip().lower()
    if t == "yours":
        return "yours"
    if t == "others":
        return "others"
    if t in ("ours", "head"):
        return "others" if rebase else "yours"
    if t in ("theirs",):
        return "yours" if rebase else "others"
    return ""


# ------------------------------------------------------------------------------------------------ resolving ---

def apply(raw: str, decisions: dict[int, tuple[str, str]]) -> str:
    """decisions: conflict number -> ("a"|"b"|"both"|"none"|"custom", text). Conflicts without a decision stay."""
    cs = find(raw)
    for c in reversed(cs):
        d = decisions.get(c["k"])
        if not d:
            continue
        how, custom = d
        if how == "a":
            new = c["a"]
        elif how == "b":
            new = c["b"]
        elif how == "both":
            new = c["a"] if c["a"] == c["b"] else (c["a"] + "\n\n" + c["b"]).strip("\n")
        elif how == "custom":
            new = custom.replace("\r\n", "\n").strip("\n")
        else:
            new = ""
        before, after = raw[:c["start"]], raw[c["end"]:]
        if new:
            rep = new + "\n"
        else:
            rep = ""
            if before.endswith("\n\n") and after.startswith("\n"):
                after = after.lstrip("\n")
        raw = before + rep + after
    return raw


def finish(root: Path, cid: str) -> list[str]:
    """After a chapter file is free of markers: tell Git, and carry on a half-done sync when nothing is left. -> messages."""
    root = Path(root)
    msgs: list[str] = []
    if not (root / ".git").exists():
        return msgs
    if P.chapter_rel(root, cid) in unmerged(root):
        r = _git(root, ["add", "--", P.chapter_rel(root, cid)])
        if r.returncode:
            return [f"Git could not mark the file as resolved: {(r.stderr or r.stdout).strip()[-200:]}"]
    st = state(root)
    if unmerged(root):
        return msgs
    if st == "rebase":
        r = _git(root, ["-c", "core.editor=true", "rebase", "--continue"])
        out = (r.stdout + r.stderr).strip()
        if r.returncode and unmerged(root):
            msgs.append("The sync went on to the next change and found more to settle.")
        elif r.returncode:
            msgs.append("Git could not continue the sync: " + out[-300:])
        else:
            msgs.append("The sync is finished on your computer. Press Sync on the Chapters page to share your changes.")
    elif st == "merge":
        r = _git(root, ["-c", "core.editor=true", "commit", "--no-edit"])
        msgs.append("The merge is saved." if r.returncode == 0 else "Git could not save the merge: " + (r.stderr or r.stdout).strip()[-300:])
    return msgs


def give_up(root: Path) -> str:
    st = state(root)
    if st == "rebase":
        r = _git(root, ["rebase", "--abort"])
    elif st == "merge":
        r = _git(root, ["merge", "--abort"])
    else:
        return "Nothing is half-done."
    return ("Gone back to before the sync. Your own changes are kept." if r.returncode == 0
            else "Git could not go back: " + (r.stderr or r.stdout).strip()[-300:])


# ------------------------------------------------------------------------------------------------ the page ---

CSS = """
.cf{background:#fff;border:1px solid #E4DFD5;border-radius:10px;margin:14px 0;padding:12px 16px;max-width:1040px}
.cf .ctx{color:#5B636B;font:13px/1.4 system-ui;margin-bottom:8px}
.cf .cols{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:800px){.cf .cols{grid-template-columns:1fr}}
.cf .col{border:1px solid #E4DFD5;border-radius:8px;padding:8px 12px;background:#FCFBF8}
.cf .col h3{margin:0 0 4px;font:600 12px system-ui;text-transform:uppercase;letter-spacing:.05em;color:#5B636B}
.cf .tx{font:16px/1.55 Georgia,serif;white-space:pre-wrap;word-break:break-word}
.cf .col.you{border-top:3px solid #1F5C73}.cf .col.oth{border-top:3px solid #B5651D}
.cf .you mark{background:#CFE6EE}.cf .oth mark{background:#F6D9B8}
.cf .pick{display:flex;gap:6px 18px;flex-wrap:wrap;margin-top:10px;font:14px system-ui;align-items:center}
.cf textarea{display:none;width:100%;min-height:120px;margin-top:8px;font:15px/1.5 Georgia,serif;border:1px solid #CFC8B8;border-radius:6px;padding:8px}
.cf.edit textarea{display:block}
.fix{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:14px 0}
"""


def _marked(a: str, b: str) -> tuple[str, str]:
    ta, tb = RU._tokens(a), RU._tokens(b)
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    ha, hb = [], []
    e = html.escape
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        sa, sb = "".join(ta[i1:i2]), "".join(tb[j1:j2])
        if tag == "equal":
            ha.append(e(sa)); hb.append(e(sb))
        else:
            if sa.strip():
                ha.append(f"<mark>{e(sa)}</mark>")
            else:
                ha.append(e(sa))
            if sb.strip():
                hb.append(f"<mark>{e(sb)}</mark>")
            else:
                hb.append(e(sb))
    return "".join(ha), "".join(hb)


def _context(raw: str, start: int) -> str:
    B = RU.parse_blocks(raw[:start])
    for b in reversed(B):
        if b.body.strip() and RU._cls(b.body) in ("text", "heading"):
            import anchors as AN
            w = re.sub(r"\s+", " ", AN.plain(b.body)).strip()
            return ("… " if len(w) > 140 else "") + w[-140:]
    return ""


def page(S, v: dict, q: dict) -> tuple[int, bytes]:
    root = Path(v["path"])
    e = S.e
    qs = "?v=" + e(v["name"])
    cnt = counts(root)
    st = state(root)
    other_files = [f for f in unmerged(root) if not (P.cid_of(root, f) in cnt)]
    nav = S.nav(v, "conflicts")
    if not cnt and not other_files and not st:
        return 200, S.page("Conflicts", nav + "<h1>Nothing to settle</h1><p class=ok>No chapter has conflicting changes right now.</p>"
                                              f"<p><a href='/{qs}'>← Chapters</a></p>")
    want = (q.get("chapter") or [""])[0]
    cid = want if want in cnt else (next(iter(cnt), ""))
    body = [nav, "<h1>Changes to settle</h1>"]
    if st:
        body.append("<p class=warn>A " + ("sync" if st == "rebase" else "merge") + " is half-done because of the places below. "
                    "Settle them and it carries on by itself.</p>")
    else:
        body.append("<p class=sub>These places hold two versions of the same passage. Choose what stays.</p>")
    if len(cnt) > 1:
        body.append("<div class=chips>" + "".join(
            (f"<b class=chip>{e(c)} ({n})</b>" if c == cid else f"<a class=chip href='/conflicts{qs}&chapter={e(c)}' style='text-decoration:none'>{e(c)} ({n})</a>")
            for c, n in cnt.items()) + "</div>")
    if cid:
        raw = (P.chapter_file(root, cid)).read_bytes().decode("utf-8")
        cs = find(raw)
        rebase = st == "rebase"
        others = who_are_others(root, cid)
        cards = []
        for c in cs:
            sa, sb = which_side(c["la"], rebase), which_side(c["lb"], rebase)
            name = lambda s, lab: ("Your version" if s == "yours" else ("Their version" + (f" ({e(others)})" if others else "")) if s == "others" else e(lab or "version"))  # noqa: E731
            ha, hb = _marked(c["a"], c["b"])
            ctx = _context(raw, c["start"])
            k = c["k"]
            only = "" if c["a"] and c["b"] else "<span class=by> (deleted on one side)</span>"
            cards.append(
                f"<div class=cf id=c{k}><div class=ctx>{('After: “' + e(ctx) + '”') if ctx else 'At the start of the chapter'}{only}</div>"
                f"<div class=cols><div class='col {'you' if sa == 'yours' else 'oth' if sa == 'others' else ''}'><h3>{name(sa, c['la'])}</h3><div class=tx>{ha or '<i>(nothing)</i>'}</div></div>"
                f"<div class='col {'you' if sb == 'yours' else 'oth' if sb == 'others' else ''}'><h3>{name(sb, c['lb'])}</h3><div class=tx>{hb or '<i>(nothing)</i>'}</div></div></div>"
                f"<div class=pick><label><input type=radio name=d{k} value=a> keep {('yours' if sa == 'yours' else 'theirs' if sa == 'others' else 'the left one')}</label>"
                f"<label><input type=radio name=d{k} value=b> keep {('yours' if sb == 'yours' else 'theirs' if sb == 'others' else 'the right one')}</label>"
                f"<label><input type=radio name=d{k} value=both> keep both</label>"
                f"<label><input type=radio name=d{k} value=custom> write it myself</label>"
                f"<label><input type=radio name=d{k} value=none> keep neither</label></div>"
                f"<textarea name=t{k}>{e((c['a'] + chr(10) * 2 + c['b']).strip(chr(10)) if c['a'] != c['b'] else c['a'])}</textarea></div>")
        body.append(
            f"<form method=post action='/conflicts/resolve{qs}' id=cf><input type=hidden name=token value='{S.TOKEN}'>"
            f"<input type=hidden name=chapter value='{e(cid)}'><input type=hidden name=sig value='{md5(raw)}'>"
            f"<div class=fix><b>{e(cid)}</b> <span class=by>{len(cs)} place{'s' if len(cs) != 1 else ''}</span>"
            "<button type=button class=alt id=allyours>Keep yours everywhere</button><button type=button class=alt id=allothers>Keep theirs everywhere</button>"
            f"<a href='/read/{e(cid)}{qs}&force=1' target=_blank>Read the whole chapter</a></div>"
            + "".join(cards) +
            "<div class=fix><button>Settle the ones I chose</button><span class=by>Places you leave unchosen stay as they are.</span></div></form>")
    if other_files:
        body.append("<p class=warn>Other files also have conflicts and have to be settled outside this app: "
                    + ", ".join(f"<span class=mono>{e(f)}</span>" for f in other_files) + "</p>")
    if st:
        body.append(f"<form method=post action='/conflicts/abort{qs}' onsubmit=\"return ask2(this,'Go back to before the sync? Your own changes are kept.')\">"
                    f"<input type=hidden name=token value='{S.TOKEN}'><button class=alt>Give up this sync and go back to before it</button></form>")
    js = ("<script>const f=document.getElementById('cf');if(f){f.addEventListener('change',ev=>{const r=ev.target;if(r.type!=='radio')return;"
          "r.closest('.cf').classList.toggle('edit',r.value==='custom')});"
          "const all=(side)=>{[...f.querySelectorAll('.cf')].forEach(c=>{const cols=[...c.querySelectorAll('.col')];const i=cols.findIndex(x=>x.classList.contains(side));"
          "if(i<0)return;const r=c.querySelector('input[value='+(i?'b':'a')+']');if(r){r.checked=true;r.dispatchEvent(new Event('change',{bubbles:true}))}})};"
          "document.getElementById('allyours').onclick=()=>all('you');document.getElementById('allothers').onclick=()=>all('oth')}</script>")
    return 200, S.page("Conflicts", f"<style>{CSS}</style>" + "".join(body) + js)


def resolve(S, v: dict, form: dict) -> bytes:
    root = Path(v["path"])
    e = S.e
    qs = "?v=" + e(v["name"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    p = P.chapter_file(root, cid)
    back = f"<p><a href='/conflicts{qs}'>← Changes to settle</a> · <a href='/{qs}'>Chapters</a></p>"
    if not S.ID_RE.match(cid) or not p.exists():
        return S.page("Conflicts", back + "<h1>No such chapter</h1>")
    raw = p.read_bytes().decode("utf-8")
    if md5(raw) != g("sig"):
        return S.page("Conflicts", back + "<h1>Not saved</h1><p class=warn>The chapter changed since the page was drawn. Open the page again.</p>")
    dec = {}
    for c in find(raw):
        how = g(f"d{c['k']}")
        if how in ("a", "b", "both", "none", "custom"):
            dec[c["k"]] = (how, g(f"t{c['k']}"))
    if not dec:
        return S.page("Conflicts", back + "<h1>Nothing chosen</h1><p>Choose for at least one place, then press the button.</p>")
    new = apply(raw, dec)
    uid = UN.write(root, p, new.encode("utf-8"), f"settled {len(dec)} conflicting place(s) in {cid}", cid)
    import reader as RD
    RD._CACHE.clear()
    left = len(find(new))
    msgs = finish(root, cid) if not left else []
    more = counts(root)
    items = [f"<p class=ok>Saved {len(dec)} choice{'s' if len(dec) != 1 else ''} in {e(cid)}."
             + (f" {left} place{'s' if left != 1 else ''} in this chapter still to settle." if left else " This chapter is settled.") + "</p>"]
    items += [f"<p class=warn>{e(m)}</p>" if "could not" in m or "more to settle" in m else f"<p class=ok>{e(m)}</p>" for m in msgs]
    nxt = (f"<p><a href='/conflicts{qs}'>Continue with the next ({sum(more.values())} place{'s' if sum(more.values()) != 1 else ''} left)</a></p>" if more else
           f"<p><a href='/read/{e(cid)}{qs}'>Read the chapter</a> · <a href='/{qs}'>Back to the chapters</a></p>")
    undo = (f"<form method=post action='/undo/do{qs}' style='margin-top:10px'><input type=hidden name=token value='{S.TOKEN}'>"
            f"<input type=hidden name=id value='{e(uid)}'><button class=alt>Undo this</button></form>") if uid and not msgs else ""
    return S.page("Conflicts", back + "<h1>Settled</h1>" + "".join(items) + nxt + undo)


def abort(S, v: dict, form: dict) -> bytes:
    msg = give_up(Path(v["path"]))
    import reader as RD
    RD._CACHE.clear()
    qs = "?v=" + S.e(v["name"])
    return S.page("Conflicts", f"<h1>Sync given up</h1><p class=ok>{S.e(msg)}</p><p><a href='/{qs}'>← Chapters</a></p>")
