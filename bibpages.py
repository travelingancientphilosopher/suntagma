"""bibpages.py --- the bibliography workbench pages of the app (imported by server.py).

    /bib                      the entries, with what needs doing in one line above them (cited works with no entry, drafts to check)
    /bib/new?chapter=&cite=   add an entry: paste the reference, get a draft, correct it, preview how it prints, save
    /bib/entry?key=           correct one entry (and, once checked, drop its AUTO-GENERATED flag)

All reading and writing of bib/volume.bib goes through the volume's own scripts/bibliography/bibfile.py (validated,
atomic, with a backup in build/bib-backups/). A chapter is changed only when you press "Apply" on the re-link step,
and its earlier text is copied to build/bib-backups/chapters/ first.
"""
from __future__ import annotations

import json
import re
import shutil
import datetime
from pathlib import Path

import paths as P

BIBF = "scripts/bibliography/bibfile.py"
LINK = "scripts/bibliography/link_citations.py"
AUTO_FIELD = re.compile(r"\n[ \t]*annote\s*=\s*\{AUTO-GENERATED[^{}]*\},?[ \t]*(?=\n)")

CSS = """
.tabs{display:flex;gap:14px;margin:0 0 18px;font-size:14px}.tabs a{text-decoration:none;padding:3px 0}.tabs b{border-bottom:2px solid #1F5C73}
h2{font:600 19px/1.3 'Source Serif 4',Georgia,serif;margin:30px 0 8px}
.item{display:flex;justify-content:space-between;gap:16px;padding:7px 12px;background:#fff;border:1px solid #E4DFD5;border-top:0}
.item:first-of-type{border-top:1px solid #E4DFD5;border-radius:8px 8px 0 0}.item:last-child{border-radius:0 0 8px 8px}
.item small{color:#5B636B}
.chapter-h{font-weight:600;font-size:14px;margin:18px 0 6px}
textarea{width:100%;font:13.5px/1.5 ui-monospace,Menlo,monospace;padding:10px;border:1px solid #CFC8B8;border-radius:8px;background:#fff}
textarea.ref{font:15px/1.5 inherit;min-height:84px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:10px 0}
button.alt{background:#fff;color:#1F5C73;border:1px solid #1F5C73}button.alt:hover{background:#EAF2F5}
.rendered{background:#fff;border:1px solid #E4DFD5;border-radius:8px;padding:12px 16px;font:16px/1.55 'Source Serif 4',Georgia,serif;min-height:48px}
.warn{background:#FBF0D3;color:#6B4E08;padding:8px 12px;border-radius:8px;font-size:14px}
.ok{background:#DDEEDD;color:#1B4F26;padding:8px 12px;border-radius:8px}
.mono{font-family:ui-monospace,Menlo,monospace;font-size:13px}
"""


def _bibf(S, root: Path, *args, stdin: str | None = None) -> dict:
    r = S.run_script(root, [BIBF, "--json", *args], input=stdin)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"ok": False, "error": (r.stderr.strip() or r.stdout.strip() or "the bibliography script gave no answer").splitlines()[-1]}


