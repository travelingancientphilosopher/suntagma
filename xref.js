/* xref.js --- Insert ▸ Cross-reference… and Insert ▸ Table… for the Edit view (both its text and its Markdown).

   A cross-reference points at a heading of the chapter, or at a marked place ([]{#pg-KEY}); it prints the page number
   (the house style's pageref.lua fills it in, in Word and in the PDF) or the heading's own words. "Mark this place"
   puts a new []{#pg-KEY} where the caret is.

   XRef.crossRef(anchorEl, getMd, insert, o)  getMd() -> the chapter's Markdown; insert(md) puts text at the caret;
                                              o.book: /xref/targets, to search the whole book; o.chapter: this chapter
   XRef.table(anchorEl, insertTable)        insertTable(md) adds a table after the current paragraph
*/
(function () {
  'use strict';
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  // pandoc's automatic identifier for a heading
  function autoId(t) {
    let s = t.replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[\^[^\]]+\]/g, '').replace(/[*_`]/g, '').toLowerCase();
    s = s.replace(/[^\p{L}\p{N}\s_.-]/gu, '').trim().replace(/\s+/g, '-').replace(/^[^\p{L}]+/u, '');
    return s || 'section';
  }
  // a target's words as the text shows them: emphasis, dashes and curly quotes drawn, note marks, links' addresses and
  // CriticMarkup's old words left out (a suggestion shows its new words)
  let LAB = {};                                       // citation key -> "Author 1999", as the editor shows citations
  function pretty(t) {
    t = String(t || '').replace(/\[((?:[^\]\[]*?)-?@[^\]]*)\]/g, (m, c) => c.replace(/-?@([A-Za-z0-9_][\w:.#$%&\-+?<>~\/]*)/g, (x, k) => { k = k.replace(/[.:;,]+$/, ''); return (LAB[k] || k) + x.slice(x.indexOf(k) + k.length - x.indexOf('@') + x.indexOf('@')).slice(0, 0); })).replace(/\{~~[\s\S]*?~>([\s\S]*?)~~\}/g, '$1').replace(/\{\+\+([\s\S]*?)\+\+\}/g, '$1').replace(/\{--[\s\S]*?--\}/g, '')
      .replace(/\{>>[\s\S]*?<<\}/g, '').replace(/\{==([\s\S]*?)==\}/g, '$1')
      .replace(/\[\^[^\]\s]+\]/g, '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[([^\]]*)\]\{[^}]*\}/g, '$1')
      .replace(/\\([^\w\s])/g, '$1').replace(/---/g, '\u2014').replace(/--/g, '\u2013')
      .replace(/(^|[\s([{\u2014\u2013-])"/g, '$1\u201c').replace(/"/g, '\u201d').replace(/(^|[\s([{\u2014\u2013-])'/g, '$1\u2018').replace(/'/g, '\u2019');
    t = t.replace(/\s+/g, ' ').trim(); if (t.length > 110) t = t.slice(0, 108).replace(/\s+\S*$/, '') + '…';   // cut after it reads as text
    return esc(t).replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/(^|[^\w*])[*_]([^*_]+)[*_](?![\w*])/g, '$1<i>$2</i>').replace(/(^|\s)[*_]+(?=\w)|(\w)[*_]+(?=\s|…|$)/g, '$1$3');
  }
  function targets(md) {
    const out = [], ids = new Set();
    let inFm = /^---\n/.test(md), inCm = false;
    md.split('\n').forEach((l, i) => {
      if (inFm) { if (i > 0 && /^(---|\.\.\.)\s*$/.test(l)) inFm = false; return; }
      if (inCm) { if (/-->/.test(l)) inCm = false; return; }
      if (/^\s*<!--/.test(l) && !/-->/.test(l)) { inCm = true; return; }
      const h = l.match(/^(#{1,6})\s+(.*?)\s*(\{([^}~+=>-][^}]*)\})?\s*$/);
      if (h) {
        const attrs = h[4] || ''; if (/\.unnumbered|\.unlisted/.test(attrs) && /bibliography|references/i.test(h[2])) return;
        const id = (attrs.match(/#([\w:.-]+)/) || [])[1] || autoId(h[2]);
        let k = id, n = 1; while (ids.has(k)) k = id + '-' + (n++); ids.add(k);
        out.push({ kind: 'heading', level: h[1].length, text: h[2].replace(/\s*\[\^[^\]\s]+\]/g, ''), id: k });
      }
      l.replace(/\[\]\{#pg-([\w:.-]+)\}/g, (m, k) => { if (!/-end$/.test(k)) out.push({ kind: 'mark', text: k, id: k, line: l.replace(/\[\]\{#[^}]*\}/g, '').trim().slice(0, 300) }); return m; });
    });
    // the notes, numbered as pandoc numbers them: in the order they are first referred to in the text (fnref.lua)
    const body = md.replace(/^---\n[\s\S]*?\n(?:---|\.\.\.)(?=\n|$)/, '').replace(/<!--[\s\S]*?-->/g, '');
    const defs = {}; body.replace(/^\[\^([^\]\s]+)\]:[ \t]*(.*)$/gm, (m, k, t) => { defs[k] = t; return m; });
    const num = {}; let n = 0;
    body.replace(/\[\^([^\]\s]+)\](?!:)/g, (m, k) => { if (!(k in num) && k in defs) num[k] = ++n; return m; });
    Object.keys(num).forEach(k => out.push({ kind: 'note', id: k, n: num[k], text: defs[k].replace(/\s+/g, ' ').trim().slice(0, 400) }));
    return out;
  }
  let open = null;
  function close() { if (open) { open.remove(); open = null; document.removeEventListener('mousedown', out, true); } }
  function out(e) { if (open && !open.contains(e.target)) close(); }
  function pop(anchor, w) {
    close(); const p = document.createElement('div'); p.className = 'xr-pop'; p.style.width = (w || 420) + 'px'; document.body.appendChild(p); open = p;
    const r = anchor ? anchor.getBoundingClientRect() : { left: innerWidth / 2 - 210, bottom: 90 };
    p.style.left = Math.max(8, Math.min(r.left, innerWidth - (w || 420) - 8)) + 'px'; p.style.top = (r.bottom + 6) + 'px';
    setTimeout(() => document.addEventListener('mousedown', out, true), 0);
    p.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); } });
    return p;
  }

  // o: {book: url of /xref/targets (the whole book can be searched), chapter: this chapter's id}
  function crossRef(anchor, getMd, insert, o) {
    o = o || {}; LAB = o.labels || {};
    const p = pop(anchor, 520);
    let mine = [], book = null, sel = 0, scope = o.book ? (lsGet('xr-scope') || 'book') : 'here', pre = lsGet('xr-pre') || '', how = {};
    const seg = (cls, items, on) => '<span class="xr-how ' + cls + '" role=group>' + items.map(([k, t]) => '<button type=button data-h="' + k + '"' + (k === on ? ' class=on' : '') + '>' + t + '</button>').join('') + '</span>';
    p.innerHTML = '<h4>Insert a cross-reference</h4><div class=xr-top>' + (o.book ? seg('xr-scope', [['here', 'This chapter'], ['book', 'Whole book']], scope) : '') +
      '<span style="flex:1"></span><span class=xr-lab>Before it</span>' + seg('xr-pre', [['', 'none'], ['cf. ', 'cf.'], ['see ', 'see']], pre) + '</div>' +
      '<input type=text placeholder="Find a section, a heading, a note or a marked place…"><div class=xr-list role=listbox></div>' +
      '<div class=xr-shows><span class=xr-lab>Shows as</span><span class=xr-how id=xr-as></span></div>' +
      '<div class=xr-prev><span class=xr-lab>In the text:</span><span class=xr-pv></span><span style="flex:1"></span><code class=xr-md></code></div>' +
      '<div class=xr-row><button type=button class=xr-mark title="Put a marker at the caret that other places can point to">＋ Mark this place…</button><span style="flex:1"></span><button type=button class=xr-no>Cancel</button><button type=button class=xr-ok>Insert</button></div>' +
      '<p class=xr-note>Page and line numbers are filled in when the Word file or PDF is made (in Word: select all and press F9), so they stay right when the text moves.</p>';
    const q = p.querySelector('input'), box = p.querySelector('.xr-list');
    Promise.resolve(getMd()).then(md => { mine = targets(md || ''); draw(); });
    if (o.book) fetch(o.book).then(r => r.json()).then(j => { book = (j.targets || []); draw(); }).catch(() => { book = []; });
    // what a target can show: its number (a section), its page, its words (a heading), a note's number
    const ways = t => t.kind === 'sec' ? [['num', t.id + ' (page.line in the PDF)']] : t.kind === 'note' ? [['note', 'n. ' + t.n]] :
      t.kind === 'heading' ? [['page', 'p. 12'], ['title', 'its words']] : [['page', 'p. 12']];
    function md(t) {
      const w = how[t.kind] && ways(t).some(x => x[0] === how[t.kind]) ? how[t.kind] : ways(t)[0][0];
      const m = t.kind === 'note' ? 'n. [' + t.n + '](#fn-' + t.id + ')' : t.kind === 'sec' ? '[' + t.id + '](#' + t.id + ')' :
        w === 'title' ? '[' + t.text + '](#' + t.id + ')' : 'p. [xxx](#pg-' + t.id + ')';
      return { m: pre + m, w };
    }
    function list() {
      const out = [];
      if (scope === 'book' && book) {
        book.filter(t => t.kind === 'sec').forEach(t => out.push(Object.assign({ g: 'Text · sections' }, t)));
        book.filter(t => t.kind !== 'sec').forEach(t => out.push(Object.assign({ g: 'Chapters, headings and marked places', here: t.chapter === o.chapter }, t)));
        mine.filter(t => t.kind === 'note').forEach(t => out.push(Object.assign({ g: 'Notes in this chapter' }, t)));
      } else mine.forEach(t => out.push(Object.assign({ g: t.kind === 'note' ? 'Notes' : 'Headings and marked places' }, t)));
      return out;
    }
    function draw() {
      const f = q.value.trim().toLowerCase();
      const hit = t => !f || [t.text, t.text2, t.id, t.where, String(t.n || '')].some(x => x && String(x).toLowerCase().includes(f));
      const shown = list().filter(hit).slice(0, 200);
      sel = Math.min(sel, Math.max(0, shown.length - 1));
      box.innerHTML = shown.length ? '' : '<div class=xr-empty>' + (f ? 'Nothing matches.' : scope === 'book' && !book ? 'Looking through the book…' : 'Nothing to point at yet: no headings, notes or marked places.') + '</div>';
      let g = null;
      shown.forEach((t, i) => {
        if (t.g !== g) { g = t.g; const h = document.createElement('div'); h.className = 'xr-g'; h.textContent = g; box.append(h); }
        const d = document.createElement('div'); d.className = 'xr-it' + (i === sel ? ' on' : ''); d.setAttribute('role', 'option');
        const k = t.kind === 'note' ? 'n. ' + t.n : t.kind === 'sec' ? '§' : t.kind === 'heading' ? '§'.repeat(Math.min(t.level || 1, 3)) : '⚑';
        const words = t.kind === 'sec' ? '<b>' + esc(t.id) + '</b> ' + pretty(t.text || t.text2 || '') : pretty(t.text) + (t.line ? ' <i>' + pretty(t.line) + '</i>' : '');
        // beside it: the chapter it is in (whole book), or a marked place's name; a note's or a heading's own name is for the file only
        const side = t.where && scope === 'book' && o.book ? (t.chapter === o.chapter ? 'this chapter' : t.where) : t.kind === 'mark' ? '#' + t.id : '';
        d.innerHTML = '<span class=xr-k>' + k + '</span><span>' + words + '</span><span class=xr-id>' + esc(side) + '</span>';
        d.onclick = () => { sel = i; draw(); }; d.ondblclick = () => { sel = i; go(); }; box.append(d);
      });
      box._shown = shown;
      const cur = shown[sel], as = p.querySelector('#xr-as');
      as.innerHTML = ''; p.querySelector('.xr-pv').textContent = ''; p.querySelector('.xr-md').textContent = '';
      if (cur) {
        const r = md(cur);
        ways(cur).forEach(([k, t]) => { const b = document.createElement('button'); b.type = 'button'; b.textContent = t; b.className = k === r.w ? 'on' : ''; b.onclick = () => { how[cur.kind] = k; draw(); }; as.append(b); });
        p.querySelector('.xr-pv').textContent = r.m.replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/xxx/, '12');
        p.querySelector('.xr-md').textContent = r.m;
        const it = box.querySelector('.xr-it.on'); if (it) it.scrollIntoView({ block: 'nearest' });
      }
    }
    function go() { const t = (box._shown || [])[sel]; if (!t) return; close(); insert(md(t).m); }
    q.oninput = () => { sel = 0; draw(); };
    q.onkeydown = e => { const n = (box._shown || []).length; if (e.key === 'ArrowDown') { sel = Math.min(n - 1, sel + 1); draw(); e.preventDefault(); } else if (e.key === 'ArrowUp') { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); } else if (e.key === 'Enter') { e.preventDefault(); go(); } };
    p.querySelectorAll('.xr-scope button').forEach(b => b.onclick = () => { scope = b.dataset.h; lsSet('xr-scope', scope); sel = 0; p.querySelectorAll('.xr-scope button').forEach(x => x.classList.toggle('on', x === b)); draw(); q.focus(); });
    p.querySelectorAll('.xr-pre button').forEach(b => b.onclick = () => { pre = b.dataset.h; lsSet('xr-pre', pre); p.querySelectorAll('.xr-pre button').forEach(x => x.classList.toggle('on', x === b)); draw(); q.focus(); });
    p.querySelector('.xr-no').onclick = close; p.querySelector('.xr-ok').onclick = go;
    p.querySelector('.xr-mark').onclick = () => {          // a name for the new place, asked in the popover itself
      const name = (q.value.trim() || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '');
      p.innerHTML = '<h4>Mark this place</h4><p class=xr-note style="margin:0 0 4px">A short name for it (letters, digits and dashes), e.g. plato-republic</p>' +
        '<input type=text class=xr-name><div class=xr-row><span style="flex:1"></span><button type=button class=xr-no>Cancel</button><button type=button class=xr-ok>Mark</button></div>';
      const inp = p.querySelector('.xr-name'); inp.value = name; inp.focus(); inp.select();
      const ok = () => { const key = inp.value.toLowerCase().replace(/[^\p{L}\p{N}_.-]+/gu, '-').replace(/^-+|-+$/g, ''); if (!key) { inp.focus(); return; } close(); insert('[]{#pg-' + key + '}'); };
      p.querySelector('.xr-no').onclick = close; p.querySelector('.xr-ok').onclick = ok;
      inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); ok(); } };
    };
    q.focus();
  }
  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { } }

  function table(anchor, insertTable) {
    const p = pop(anchor, 260), R = 8, C = 6; let r0 = 3, c0 = 3;
    p.innerHTML = '<h4>Insert a table</h4><div class=xr-grid></div><div class=xr-size>3 × 3</div><label class=xr-hd><input type=checkbox checked> First row is a header</label>';
    const g = p.querySelector('.xr-grid'), sz = p.querySelector('.xr-size');
    for (let r = 1; r <= R; r++) for (let c = 1; c <= C; c++) { const d = document.createElement('i'); d.dataset.r = r; d.dataset.c = c; g.append(d); }
    const paint = () => { g.querySelectorAll('i').forEach(d => d.classList.toggle('on', +d.dataset.r <= r0 && +d.dataset.c <= c0)); sz.textContent = c0 + ' columns × ' + r0 + ' rows'; };
    g.onmouseover = e => { const d = e.target.closest('i'); if (!d) return; r0 = +d.dataset.r; c0 = +d.dataset.c; paint(); };
    g.onclick = () => {
      const hd = p.querySelector('.xr-hd input').checked, cells = n => '| ' + Array.from({ length: c0 }, (_, i) => n(i)).join(' | ') + ' |';
      const rows = [cells(i => hd ? 'Heading ' + (i + 1) : '   '), cells(() => '---')];
      for (let r = hd ? 1 : 0; r < r0; r++) rows.push(cells(() => '   '));     // without a header row, the first row stays empty
      close(); insertTable(rows.join('\n'));
    };
    paint();
  }

  const CSS = `.xr-pop{position:fixed;z-index:320;background:#fff;border:1px solid #D6CFC0;border-radius:12px;box-shadow:0 12px 34px rgba(0,0,0,.18);padding:12px 14px;font:13.5px/1.45 system-ui;color:#23272B}
.xr-pop h4{margin:0 0 8px;font:600 13.5px system-ui}.xr-pop input[type=text]{width:100%;box-sizing:border-box;font:14px system-ui;border:1px solid #D6CFC0;border-radius:7px;padding:6px 8px;margin:6px 0}
.xr-how{display:inline-flex;background:#EFEBE2;border-radius:8px;padding:2px}.xr-how button{border:0;background:none;border-radius:6px;padding:3px 10px;font:12.5px system-ui;cursor:pointer;color:#3B434B}.xr-how button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.xr-list{max-height:260px;overflow:auto;margin:2px -4px}.xr-it{display:flex;gap:8px;align-items:baseline;padding:5px 8px;border-radius:7px;cursor:pointer}.xr-it:hover{background:#F5F2EA}.xr-it.on{background:#DCE9EE}
.xr-it .xr-k{color:#8A9096;width:22px;flex:none;font-size:12px}.xr-it span:nth-child(2){flex:1;min-width:0}.xr-it i{color:#7A8088}.xr-id{color:#9AA0A6;font:11.5px ui-monospace,Menlo,monospace;max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:none}.xr-empty{color:#7A8088;padding:8px}
.xr-row{display:flex;gap:6px;align-items:center;margin-top:8px}.xr-row button{font:13px system-ui;border:1px solid #D6CFC0;background:#fff;border-radius:7px;padding:4px 10px;cursor:pointer}.xr-row .xr-ok{background:#1F5C73;border-color:#1F5C73;color:#fff;font-weight:600}.xr-row .xr-mark{border-style:dashed;color:#1F5C73}
.xr-note{color:#7A8088;font-size:12px;margin:8px 0 0}
.xr-top,.xr-shows,.xr-prev{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.xr-shows{margin-top:8px;padding-top:8px;border-top:1px solid #EEE9DE}.xr-lab{color:#6A7178;font-size:12.5px}
.xr-prev{margin-top:8px;background:#F8F6F1;border-radius:7px;padding:6px 9px}.xr-pv{font:15px 'Source Serif 4',Georgia,serif}.xr-md{font:11.5px ui-monospace,Menlo,monospace;color:#5E656C}
.xr-g{font:600 10.5px system-ui;letter-spacing:.07em;text-transform:uppercase;color:#8A9096;margin:8px 8px 2px}.xr-it b{font-weight:600}.xr-id{max-width:170px}
.xr-grid{display:grid;grid-template-columns:repeat(6,26px);gap:3px}.xr-grid i{display:block;height:20px;border:1px solid #D6CFC0;border-radius:3px;background:#fff;cursor:pointer}.xr-grid i.on{background:#DCE9EE;border-color:#7FA9B8}
.xr-size{color:#5E656C;font-size:12.5px;margin:6px 0}.xr-hd{display:flex;gap:6px;align-items:center;font-size:13px}`;
  const st = document.createElement('style'); st.textContent = CSS; document.head.appendChild(st);
  window.XRef = { crossRef, table, targets, autoId };
})();
