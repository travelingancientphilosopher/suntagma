/* nocite.js --- the works a chapter lists in its bibliography without citing them (front matter `nocite:`), in a window.
   Nocite.config({v, token});  Nocite.open(cid, onchange)      Needs bibedit.js (window styling). */
(function () {
  const CFG = { v: '', token: '' };
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  async function get(u) { const r = await fetch(u + (u.includes('?') ? '&' : '?') + 'v=' + encodeURIComponent(CFG.v)); return r.json() }
  async function post(u, d) { const r = await fetch(u + '?v=' + encodeURIComponent(CFG.v), { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams(Object.assign({ token: CFG.token }, d)) }); return r.json() }
  const CSS = `.nc h2{margin:0 0 4px;font:600 20px Georgia,serif}.nc .sub{color:#5B636B;margin:0 0 10px}.nc .why{background:#EAF2F5;border-radius:8px;padding:9px 12px;font-size:13.5px;margin:8px 0 14px}
.nc .it{display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-bottom:1px solid #EEE9DC}.nc .it .t{flex:1}.nc .it .k{font:12px ui-monospace,Menlo,monospace;color:#7A8088}
.nc .tag{font-size:11.5px;border-radius:99px;padding:1px 8px;margin-left:6px;background:#F3E4C2;color:#6B4E08}.nc .tag.w{background:#F7D9D0;color:#8A2C0C}
.nc button{font:13px system-ui;border:1px solid #CFC8B8;background:#fff;color:#25282B;border-radius:7px;padding:4px 11px;cursor:pointer}.nc button.add{background:#1F5C73;color:#fff;border-color:#1F5C73}
.nc button.rm{color:#A33B0E}.nc input{font:inherit;border:1px solid #CFC8B8;border-radius:6px;padding:6px 9px;width:100%;box-sizing:border-box}
.nc h3{font:600 15px Georgia,serif;margin:20px 0 4px;color:#1F5C73}.nc .foot{display:flex;justify-content:flex-end;margin-top:16px}.nc .none{color:#7A8088;padding:8px 0}`;
  function overlay() {
    if (window.BibEd && BibEd.injectCSS) BibEd.injectCSS();
    if (!document.getElementById('nc-css')) { const s = document.createElement('style'); s.id = 'nc-css'; s.textContent = CSS; document.head.appendChild(s) }
    const ov = document.createElement('div'); ov.className = 'be-ov'; const box = document.createElement('div'); box.className = 'be-box nc'; ov.appendChild(box); document.body.appendChild(ov); if (window.veWin) veWin(box, 'nocite', { axis: 'x' });
    const close = () => ov.remove(); ov.addEventListener('mousedown', e => { if (e.target === ov) close() }); return { box, close };
  }
  const line = x => '<b>' + esc(x.author || '(no author)') + '</b> ' + esc(x.year || '') + '. <i>' + esc(x.title || '') + '</i>';

  async function open(cid, onchange) {
    const { box, close } = overlay(); let j, timer, changed = false;
    async function load() { j = await get('/chapter/nocite?chapter=' + encodeURIComponent(cid)); draw() }
    async function act(add, remove) {
      const r = await post('/chapter/nocite-save', { chapter: cid, add: JSON.stringify(add), remove: JSON.stringify(remove), sig: j.sig });
      if (!r.ok) { box.querySelector('#msg').innerHTML = '<span style="color:#A33B0E">' + esc(r.error || 'not saved') + '</span>'; return }
      changed = true; await load(); box.querySelector('#q').focus();
    }
    function draw() {
      if (!j.ok) { box.innerHTML = '<p>' + esc(j.error) + '</p>'; return }
      const items = j.items.map(x => '<div class=it><div class=t>' + (x.in_bib ? line(x) : '<b class=k>@' + esc(x.key) + '</b> <span class="tag w">not in the bibliography file</span>') +
        (x.cited ? '<span class=tag>also cited in the text</span>' : '') + '<br><span class=k>' + esc(x.key) + '</span></div><button type=button class=rm data-rm="' + esc(x.key) + '">Remove</button></div>').join('') +
        (j.star ? '<div class=it><div class=t><b>The whole bibliography file</b> <span class=k>(@*)</span><br>Every entry in <span class=k>volume.bib</span> is listed, cited or not.</div><button type=button class=rm data-rm="*">Remove</button></div>' : '');
      box.innerHTML = '<h2>Works listed without being cited</h2><p class=sub>For this chapter’s bibliography</p>' +
        '<div class=why><b>What is this?</b> A chapter’s bibliography normally lists only the works cited in its text. Works you add here are listed <i>as well</i>, even though no footnote cites them: editions of ancient texts, translations, standard reference works. This is the <span class=k>nocite</span> line of the chapter’s details. Removing a work here only takes it off this list; the entry stays in the bibliography file and in any chapter that cites it.</div>' +
        '<h3>Listed now (' + (j.items.length + (j.star ? 1 : 0)) + ')</h3>' + (items || '<div class=none>Nothing is listed beyond what the text cites.</div>') +
        '<h3>Add a work</h3><input id=q placeholder="Search the bibliography by author, title, year or key…" autocomplete=off><div id=res></div>' +
        '<p class=sub style="font-size:12.5px;margin-top:8px">Not in the bibliography yet? Add it on the Bibliography page (“New entry”) first, then come back.</p>' +
        '<div class=foot><span id=msg style="flex:1"></span><button type=button id=done>Done</button></div>';
      box.querySelectorAll('[data-rm]').forEach(b => b.onclick = () => act([], [b.dataset.rm]));
      box.querySelector('#done').onclick = () => { close(); if (changed && onchange) onchange() };
      const q = box.querySelector('#q');
      q.oninput = () => { clearTimeout(timer); timer = setTimeout(async () => {
        const t = q.value.trim(); const res = box.querySelector('#res'); if (!t) { res.innerHTML = ''; return }
        const r = await get('/bib/list?q=' + encodeURIComponent(t) + '&size=8'); const have = new Set(j.items.map(x => x.key));
        res.innerHTML = r.rows.length ? r.rows.map(x => '<div class=it><div class=t>' + line(x) + '<br><span class=k>' + esc(x.key) + '</span></div>' +
          (have.has(x.key) ? '<span class=tag>already listed</span>' : '<button type=button class=add data-add="' + esc(x.key) + '">Add</button>') + '</div>').join('') + (r.total > 8 ? '<div class=none>' + (r.total - 8) + ' more; narrow the search.</div>' : '') : '<div class=none>No entry matches.</div>';
        res.querySelectorAll('[data-add]').forEach(b => b.onclick = () => act([b.dataset.add], []));
      }, 200) };
    }
    box.innerHTML = '<p>Loading…</p>'; await load();
  }
  window.Nocite = { config: c => Object.assign(CFG, c), open };
})();
