"""changesbar.py --- the "Compare … with …" strip at the top of Changes mode.

Changes mode shows one of two existing pages: the changes view (the chapter now against an earlier version, drawn as
a document with insertions and deletions: reader.changes_page) or the review of a returned Word file (one card per
change to accept or leave out: imports.review_page). The strip above both says what is compared and switches:

  newer:  the chapter now  |  each returned Word file still to bring in
  older:  last time you looked | what was last sent | the last recorded version | a saved version (Git)

For the chapter now there is also a button that makes a Word file with those changes tracked. Picking a returned file opens its review (its own baseline is the older side); anything else opens the changes view.
"""
from __future__ import annotations

import html
import json
import time
from pathlib import Path

import paths as P
import tracked as TK


def _git_versions(root: Path, cid: str, n: int = 10) -> list[tuple[str, str]]:
    import seen as SN
    if not SN.is_git(root):
        return []
    r = SN._git(root, ["log", f"-{n}", "--format=%h\x1f%an\x1f%at\x1f%s", "--", P.chapter_rel(root, cid)])
    out = []
    for ln in r.stdout.splitlines():
        a = ln.split("\x1f")
        if len(a) == 4:
            when = time.strftime("%-d %b %Y", time.localtime(int(a[2] or 0)))
            msg = a[3] if len(a[3]) <= 48 else a[3][:46] + "…"
            out.append((a[0], f"Saved version, {when} ({a[1]}: {msg})"))
    return out


def options(S, v: dict, cid: str) -> dict:
    import imports as IM
    import seen as SN
    root = Path(v["path"])
    newer = [("now", "The paper now" if P.is_paper(root) else "The chapter now", "")]
    for e in reversed(IM.load_log(root)):
        if e.get("chapter") == cid and e.get("state") in ("ready", "running"):
            when = time.strftime("%-d %b", time.localtime(e.get("ts") or 0))
            newer.append((f"imp:{e['id']}", f"{e['file']}, returned {when}", f"/import/review/{e['id']}"))
    older = []
    if SN.text_at(root, cid):
        older.append(("seen", "Last time you looked"))
    d = root / "sent" / cid
    snaps = sorted(d.glob("*.md")) if d.exists() else []
    if snaps:
        p = snaps[-1].stem.split("-")
        when = f"{int(p[0][6:8])} {time.strftime('%b', time.strptime(p[0][4:6], '%m'))} {p[0][:4]}" if p and len(p[0]) >= 8 and p[0][:8].isdigit() else snaps[-1].stem
        older.append(("sent", f"What was last sent, {when}"))
    if (P.baselines_dir(root) / f"{cid}.md").exists():
        older.append(("baseline", "The last recorded version"))
    older += [(f"git:{h}", lab) for h, lab in _git_versions(root, cid)]
    return {"newer": newer, "older": older}


# a Word file of the text now with the changes since the older version as tracked changes (send.changes, tracked.py)
WORD = ("<button type=button id=cmpword style='margin-left:auto;font:inherit;border:1px solid #D6CFC0;border-radius:7px;padding:5px 11px;background:#fff;color:#23272B;cursor:pointer' "
        "title='A Word file of the text as it is now, with what changed since the older version as tracked changes. It has no comments in it.'>Word with tracked changes</button>"
        "<div id=cmpout role=status style='flex:1 0 100%;font-size:13px;color:#4A5158;text-align:right' hidden></div>")
WORD_JS = r"""
const b=document.getElementById('cmpword'),out=document.getElementById('cmpout');if(!b)return;const u=x=>x+(V?(x.includes('?')?'&':'?')+'v='+encodeURIComponent(V):'');
const say=t=>{out.hidden=false;document.getElementById('cmpbar').classList.add('said');out.textContent=t},post=async(p,d)=>(await fetch(u(p),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:T,v:V},d))})).json();
b.onclick=async()=>{b.disabled=true;say('Making the Word file…');try{const j=await post('/send/changes',{chapter:C,since:document.getElementById('cmpold').value});if(!j.ok)throw new Error(j.error||'could not start');
 for(let t=Date.now();;){await new Promise(r=>setTimeout(r,700));const s=await (await fetch(u('/api/job/'+j.job))).json();if(s.status==='running'){say('Making the Word file… '+Math.round((Date.now()-t)/1000)+' s');continue}
  if(s.status!=='done'){say('The file could not be made. ');const a=document.createElement('a');a.href=u('/job/'+j.job);a.textContent='See what happened';out.append(a);return}break}
 say('Marking the changes…');const r=await trackedCompare(j.compare,C,T,u,j.stem),f=r.export||r.output;
 try{Object.keys(localStorage).filter(k=>k.startsWith('ve-trk:')&&k.endsWith(':'+C)).forEach(k=>localStorage.removeItem(k))}catch(e){}   // Layout's own file of this kind was replaced
 say((r.note?r.note+' ':'')+'Saved as '+f+' ');[['Open','/layout/open'],['Show in Finder','/reveal']].forEach(([t,p])=>{const a=document.createElement('a');a.href='#';a.textContent=t;a.style.marginLeft='10px';a.onclick=async e=>{e.preventDefault();const k=await post(p,{p:f});if(k&&k.ok===false)say(k.error)};out.append(a)})
}catch(e){say('The file could not be made ('+(e&&e.message||e)+').')}finally{b.disabled=false}};
"""


