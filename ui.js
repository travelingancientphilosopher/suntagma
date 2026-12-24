/* ui.js --- small things every page of the app shares.
   - in-page confirmation window instead of the browser's confirm():   await ask('Delete?')   /   onsubmit="return ask2(this,'Delete?')"
   - when the page is shown inside the workspace window (an iframe): class "emb" on <html>, no new tabs for links of this app */
(function () {
  const emb = !!window.__sheet || (function () { try { return self !== top } catch (e) { return true } })();   // __sheet: the desktop app's Open/New window
  if (emb) document.documentElement.classList.add('emb');
  if (emb && /[?&]chapter=/.test(location.search)) document.documentElement.classList.add('onechap');   // the chapter header above the frame names it
  const css = `.ask-ov{position:fixed;inset:0;background:rgba(30,30,30,.4);z-index:9999;display:flex;align-items:center;justify-content:center;padding:20px}
.ask-box{background:#fff;border-radius:12px;max-width:440px;width:100%;padding:20px 22px 16px;box-shadow:0 12px 40px rgba(0,0,0,.3);font:15px/1.5 system-ui,-apple-system,sans-serif;color:#25282B}
.ask-box p{margin:0 0 16px}.ask-box .r{display:flex;gap:10px;justify-content:flex-end}
.ask-box button{font:inherit;font-weight:600;padding:7px 16px;border-radius:8px;border:1px solid #1F5C73;background:#1F5C73;color:#fff;cursor:pointer}
.ask-box button.no{background:#fff;color:#1F5C73}.ask-box button.x{color:#9B2C2C;border-color:#D9A3A3;margin-right:auto}`;
  // ask(msg, ok, extra): a third button (on the left, red) answers 'extra'
  function ask(msg, okLabel, extraLabel) {
    return new Promise(res => {
      if (!document.getElementById('ask-css')) { const s = document.createElement('style'); s.id = 'ask-css'; s.textContent = css; document.head.appendChild(s) }
      const ov = document.createElement('div'); ov.className = 'ask-ov';
      const box = document.createElement('div'); box.className = 'ask-box'; box.setAttribute('role', 'dialog');
      const p = document.createElement('p'); p.textContent = msg;
      const r = document.createElement('div'); r.className = 'r';
      const no = document.createElement('button'); no.type = 'button'; no.className = 'no'; no.textContent = 'Cancel';
      const ok = document.createElement('button'); ok.type = 'button'; ok.textContent = okLabel || 'OK';
      if (extraLabel) { const x = document.createElement('button'); x.type = 'button'; x.className = 'no x'; x.textContent = extraLabel; x.onclick = () => done('extra'); r.append(x) }
      r.append(no, ok); box.append(p, r); ov.appendChild(box); document.body.appendChild(ov);
      const done = v => { document.removeEventListener('keydown', key, true); ov.remove(); res(v) };
      const key = e => { if (e.key === 'Escape') { e.preventDefault(); done(false) } else if (e.key === 'Enter') { e.preventDefault(); done(true) } };
      document.addEventListener('keydown', key, true);
      no.onclick = () => done(false); ok.onclick = () => done(true); ov.addEventListener('mousedown', e => { if (e.target === ov) done(false) });
      setTimeout(() => ok.focus(), 0);
    });
  }
  // the same window with a text field (the browser's prompt() does nothing in the desktop app): the text, or null
  function askText(msg, value, okLabel) {
    return new Promise(res => {
      if (!document.getElementById('ask-css')) { const s = document.createElement('style'); s.id = 'ask-css'; s.textContent = css; document.head.appendChild(s) }
      const ov = document.createElement('div'); ov.className = 'ask-ov';
      const box = document.createElement('div'); box.className = 'ask-box'; box.setAttribute('role', 'dialog');
      const p = document.createElement('p'); p.textContent = msg; p.style.marginBottom = '10px';
      const inp = document.createElement('input'); inp.value = value || ''; inp.style.cssText = 'width:100%;box-sizing:border-box;font:inherit;border:1px solid #CFC8B8;border-radius:7px;padding:6px 9px;margin:0 0 16px';
      const r = document.createElement('div'); r.className = 'r';
      const no = document.createElement('button'); no.type = 'button'; no.className = 'no'; no.textContent = 'Cancel';
      const ok = document.createElement('button'); ok.type = 'button'; ok.textContent = okLabel || 'OK';
      r.append(no, ok); box.append(p, inp, r); ov.appendChild(box); document.body.appendChild(ov);
      const done = v => { ov.remove(); res(v) };
      inp.onkeydown = e => { if (e.key === 'Escape') { e.preventDefault(); done(null) } else if (e.key === 'Enter') { e.preventDefault(); done(inp.value) } };
      no.onclick = () => done(null); ok.onclick = () => done(inp.value); ov.addEventListener('mousedown', e => { if (e.target === ov) done(null) });
      setTimeout(() => { inp.focus(); inp.select() }, 0);
    });
  }
  window.askText = askText;
  function ask2(form, msg) { ask(msg).then(v => { if (v) HTMLFormElement.prototype.submit.call(form) }); return false }
  window.ask = ask; window.ask2 = ask2;
  // in the app's own window, a link to another website opens in the browser
  document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[href]'); if (!a || !/^https?:/i.test(a.href)) return;
    let ext = false; try { ext = new URL(a.href).origin !== location.origin } catch (x) { }
    if (ext && (window.pywebview || (window.top && window.top.pywebview))) { e.preventDefault(); fetch('/open-url?u=' + encodeURIComponent(a.href)) }
  }, true);
  // inside the workspace the sidebar is the way back: a "← Chapters" link to the old chapters list is hidden
  if (emb) document.querySelectorAll('a[href]').forEach(a => {
    let u; try { u = new URL(a.href, location.href) } catch (x) { return }
    if (u.origin !== location.origin || u.pathname !== '/' || !/^\s*(←|&larr;)/.test(a.textContent)) return;
    const p = a.parentElement; a.remove();
    if (p && p.tagName === 'P' && !p.textContent.replace(/[·\s]/g, '')) p.remove();
  });
  // a file dragged over a page in the workspace: the workspace shows its drop zone above the page
  if (emb && !window.__sheet) document.addEventListener('dragenter', e => {
    if (e.dataTransfer && [...e.dataTransfer.types].includes('Files') && !(e.target.closest && e.target.closest('.drop'))) {
      try { parent.postMessage({ dropfile: 1 }, location.origin) } catch (x) { }
    }
  });
  // pickFolder(prompt): the path of a folder the person chooses ('' when they cancel). In the desktop app its own folder
  // dialog (asked for through the window), in a browser the Mac's dialog through the server (/pick-folder).
  const desk = (function () { try { return !!(window.__desktop || (top !== self && top.__desktop)) } catch (e) { return false } })();
  const waits = {}; let seq = 0;
  window.__picked = (id, p) => { const f = waits[id]; if (f) { delete waits[id]; f(p || '') } };
  addEventListener('message', e => { if (e.origin === location.origin && e.data && e.data.picked) window.__picked(e.data.picked, e.data.path) });
  window.pickFolderAvailable = async () => desk || (await fetch('/pick-folder?ok=1').then(r => r.json()).catch(() => ({}))).ok;
  window.pickFolder = (prompt, token) => new Promise(res => {
    if (desk) {
      const id = 'p' + (++seq) + '-' + Date.now(); waits[id] = res;
      if (top === self) location.href = '/desktop/pick?id=' + encodeURIComponent(id) + '&prompt=' + encodeURIComponent(prompt || '');
      else top.postMessage({ pick: id, prompt: prompt || '' }, location.origin);
      return;
    }
    fetch('/pick-folder', { method: 'POST', body: new URLSearchParams({ token: token || '' }), headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })
      .then(r => r.json()).then(j => res(j.path || '')).catch(() => res(''));
  });
  // pickFile(prompt, ['docx'], token): the path of one file the person chooses ('' when they cancel), like pickFolder
  window.pickFile = (prompt, exts, token) => new Promise(res => {
    const ext = (exts || []).join(',');
    if (desk) {
      const id = 'p' + (++seq) + '-' + Date.now(); waits[id] = res;
      if (top === self) location.href = '/desktop/pick?id=' + encodeURIComponent(id) + '&prompt=' + encodeURIComponent(prompt || '') + '&kind=file&ext=' + encodeURIComponent(ext);
      else top.postMessage({ pick: id, prompt: prompt || '', kind: 'file', ext }, location.origin);
      return;
    }
    fetch('/pick-file', { method: 'POST', body: new URLSearchParams({ token: token || '', prompt: prompt || '', ext }), headers: { 'Content-Type': 'application/x-www-form-urlencoded' } })
      .then(r => r.json()).then(j => res(j.path || '')).catch(() => res(''));
  });
  if (emb && !window.__sheet) document.addEventListener('click', e => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target.closest && e.target.closest('a[href]'); if (!a || a.hasAttribute('download')) return;
    if (a.target && a.target !== '_self') return;
    let u; try { u = new URL(a.href, location.href) } catch (x) { return }
    if (u.origin !== location.origin || /^\/(file|reveal|static)\b/.test(u.pathname)) return;
    if (u.pathname === location.pathname && u.search === location.search) return;   // a link within the page
    let go = null; try { go = parent.__go } catch (x) { }
    if (typeof go !== 'function') return;
    e.preventDefault(); go(u.pathname + u.search + u.hash);
  });
  // inside the workspace, a link that would open a new tab stays in the window
  if (emb) document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[target=_blank]'); if (!a) return;   // _top (open a volume) still takes the whole window
    try { if (new URL(a.href, location.href).origin === location.origin) a.target = '_self' } catch (x) { }
  }, true);
  // The chapter's facts (length, comments, stage, when it was last sent) in a small card to the right of its title,
  // shown while the pointer is over the title (Read and Edit). The window sends them as {info}.
  let INFO = null, tiCard = null, tiT = 0;
  window.addEventListener('message', e => { if (e.origin === location.origin && e.data && e.data.info) INFO = e.data.info });
  const TSEL = '#text > h1, .front .ft';
  function tiShow(h) {
    if (!INFO) return;
    if (!tiCard) {
      tiCard = document.createElement('div'); tiCard.id = 'tinfo'; tiCard.setAttribute('role', 'tooltip');
      const st = document.createElement('style'); st.textContent = '#tinfo{position:fixed;z-index:60;background:#fff;border:1px solid #E3DED3;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.12);padding:10px 14px 8px;font:13px/1.5 system-ui,-apple-system,sans-serif;color:#25282B;min-width:190px;max-width:280px;opacity:0;transition:opacity .12s;pointer-events:auto}#tinfo.on{opacity:1}#tinfo dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:2px 12px}#tinfo dt{color:#6B7279}#tinfo dd{margin:0}#tinfo .pill{display:inline-block;border-radius:99px;padding:0 8px;font-size:12px}#tinfo a{display:block;margin-top:7px;color:#1F5C73;font-weight:600;text-decoration:none;cursor:pointer}#tinfo a:hover{text-decoration:underline}';
      document.head.appendChild(st); document.body.appendChild(tiCard);
      tiCard.addEventListener('mouseenter', () => clearTimeout(tiT)); tiCard.addEventListener('mouseleave', tiHide);
    }
    const I = INFO, esc = t => String(t).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
    const rows = [['Stage', I.stage ? '<span class=pill style="background:' + esc(I.bg || '#EEE') + ';color:' + esc(I.fg || '#333') + '">' + esc(I.stage) + '</span>' : ''],
      ['Length', I.words ? Number(I.words).toLocaleString('en-US') + ' words' : ''], ['Comments', I.comments ? I.comments + ' open' : 'none open'],
      ['Last sent', I.sent ? esc(I.sent) : 'not yet']].filter(r => r[1]);
    tiCard.innerHTML = '<dl>' + rows.map(r => '<dt>' + r[0] + '</dt><dd>' + r[1] + '</dd>').join('') + '</dl>' + (I.id ? '<a>Details…</a>' : '');
    const a = tiCard.querySelector('a'); if (a) a.onclick = () => { tiHide(); let go = null; try { go = parent.__go } catch (x) { } const u = '/chapter/' + encodeURIComponent(I.id); if (typeof go === 'function') go(u); else location.href = u };
    // to the right of the words of the title (not of its box), or under it when there is no room
    const r = document.createRange(); r.selectNodeContents(h); const rs = [...r.getClientRects()]; const box = h.getBoundingClientRect();
    const right = rs.length ? Math.max(...rs.map(x => x.right)) : box.right, top = rs.length ? rs[0].top : box.top;
    tiCard.style.display = 'block'; const w = tiCard.offsetWidth;
    if (right + 18 + w < window.innerWidth - 8) { tiCard.style.left = (right + 18) + 'px'; tiCard.style.top = Math.max(8, top) + 'px' }
    else { tiCard.style.left = Math.max(8, Math.min(box.left, window.innerWidth - w - 8)) + 'px'; tiCard.style.top = (box.bottom + 6) + 'px' }
    requestAnimationFrame(() => tiCard.classList.add('on'));
  }
  function tiHide() { clearTimeout(tiT); if (tiCard) { tiCard.classList.remove('on'); tiCard.style.display = 'none' } }
  document.addEventListener('mouseover', e => {
    const h = e.target.closest && e.target.closest(TSEL);
    if (h) { clearTimeout(tiT); if (!tiCard || !tiCard.classList.contains('on')) tiT = setTimeout(() => tiShow(h), 300); return }
    if (tiCard && tiCard.contains(e.target)) return;
    if (tiCard && tiCard.classList.contains('on')) { clearTimeout(tiT); tiT = setTimeout(tiHide, 250) } else clearTimeout(tiT);
  });
  window.addEventListener('scroll', () => { if (tiCard && tiCard.classList.contains('on')) tiHide() }, { passive: true });
  // Smooth scrolling of the page is done here, frame by frame. The Mac app's web engine (WebKit) drops a smooth scroll
  // as soon as the page changes a class or the selection, and nearly every jump does that right after (a flash, a caret):
  // a click on a note number, a change or a comment then did nothing at all.
  const W = window, oTo = W.scrollTo.bind(W), oBy = W.scrollBy.bind(W), oInto = Element.prototype.scrollIntoView;
  let anim = 0;
  W.addEventListener('wheel', () => anim++, { passive: true });
  W.addEventListener('touchstart', () => anim++, { passive: true });
  function glide(top) {
    const s = document.scrollingElement || document.documentElement;
    top = Math.max(0, Math.min(s.scrollHeight - W.innerHeight, top));
    const from = W.scrollY, d = top - from; if (Math.abs(d) < 1) return;
    const id = ++anim, t0 = performance.now(), dur = Math.min(450, 160 + Math.abs(d) / 25);
    const step = t => {
      if (id !== anim) return;
      const k = Math.min(1, (t - t0) / dur), e = k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      oTo(W.scrollX, from + d * e); if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  const smooth = o => o && typeof o === 'object' && o.behavior === 'smooth';
  W.scrollTo = function (a, b) { if (smooth(a) && 'top' in a) return glide(a.top); anim++; return smooth(a) ? oTo({ ...a, behavior: 'auto' }) : (b === undefined ? oTo(a) : oTo(a, b)) };   // one argument stays one: (options, undefined) reads as x, y = 0
  W.scrollBy = function (a, b) { if (smooth(a) && 'top' in a) return glide(W.scrollY + a.top); anim++; return smooth(a) ? oBy({ ...a, behavior: 'auto' }) : (b === undefined ? oBy(a) : oBy(a, b)) };
  function inBox(el) {   // inside a scrolling box of its own (a list, a menu): leave that to the browser
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const o = getComputedStyle(p).overflowY; if ((o === 'auto' || o === 'scroll') && p.scrollHeight > p.clientHeight) return true;
    }
    return false;
  }
  Element.prototype.scrollIntoView = function (o) {
    if (!smooth(o) || !this.isConnected || this.ownerDocument !== document || inBox(this)) return oInto.call(this, o);
    const r = this.getBoundingClientRect(), h = W.innerHeight, b = o.block || 'start', y = W.scrollY;
    if (b === 'center') return glide(y + r.top + r.height / 2 - h / 2);
    if (b === 'end') return glide(y + r.bottom - h);
    if (b === 'nearest') { if (r.top < 0) glide(y + r.top); else if (r.bottom > h) glide(y + r.bottom - h); return }
    const m = (parseFloat(getComputedStyle(this).scrollMarginTop) || 0) + (parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0);
    glide(y + r.top - m);
  };
})();

