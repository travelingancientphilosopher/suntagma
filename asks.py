"""asks.py --- "Asks for an author": the open comment threads of one chapter as text to paste into an email.

The text itself is made by the volume's scripts/checks/author_asks.py (the same thing `make author-asks CHAPTER=<id>` runs);
this page lets you choose which threads go in, switch plain text / Markdown, edit the wording, and copy it.
"""
from __future__ import annotations

import json
from pathlib import Path

import paths as P

SCRIPT = "scripts/checks/author_asks.py"


def _run(S, root: Path, *args) -> str:
    r = S.run_script(root, [SCRIPT, *args])
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "the script failed")
    return r.stdout


def data_json(S, v, q: dict) -> dict:
    cid = (q.get("chapter") or [""])[0]
    root = Path(v["path"])
    if not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return {"ok": False, "error": "no such chapter"}
    try:
        return json.loads(_run(S, root, cid, "--json"))
    except (RuntimeError, ValueError) as e:
        return {"ok": False, "error": str(e)}


def text_json(S, v, q: dict) -> dict:
    g = lambda k, d="": (q.get(k) or [d])[0]  # noqa: E731
    cid = g("chapter")
    root = Path(v["path"])
    if not S.ID_RE.match(cid) or not (P.chapter_file(root, cid)).exists():
        return {"ok": False, "error": "no such chapter"}
    only = ",".join(x for x in g("only").split(",") if x.strip().isdigit())
    args = [cid, "--format", "markdown" if g("format") == "markdown" else "text", "--only", only or "-1"]
    if g("greeting", "1") != "1":
        args.append("--no-greeting")
    try:
        return {"ok": True, "text": _run(S, root, *args)}
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}


def page(S, v, q: dict) -> bytes:
    import imports as IM
    root = Path(v["path"])
    chs = IM.chapters_of(S, root)
    cid = (q.get("chapter") or [""])[0]
    if cid not in [c["id"] for c in chs]:
        cid = chs[0]["id"] if chs else ""
    opts = "".join(f"<option value='{S.e(c['id'])}'{' selected' if c['id'] == cid else ''}>{S.e(IM.chname(c))}</option>" for c in chs)
    body = (S.nav(v, "asks") + "<h1>Asks for an author</h1>"
            "<p class=sub style='max-width:760px'>The open comment threads of a chapter, ready to paste into an email. Tick the ones to include, adjust the wording below, then copy. "
            "Threads where an author wrote last are not asked again unless you tick “also”. The same text comes from <span class=mono>make author-asks CHAPTER=…</span>.</p>"
            f"<div class=row><label>Chapter <select id=chsel>{opts}</select></label>"
            "<label><input type=checkbox id=gr checked> greeting and thanks</label>"
            "<label>Format <select id=fmt><option value=text>plain text (email)</option><option value=markdown>Markdown</option></select></label></div>"
            "<div id=info class=by></div><div id=list></div>"
            "<h2>The text</h2><textarea id=out rows=18 style='width:100%;font:14px/1.5 ui-monospace,Menlo,monospace;padding:10px;border:1px solid #CFC8B8;border-radius:8px'></textarea>"
            "<div class=row><button type=button id=copy>Copy to clipboard</button><span class=by id=msg></span></div>"
            f"<style>.th{{background:#fff;border:1px solid #E4DFD5;border-radius:8px;padding:8px 12px;margin:6px 0;display:flex;gap:10px}}.th small{{color:#5B636B}}.th .q{{color:#5B636B;font-style:italic}}.th.ans{{opacity:.7}}label{{font-size:14px}}</style>"
            "<script>"
            f"const V={json.dumps(v['name'])};const $=i=>document.getElementById(i);const esc=s=>String(s==null?'':s).replace(/[&<>\"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}}[c]));"
            "let D=null,seq=0;const dsh=t=>String(t||'').replace(/---/g,'—').replace(/--/g,'–');"
            "async function load(){const j=await (await fetch('/asks/data?chapter='+encodeURIComponent($('chsel').value)+'&v='+encodeURIComponent(V))).json();"
            " if(!j.ok){$('list').innerHTML='<p class=err>'+esc(j.error)+'</p>';return}D=j;"
            " const th=j.threads;$('info').textContent=th.length+' open thread'+(th.length==1?'':'s')+' in this chapter'+(j.skipped?'; '+j.skipped+' left out because an author wrote last (tick “also” to ask again)':'')+'.';"
            " $('list').innerHTML=th.length?th.map(t=>'<label class=\"th'+(t.awaiting_editors?' ans':'')+'\"><input type=checkbox class=sel value='+t.idx+(j.default.includes(t.idx)?' checked':'')+'><span><b>'+esc(t.anchor?'“'+t.anchor.slice(0,90)+'”':(t.note?'Footnote '+t.note:'General'))+'</b> <small>'+esc(dsh(t.section))+'</small><br>'+esc(t.entries[0].who)+': '+esc(dsh(t.entries[0].text.slice(0,200)))+(t.awaiting_editors?'<br><small>an author wrote last'+(' (also)')+'</small>':'')+'</span></label>').join(''):'<p class=by>Nothing open.</p>';"
            " document.querySelectorAll('.sel').forEach(c=>c.onchange=render);render()}"
            "async function render(){const my=++seq;const ids=[...document.querySelectorAll('.sel:checked')].map(c=>c.value).join(',');"
            " const j=await (await fetch('/asks/text?chapter='+encodeURIComponent($('chsel').value)+'&only='+ids+'&format='+$('fmt').value+'&greeting='+($('gr').checked?1:0)+'&v='+encodeURIComponent(V))).json();if(my!==seq)return;$('out').value=j.ok?j.text:j.error}"
            "$('chsel').onchange=load;$('gr').onchange=render;$('fmt').onchange=render;"
            "$('copy').onclick=async()=>{try{await navigator.clipboard.writeText($('out').value);$('msg').textContent='Copied.'}catch(e){$('out').select();document.execCommand('copy');$('msg').textContent='Copied.'}setTimeout(()=>$('msg').textContent='',2500)};"
            "load();</script>")
    return S.page("Asks for an author", body)
