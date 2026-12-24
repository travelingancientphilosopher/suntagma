// sections.js --- the sections of the facing part that is open, under its row in the sidebar (rows from sections.py).
// Unfolded: every section, in a list that scrolls by itself, with a Find box. Folded: the first, those around the one
// being read, and the last. The shell calls keep() before it redraws the sidebar, sync() after, and watch() on a page.
const Sections = (() => {
 const FEW = 7, FIND = 12;                      // up to FEW sections: no folding; more than FIND: a Find box
 const DATA = {}, LAST = {};                    // by part: its sections; the section last read there
 let part = null, box = null, list = null, find = null, hold = null, kept = null, drawn = '', asking = '', ro = null;

 // Which rows to show, folded. rows: [{k}], cur: the row being read. -> [index | {gap: sections left out}]
 function fold(rows, cur) {
  const S = rows.map((r, i) => i).filter(i => rows[i].k !== 'h'), n = S.length, c = Math.max(0, S.indexOf(cur));
  if (n <= FEW) return rows.map((r, i) => i);
  // near either end five in a row, so that the list keeps its height while the text scrolls
  const [a, b] = c <= 3 ? [0, 4] : c >= n - 4 ? [n - 5, n - 1] : [c - 1, c + 1];
  const show = new Set([S[0], S[n - 1]]);
  for (let i = a; i <= b; i++) show.add(S[i]);
  // the headings (book, chapter) that the section being read is under
  for (let i = S[c], lv = 99; i >= 0; i--) if (rows[i].k === 'h' && rows[i].lv < lv) { show.add(i); lv = rows[i].lv }
  const out = [];
  for (let i = 0, hid = []; i < rows.length; i++) {
   if (!show.has(i)) { hid.push(i); continue }
   const k = hid.filter(j => rows[j].k !== 'h').length;
   if (k > 1) out.push({ gap: k }); else if (out.length) out.push(...hid);
   hid = []; out.push(i);
  }
  return out;
 }
 // letters compared without accents, breathings, case or final sigma
 const norm = t => (t || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/ς/g, 'σ').replace(/[\u2018\u2019]/g, "'");
 // the rows that a search finds: a number from its start, words anywhere in either language's heading
 function search(rows, q) {
  const w = norm(q).trim(), ws = w.split(/\s+/);
  return rows.map((r, i) => i).filter(i => { const r = rows[i], t = norm(r.t + ' ' + (r.o || '') + ' ' + (r.sub || []).map(x => x[1]).join(' '));
   return (r.k !== 'h' && norm(r.id).startsWith(w)) || ws.every(x => t.includes(x)) });
 }

 const el = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e };
 const folded = () => LS.get('ve-secfold', '0') === '1';
 const many = j => j.rows.filter(r => r.k !== 'h').length > FEW;
 const doc = () => { try { return view.contentDocument } catch (e) { return null } };

 // ---- the section being read
 function reading() {
  const j = DATA[part]; if (!j) return null;
  if (hold && hold.part === part && j.rows.some(r => r.id === hold.id)) return hold.id;
  const d = doc(); if (!d || CUR !== 'f:' + part || MODE === 'layout') return LAST[part] || null;
  const went = d.querySelector('#rows'); if (went && went.dataset.at && j.rows.some(r => r.id === went.dataset.at)) return went.dataset.at;   // gone to from the page itself
  let id = null;
  if (d.body && d.body.classList.contains('mdv')) {
   for (const s of ['right', 'left']) { const b = d.querySelector('#m' + s + ' .sc'); if (!b || !view.contentWindow.marks) continue;
    for (const m of view.contentWindow.marks(s)) if (m.y <= b.scrollTop + 60 || !id) id = m.id; if (id) break }
  } else {
   const R = d.querySelector('#rows'); if (!R) return LAST[part] || null;
   const inner = R.scrollHeight > R.clientHeight + 1, bar = d.querySelector('#cbar'), sc = inner ? R : d.scrollingElement;
   const top = inner ? R.getBoundingClientRect().top : bar ? bar.getBoundingClientRect().bottom : 0, end = view.clientHeight;
   const open = d.querySelector('.frow .c.open');   // a section being written in counts for as long as it is in view
   if (open) { const b = open.closest('.frow').getBoundingClientRect(); if (b.bottom > top + 20 && b.top < end - 20) return open.closest('.frow').id.slice(2) }
   const rs = [...d.querySelectorAll('#rows>.frow,#rows>.row:not(.hid)')]; if (!rs.length) return LAST[part] || null;
   for (const r of rs) { if (id && r.getBoundingClientRect().top > top + 60) break; id = r.id.slice(2) }
   if (sc.scrollTop > 0 && sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 2) id = rs[rs.length - 1].id.slice(2);
  }
  return id;
 }
 // a heading row at the top of the page stands for the section after it
 function current() { const j = DATA[part], id = reading(); if (!j) return -1; let i = j.rows.findIndex(r => r.id === id);
  if (i < 0) i = 0; while (i < j.rows.length - 1 && j.rows[i].k === 'h') i++; return i }

 // ---- going to a section (h: one of the headings inside it)
 function jump(r, h) {
  hold = { part, id: r.id }; LAST[part] = r.id;
  const d = doc(), w = view.contentWindow, there = d && CUR === 'f:' + part && MODE !== 'layout';
  if (there && d.body.classList.contains('mdv')) {
   for (const s of ['right', 'left']) { const b = d.querySelector('#m' + s + ' .sc'), m = b && w.marks && w.marks(s).find(m => m.id === r.id);
    if (m) { b.dispatchEvent(new w.Event('pointerenter')); b.scrollTop = Math.max(0, m.y - 8); draw(); return } }
  }
  const e = there && d.getElementById('r-' + r.id);
  if (!e || !e.offsetParent && !e.classList.contains('hid')) { go('/facing/' + encodeURIComponent(part) + '?at=' + encodeURIComponent(r.id)); draw(); return }
  e.classList.remove('hid');                    // Changes lists only what changed: a section asked for shows all the same
  let to = e;
  if (h) { const c = e.querySelector(h[2] === 'right' ? '.c.R' : '.c.L');
   to = (c && [...c.querySelectorAll('h1,h2,h3,h4,h5,h6')].find(x => plainHead(x.textContent) === plainHead(h[1]))) || e }
  const R = d.querySelector('#rows'), inner = R && R.scrollHeight > R.clientHeight + 1, bar = d.querySelector('#cbar'), sc = inner ? R : d.scrollingElement;
  const top = inner ? R.getBoundingClientRect().top : bar ? bar.getBoundingClientRect().bottom : 0;
  const by = to.getBoundingClientRect().top - top - (to === e ? 0 : 12);
  sc.scrollTo({ top: sc.scrollTop + by, behavior: Math.abs(by) > view.clientHeight * 4 ? 'auto' : 'smooth' });   // far away: straight there
  draw();
 }

 // ---- drawing
 function line(r, on, sub) {
  const j = DATA[part], a = el('a', 'it sec' + (r.k === 'h' ? ' hd' : '') + (sub ? ' sb' : '') + (on ? ' cur' : '') + (r.g && !sub ? ' un' : ''));
  a.append(el('span', 'n', r.k === 'h' || sub ? '' : r.id)); const t = el('span', 't', sub ? sub[1] : r.t || '—'); t.dir = 'auto'; t.lang = j.langs[sub ? sub[2] : r.s];
  a.append(t); a.title = sub ? sub[1] : (r.k === 'h' ? '' : r.id + '  ') + [r.t, r.o].filter(Boolean).join('\n') + (r.g ? '\nNot translated yet' : '');
  if (r.k === 'h') a.style.setProperty('--lv', r.lv - Math.min(...j.rows.filter(x => x.k === 'h').map(x => x.lv)));
  if (on) a.setAttribute('aria-current', 'true');
  a.onclick = e => { e.preventDefault(); if (find.value) { find.value = ''; drawn = '' } jump(r, sub) }; return a;
 }
 function draw() {
  const j = DATA[part]; if (!box || !j) return;
  const c = current(), q = find.value.trim(), can = many(j), f = can && folded(); if (c < 0) return; LAST[part] = j.rows[c].id;
  find.style.display = !f && j.rows.length > FIND ? '' : 'none';
  const key = [part, j.sig, c, q, f].join('|'); if (key === drawn) return
  const moved = !drawn.startsWith([part, j.sig, c, ''].join('|')) || !q; drawn = key;
  const top = list.scrollTop; list.innerHTML = ''; box.classList.toggle('fold', f);
  box.style.setProperty('--nw', Math.min(8, Math.max(2, ...j.rows.map(r => r.k === 'h' ? 0 : r.id.length))) + 'ch');
  const show = q && !f ? search(j.rows, q) : f ? fold(j.rows, c) : j.rows.map((r, i) => i);
  show.forEach(i => {
   if (i.gap) { const g = el('a', 'it sec gap'); g.append(el('span', 'n', '⋯'), el('span', 't', '')); g.title = i.gap + ' more sections: click to show them all'; g.onclick = () => setFold(false); list.append(g); return }
   const r = j.rows[i], on = i === c && !q; list.append(line(r, on));
   if (on) { const lv = Math.min(...(r.sub || []).map(x => x[0])); (r.sub || []).forEach(h => { const a = line(r, false, h); a.style.setProperty('--lv', Math.min(3, h[0] - lv)); list.append(a) }) } });
  if (q && !show.length) list.append(el('div', 'none', 'No section found'));
  fit(); list.scrollTop = q ? 0 : top;
  const on = list.querySelector('.cur');        // keep the section being read in view, without moving the sidebar itself
  if (on && moved) { const y = on.offsetTop - list.offsetTop; if (y < list.scrollTop + 26 || y + on.offsetHeight > list.scrollTop + list.clientHeight - 26) list.scrollTop = y - list.clientHeight / 2 + 14 }
 }
 // the list takes the height that is left, so that the rows under it stay in view
 function fit() { const nav = $('#nav'); if (!box || !box.isConnected) return; const t = list.scrollTop; list.style.maxHeight = 'none';
  const rest = nav.scrollHeight - list.offsetHeight, room = nav.clientHeight - rest - 1;
  list.style.maxHeight = list.scrollHeight > room && nav.scrollHeight > nav.clientHeight ? Math.max(156, room) + 'px' : 'none'; list.scrollTop = t }
 function setFold(on) { LS.set('ve-secfold', on ? '1' : '0'); find.value = ''; drawn = ''; sync() }
 function build() {
  box = el('div'); box.id = 'secs'; find = el('input'); find.type = 'search'; find.placeholder = 'Find a section…'; find.setAttribute('aria-label', 'Find a section by its number or heading'); find.autocomplete = 'off'; find.spellcheck = false;
  list = el('div', 'l'); box.append(find, list); find.oninput = draw;
  find.onkeydown = e => { e.stopPropagation(); if (e.key === 'Escape') { find.value = ''; draw(); find.blur() }
   if (e.key === 'Enter' && !e.isComposing) { const j = DATA[part], q = find.value.trim(); if (!q) return; const hit = search(j.rows, q), i = hit.find(i => norm(j.rows[i].id) === norm(q)) ?? hit[0];
    if (i !== undefined) { find.value = ''; drawn = ''; jump(j.rows[i]) } } };
  ro = new ResizeObserver(() => fit()); ro.observe($('#nav'));
 }
 // before the sidebar is drawn again: what a redraw would lose
 function keep() { kept = box && box.isConnected ? { top: list.scrollTop, sel: document.activeElement === find ? [find.selectionStart, find.selectionEnd] : null } : null }
 function sync() {
  const open = D && D.facing && CUR && CUR.startsWith('f:') ? D.facing.find(f => f.kind === 'facing' && 'f:' + f.id === CUR) : null;
  const old = $('#nav .secarrow'); if (old) { old.classList.remove('secarrow'); old.textContent = '⇆'; ['role', 'tabindex', 'aria-expanded', 'aria-label', 'title'].forEach(k => old.removeAttribute(k)); old.onclick = old.onkeydown = null }
  if (!open) { if (box) box.remove(); part = null; return }
  if (!box) build();
  if (part !== open.id) { part = open.id; find.value = ''; drawn = ''; list.innerHTML = ''; kept = null }
  const j = DATA[part], want = part + '|' + open.sig;
  if ((!j || j.sig !== open.sig) && asking !== want) { const p = part; asking = want;
   fetch(withV('/facing/sections?part=' + encodeURIComponent(p))).then(r => r.json()).then(x => { if (x.ok) { DATA[p] = x; sync() } }).catch(() => {}).finally(() => { if (asking === want) asking = '' }) }
  const at = $$('#nav .it').find(a => a.dataset.go === '/facing/' + encodeURIComponent(part));
  if (!at || !j || j.rows.filter(r => r.k !== 'h').length < 2) { box.remove(); return }
  if (at.nextSibling !== box) { at.after(box); if (kept) { fit(); list.scrollTop = kept.top; if (kept.sel) { find.focus({ preventScroll: true }); find.setSelectionRange(...kept.sel) } } } kept = null;
  if (many(j)) { const n = at.querySelector('.n'), f = folded(); n.classList.add('secarrow'); n.textContent = f ? '›' : '⌄'; n.setAttribute('role', 'button'); n.tabIndex = 0;
   n.setAttribute('aria-expanded', String(!f)); n.title = f ? 'Show every section' : 'Show only the sections around this one'; n.setAttribute('aria-label', n.title);
   const flip = e => { e.preventDefault(); e.stopPropagation(); setFold(!f) }; n.onclick = flip; n.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') flip(e) } }
  draw(); fit();
 }
 // a page was opened in the window: follow its scrolling (the text scrolls inside the page, hence the capture)
 function watch() {
  const d = doc(); if (!d || d._secs || !CUR || !CUR.startsWith('f:')) return; d._secs = true; let t = 0;
  const later = () => { if (!t) t = setTimeout(() => { t = 0; if (d === doc()) draw() }, 100) }, free = () => { hold = null; later() };
  let at = null; try { at = new URL(view.src).searchParams.get('at') } catch (e) {}
  hold = at && MODE === 'review' ? { part: CUR.slice(2), id: at } : null;
  d.addEventListener('scroll', later, { passive: true, capture: true });
  ['wheel', 'touchmove', 'pointerdown', 'keydown'].forEach(k => d.addEventListener(k, free, { passive: true, capture: true }));
  d.addEventListener('click', () => setTimeout(later, 200), true);
  const R = d.querySelector('#rows'); if (R) new view.contentWindow.MutationObserver(later).observe(R, { childList: true });
 }
 return { fold, search, keep, sync, watch };
})();
if (typeof module !== 'undefined') module.exports = Sections;
