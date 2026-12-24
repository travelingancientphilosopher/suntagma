// Links inside the book, in the Read view (and any page that wants them): hovering a link to a section of a facing text, a
// heading or a marked place peeks at what it points to (xrefs.py, /xref/peek); a click opens it; a lemma's number is a chip;
// lemmata whose words left their section are flagged (/commentary/check); "Side by side" shows the text in a column that
// follows the lemma at the top of the screen.
//   XPeek.init({root: () => element, url: path => path + '?v=…', chapter: 'commentary', bar: () => element, toast})
(function () {
  'use strict';
  const el = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
  const CSS = `
.xp-lem>a.xp-in{font:600 .62em ui-monospace,Menlo,monospace;color:#1F5C73;background:#E3EEF2;border-radius:5px;padding:2px 6px;margin-right:6px;text-decoration:none;vertical-align:.18em}
a.xp-in{color:#1F5C73;text-decoration:underline dotted 1.5px;text-underline-offset:3px;cursor:pointer}
.xp-lem>a.xp-in:hover{background:#CFE2E9}
[data-xpwarn]::after{content:attr(data-xpwarn);margin-left:10px;font:600 11px system-ui;color:#8A5A12;background:#FBEFD9;border-radius:5px;padding:1px 6px;vertical-align:.25em;white-space:nowrap}
#xpeek{position:fixed;z-index:64;width:470px;max-width:calc(100vw - 20px);background:#fff;border:1px solid #C9D9DF;border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.16);padding:10px 12px;font:13px/1.5 system-ui;display:none;color:#23272B;text-align:left;text-indent:0}#xpeek.on{display:block}
#xpeek .k{font-size:11.5px;color:#5E656C;margin-bottom:4px}#xpeek .k b{color:#1F5C73}#xpeek .two{display:grid;grid-template-columns:1fr 1fr;gap:14px}#xpeek .two div,#xpeek .tx{font:13.5px/1.55 'Source Serif 4',Georgia,serif;max-height:200px;overflow:auto}
#xpeek .two [lang=grc],#xpeek .two [lang=el]{font-family:'GFS Didot','Source Serif 4',Georgia,serif}#xpeek mark{background:#FCE9B5}#xpeek .h{font-weight:600;margin-bottom:2px}#xpeek .two p{margin:0 0 .5em;white-space:pre-line}#xpeek .two p.hd{font-weight:700;margin-bottom:.15em}
#xpeek .act{display:flex;gap:14px;margin-top:7px}#xpeek .act button{border:0;background:none;padding:0;font:600 12px system-ui;color:#1F5C73;cursor:pointer}
#sbs{position:fixed;right:0;bottom:0;width:var(--sbx);z-index:22;display:none;border-left:1px solid #E3DED3;background:#FAF8F3}body.sbs #sbs{display:block}#sbs iframe{width:100%;height:100%;border:0;display:block}
#sbs .x{position:absolute;top:6px;right:10px;z-index:2;border:1px solid #DDD6C6;background:rgba(255,255,255,.9);border-radius:6px;font:12px system-ui;color:#3B434B;padding:2px 9px;cursor:pointer}`;

  let O = null, XPK = null, XPT = 0, SBSID = '';
  const idOf = a => { const h = a && a.getAttribute && a.getAttribute('href'); return h && h[0] === '#' ? decodeURIComponent(h.slice(1)) : ''; };
  // a link to somewhere in the book: not a note, a note's way back, or a citation's entry
  const isIn = a => { const id = idOf(a); return !!id && O && O.root().contains(a) && !/^(fn|fnref|ref-)/.test(id) && !a.classList.contains('footnote-ref') && !a.classList.contains('footnote-back'); };
  const lemOf = a => { const h = a.closest('h1,h2,h3,h4,h5,h6'); return h && (h.classList.contains('lemma') || /lemma/.test(h.dataset.suf || '')) ? h : null; };
  const lemWords = a => { const h = lemOf(a); return h ? h.textContent.replace(a.textContent, '').trim() : ''; };
  // a text as the server sends it (plainmd.marked): headings bold on their own line, paragraphs, the lemma's words in yellow
  function fill(box, blocks, none) {
    if (!blocks || !blocks.length) { box.textContent = none || ''; return; }
    blocks.forEach(b => { const d = el('p', b.h ? 'hd' : null); b.r.forEach(([t, m]) => d.append(m ? el('mark', null, t) : t)); box.append(d); });
  }
  const peek = (id, words) => fetch(O.url('/xref/peek?id=' + encodeURIComponent(id) + (words ? '&words=' + encodeURIComponent(words) : ''))).then(r => r.json()).catch(() => null);
  function go(j) {
    const u = j.kind === 'sec' ? '/facing/' + encodeURIComponent(j.part.split('/').pop()) + '?at=' + encodeURIComponent(j.id)
      : '/write/' + encodeURIComponent(j.chapter) + '?at=' + encodeURIComponent(j.text || '');
    let g = null; try { g = parent.__go; } catch (e) { /* not in the app */ }
    if (typeof g === 'function' && parent !== window) g(u); else location.href = O.url(u);
  }
  function hide() { const p = document.getElementById('xpeek'); if (p) p.classList.remove('on'); XPK = null; }
  async function show(a) {
    if (XPK === a && document.querySelector('#xpeek.on')) return; XPK = a;
    const j = await peek(idOf(a), lemWords(a)); if (XPK !== a || !j) return;
    let p = document.getElementById('xpeek');
    if (!p) { p = el('div'); p.id = 'xpeek'; document.body.append(p); p.onmouseenter = () => clearTimeout(XPT); p.onmouseleave = () => { XPT = setTimeout(hide, 250); }; p.addEventListener('mousedown', e => e.preventDefault()); }
    p.innerHTML = ''; const k = el('div', 'k'); p.append(k); const act = el('div', 'act');
    const btn = (t, f) => { const b = el('button', null, t); b.type = 'button'; b.onclick = e => { e.stopPropagation(); hide(); f(); }; act.append(b); };
    if (!j.ok) { k.textContent = j.error || 'Not found'; k.style.color = '#8A2A1B'; }
    else if (j.kind === 'sec') {
      k.append(el('b', null, j.id), ' in ' + j.title); const two = el('div', 'two'), L = el('div'), R = el('div'); L.lang = j.langs.left; R.lang = j.langs.right;
      fill(L, j.blocks.left, '(no ' + j.names.left + ' yet)'); fill(R, j.blocks.right, '(no ' + j.names.right + ' yet)');
      two.append(L, R); p.append(two); btn('Open in the text →', () => go(j)); btn('Side by side', () => sbs(j));
    } else {
      k.append(el('b', null, j.kind === 'heading' ? 'Heading' : 'Marked place'), ' in ' + j.where); p.append(el('div', 'h', RichEd.dashes(j.text || j.id)));
      if (j.snippet) p.append(el('div', 'tx', j.snippet)); btn('Open →', () => go(j));
    }
    if (act.children.length) p.append(act); p.classList.add('on'); const r = a.getBoundingClientRect(); let top = r.bottom + 6;
    if (top + p.offsetHeight > innerHeight - 10) top = Math.max(8, r.top - p.offsetHeight - 6);
    p.style.top = top + 'px'; p.style.left = Math.max(8, Math.min(innerWidth - p.offsetWidth - 10, r.left - 10)) + 'px';
  }
  function sbs(j) {
    let s = document.getElementById('sbs');
    if (!s) {
      s = el('aside'); s.id = 'sbs'; const x = el('button', 'x', 'Close ×'); x.type = 'button';
      x.onclick = () => { document.body.classList.remove('sbs'); if (O.onSbs) O.onSbs(false); }; const f = el('iframe'); f.title = 'The text'; s.append(x, f); document.body.append(s);
      if (window.veGrip) veGrip(s, 've-sbw', 'left', 320, 4000, .7);
    }
    const b = O.bar && O.bar(); s.style.top = (b ? b.getBoundingClientRect().bottom : 0) + 'px';
    const f = s.querySelector('iframe'); const u = '/facing/' + encodeURIComponent(j.part.split('/').pop()) + '?embed=1';
    if (!f.src.includes(u)) f.src = O.url(u) + '#' + encodeURIComponent(j.id); else f.contentWindow.postMessage({ goto: j.id }, location.origin);
    SBSID = j.id; document.body.classList.add('sbs'); if (O.onSbs) O.onSbs(true);
  }
  // mark the links and flag the lemmata that no longer fit
  async function mark() {
    const R = O.root(); if (!R) return;
    R.querySelectorAll('a[href^="#"]').forEach(a => { const on = isIn(a); a.classList.toggle('xp-in', on); const h = on && lemOf(a); if (h && h.querySelector('a[href^="#"]') === a) h.classList.add('xp-lem'); });
    if (!R.querySelector('.xp-lem')) return;
    const j = await fetch(O.url('/commentary/check')).then(r => r.json()).catch(() => null); if (!j || !j.ok) return;
    R.querySelectorAll('[data-xpwarn]').forEach(h => delete h.dataset.xpwarn);
    j.problems.filter(x => !O.chapter || x.chapter === O.chapter).forEach(x => {
      const h = [...R.querySelectorAll('.xp-lem')].find(h => { const a = h.querySelector('a.xp-in'); return a && idOf(a) === x.id && h.textContent.includes(x.words); });
      if (h) h.dataset.xpwarn = x.problem === 'gone' ? 'no section ' + x.id : 'words not found in ' + x.id;
    });
  }
  function init(o) {
    O = o; if (!document.getElementById('xpeek-css')) { const s = el('style'); s.id = 'xpeek-css'; s.textContent = CSS; document.head.append(s); }
    document.addEventListener('mouseover', e => {
      const a = e.target.closest && e.target.closest('a[href^="#"]'); if (e.target.closest && e.target.closest('#xpeek')) return; clearTimeout(XPT);
      if (isIn(a)) XPT = setTimeout(() => show(a), 300); else if (document.querySelector('#xpeek.on')) XPT = setTimeout(hide, 300);
    });
    // a click opens it: a place in this page scrolls there, anything else opens its page
    document.addEventListener('click', e => {
      const a = e.target.closest && e.target.closest('a[href^="#"]'); if (!isIn(a)) return;
      const id = idOf(a); if (document.getElementById(id)) return;
      e.preventDefault(); e.stopPropagation(); hide();
      peek(id).then(j => { if (j && j.ok) go(j); else if (O.toast) O.toast((j && j.error) || 'Not found'); });
    }, true);
    document.addEventListener('mousedown', e => { if (!e.target.closest('#xpeek')) hide(); });
    addEventListener('scroll', () => {
      if (!document.body.classList.contains('sbs')) return; clearTimeout(sbs.t);
      sbs.t = setTimeout(() => {
        const lim = innerHeight * .4; let id = '';
        O.root().querySelectorAll('.xp-lem>a.xp-in').forEach(a => { if (a.getBoundingClientRect().top < lim) id = idOf(a); });
        if (id && id !== SBSID) { SBSID = id; const f = document.querySelector('#sbs iframe'); if (f) f.contentWindow.postMessage({ goto: id }, location.origin); }
      }, 150);
    }, { passive: true });
    mark();
  }
  window.XPeek = { init, mark, hide, fill };
})();