def current_csl(root: Path) -> str:
    try:
        m = re.search(r"^csl:\s*(\S+)", (root / "project.yaml").read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    return m.group(1).strip("'\"") if m else "style/harvard-cite-them-right.csl"


def _tabs(S, v, here: str) -> str:
    return S.nav(v, "bib")


def _page(S, v, title: str, body: str, here: str = "bib") -> bytes:
    return S.page(title, f"<style>{CSS}</style>" + _tabs(S, v, here) + body)


# ------------------------------------------------------------------------------------------ overview ---

PAGE_CSS = """
[hidden]{display:none!important}
#attn{margin:8px 0 0;font-size:14.5px}#attn:empty{display:none}#attn i{font-style:normal;color:#A9A291;margin:0 9px}
#attn button{background:none;border:0;padding:0;font:inherit;color:#5B636B;border-radius:0}#attn button.hot{color:#8A3B12}
#attn button:hover,#attn button[aria-pressed=true]{filter:none;text-decoration:underline;text-underline-offset:4px}
.empty{margin:26px 0;color:#5B636B;max-width:560px}.empty>b{color:#25282B;font-size:16px}.empty p{margin:6px 0}
.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap}.top h1{margin:0}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:18px 0 10px}.bar input[type=text]{min-width:300px;flex:1}
.erow{display:flex;justify-content:space-between;gap:14px;padding:7px 12px;background:#fff;border:1px solid #E4DFD5;border-top:0;align-items:baseline}
.erow:first-child{border-top:1px solid #E4DFD5;border-radius:8px 8px 0 0}
.erow .t small{color:#5B636B}.erow .acts{white-space:nowrap}.erow .acts button{margin-left:6px}
.erow .iss{color:#8A5A00;font-size:12.5px;display:block}
.sbtn{font:13px system-ui;border:1px solid #1F5C73;background:#fff;color:#1F5C73;border-radius:6px;padding:2px 10px;cursor:pointer}.sbtn:hover{background:#EAF2F5}
.more{margin:10px 0;text-align:center}
.sev-bad{color:#A33B0E}.sev-warn{color:#8A5A00}.sev-info{color:#5B636B}
"""



def _edit_btn(S, key: str, label: str = "Edit") -> str:
    return f"<button type=button class=sbtn data-edit='{S.e(key)}'>{label}</button>"


def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _attention(S, missing: int, unresolved: int, drafts: int) -> str:
    """The one line under the title: only what needs doing, most urgent first; empty when nothing does."""
    items = [(k, n, text, cls) for k, n, text, cls in (
        ("missing", missing, _n(missing, "cited work has no entry", "cited works have no entry"), " class=hot"),
        ("unresolved", unresolved, _n(unresolved, "typed citation matches no entry", "typed citations match no entry"), " class=hot"),
        ("drafts", drafts, _n(drafts, "draft to check", "drafts to check"), "")) if n]
    return "<p id=attn>" + "<i>·</i>".join(f"<button type=button data-view={k}{cls}>{S.e(text)}</button>" for k, n, text, cls in items) + "</p>"


def _view(key: str, body: str) -> str:
    return f"<section class=view data-name={key} hidden>{body}<p class=by data-none hidden>No entries match.</p><div class=more></div></section>"


def overview(S, v) -> bytes:
    """One list and one menu. The menu (and the line under the title) chooses what the list shows: all entries, searched and
    paged by /bib/list, or one of the groups (`section.view`), which are in the page already. A group with nothing in it is not offered."""
    import bibtools as BT
    import libraries as LIB
    root = Path(v["path"])
    a = _bibf(S, root, "audit")
    if a.get("ok") is False:
        return _page(S, v, "Bibliography", f"<h1>Bibliography</h1><p class=err>{S.e(a.get('error'))}</p>")
    es = BT.entries(root)
    damaged = BT.check(es)
    total, cited = len(es), sum(bool(e["chapters"]) for e in es)
    bibname = Path(P.bib_rel(root)).name
    allmiss = sorted({k for c in a["chapters"].values() for k in c["missing"]})
    odd = [(o['key'], f"@{o['type']}") for o in a["odd_types"]] + [(i['key'], f"no {', '.join(i['missing'])}") for i in a["incomplete"]]

    menu, views = [("", "All entries", total)], []
    if cited and cited < total:
        menu.append(("cited", "Cited", cited))

    def group(key, label, n, body):
        if n:
            menu.append((key, label, n))
            views.append(_view(key, body))

    def by_chapter(field, row):
        """The rows of each chapter under its name (no name when the project is a single text)."""
        res = []
        for cid, c in a["chapters"].items():
            if c[field]:
                head = f"<div class=chapter-h>{S.e(cid)}</div>" if len(a["chapters"]) > 1 else ""
                res.append(f"<div class=grp>{head}<div>{''.join(row(cid, x) for x in c[field])}</div></div>")
        return "".join(res)

    # ---- cited keys with no entry; those a reference library has are copied in with one click (the GUI's link-citations)
    copy = ""
    if allmiss:
        f = LIB.find_keys(root, allmiss)
        if f["found"]:
            libs = ", ".join(sorted({h["lib"] for h in f["found"].values()}))
            rest = f"<span class=by>{len(f['missing'])} not in any reference library</span>" if f["missing"] else ""
            copy = (f"<div class=row><button type=button class=sbtn id=adoptall data-keys='{S.e(','.join(f['found']))}'>Copy "
                    f"{_n(len(f['found']), 'cited entry', 'cited entries')} from {S.e(libs)} into {S.e(bibname)}</button>{rest}</div>")
        elif not f["libraries"]:
            copy = ("<p class=by>Add your Zotero library (a Better BibTeX .bib export) in <a href='/app-settings#libs'>App settings → Reference libraries</a>, "
                    "and cited works it has can be copied in with one click.</p>")
    group("missing", "Cited, no entry", len(allmiss), copy + by_chapter("missing", lambda cid, k: (
        f"<div class=item><span class=mono>@{S.e(k)}</span>"
        f"<button type=button class=sbtn data-new data-chapter='{S.e(cid)}' data-key='{S.e(k)}'>Add entry</button></div>")))
    group("unresolved", "Typed citations, no match", a["unresolved_total"], by_chapter("unresolved", lambda cid, u: (
        f"<div class=item><span>{S.e(u['cite'])} <small>— {S.e(u['reason'])}</small></span>"
        f"<button type=button class=sbtn data-new data-chapter='{S.e(cid)}' data-cite='{S.e(u['cite'])}'>Add entry</button></div>")))

    rows = []
    for d in sorted(a["drafts"], key=lambda d: (d["author"].lower(), d["year"])):
        ch = ", ".join(c.split("-")[0] for c in d["chapters"]) if len(a["chapters"]) > 1 else ""
        rows.append(f"<div class=erow><span class=t><b>{S.e(d['author'] or '—')}</b> {S.e(d['year'])} <small>{S.e(d['title'][:90])} · <span class=mono>{S.e(d['key'])}</span>"
                    f"{' · ch. ' + S.e(ch) if ch else '' if d['chapters'] else ' · not cited'}</small></span><span class=acts>{_edit_btn(S, d['key'], 'Check')}</span></div>")
    group("drafts", "Drafts to check", len(a["drafts"]),
          "<p class=by>Drafted from a typed bibliography. Open one, correct it against the source (or “Look up” a better version), and tick “checked”.</p>"
          f"<div>{''.join(rows)}</div>")

    by_key = {d["key"]: d for d in a.get("unused_info", [])}
    rows = []
    for k in a["unused"]:
        d = by_key.get(k, {})
        rows.append(f"<div class=erow><label class=t><input class=un type=checkbox name=key value='{S.e(k)}'> <b>{S.e(d.get('author') or '—')}</b> {S.e(d.get('year') or '')} "
                    f"<small>{S.e((d.get('title') or '')[:80])} · <span class=mono>{S.e(k)}</span></small></label><span class=acts>{_edit_btn(S, k)}</span></div>")
    group("unused", "Never cited", len(a["unused"]),
          f"<form method=post action='/bib/delete?v={S.e(v['name'])}' onsubmit=\"const n=this.querySelectorAll('.un:checked').length;return ask2(this,'Delete '+n+(n===1?' entry':' entries')+' from '+this.dataset.bib+'?')\" data-bib='{S.e(bibname)}'>"
          f"<input type=hidden name=token value='{S.TOKEN}'>"
          "<div class=row><label><input type=checkbox id=unall> Select all</label><button class=alt>Delete selected</button></div>"
          f"<div>{''.join(rows)}</div></form>")

    rows = []
    for d in damaged:
        msgs = "".join(f"<span class='iss sev-{S.e(i['sev'])}'>• {S.e(i['msg'])}</span>" for i in d["issues"])
        rows.append(f"<div class=erow><span class=t><b>{S.e(d['author'] or '—')}</b> {S.e(d['year'])} <small>{S.e(d['title'][:80])} · <span class=mono>{S.e(d['key'])}</span></small>{msgs}</span>"
                    f"<span class=acts>{_edit_btn(S, d['key'])}</span></div>")
    group("damaged", "Look damaged", len(damaged), f"<div>{''.join(rows)}</div>")
    group("odd", "Odd or incomplete", len(odd), "<div>" + "".join(
        f"<div class=erow><span class=t><span class=mono>{S.e(k)}</span> <small>{S.e(w)}</small></span><span class=acts>{_edit_btn(S, k)}</span></div>" for k, w in odd) + "</div>")

    out = ["<div class=top><h1>Bibliography</h1><button type=button class=sbtn id=newentry style='font-size:14px;padding:5px 14px'>＋ New entry</button></div>",
           _attention(S, len(allmiss), a["unresolved_total"], len(a["drafts"]))]
    if a["problems"] or a["duplicate_keys"]:
        out.append("<div class=warn><b>File problems:</b> " + S.e("; ".join(a["problems"] + [f"duplicate key {k}" for k in a["duplicate_keys"]])) + "</div>")
    opts = "".join(f"<option value='{k}'>{label} ({n})</option>" for k, label, n in menu)
    out.append(f"<div class=bar{'' if total else ' hidden'}><input type=text id=eq placeholder='Search author, title, year, key, DOI or ISBN' autocomplete=off>"
               f"<select id=ef aria-label='Which entries to show'{' hidden' if len(menu) == 1 else ''}>{opts}</select><span class=by id=ecount></span></div>")
    if total:
        out.append("<div id=all><div id=elist></div><div class=more id=emore></div></div>")
    else:
        zot = ("Works in your reference libraries are copied in when you cite them." if LIB.paths(root) else
               "To bring in works from Zotero, name your library in <a href='/app-settings#libs'>App settings → Reference libraries</a>.")
        out.append("<div id=all class=empty><b>No entries yet</b><p><b>＋ New entry</b> fills one in from a DOI, an ISBN or a title. "
                   f"You can also add a work while citing it in the text.</p><p>{zot}</p></div>")
    out.append(f"<div id=views>{''.join(views)}</div>")
    out.append(f"<style>{PAGE_CSS}</style><script src='/static/bibedit.js'></script><script>BibEd.config({{v:{json.dumps(v['name'])},token:{json.dumps(S.TOKEN)}}});const V={json.dumps(v['name'])},BTOK={json.dumps(S.TOKEN)};{PAGE_JS}</script>")
    return _page(S, v, "Bibliography", "".join(out))


PAGE_JS = r"""
const $=s=>document.querySelector(s),$$=(s,r)=>[...(r||document).querySelectorAll(s)];
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const SIZE=40;let start=0,timer=null,seq=0,view='',cap=SIZE,total=!!$('#elist');
const section=()=>$('.view[data-name="'+view+'"]');
async function loadList(append){
  if(!total)return;
  const my=++seq,q=$('#eq').value.trim();
  const r=await fetch('/bib/list?q='+encodeURIComponent(q)+'&f='+(view==='cited'?view:'')+'&start='+start+'&size='+SIZE+'&v='+encodeURIComponent(V));const j=await r.json();if(my!==seq)return;
  const html=j.rows.map(e=>'<div class=erow data-k="'+esc(e.key)+'"><span class=t><b>'+esc(e.author||'—')+'</b> '+esc(e.year)+' <small>'+esc((e.title||'').slice(0,100))+(e.where?' · <i>'+esc(e.where.slice(0,50))+'</i>':'')+' · <span class=mono>'+esc(e.key)+'</span>'+(e.chapters.length?' · cited in '+e.chapters.length+' chapter'+(e.chapters.length>1?'s':''):' · not cited')+(e.draft?' · <b>draft</b>':'')+'</small>'+e.issues.map(m=>'<span class="iss">• '+esc(m)+'</span>').join('')+'</span><span class=acts><button type=button class=sbtn data-inline="'+esc(e.key)+'">Edit</button></span></div>').join('');
  if(append)$('#elist').insertAdjacentHTML('beforeend',html);else $('#elist').innerHTML=html||'<p class=by>No entries match.</p>';
  // the menu has the numbers; beside it only how many a search found (or the total, when there is no menu)
  $('#ecount').textContent=q?j.total+' found':$('#ef').hidden?j.total+' entr'+(j.total===1?'y':'ies'):'';
  const shown=start+j.rows.length;$('#emore').innerHTML=shown<j.total?'<button type=button class=sbtn id=emorebtn>Show '+Math.min(SIZE,j.total-shown)+' more ('+(j.total-shown)+' left)</button>':'';
  const mb=$('#emorebtn');if(mb)mb.onclick=()=>{start=shown;loadList(true)};
}
// one group: the same search box narrows it, 40 rows at a time
function drawGroup(){
  const s=section(),words=$('#eq').value.toLowerCase().split(/\s+/).filter(Boolean);let n=0;
  for(const r of $$('.erow,.item',s)){const h=r.closest('.grp')?.querySelector('.chapter-h'),t=((h?h.textContent:'')+' '+r.textContent).toLowerCase(),hit=words.every(w=>t.includes(w));
    r.classList.toggle('miss',!hit);if(hit)n++;r.hidden=!hit||n>cap}
  for(const g of $$('.grp',s))g.hidden=!$$('.item',g).some(r=>!r.hidden);
  s.querySelector('[data-none]').hidden=n>0;
  s.querySelector('.more').innerHTML=n>cap?'<button type=button class=sbtn data-more>Show more ('+(n-cap)+' left)</button>':'';
  $('#ecount').textContent=words.length?n+' found':'';
}
function draw(){
  const s=section();$('#all').hidden=!!s;for(const x of $$('.view'))x.hidden=x!==s;
  for(const b of $$('#attn button'))b.setAttribute('aria-pressed',b.dataset.view===view);
  $('#ef').value=view;
  if(s){seq++;drawGroup()}else{start=0;loadList(false)}
}
function show(name){view=name;cap=SIZE;draw()}
$('#eq').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>{cap=SIZE;draw()},200)};
$('#ef').onchange=()=>show($('#ef').value);
// after a save: the line, the menu and the groups again from the server, without losing the place or the search
async function renew(){
  const d=new DOMParser().parseFromString(await (await fetch(location.href)).text(),'text/html');
  if(!d.querySelector('#attn')||!!d.querySelector('#elist')!==total){location.reload();return}
  for(const id of ['#attn','#ef','#views'])$(id).innerHTML=d.querySelector(id).innerHTML;
  $('#ef').hidden=d.querySelector('#ef').hidden;
  if(view&&![...$('#ef').options].some(o=>o.value===view))view='';
  draw();
}
const saved=()=>setTimeout(renew,500);
document.addEventListener('click',e=>{
  const at=e.target.closest('#attn button');if(at){show(view===at.dataset.view?'':at.dataset.view);return}
  if(e.target.closest('[data-more]')){cap+=80;drawGroup();return}
  if(e.target.id==='unall'){for(const c of $$('.erow:not(.miss) .un'))c.checked=e.target.checked;return}
  const aa=e.target.closest('#adoptall');if(aa){adopt(aa);return}
  // editing: in place in the list, or in a window from the groups
  const ib=e.target.closest('[data-inline]');
  if(ib){const row=ib.closest('.erow');const nxt=row.nextElementSibling;if(nxt&&nxt.classList.contains('edhost')){nxt.remove();ib.textContent='Edit';return}
    const host=document.createElement('div');host.className='edhost be-in';row.after(host);ib.textContent='Close';
    BibEd.mount(host,{key:ib.dataset.inline,onSaved:saved,onClose:()=>{host.remove();ib.textContent='Edit'}});return}
  const eb=e.target.closest('[data-edit]');if(eb){BibEd.modal({key:eb.dataset.edit,onSaved:saved});return}
  const nb=e.target.closest('[data-new]');if(nb){const d=nb.dataset;BibEd.modal({new:true,key:d.key||'',chapter:d.chapter||'',cite:d.cite||'',ref:'',onSaved:saved});
    if(d.cite)fetch('/bib/typed-ref?chapter='+encodeURIComponent(d.chapter)+'&cite='+encodeURIComponent(d.cite)+'&v='+encodeURIComponent(V)).then(r=>r.json()).then(j=>{const q=document.querySelector('#be-q');if(q&&j.ref&&!q.value)q.value=j.ref})}
});
async function adopt(aa){aa.disabled=true;const r=await fetch('/bib/adopt-many?v='+encodeURIComponent(V),{method:'POST',body:new URLSearchParams({token:BTOK,keys:aa.dataset.keys})}).then(r=>r.json()).catch(()=>null);
  if(r&&r.ok){aa.textContent='Copied '+r.added.length+' into '+r.bib;setTimeout(renew,900)}else{aa.disabled=false;aa.textContent=(r&&r.error)||'Not copied'}}
$('#newentry').onclick=()=>BibEd.modal({new:true,onSaved:saved});
// nothing in the library yet, but works are cited: start with those
const first=$('#attn button');show(!total&&first?first.dataset.view:'');
"""


# ----------------------------------------------------------------------------------------------- editor ---

def editor(S, v, q: dict) -> tuple[int, bytes]:
    """/bib/new?chapter=&cite=&key=  and  /bib/entry?key=  --- the shared entry editor on a page of its own."""
    root = Path(v["path"])
    key = (q.get("key") or [""])[0]
    cid = (q.get("chapter") or [""])[0]
    cite = (q.get("cite") or [""])[0]
    if cid and (not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists()):
        return 404, S.page("Not found", "<h1>Not found</h1>")
    exists = False
    if key:
        import bibtools as BT
        exists = any(e["key"] == key for e in BT.entries(root))
    ref = _typed_ref(root, cid, cite) if cid and cite else ""
    opts = {"key": key, "chapter": cid, "cite": cite, "ref": ref, "new": not exists}
    qv = S.e(v["name"])
    after = ("<div id=after></div>"
             f"<script>const CH={json.dumps(cid)};</script>")
    body = (f"<div id=host class=be-in style='margin-top:16px'></div>{after}"
            f"<p><a href='/bib?v={qv}'>← back to the bibliography</a></p>"
            f"<style>{PAGE_CSS}</style><script src='/static/bibedit.js'></script>"
            f"<script>BibEd.config({{v:{json.dumps(v['name'])},token:{json.dumps(S.TOKEN)}}});"
            f"const O={json.dumps(opts)};O.onSaved=r=>{{if(CH)document.getElementById('after').innerHTML="
            f"'<h2>Next: link it in the chapter</h2><p>Re-run the citation linker on <b>'+CH+'</b> so the text citations that point to this entry become <span class=mono>[@'+r.key+']</span>.</p>"
            f"<form method=post action=\"/bib/relink?v={qv}\" class=row><input type=hidden name=token value=\"{S.TOKEN}\"><input type=hidden name=chapter value=\"'+CH+'\">"
            f"<button name=mode value=dry>Show what it would change</button> <button class=alt name=mode value=apply>Apply to the chapter</button></form>'}};"
            f"O.onClose=()=>location.href='/bib?v={qv}';BibEd.mount(document.getElementById('host'),O);</script>")
    return 200, _page(S, v, "Bibliography entry", body)


def api_lookup(S, v, q: dict) -> dict:
    import bibtools as BT
    import lookup as LK
    root = Path(v["path"])
    taken = {e["key"] for e in BT.entries(root)}
    return LK.find((q.get("q") or [""])[0], taken)


def api_check_one(S, v, form) -> dict:
    import bibtools as BT
    raw = (form.get("entry") or [""])[0]
    f, prob = BT.fields_of(raw)
    m = re.match(r"\s*@(\w+)\s*[{(]\s*([^,\s]*)", raw)
    e = {"key": m.group(2) if m else "", "type": (m.group(1).lower() if m else "misc"), "f": f, "prob": prob, "title": BT.plain(f.get("title", ""))}
    return {"issues": BT.check_one(e, True)}


def list_json(S, v, q: dict) -> dict:
    import bibtools as BT
    g = lambda k, d="": (q.get(k) or [d])[0]
    try:
        start, size = int(g("start", "0")), min(200, int(g("size", "40")))
    except ValueError:
        start, size = 0, 40
    return BT.page_of(Path(v["path"]), g("q"), g("f"), start, size)


def typed_ref_json(S, v, q: dict) -> dict:
    cid, cite = (q.get("chapter") or [""])[0], (q.get("cite") or [""])[0]
    root = Path(v["path"])
    return {"ref": _typed_ref(root, cid, cite) if S.ID_RE.match(cid) and (P.chapter_file(root, cid)).exists() else ""}


def _typed_ref(root: Path, cid: str, cite: str) -> str:
    """The typed-bibliography line of the chapter that looks like `cite` (Surname Year)."""
    md = re.sub(r"<!--.*?-->", "", (P.chapter_file(root, cid)).read_text(encoding="utf-8"), flags=re.S)
    m = re.match(r"^(.*?)[\s,(]+(\d{4})[a-z]?\b", cite.strip())
    if not m:
        return ""
    names = re.findall(r"[^\W\d_][\w'’\-]+", m.group(1))
    if not names:
        return ""
    hb = re.search(r"^#{1,6}\s*(bibliography|references|works cited|primary sources|secondary literature|literature|sources)\b.*$", md, re.I | re.M)
    for scope in ([md[hb.end():]] if hb else []) + [md]:
        for ln in scope.split("\n"):
            s = ln.strip()
            if len(s) > 25 and not s.startswith(("[^", "<!--", "#")) and re.match(r"^\W*" + re.escape(names[0]), s) and m.group(2) in s:
                return s
    return ""


# ------------------------------------------------------------------------------------------------ actions ---

def api_draft(S, v, form) -> dict:
    return _bibf(S, Path(v["path"]), "draft", "--text", (form.get("text") or [""])[0])


def api_preview(S, v, form) -> dict:
    root = Path(v["path"])
    entry = (form.get("entry") or [""])[0]
    if not shutil.which("pandoc"):
        return {"error": "pandoc is not installed"}
    csl_rel = current_csl(root)
    if not (root / csl_rel).exists():
        return {"error": f"{csl_rel} not found"}
    m = re.search(r"@\w+\s*\{\s*([^,\s]+)\s*,", entry)
    if not m:
        return {"error": "no entry to preview"}
    tmp = root / "build" / "_bib_preview.bib"
    tmp.parent.mkdir(exist_ok=True)
    tmp.write_text(entry, encoding="utf-8")
    meta = (f"---\nbibliography: {json.dumps('build/_bib_preview.bib')}\ncsl: {json.dumps(csl_rel)}\n"
            f"lang: en-US\nnocite: |\n  @{m.group(1)}\n---\n\n::: {{#refs}}\n:::\n")
    r = S.run_script(root, ["-c", "import subprocess,sys;p=subprocess.run(['pandoc','-f','markdown','-t','html','--citeproc','--wrap=none'],input=sys.stdin.read(),capture_output=True,text=True);sys.stdout.write(p.stdout);sys.stderr.write(p.stderr)"], input=meta)
    body = re.search(r'<div id="ref-[^"]*"[^>]*>\s*(.*?)\s*</div>', r.stdout, re.S)
    if not body:
        warn = (r.stderr.strip().splitlines() or ["pandoc could not format this entry — check the braces and field names"])[0]
        if "Error reading bibliography" in warn:
            warn = "pandoc cannot read this as BibLaTeX — check the braces, commas and field names"
        return {"error": warn}
    return {"html": re.sub(r"</?a\b[^>]*>", "", body.group(1))}


def show_json(S, v, q: dict) -> dict:
    key = (q.get("key") or [""])[0]
    return _bibf(S, Path(v["path"]), "show", key)


def save_json(S, v, form) -> dict:
    """Save one entry from the Read view's popup editor (same rules as the full editor)."""
    root = Path(v["path"])
    entry = (form.get("entry") or [""])[0].replace("\r\n", "\n")
    replace = (form.get("replace") or [""])[0]
    if form.get("verified") and (form["verified"][0]):
        entry = AUTO_FIELD.sub("", "\n" + entry).lstrip("\n")
    args = ["put"] + (["--replace", replace] if replace else []) + (["--base-md5", form["md5"][0]] if replace and form.get("md5") and form["md5"][0] else [])
    r = _bibf(S, root, *args, stdin=entry)
    if r.get("ok") and replace and r.get("key") and r["key"] != replace and (form.get("recite") or [""])[0]:
        r["recited"] = recite(root, replace, r["key"])
    return r


def recite(root: Path, old: str, new: str) -> dict:
    """A renamed entry: change @old to @new in every chapter (citations and nocite), each file one undoable edit."""
    import undo as UN
    pat = re.compile(r"(?<![\w@])@" + re.escape(old) + r"(?![\w:.#$%&+?<>~/-]*\w)|(?<![\w@])@\{" + re.escape(old) + r"\}")
    files, n = [], 0
    for f in P.chapter_files(root):
        t = f.read_text(encoding="utf-8")
        t2, k = pat.subn(lambda m: "@{" + new + "}" if m.group(0).startswith("@{") else "@" + new, t)
        if k:
            UN.write(root, f, t2.encode("utf-8"), f"citations of {old} renamed to {new}", f.stem)
            files.append(f.stem); n += k
    return {"n": n, "chapters": files}


def save(S, v, form) -> bytes:
    root = Path(v["path"])
    entry = (form.get("entry") or [""])[0].replace("\r\n", "\n")
    replace = (form.get("replace") or [""])[0]
    cid = (form.get("chapter") or [""])[0]
    if form.get("verified"):
        entry = AUTO_FIELD.sub("", "\n" + entry).lstrip("\n")
    args = ["put"] + (["--replace", replace] if replace else []) + (["--base-md5", form["md5"][0]] if replace and form.get("md5") and form["md5"][0] else [])
    r = _bibf(S, root, *args, stdin=entry)
    q = "?v=" + S.e(v["name"])
    if not r.get("ok"):
        return _page(S, v, "Not saved", f"<h1>Not saved</h1><p class=warn>{S.e(r.get('error'))}</p><p>Go back in the browser to keep your text and correct it.</p>")
    nxt = f"<p><a href='/bib{q}'>← back to the bibliography</a></p>"
    if cid and S.ID_RE.match(cid):
        nxt = ("<h2>Next: link it in the chapter</h2>"
               f"<p>Re-run the citation linker on <b>{S.e(cid)}</b> so the text citations that point to this entry become <span class=mono>[@{S.e(r['key'])}]</span>.</p>"
               f"<form method=post action='/bib/relink{q}' class=row><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=chapter value='{S.e(cid)}'>"
               "<button name=mode value=dry>Show what it would change</button> <button class=alt name=mode value=apply>Apply to the chapter</button></form>" + nxt)
    return _page(S, v, "Saved", f"<h1>Saved</h1><p class=ok>Entry <span class=mono>{S.e(r['key'])}</span> {S.e(r['action'])}. Previous file kept in build/bib-backups.</p>{nxt}")


def relink(S, v, form) -> bytes:
    root = Path(v["path"])
    cid = (form.get("chapter") or [""])[0]
    mode = (form.get("mode") or ["dry"])[0]
    path = P.chapter_file(root, cid)
    if not S.ID_RE.match(cid) or not path.exists():
        return S.page("Not found", "<h1>Not found</h1>")
    args = [LINK, "--md", P.chapter_rel(root, cid), "--master-bib", P.bib_rel(root)]
    if mode == "apply":
        dest = root / "build" / "bib-backups" / "chapters"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest / f"{cid}.{datetime.datetime.now():%Y%m%d-%H%M%S}.md")
        args.append("--apply")
    r = S.run_script(root, args)
    log = ((r.stdout or "") + ("\n" + r.stderr if r.stderr.strip() else "")).strip() or "(no output)"
    head = ("Applied to the chapter" if mode == "apply" else "What the linker would do (nothing changed yet)") if r.returncode == 0 else "The linker stopped"
    again = ("" if mode == "apply" else
             f"<form method=post action='/bib/relink?v={S.e(v['name'])}' class=row><input type=hidden name=token value='{S.TOKEN}'>"
             f"<input type=hidden name=chapter value='{S.e(cid)}'><button name=mode value=apply>Apply to the chapter</button></form>")
    tail = ("<p class=by>The chapter's earlier text was copied to build/bib-backups/chapters/. Review it with “since baseline” on the chapters page, then sync.</p>" if mode == "apply" else "")
    return _page(S, v, "Linker", f"<h1>{head}</h1><pre class=log>{S.e(log)}</pre>{again}{tail}<p><a href='/bib?v={S.e(v['name'])}'>← back to the bibliography</a></p>")


def delete(S, v, form) -> bytes:
    root = Path(v["path"])
    keys = form.get("key") or []
    if not keys:
        return _page(S, v, "Nothing selected", f"<h1>Nothing selected</h1><p><a href='/bib?v={S.e(v['name'])}'>← back</a></p>")
    r = _bibf(S, root, "delete", "--only-unused", *keys)
    back = f"<p><a href='/bib?v={S.e(v['name'])}'>← back to the bibliography</a></p>"
    if not r.get("ok"):
        return _page(S, v, "Not deleted", f"<h1>Not deleted</h1><p class=warn>{S.e(r.get('error'))}</p>{back}")
    return _page(S, v, "Deleted", f"<h1>Deleted</h1><p class=ok>{r['count']} unused entr{'y' if r['count'] == 1 else 'ies'} removed from volume.bib. The previous file is in build/bib-backups.</p>{back}")
