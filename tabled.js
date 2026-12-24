/* tabled.js --- a pipe table in the Edit view, edited as a table: type in the cells, Tab and Enter move between them,
   and a small bar over the table adds and removes rows and columns, sets the header row and each column's alignment.
   What is typed is written back as a tidy pipe table (columns padded), so the Markdown stays readable.

   TabEd.parse(md)   -> {pre, rows:[[cell md]], hdr, align:['', 'l', 'c', 'r'], post} or null (not a pipe table)
   TabEd.serialize(t)-> the Markdown again
   TabEd.mount(host, md, {draw, mdOf, onChange(md, step), onMarkdown(), onRemove(), locked()})  draws the table into host
     step: a row, a column or a setting (a step of its own for undo), not typing. The mounted table has focus(r, c),
     select() (the whole table: Backspace, Delete or cut takes it out through onRemove, copy gives its Markdown)
     and goTo(md) (the caret in the first cell that differs from md, after undo)
*/
(function () {
  'use strict';
  const SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

  function splitRow(l) {                     // '| a | b \| c |' -> ['a', 'b \| c'] (a | inside `code` is not a border)
    let s = l.trim();
    if (s.startsWith('|')) s = s.slice(1);
    if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);
    const out = []; let cur = '', tick = false;
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (c === '\\' && s[i + 1] === '|') { cur += '\\|'; i++; continue; }
      if (c === '`') tick = !tick;
      if (c === '|' && !tick) { out.push(cur.trim()); cur = ''; continue; }
      cur += c;
    }
    out.push(cur.trim());
    return out;
  }

  function parse(md) {
    const lines = String(md || '').replace(/\s+$/, '').split('\n');
    const first = lines.findIndex(l => /^\s*\|/.test(l));
    if (first < 0) return null;
    let last = first; while (last + 1 < lines.length && /^\s*\|/.test(lines[last + 1])) last++;
    const tl = lines.slice(first, last + 1);
    if (tl.length < 2 || !SEP.test(tl[1])) return null;
    const pre = lines.slice(0, first), post = lines.slice(last + 1);
    if (pre.some(l => l.trim()) && !/^(Table)?:\s/.test(pre.join('\n').trim())) return null;    // only a caption may stand around it
    if (post.some(l => l.trim()) && !/^(Table)?:\s/.test(post.join('\n').trim())) return null;
    const align = splitRow(tl[1]).map(c => { const a = c.startsWith(':'), z = c.endsWith(':'); return a && z ? 'c' : z ? 'r' : a ? 'l' : ''; });
    let rows = [splitRow(tl[0])].concat(tl.slice(2).map(splitRow));
    const n = Math.max(align.length, ...rows.map(r => r.length));
    rows = rows.map(r => { const x = r.slice(0, n); while (x.length < n) x.push(''); return x; });
    while (align.length < n) align.push('');
    const hdr = rows[0].some(c => c);
    return { pre: pre.join('\n'), rows: hdr ? rows : rows.slice(1).length ? rows.slice(1) : [rows[0]], hdr, align, post: post.join('\n') };
  }

  const width = s => [...s].length;
  function serialize(t) {
    const n = t.align.length;
    const clean = c => String(c || '').replace(/\s*\n\s*/g, ' ').replace(/(^|[^\\])\|/g, '$1\\|').trim();
    const head = t.hdr ? t.rows[0].map(clean) : Array(n).fill('');
    const body = (t.hdr ? t.rows.slice(1) : t.rows).map(r => r.map(clean));
    const w = t.align.map((a, i) => Math.max(3, width(head[i]), ...body.map(r => width(r[i] || ''))));
    const pad = (s, i) => s + ' '.repeat(w[i] - width(s));
    const line = r => '| ' + r.map(pad).join(' | ') + ' |';
    const sep = '|' + t.align.map((a, i) => { const k = w[i] + 2; return a === 'c' ? ':' + '-'.repeat(k - 2) + ':' : a === 'r' ? '-'.repeat(k - 1) + ':' : a === 'l' ? ':' + '-'.repeat(k - 1) : '-'.repeat(k); }).join('|') + '|';
    const out = [line(head), sep].concat(body.map(line)).join('\n');
    return [t.pre, out, t.post].filter(x => x && x.trim()).join('\n');
  }

  const ICON = {
    rowA: '<path d="M2 9h12v5H2zM8 2v5M5.5 4.5H10.5"/>', rowB: '<path d="M2 2h12v5H2zM8 9v5M5.5 11.5h5"/>',
    colL: '<path d="M9 2h5v12H9zM2 8h5M4.5 5.5v5"/>', colR: '<path d="M2 2h5v12H2zM9 8h5M11.5 5.5v5"/>',
    delR: '<path d="M2 5h12v6H2zM6 7l4 2M10 7l-4 2"/>', delC: '<path d="M5 2h6v12H5zM7 6l2 4M9 6l-2 4"/>',
    hdr: '<path d="M2 3h12v10H2zM2 6.5h12"/><path d="M2 3h12v3.5H2z" fill="currentColor" stroke="none" opacity=".35"/>',
    al: '<path d="M2 4h12M2 7h8M2 10h12M2 13h8"/>', ac: '<path d="M2 4h12M4 7h8M2 10h12M4 13h8"/>', ar: '<path d="M2 4h12M6 7h8M2 10h12M6 13h8"/>',
    all: '<path d="M4.5 4.5h7v7h-7zM4.5 8h7M8 4.5v7"/><path d="M1.5 4V1.5H4M12 1.5h2.5V4M14.5 12v2.5H12M4 14.5H1.5V12"/>',
    del: '<path d="M2.5 4.5h11M6.5 4.5v-2h3v2M4 4.5l.7 9h6.6l.7-9M6.8 7v4M9.2 7v4"/>',
    md: '<path d="M2 4h12v8H2zM4 10V6l2 2 2-2v4M11 6v4M9.5 8.5 11 10l1.5-1.5"/>'
  };
  const svg = k => '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICON[k] + '</svg>';

  function css() {
    if (document.getElementById('tabled-css')) return;
    const st = document.createElement('style'); st.id = 'tabled-css';
    st.textContent = '.wtab-w{position:relative;margin:0 0 1em;font:inherit;white-space:normal;cursor:auto}' +
      '.wtab{border-collapse:collapse;width:auto;min-width:50%;max-width:100%;font-size:.92em;line-height:1.45}' +
      '.wtab th,.wtab td{border:1px solid #DDD6C6;padding:5px 9px;min-width:3em;vertical-align:top;outline:none;user-select:text;-webkit-user-select:text}' +
      '.wtab th{background:#F3F0E8;font-weight:600;text-align:left}.wtab .cur{box-shadow:inset 0 0 0 2px #7FA9BA;background:#FDFCF9}' +
      '.wtab-w:focus{outline:none}.wtab-w.sel .wtab{outline:2px solid #7FA9BA;outline-offset:1px}.wtab-w.sel th,.wtab-w.sel td{background:#DCE9EE}.wtab-w.sel ::selection{background:transparent}' +
      '.wtab [data-al=c]{text-align:center}.wtab [data-al=r]{text-align:right}' +
      '.wtab-bar{position:absolute;left:0;bottom:100%;margin-bottom:4px;display:none;gap:1px;align-items:center;background:#fff;border:1px solid #DDD6C6;border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.1);padding:2px;z-index:20}' +
      '.wtab-w.on .wtab-bar{display:flex}body.locked .wtab-w .wtab-bar{display:none!important}' +
      '.wtab-bar button{width:26px;height:24px;border:0;background:none;border-radius:5px;color:#3B434B;display:flex;align-items:center;justify-content:center;cursor:pointer}' +
      '.wtab-bar button:hover{background:#EDE9DF}.wtab-bar button.on{background:#DCE9EE;color:#123E4F}.wtab-bar i{width:1px;height:16px;background:#E3DED3;margin:0 3px}';
    document.head.append(st);
  }

  function mount(host, md, o) {
    css();
    const t = parse(md); if (!t) return null;
    let cur = { r: 0, c: 0 };
    const wrap = document.createElement('div'); wrap.className = 'wtab-w'; wrap.tabIndex = -1;
    const bar = document.createElement('div'); bar.className = 'wtab-bar'; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', 'Table');
    const tbl = document.createElement('table'); tbl.className = 'wtab';
    wrap.append(bar, tbl); host.append(wrap);
    const btn = (k, title, f) => { const b = document.createElement('button'); b.type = 'button'; b.title = title; b.setAttribute('aria-label', title); b.innerHTML = svg(k);
      b.addEventListener('mousedown', e => e.preventDefault()); b.onclick = e => { e.stopPropagation(); f(); }; bar.append(b); return b; };
    const sep = () => bar.append(document.createElement('i'));

    function read() { const cells = [...tbl.rows].map(tr => [...tr.cells].map(td => o.mdOf(td))); t.rows = cells; }
    function changed(step) { read(); o.onChange(serialize(t), step); }
    function draw(focus) {
      tbl.innerHTML = '';
      t.rows.forEach((r, ri) => {
        const tr = tbl.insertRow();
        r.forEach((c, ci) => {
          const td = document.createElement(t.hdr && ri === 0 ? 'th' : 'td');
          td.dataset.al = t.align[ci] || ''; td.contentEditable = o.locked() ? 'false' : 'true'; td.spellcheck = true;
          o.draw(c, td); tr.append(td);
        });
      });
      hb.classList.toggle('on', t.hdr); alB.forEach(([a, b]) => b.classList.toggle('on', (t.align[cur.c] || 'l') === a || (!t.align[cur.c] && a === 'l')));
      if (focus) { const td = cell(cur.r, cur.c); if (td) { td.focus(); place(td, true); } }
    }
    const cell = (r, c) => tbl.rows[r] && tbl.rows[r].cells[c];
    function place(td, end) { const r = document.createRange(); r.selectNodeContents(td); r.collapse(!end); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
    function move(r, c) {
      const nr = t.rows.length, nc = t.align.length;
      if (c >= nc) { c = 0; r++; } if (c < 0) { c = nc - 1; r--; }
      if (r < 0) return;
      if (r >= nr) { read(); t.rows.push(Array(nc).fill('')); cur = { r, c }; draw(true); changed(true); return; }
      cur = { r, c }; const td = cell(r, c); if (td) { td.focus(); place(td, true); }
    }
    const edit = f => { read(); f(); cur.r = Math.min(cur.r, t.rows.length - 1); cur.c = Math.min(cur.c, t.align.length - 1); draw(true); o.onChange(serialize(t), true); };
    // the whole table chosen: the table itself has the focus, and no cell
    function select() {
      if (o.locked()) return;
      tbl.querySelectorAll('.cur').forEach(x => x.classList.remove('cur'));
      wrap.focus({ preventScroll: true }); wrap.classList.add('on', 'sel');
      const r = document.createRange(); r.selectNodeContents(tbl); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
    }
    const chosen = () => wrap.classList.contains('sel') && document.activeElement === wrap;
    if (o.onRemove) { btn('all', 'Select the whole table (⌘A twice); Delete then removes it', select); sep(); }
    btn('rowA', 'Row above', () => edit(() => t.rows.splice(t.hdr && cur.r === 0 ? 1 : cur.r, 0, Array(t.align.length).fill(''))));
    btn('rowB', 'Row below', () => edit(() => { t.rows.splice(cur.r + 1, 0, Array(t.align.length).fill('')); cur.r++; }));
    btn('colL', 'Column to the left', () => edit(() => { t.rows.forEach(r => r.splice(cur.c, 0, '')); t.align.splice(cur.c, 0, ''); }));
    btn('colR', 'Column to the right', () => edit(() => { t.rows.forEach(r => r.splice(cur.c + 1, 0, '')); t.align.splice(cur.c + 1, 0, ''); cur.c++; }));
    sep();
    btn('delR', 'Delete this row', () => { if (t.rows.length <= 1) return; edit(() => { t.rows.splice(cur.r, 1); if (cur.r === 0 && t.hdr) t.hdr = t.rows.length > 1 && t.hdr; }); });
    btn('delC', 'Delete this column', () => { if (t.align.length <= 1) return; edit(() => { t.rows.forEach(r => r.splice(cur.c, 1)); t.align.splice(cur.c, 1); }); });
    sep();
    const hb = btn('hdr', 'First row is a header', () => edit(() => { t.hdr = !t.hdr; }));
    const alB = [['l', btn('al', 'Align the column left', () => edit(() => { t.align[cur.c] = 'l'; }))],
                 ['c', btn('ac', 'Center the column', () => edit(() => { t.align[cur.c] = 'c'; }))],
                 ['r', btn('ar', 'Align the column right', () => edit(() => { t.align[cur.c] = 'r'; }))]];
    sep();
    btn('md', 'Edit as Markdown', () => o.onMarkdown());
    if (o.onRemove) btn('del', 'Delete the table', () => o.onRemove());

    tbl.addEventListener('focusin', e => {
      const td = e.target.closest('td,th'); if (!td) return;
      td.contentEditable = o.locked() ? 'false' : 'true';
      tbl.querySelectorAll('.cur').forEach(x => x.classList.remove('cur')); td.classList.add('cur');
      cur = { r: td.parentNode.rowIndex, c: td.cellIndex }; wrap.classList.remove('sel'); wrap.classList.add('on');
      alB.forEach(([a, b]) => b.classList.toggle('on', (t.align[cur.c] || 'l') === a));
    });
    wrap.addEventListener('focusout', () => setTimeout(() => { if (!wrap.contains(document.activeElement)) { wrap.classList.remove('on', 'sel'); tbl.querySelectorAll('.cur').forEach(x => x.classList.remove('cur')); } }, 0));
    tbl.addEventListener('input', e => { e.stopPropagation(); changed(); });
    wrap.addEventListener('keydown', e => {
      if (e.target !== wrap || !chosen() || e.metaKey || e.ctrlKey) return;
      e.stopPropagation();
      if (e.key === 'Backspace' || e.key === 'Delete') { e.preventDefault(); o.onRemove(); }
      else if (e.key === 'Escape' || e.key === 'Enter') { e.preventDefault(); draw(true); }
    });
    const copy = e => {
      if (!chosen()) return;
      e.preventDefault(); e.stopPropagation(); read();
      const x = tbl.cloneNode(true); x.removeAttribute('class'); x.querySelectorAll('td,th').forEach(c => [...c.attributes].forEach(a => c.removeAttribute(a.name)));
      e.clipboardData.setData('text/plain', serialize(t)); e.clipboardData.setData('text/html', x.outerHTML);
      if (e.type === 'cut') o.onRemove();
    };
    if (o.onRemove) { wrap.addEventListener('copy', copy); wrap.addEventListener('cut', copy); }
    tbl.addEventListener('keydown', e => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'a') {      // ⌘A: the cell, then the table
        e.preventDefault(); e.stopPropagation();
        const td = cell(cur.r, cur.c), s = getSelection(), all = td ? td.textContent.replace(/\u200b/g, '') : '';
        if (o.onRemove && (!all.trim() || s.toString().replace(/\u200b/g, '').trim() === all.trim())) select();
        else if (td) { const r = document.createRange(); r.selectNodeContents(td); s.removeAllRanges(); s.addRange(r); }
        return;
      }
      if (e.metaKey || e.ctrlKey) return;                                 // ⌘B, ⌘I, ⌘Z… go to the editor as usual
      e.stopPropagation();
      if (e.key === 'Tab') { e.preventDefault(); move(cur.r, cur.c + (e.shiftKey ? -1 : 1)); }
      else if (e.key === 'Enter') { e.preventDefault(); move(cur.r + (e.shiftKey ? -1 : 1), cur.c); }
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const s = getSelection(), td = cell(cur.r, cur.c); if (!s.rangeCount || !td) return;
        const rr = s.getRangeAt(0).getBoundingClientRect(), tb = td.getBoundingClientRect();
        const edge = e.key === 'ArrowDown' ? (!rr.height || rr.bottom > tb.bottom - 22) : (!rr.height || rr.top < tb.top + 22);
        if (edge) { e.preventDefault(); move(cur.r + (e.key === 'ArrowDown' ? 1 : -1), cur.c); }
      } else if (e.key === 'Escape') { e.preventDefault(); document.activeElement && document.activeElement.blur(); }
    });
    tbl.addEventListener('beforeinput', e => { e.stopPropagation(); if (e.inputType === 'insertParagraph' || e.inputType === 'insertLineBreak') e.preventDefault(); });
    tbl.addEventListener('paste', e => {                                  // plain words only: a cell is one line
      e.preventDefault(); e.stopPropagation();
      const x = (e.clipboardData && e.clipboardData.getData('text/plain') || '').replace(/\s*\n\s*/g, ' ');
      document.execCommand('insertText', false, x);
    });
    draw(false);
    // a new table: the first cell's words chosen, so typing replaces the placeholder
    return { focus(r, c) { cur = { r: r || 0, c: c || 0 }; draw(true); const td = cell(cur.r, cur.c); if (td) { const g = document.createRange(); g.selectNodeContents(td); const s = getSelection(); s.removeAllRanges(); s.addRange(g); } },
      select,
      goTo(old) {
        const was = old ? parse(old) : null; cur = { r: 0, c: 0 };
        if (was) {
          const r = t.rows.findIndex((x, i) => !was.rows[i] || x.some((c, k) => c !== was.rows[i][k]));
          if (r >= 0) cur = { r, c: Math.max(0, t.rows[r].findIndex((c, k) => !was.rows[r] || c !== was.rows[r][k])) };
          else cur.r = Math.max(0, Math.min(t.rows.length, was.rows.length) - 1);
        }
        draw(true);
      }, table: t };
  }

  window.TabEd = { parse, serialize, mount, splitRow };
})();
