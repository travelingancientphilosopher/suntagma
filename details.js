/* details.js --- edit a chapter's front matter and the volume's details in a window.
   Details.config({v, token});  Details.chapter(cid);  Details.volume(hostElement)
   Needs bibedit.js (for the window styling). */
(function () {
  const CFG = { v: '', token: '' };
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  async function get(u) { const r = await fetch(u + (u.includes('?') ? '&' : '?') + 'v=' + encodeURIComponent(CFG.v)); return r.json() }
  // a "Choose…" button after every field that holds a file or folder: the system's dialog, the answer written relative to
  // the project when it is inside it
  const PATHS = { bibliography: ['file', ['bib']], csl: ['file', ['csl']], 'pdf-template': ['file', ['latex', 'tex', 'ltx']], 'docx-reference': ['file', ['docx', 'dotx']],
    chapters: ['folder'], sent: ['folder'], build: ['folder'], style: ['folder'] };
  function pathButtons(root) {
    root.querySelectorAll('input[id^="f-"],input[data-p]').forEach(inp => {
      const k = inp.dataset.p || inp.id.slice(2), w = PATHS[k]; if (!w || inp.nextElementSibling && inp.nextElementSibling.classList.contains('pick')) return;
      const b = document.createElement('button'); b.type = 'button'; b.className = 'pick'; b.textContent = 'Choose…'; b.title = 'Choose the ' + (w[0] === 'file' ? 'file' : 'folder');
      b.onclick = async () => {
        const p = w[0] === 'file' ? (window.pickFile ? await pickFile('Choose the file for “' + k + '”', w[1], CFG.token) : '') : (window.pickFolder ? await pickFolder('Choose the folder for “' + k + '”', CFG.token) : '');
        if (!p) return; const r = await get('/relpath?p=' + encodeURIComponent(p)); inp.value = r.path || p; inp.dispatchEvent(new Event('input', { bubbles: true }));
      };
      const wrap = document.createElement('span'); wrap.className = 'pk'; inp.before(wrap); wrap.append(inp, b);
    });
  }
  async function post(u, d) { const r = await fetch(u + '?v=' + encodeURIComponent(CFG.v), { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams(Object.assign({ token: CFG.token }, d)) }); return r.json() }
  const CSS = `.dt .pk{display:flex;gap:6px;align-items:center;min-width:0;flex:1}.dt .pk input{flex:1;min-width:0}.dt .pick{flex:none;font:12.5px system-ui;border:1px solid #CFC8B8;background:#fff;border-radius:6px;padding:4px 10px;cursor:pointer;color:#1F5C73}.dt .pick:hover{background:#F3F0E8}.dt .row2{display:grid;grid-template-columns:130px 1fr;gap:6px 10px;align-items:start;margin-top:8px}.dt .row2>label{padding-top:6px;color:#4A4F55;font-weight:600;font-size:13px}
.dt input,.dt textarea,.dt select{font:inherit;border:1px solid #CFC8B8;border-radius:6px;padding:5px 8px;background:#fff;width:100%;box-sizing:border-box}
.dt h3{font:600 15px Georgia,serif;margin:18px 0 2px;color:#1F5C73}.dt .au{display:grid;grid-template-columns:1.3fr 1.3fr 1fr 1fr 26px;gap:6px;margin:5px 0}.dt .kv{display:grid;grid-template-columns:200px 1fr 26px;gap:6px;margin:5px 0}
.dt .x{border:0;background:none;color:#A33B0E;font-size:18px;cursor:pointer;padding:0;width:auto}.dt .note{color:#7A8088;font-size:12.5px;margin:2px 0}.dt .mini{font:13px system-ui;color:#1F5C73;background:none;border:0;cursor:pointer;padding:4px 0;width:auto}
.dt textarea.raw{font:13px/1.5 ui-monospace,Menlo,monospace;min-height:300px}.dt .tabs{display:flex;gap:4px;margin:12px 0 4px}.dt .tabs button{font:13px system-ui;color:#25282B;border:1px solid #CFC8B8;background:#fff;border-radius:6px;padding:3px 12px;cursor:pointer}.dt .tabs button.on{background:#1F5C73;color:#fff;border-color:#1F5C73}.dt .btn{font:14px system-ui;border:0;background:#1F5C73;color:#fff;border-radius:7px;padding:6px 14px;cursor:pointer;width:auto}.dt .btn.alt{background:#fff;color:#1F5C73;border:1px solid #1F5C73}.dt .foot{display:flex;gap:10px;align-items:center;margin-top:14px}.dt .sp{flex:1}.dt .okm{color:#1B6B30}.dt .err{color:#A33B0E}`;
  function css() { if (window.BibEd && BibEd.injectCSS) BibEd.injectCSS(); if (!document.getElementById('dt-css')) { const s = document.createElement('style'); s.id = 'dt-css'; s.textContent = CSS; document.head.appendChild(s) } }
  function overlay() {
    css(); const ov = document.createElement('div'); ov.className = 'be-ov'; const box = document.createElement('div'); box.className = 'be-box dt'; ov.appendChild(box); document.body.appendChild(ov);
    const close = () => ov.remove(); ov.addEventListener('mousedown', e => { if (e.target === ov) close() }); return { box, close };
  }
  const inp = (id, v, ph) => '<input id="' + id + '" value="' + esc(v) + '"' + (ph ? ' placeholder="' + esc(ph) + '"' : '') + '>';

  // ---- a chapter's details: calm cards (title, stage, authors, abstract), the rarer options folded away, YAML behind a link
  const CSS2 = `.dt2{display:flex;flex-direction:column;background:#F7F5F0;width:min(720px,100%);padding:0;overflow:hidden}
.dt2 .hd{display:flex;align-items:flex-start;gap:12px;padding:18px 22px 12px;background:#fff;border-bottom:1px solid #ECE7DC}.dt2 .hd h2{font:600 18px/1.3 'Source Serif 4',Charter,Georgia,serif;margin:0;color:#1F2328}.dt2 .hd .id{font:12px ui-monospace,Menlo,monospace;color:#8A9096;margin-top:3px}
.dt2 .hd .sp{flex:1}.dt2 .hd .xb{border:0;background:none;font-size:20px;line-height:1;color:#6A7178;cursor:pointer;border-radius:6px;padding:2px 8px}.dt2 .hd .xb:hover{background:#F1EEE6}
.dt2 .bd{flex:1 1 auto;padding:14px 22px 6px;max-height:calc(100vh - 220px);overflow:auto}
.dt2 .card{background:#fff;border:1px solid #E8E3D8;border-radius:12px;padding:12px 14px;margin:0 0 12px}.dt2 .card>.lab{font:600 11.5px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#7A8088;margin:0 0 8px;display:flex;align-items:center}
.dt2 .card>.lab .sp{flex:1}.dt2 .card>.lab button{font:500 12.5px system-ui;letter-spacing:0;text-transform:none;color:#1F5C73;background:none;border:0;cursor:pointer;border-radius:6px;padding:2px 6px}.dt2 .card>.lab button:hover{background:#EEF5F8}
.dt2 .f{display:grid;grid-template-columns:120px 1fr;align-items:center;gap:4px 10px;margin:2px 0}.dt2 .f>span{color:#5E656C;font-size:13px}
.dt2 input,.dt2 textarea,.dt2 select{font:14px/1.45 system-ui;border:1px solid transparent;border-radius:7px;padding:5px 8px;background:#FAF8F3;width:100%;box-sizing:border-box;color:#1F2328}
.dt2 input:hover,.dt2 textarea:hover{border-color:#E3DED3}.dt2 input:focus,.dt2 textarea:focus,.dt2 select:focus{outline:none;border-color:#9CC0CD;background:#fff;box-shadow:0 0 0 3px rgba(31,92,115,.1)}
.dt2 input.big{font:600 17px/1.3 'Source Serif 4',Charter,Georgia,serif;padding:6px 8px}.dt2 textarea.abs{font:15px/1.55 'Source Serif 4',Charter,Georgia,serif;min-height:120px;resize:vertical}
.dt2 .stages{display:flex;flex-wrap:wrap;gap:6px}.dt2 .stages button{display:inline-flex;align-items:center;gap:6px;border:1px solid #E3DED3;background:#fff;border-radius:99px;padding:3px 11px;font:13px system-ui;color:#3B434B;cursor:pointer}
.dt2 .stages button i{width:8px;height:8px;border-radius:50%}.dt2 .stages button.on{font-weight:600;box-shadow:0 0 0 2px currentColor inset}
.dt2 .au{display:grid;grid-template-columns:1fr 1fr 26px;gap:4px 6px;padding:8px 0;border-top:1px solid #F0ECE3}.dt2 .au:first-of-type{border-top:0;padding-top:0}.dt2 .au input[data-k=name]{font-weight:600}
.dt2 .au .x,.dt2 .kv .x{border:0;background:none;color:#9AA0A6;font-size:17px;cursor:pointer;padding:0;border-radius:6px;width:26px;height:28px}.dt2 .au .x:hover,.dt2 .kv .x:hover{color:#A33B0E;background:#FBEDE8}
.dt2 .kv{display:grid;grid-template-columns:170px 1fr 26px;gap:6px;margin:4px 0}.dt2 .add{font:13px system-ui;color:#1F5C73;background:none;border:0;cursor:pointer;padding:4px 0}
.dt2 details.more>summary{cursor:pointer;color:#3B434B;font:600 13px system-ui;padding:6px 2px;list-style:none}.dt2 details.more>summary::before{content:'▸';display:inline-block;width:14px;color:#8A9096;transition:transform .15s}.dt2 details.more[open]>summary::before{transform:rotate(90deg)}
.dt2 .note{color:#7A8088;font-size:12.5px;margin:4px 0}.dt2 .mono{font-family:ui-monospace,Menlo,monospace;font-size:12.5px}
.yhl{position:relative;background:#fff;border-radius:7px}.yhl pre{position:absolute;left:0;top:0;right:0;margin:0;overflow:hidden;pointer-events:none;white-space:pre-wrap;overflow-wrap:break-word;font:13px/1.55 ui-monospace,Menlo,monospace;padding:5px 8px;border:1px solid transparent;color:#2E3338;box-sizing:border-box}.yhl textarea{position:relative;background:transparent!important;color:transparent!important;caret-color:#1F2328}.yhl textarea::selection{background:rgba(31,92,115,.22);color:transparent}.yk{color:#1F5C73;font-weight:600}.yd{color:#9AA0A6}.ys{color:#2F6B3A}.yn{color:#9A4F0E}.yo{color:#8A6FB3}.yc{color:#9AA0A6;font-style:italic}.yv{color:#2E3338}
.dt2 textarea.raw{font:13px/1.55 ui-monospace,Menlo,monospace;min-height:320px;background:#fff;border-color:#E3DED3}
.dt2 .ft{margin-top:auto;display:flex;align-items:center;gap:10px;padding:12px 22px;background:#fff;border-top:1px solid #ECE7DC}.dt2 .ft .sp{flex:1}.dt2 .ft .lk{font:13px system-ui;color:#5E656C;background:none;border:0;cursor:pointer;padding:4px 6px;border-radius:6px}.dt2 .ft .lk:hover{background:#F1EEE6;color:#1F5C73}
.dsum{font:14px system-ui;color:#3B434B}.dsum .dt-t{font:600 1.62em/1.2 'Source Serif 4',Charter,Georgia,serif;color:#1F2328}.dsum .dt-s{font:italic 1.05em/1.35 'Source Serif 4',Charter,Georgia,serif;color:#3B434B;margin-top:.25em}
.dsum .dt-a{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:14px}.dsum .dt-a b{font-weight:600;color:#2E3338}.dsum .dt-a i{color:#6A7178}
.dsum .dt-row{display:flex;align-items:center;gap:6px 10px;margin-top:12px}.dsum .sp{flex:1}.dsum .dt-st{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;padding:1px 10px;border-radius:99px}.dsum .dt-st i{width:7px;height:7px;border-radius:50%}
.dsum{position:relative}.dsum .dt-row.bare{position:absolute;top:0;right:0;margin:0}.dsum .dt-row button{font:12.5px system-ui;border:1px solid #DDD6C6;background:#fff;color:#1F5C73;border-radius:7px;padding:3px 10px;cursor:pointer;opacity:.0;transition:opacity .15s}.dsum:hover .dt-row button,.dsum .dt-row button:focus{opacity:1}.dsum .dt-row button:hover{background:#EEF5F8}
.dsum .dt-ab{margin-top:32px;font:15px/1.55 'Source Serif 4',Charter,Georgia,serif;color:#4A5158;border-left:2px solid #E3DED3;padding-left:12px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.dsum .dt-br{display:inline-block;font:600 .5em/1 system-ui;color:#9AA0A6;border:1px solid #DDD6C6;border-radius:4px;padding:2px 4px;margin:0 .3em;vertical-align:.35em;cursor:help}
.dsum .dt-pv{margin-top:10px;font:italic 13.5px/1.45 'Source Serif 4',Charter,Georgia,serif;color:#7A6A48;background:#FBF6EA;border:1px dashed #E3D4AE;border-radius:8px;padding:6px 10px;cursor:pointer}.dsum .dt-pv:hover{border-style:solid}.dsum .dt-pv b{font:600 11px system-ui;letter-spacing:.04em;text-transform:uppercase;color:#9A8050;margin-right:6px;font-style:normal}
.dt2 input.sub{display:block;width:100%;box-sizing:border-box;margin-top:6px;font:italic 17px/1.3 'Source Serif 4',Charter,Georgia,serif;color:#3B434B}
.dt2 .btn{font:600 14px system-ui;border:0;background:#1F5C73;color:#fff;border-radius:8px;padding:7px 16px;cursor:pointer;width:auto}.dt2 .btn.alt{background:#fff;color:#3B434B;border:1px solid #D6CFC0;font-weight:500}.dt2 .okm{color:#1B6B30}.dt2 .err{color:#A33B0E}`;
  function css2() { css(); if (!document.getElementById('dt2-css')) { const s = document.createElement('style'); s.id = 'dt2-css'; s.textContent = CSS2; document.head.appendChild(s) } }
  const LABELS = { 'short-title': 'Short title', bibliography: 'Bibliography file', csl: 'Citation style', lang: 'Language', 'link-citations': 'Link citations', nocite: 'Listed, not cited' };

  async function chapter(cid, opts) {
    opts = opts || {}; css2();
    const ov = document.createElement('div'); ov.className = 'be-ov'; const box = document.createElement('div'); box.className = 'be-box dt2'; ov.appendChild(box); document.body.appendChild(ov); if (window.veWin) veWin(box, 'details');
    let dirty = false, moved = false; const close = async () => { if (dirty && !await (window.ask ? window.ask('Close without saving the changes?', 'Close') : Promise.resolve(window.confirm('Close without saving the changes?')))) return; ov.remove(); document.removeEventListener('keydown', key, true); if (moved) location.reload() };
    const key = e => { if (e.key === 'Escape' && !document.querySelector('.sg-ov,.ask-ov')) { e.preventDefault(); e.stopPropagation(); close() } };
    document.addEventListener('keydown', key, true);
    ov.addEventListener('mousedown', e => { if (e.target === ov) close() });
    box.innerHTML = '<div class=bd><p>Loading…</p></div>';
    const j = await get('/chapter/details?chapter=' + encodeURIComponent(cid));
    if (!j.ok) { box.innerHTML = '<div class=bd><p class=err>' + esc(j.error) + '</p></div>'; return }
    let raw = !!opts.raw; const au = j.authors.map(a => Object.assign({}, a)); const custom = j.custom.map(c => Object.assign({}, c)); const F = Object.assign({}, j.fields);
    let stages = (j.stages || j.statuses.map(s => ({ id: s, label: s, dot: '#BDB6A6' })));
    function grab() {
      if (raw) { const r = box.querySelector('#raw'); if (r) window._rawfm = r.value; return }
      ['title', 'subtitle', 'short-title', 'abstract', 'keywords', 'provisional-note', 'bibliography', 'link-citations', 'nocite', 'csl', 'lang', 'numbered-headings'].forEach(k => { const e = box.querySelector('#f-' + k); if (e) F[k] = e.value });
      box.querySelectorAll('.au').forEach((r, i) => { if (au[i]) ['name', 'affiliation', 'email', 'orcid'].forEach(k => { const e = r.querySelector('[data-k=' + k + ']'); if (e) { if (e.value) au[i][k] = e.value; else delete au[i][k] } }) });
      box.querySelectorAll('.kv').forEach((r, i) => { if (custom[i]) { custom[i].k = r.querySelector('[data-c=k]').value.trim(); custom[i].v = r.querySelector('[data-c=v]').value } });
    }
    const field = (k, v, ph) => '<label class=f><span>' + esc(LABELS[k] || k) + '</span><input id="f-' + k + '" value="' + esc(v) + '"' + (ph ? ' placeholder="' + esc(ph) + '"' : '') + '></label>';
    let moreOpen = !!(opts.more || opts.focus), drawn = false;   // the title takes the focus on the first drawing only (not after Add or ×)
    function draw() {
      const md = box.querySelector('details.more'); if (md) moreOpen = md.open;
      const bd0 = box.querySelector('.bd'), top = bd0 ? bd0.scrollTop : 0;
      const st = stages.slice(); if (F.status && !st.some(s => s.id === F.status)) st.push({ id: F.status, label: F.status, dot: '#BDB6A6' });
      const head = '<div class=hd><div><h2>' + esc((F.title || cid).replace(/[*_]/g, '')) + '</h2><div class=id>' + esc(cid) + '</div></div><span class=sp></span><button type=button class=xb aria-label=Close title="Close (Esc)">×</button></div>';
      const body = raw
        ? '<div class=card><div class=lab>Front matter as YAML</div><textarea class=raw id=raw spellcheck=false>' + esc(window._rawfm != null ? window._rawfm : j.raw) + '</textarea><p class=note>The text between the two <span class=mono>---</span> lines at the top of the file. Indentation matters.</p></div>'
        : '<div class=card><div class=lab>Title</div><input class=big id=f-title value="' + esc(F.title) + '" placeholder="Title">' +
          '<input class=sub id=f-subtitle value="' + esc(F.subtitle || '') + '" placeholder="Subtitle (optional)">' +
          '<label class=f style="margin-top:6px"><span>Short title</span><input id=f-short-title value="' + esc(F['short-title']) + '" placeholder="For running heads and the contents, if the title is long"></label>' +
          '</div>' +
          '<div class=card><div class=lab>Stage<span class=sp></span>' + (window.StageEd ? '<button type=button id=edst>Edit stages…</button>' : '') + '</div><div class=stages>' + st.map(s => '<button type=button data-st="' + esc(s.id) + '" class="' + (s.id === (F.status || '') ? 'on' : '') + '" style="' + (s.id === (F.status || '') ? 'color:' + (s.fg || '#3B434B') + ';background:' + (s.bg || '#F1EEE7') : '') + '"><i style="background:' + esc(s.dot) + '"></i>' + esc(s.label) + '</button>').join('') + '</div></div>' +
          '<div class=card><div class=lab>Authors<span class=sp></span>' + (j.complex.includes('author') ? '' : '<button type=button id=addau>＋ Add</button>') + '</div>' +
          (j.complex.includes('author') ? '<p class=note>The authors are written in a form this window cannot show; edit them as YAML.</p>' :
            (au.length ? '' : '<p class=note>No authors yet.</p>') + au.map((a, i) => '<div class=au><input data-k=name placeholder="Name" value="' + esc(a.name || '') + '"><input data-k=affiliation placeholder="Affiliation" value="' + esc(a.affiliation || '') + '"><button type=button class=x data-ra="' + i + '" title="Remove this author" aria-label=Remove>×</button>' +
              '<input data-k=email placeholder="Email" value="' + esc(a.email || '') + '"><input data-k=orcid placeholder="ORCID" value="' + esc(a.orcid || '') + '"><span></span></div>').join('')) + '</div>' +
          '<div class=card><div class=lab>Abstract</div><textarea class=abs id=f-abstract placeholder="No abstract yet">' + esc(F.abstract) + '</textarea>' +
          '<label class=f style="margin-top:10px"><span>Keywords</span><input id=f-keywords value="' + esc(F.keywords || '') + '" placeholder="e.g. Plethon; Bessarion; Aristotle (separate them with ;)"></label>' +
          '<p class=note>Printed under the abstract in Word and the PDF, and saved in the files’ properties.</p></div>' +
          '<details class=more' + (moreOpen ? ' open' : '') + '><summary>More: provisional note, bibliography, citation style, language, other fields</summary>' +
          '<div class=card><div class=lab>Provisional note</div><textarea class=abs id=f-provisional-note rows=2 style="min-height:56px" placeholder="e.g. This is a draft, to be shortened for publication.">' + esc(F['provisional-note'] || '') + '</textarea>' +
          '<p class=note>Printed under the abstract, small and in italics, in Word and the PDF; leave it empty for none. Not part of the word count.</p></div><div class=card>' +
          field('bibliography', F.bibliography) + field('csl', F.csl, 'only if this chapter uses another style') + field('lang', F.lang, 'e.g. en-US') +
          '<label class=f><span>Link citations</span><select id=f-link-citations>' + [['', 'As the volume'], ['true', 'Yes'], ['false', 'No']].map(([x, t]) => '<option value="' + x + '"' + (x === F['link-citations'] ? ' selected' : '') + '>' + t + '</option>').join('') + '</select></label>' +
          '<label class=f><span>Headings</span><select id=f-numbered-headings>' + [['', 'As set in Layout → Page and type'], ['false', 'Not numbered in this chapter']].map(([x, t]) => '<option value="' + x + '"' + (x === String(F['numbered-headings'] || '').replace(/^(no|off)$/, 'false') ? ' selected' : '') + '>' + t + '</option>').join('') + '</select></label>' +
          '<label class=f style="align-items:start"><span style="padding-top:6px">Listed, not cited</span><textarea id=f-nocite rows=2 placeholder="@key1, @key2: works in the bibliography without a citation in the text">' + esc(F.nocite) + '</textarea></label></div>' +
          '<div class=card><div class=lab>Other fields<span class=sp></span><button type=button id=addc>＋ Add</button></div>' +
          (custom.length ? '' : '<p class=note>Any other <span class=mono>key: value</span> you want at the top of the file.</p>') +
          custom.map((c, i) => '<div class=kv><input data-c=k placeholder="name" value="' + esc(c.k) + '"><input data-c=v placeholder="value" value="' + esc(c.v) + '"><button type=button class=x data-rc="' + i + '" title="Remove" aria-label=Remove>×</button></div>').join('') +
          (j.complex.filter(k => k !== 'author').length ? '<p class=note>Edit as YAML for: <span class=mono>' + esc(j.complex.filter(k => k !== 'author').join(', ')) + '</span></p>' : '') + '</div></details>';
      box.innerHTML = head + '<div class=bd>' + body + '</div><div class=ft><button type=button class=lk id=rawb>' + (raw ? '← Back to the form' : 'Edit as YAML') + '</button><span id=msg></span><span class=sp></span><button type=button class="btn alt" id=cancel>Cancel</button><button type=button class=btn id=save>Save</button></div>';
      window._rawfm = raw ? window._rawfm : null; pathButtons(box);
      { const bd1 = box.querySelector('.bd'); if (bd1 && top) bd1.scrollTop = top }
      box.querySelector('.xb').onclick = close; box.querySelector('#cancel').onclick = close;
      box.querySelector('#rawb').onclick = () => { grab(); raw = !raw; if (!raw) window._rawfm = null; draw() };
      box.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { grab(); F.status = b.dataset.st; dirty = true; draw() });
      const es = box.querySelector('#edst'); if (es) es.onclick = () => { grab(); StageEd.open({ v: CFG.v, token: CFG.token, onSaved: async (r, moves) => {
        grab(); stages = r.stages; if (moves[F.status || 'stub']) F.status = moves[F.status || 'stub'];
        if (r.moved.includes(cid)) { const n = await get('/chapter/details?chapter=' + encodeURIComponent(cid)); if (n.ok) j.sig = n.sig; moved = true }     // the file's own stage was moved: the page behind is read again on closing
        else if (F.status) { const n = await get('/chapter/details?chapter=' + encodeURIComponent(cid)); if (n.ok) stages = n.stages }
        draw(); try { if (window.parent !== window && window.parent.stagesChanged) window.parent.stagesChanged() } catch (e) { /* */ } } }) };
      box.querySelectorAll('[data-ra]').forEach(b => b.onclick = () => { grab(); au.splice(+b.dataset.ra, 1); dirty = true; draw() });
      box.querySelectorAll('[data-rc]').forEach(b => b.onclick = () => { grab(); custom.splice(+b.dataset.rc, 1); dirty = true; draw() });
      const aa = box.querySelector('#addau'); if (aa) aa.onclick = () => { grab(); au.push({ name: '' }); dirty = true; draw(); const l = [...box.querySelectorAll('.au [data-k=name]')].pop(); l && l.focus() };
      const ac = box.querySelector('#addc'); if (ac) ac.onclick = () => { grab(); custom.push({ k: '', v: '' }); dirty = true; draw(); const l = [...box.querySelectorAll('.kv [data-c=k]')].pop(); l && l.focus() };
      box.querySelectorAll('input,textarea,select').forEach(e => e.addEventListener('input', () => { dirty = true }));
      const ab = box.querySelector('#f-abstract'); if (ab) { const fit = () => { const sc = box.querySelector('.bd'), t = sc ? sc.scrollTop : 0; ab.style.height = 'auto'; ab.style.height = Math.min(420, Math.max(120, ab.scrollHeight + 2)) + 'px'; if (sc) sc.scrollTop = t };   /* keeps the place: 'auto' would shrink the page for a moment */ ab.addEventListener('input', fit); setTimeout(fit, 0) }
      box.querySelector('#save').onclick = async () => {
        grab(); const rawEl = box.querySelector('#raw');
        const payload = { chapter: cid, data: JSON.stringify(rawEl ? { sig: j.sig, raw: rawEl.value } : { sig: j.sig, fields: F, authors: j.complex.includes('author') ? null : au, custom: custom }) };
        const r = await post('/chapter/details-save', payload);
        if (!r.ok) { box.querySelector('#msg').innerHTML = '<span class=err>' + esc(r.error || 'not saved') + '</span>'; return }
        dirty = false; box.querySelector('#msg').innerHTML = '<span class=okm>' + (r.unchanged ? 'Nothing changed.' : 'Saved.') + '</span>';
        try { if (window.parent !== window && window.parent.refreshShell) window.parent.refreshShell() } catch (e) { /* */ }
        setTimeout(() => { if (opts.onSaved) { ov.remove(); document.removeEventListener('keydown', key, true); opts.onSaved(r) } else location.reload() }, 450);
      };
      if (raw) { const r = box.querySelector('#raw'); if (r) yamlColors(r) }
      if (!raw && !drawn) { const t = box.querySelector(opts.focus ? '#f-' + opts.focus : '#f-title') || box.querySelector('#f-title'); if (t && !opts.noFocus) { t.focus(); if (opts.focus) t.scrollIntoView({ block: 'center' }) } }
      drawn = true;
    }
    draw();
  }

  // ---- YAML in color: the text drawn again, colored, under a textarea whose own letters are transparent
  function yamlColors(ta) {
    const w = document.createElement('div'); w.className = 'yhl'; ta.before(w); const pre = document.createElement('pre'); pre.setAttribute('aria-hidden', 'true'); w.append(pre, ta);
    const val = v => { const m = /^(\s*)(.*?)(\s*)$/.exec(v); let x = m[2]; let c = '';
      const hm = /^(.*?)(\s+#.*)$/.exec(x); if (hm && !/^["']/.test(x)) { x = hm[1]; c = '<span class=yc>' + esc(hm[2]) + '</span>' }
      const cls = /^(["']).*\1$/.test(x) ? 'ys' : /^(true|false|null|~|-?\d+(\.\d+)?)$/.test(x) ? 'yn' : /^[|>][-+]?$/.test(x) ? 'yo' : 'yv';
      return m[1] + (x ? '<span class=' + cls + '>' + esc(x) + '</span>' : '') + c + m[3] };
    const line = l => { if (/^\s*#/.test(l) || /^(---|\.\.\.)\s*$/.test(l)) return '<span class=yc>' + esc(l) + '</span>';
      const m = /^(\s*)(- )?([^\s:#][^:#]*?)(:)(\s|$)(.*)$/.exec(l);
      if (m) return m[1] + (m[2] ? '<span class=yd>- </span>' : '') + '<span class=yk>' + esc(m[3]) + '</span><span class=yd>:</span>' + m[5] + val(m[6]);
      const d = /^(\s*)(- )(.*)$/.exec(l); if (d) return d[1] + '<span class=yd>- </span>' + val(d[3]);
      return val(l) };
    const paint = () => { pre.innerHTML = ta.value.split('\n').map(line).join('\n') + '\n'; pre.scrollTop = ta.scrollTop };
    ta.addEventListener('input', paint); ta.addEventListener('scroll', () => { pre.scrollTop = ta.scrollTop });
    try { new ResizeObserver(() => { pre.style.height = ta.offsetHeight + 'px' }).observe(ta) } catch (e) { /* */ }
    paint();
  }

  // ---- the same details, read only: a summary card (the top of a chapter in Edit), with links into the window above
  function summaryCard(fm, opts) {
    css2(); opts = opts || {};
    const y = fm || '';
    const f = k => { const m = new RegExp('^' + k + ':[ \\t]*(.*)$', 'm').exec(y); if (!m) return ''; let v = m[1].trim(); if (v === '|' || v === '>' || v === '|-' || v === '>-') { const rest = y.slice(m.index + m[0].length + 1).split('\n'); const out = []; for (const l of rest) { if (/^\s+\S/.test(l) || l === '') out.push(l.trim()); else break } v = out.join(' ').trim() } return v.replace(/^["']|["']$/g, '') };
    const who = []; let cur = null;
    y.split('\n').forEach(l => { let m = l.match(/^\s*-\s*name:\s*["']?(.*?)["']?\s*$/); if (m) { cur = { name: m[1] }; who.push(cur); return } m = l.match(/^\s+affiliation:\s*["']?(.*?)["']?\s*$/); if (m && cur) cur.aff = m[1] });
    if (!who.length) { const m = y.match(/^author:\s*["']?(.+?)["']?\s*$/m); if (m) m[1].split(/\s*(?:;|\band\b)\s*/).forEach(n => who.push({ name: n })) }
    // as printed: no * or _, and -- / --- as en and em dashes
    const plain = s => s.replace(/[*_]/g, '').replace(/---/g, '—').replace(/--/g, '–');
    const st = opts.stage || null;
    const c = document.createElement('div'); c.className = 'dsum';
    c.innerHTML = '<div class=dt-t></div><div class=dt-s></div><div class=dt-row><div class=dt-a></div><span class=dt-st></span><span class=sp></span><button type=button class=dt-ed>Details…</button></div><div class=dt-ab></div>';
    const brk = '<span class=dt-br title="A line break in the title: Word and the PDF start a new line here. The // itself is not printed.">//</span>';
    const tline = t => esc(t).split(/\s+\/\/\s+/).join(brk);
    c.querySelector('.dt-t').innerHTML = tline(plain(f('title')) || 'Untitled');
    const sub = plain(f('subtitle')); if (sub) c.querySelector('.dt-s').innerHTML = tline(sub); else c.querySelector('.dt-s').remove();
    c.querySelector('.dt-a').innerHTML = who.map(a => '<span><b>' + esc(plain(a.name)) + '</b>' + (a.aff ? ' <i>' + esc(plain(a.aff)) + '</i>' : '') + '</span>').join('');
    if (!who.length) c.querySelector('.dt-row').classList.add('bare');   // no authors: the row takes no room under the title
    c.querySelector('.dt-st').remove();   // the stage is in the window bar
    const ab = plain(f('abstract')); const abe = c.querySelector('.dt-ab'); if (ab) { abe.textContent = ab; abe.title = 'Abstract' } else abe.remove();
    const pv = plain(f('provisional-note'));            // shown only when the chapter has one
    if (pv) { const pe = document.createElement('div'); pe.className = 'dt-pv'; pe.title = 'Click to change it (Details ▸ More)'; pe.innerHTML = '<b>Provisional note</b>'; pe.append(pv);
      pe.onclick = e => { e.stopPropagation(); opts.onDetails && opts.onDetails('provisional-note') }; (c.querySelector('.dt-ab') || c.querySelector('.dt-row')).after(pe) }
    c.querySelector('.dt-ed').onclick = e => { e.stopPropagation(); opts.onDetails && opts.onDetails() };
    return c;
  }

  async function volume(host) {
    css(); const j = await get('/volume/meta'); if (!j.ok) { host.textContent = j.error; return }
    const V = j.volume, P = j.project;
    host.className = (host.className || '') + ' dt';
    host.innerHTML = '<div class=row2><label>Title</label>' + inp('v-title', V.title) + '<label>Subtitle</label>' + inp('v-subtitle', V.subtitle) +
      '<label>Editors</label><textarea id=v-editors rows=3 placeholder="one name per line">' + esc(V.editors.join('\n')) + '</textarea>' + '<label>Publisher</label>' + inp('v-publisher', V.publisher) + '</div>' +
      '<p class=note>These are in the <span class=mono>volume:</span> block of chapters/_toc.yaml.</p>' +
      '<details style="margin-top:14px"><summary style="cursor:pointer;color:#1F5C73;font-weight:600">project.yaml — names and folders</summary><div class=row2>' +
      P.map((p, i) => '<label title="' + esc(p.comment) + '">' + esc(p.k) + '</label><input data-p="' + esc(p.k) + '" value="' + esc(p.v) + '">').join('') +
      '</div><p class=note>The volume’s short name is used in file names. The folder entries rarely need changing; a wrong path breaks the app until it is put back (History and undo can do that).</p></details>' +
      '<div class=foot style="margin-top:12px"><span id=vmsg></span><span class=sp></span><button type=button class=btn id=vsave>Save</button></div>';
    pathButtons(host);
    host.querySelector('#vsave').onclick = async () => {
      const project = {}; host.querySelectorAll('[data-p]').forEach(e => project[e.dataset.p] = e.value);
      const data = { sig: j.sig, volume: { title: host.querySelector('#v-title').value, subtitle: host.querySelector('#v-subtitle').value, publisher: host.querySelector('#v-publisher').value, editors: host.querySelector('#v-editors').value.split('\n') }, project };
      const r = await post('/volume/meta-save', { data: JSON.stringify(data) });
      host.querySelector('#vmsg').innerHTML = r.ok ? '<span class=okm>' + (r.changed ? 'Saved. It is a change to tracked files: sync when you are happy with it.' : 'Nothing changed.') + '</span>' : '<span class=err>' + esc(r.error || 'not saved') + '</span>';
      if (r.ok && r.changed) setTimeout(() => location.reload(), 1200);
    };
  }
  window.Details = { config(c) { Object.assign(CFG, c) }, chapter, volume, summaryCard };
})();