// Waiting: inside the workspace window, tell it when something the person started here takes a moment (shell.py busy()):
// requests started by a click or a key, and forms that load a new page. Outside the window nothing changes.
(function () {
  let inFrame = false;
  try { inFrame = self !== top && parent.location.origin === location.origin } catch (e) { inFrame = false }
  if (!inFrame) return;
  let last = 0, n = 0, end = 0;
  const tell = d => { try { parent.postMessage({ busy: d }, location.origin) } catch (e) {} };
  addEventListener('pointerdown', () => last = Date.now(), true);
  addEventListener('keydown', () => last = Date.now(), true);
  const F = window.fetch.bind(window);
  window.fetch = function (...a) {
    const t = Date.now();
    if (!(t - last < 1500 || n > 0 || t - end < 300)) return F(...a);
    n++; tell(1);
    return F(...a).finally(() => { n--; end = Date.now(); tell(-1) });
  };
  addEventListener('submit', e => { if (!e.defaultPrevented && !(e.target.target && e.target.target !== '_self')) tell('nav') });
  addEventListener('pagehide', () => { if (n) { tell(-n); n = 0 } });
  const sub = HTMLFormElement.prototype.submit;   // forms sent after ask2()'s confirmation
  HTMLFormElement.prototype.submit = function () { if (!(this.target && this.target !== '_self')) tell('nav'); return sub.call(this) };
})();