def bar(S, v: dict, cid: str, newer: str, older: str) -> str:
    o = options(S, v, cid)
    vq = "" if S.ROOT_OVERRIDE else v["name"]
    e = html.escape
    nopts = "".join(f"<option value='{e(k)}' data-u='{e(u)}'{' selected' if k == newer else ''}>{e(lab)}</option>" for k, lab, u in o["newer"])
    oopts = "".join(f"<option value='{e(k)}'{' selected' if k == older else ''}>{e(lab)}</option>" for k, lab in o["older"])
    if older and older not in [k for k, _ in o["older"]]:
        oopts = f"<option value='{e(older)}' selected>{e(older)}</option>" + oopts
    imp = newer.startswith("imp:")
    return ("<div id=cmpbar style='display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:10px 22px;background:#fff;border-bottom:1px solid #E3DED3;"
            "font:14px/1.4 -apple-system,system-ui,sans-serif;color:#23272B'>"
            "<span style='color:#5E656C'>Compare</span>"
            f"<select id=cmpnew aria-label='Newer version' style='font:inherit;border:1px solid #D6CFC0;border-radius:7px;padding:5px 8px;background:#fff;max-width:340px'>{nopts}</select>"
            "<span style='color:#5E656C'>with</span>"
            + (f"<span style='color:#3B434B'>what it was compared with when it was brought in</span>" if imp else
               f"<select id=cmpold aria-label='Older version' style='font:inherit;border:1px solid #D6CFC0;border-radius:7px;padding:5px 8px;background:#fff;max-width:380px'>{oopts or '<option>nothing to compare with yet</option>'}</select>")
            + (WORD if newer == "now" and older else "") + "</div><style>html.emb #cmpbar~.bar>b,html.emb #cmpbar~.bar>b+span{display:none}</style>"
            f"<script>(function(){{const C={json.dumps(cid)},V={json.dumps(vq)};const q=u=>u+(V?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(V):'');"
            "const n=document.getElementById('cmpnew'),o=document.getElementById('cmpold');"
            # comparing takes a moment (pandoc runs twice): a spinner by the menus and the page dimmed until the new one comes
            "function busy(){const p=(o||n).parentNode;if(!document.getElementById('cmpbusy')){const st=document.createElement('style');"
            "st.textContent='#cmpbusy{display:inline-flex;align-items:center;gap:7px;font:13px system-ui;color:#5B636B;margin-left:8px}#cmpbusy i{width:13px;height:13px;border:2px solid #C9D6DC;border-top-color:#1F5C73;border-radius:50%;animation:cmpspin .7s linear infinite}@keyframes cmpspin{to{transform:rotate(360deg)}}body.cmpwait #sheet,body.cmpwait #wrap{opacity:.45;transition:opacity .2s;pointer-events:none}';"
            "document.head.append(st);const b=document.createElement('span');b.id='cmpbusy';b.setAttribute('role','status');b.innerHTML='<i></i>Comparing…';p.append(b)}"
            "document.body.classList.add('cmpwait');n.disabled=true;if(o)o.disabled=true}"
            "addEventListener('pageshow',e=>{if(e.persisted){document.body.classList.remove('cmpwait');n.disabled=false;if(o)o.disabled=false;const b=document.getElementById('cmpbusy');b&&b.remove()}});"
            "function go(){const opt=n.options[n.selectedIndex];if(opt.dataset.u){busy();location.href=q(opt.dataset.u);return}"
            "if(o&&o.value){busy();location.href=q('/changes/'+encodeURIComponent(C)+'?since='+encodeURIComponent(o.value))}}"
            "n.onchange=go;if(o)o.onchange=go})()</script>"
            + (f"<script>{TK.JS}(function(){{const C={json.dumps(cid)},V={json.dumps(vq)},T={json.dumps(S.TOKEN)};{WORD_JS}}})()</script>" if newer == "now" and older else ""))


def inject(page: bytes, strip: str) -> bytes:
    """Put the strip at the top of a page: an app page (<main>) or the reader's own (its bar)."""
    s = page.decode("utf-8")
    for mark in ('<div class="bar">', "<main>"):
        i = s.find(mark)
        if i >= 0:
            if mark == "<main>":
                i += len(mark)
            return (s[:i] + strip + s[i:]).encode("utf-8")
    return page
