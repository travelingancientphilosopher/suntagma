/* winsize.js --- the windows that open over a page can be dragged larger by an edge or a corner.
   veWin(box, key, {axis: 'x', host, sides})
     box    the window itself, inside its full-screen backdrop
     key    the name its size is kept under (localStorage ve-win, mirrored to ui.json "windows"); a second call with
            another key gives the same box that window's size (the settings window shows several pages)
     axis   'x': only the width (a window that always shows all it has, so more height would be empty)
     host   what holds the handles, when that is not the backdrop; sides() then says which edges are free (the People panel)
   The usual size is the smallest: the size is set as min-width / min-height, so the window's own CSS still holds below
   it. It is cut to what fits on the screen each time; the size kept is the one chosen. Double-click: the usual size.
   server.py puts this file into every page, before the page's own scripts. */
(function () {
  const KEY = 've-win', TIP = 'Drag to resize. Double-click for the usual size.';
  const CUR = { n: 'ns', s: 'ns', e: 'ew', w: 'ew', ne: 'nesw', sw: 'nesw', nw: 'nwse', se: 'nwse' };
  const all = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {} } catch (e) { return {} } };
  const px = v => parseFloat(v) || 0;

  window.veWin = function (box, key, o) {
    if (!box || !box.parentElement) return;
    if (box.__win) { box.__win(key); return }
    o = o || {};
    const host = o.host || box.parentElement, free = !!o.host, x = o.axis === 'x', grips = {};
    let last = 0, now = null;                                  // now: the size while dragging
    const kept = () => { const s = all()[key]; return Array.isArray(s) ? [+s[0] || 0, x ? 0 : +s[1] || 0] : [0, 0] };
    const keep = (w, h) => { const a = all(); if (w || h) a[key] = [w, h]; else delete a[key]; try { localStorage.setItem(KEY, JSON.stringify(a)) } catch (e) { } };
    // the most that fits: the screen less the backdrop's own margins, or what is left beside a panel's fixed edge
    function room() {
      if (free) { const r = box.getBoundingClientRect(); return [(o.sides() === 'w' ? r.right : innerWidth - r.left) - 8, innerHeight - r.top - 16] }
      const c = getComputedStyle(host);
      return [(host.clientWidth || innerWidth) - Math.max(12, px(c.paddingLeft)) - Math.max(12, px(c.paddingRight)),
        innerHeight - Math.max(16, px(c.paddingTop)) - Math.max(16, px(c.paddingBottom))];
    }
    function set(w, h) {
      const c = getComputedStyle(box), cb = c.boxSizing !== 'border-box', m = room();
      const inW = cb ? px(c.paddingLeft) + px(c.paddingRight) + px(c.borderLeftWidth) + px(c.borderRightWidth) : 0;
      const inH = cb ? px(c.paddingTop) + px(c.paddingBottom) + px(c.borderTopWidth) + px(c.borderBottomWidth) : 0;
      const W = w ? Math.max(0, Math.min(w, m[0]) - inW) + 'px' : '', H = h ? Math.max(0, Math.min(h, m[1]) - inH) + 'px' : '';
      if (box.style.minWidth !== W) box.style.minWidth = W;
      if (box.style.minHeight !== H) box.style.minHeight = H;
    }
    function place() {
      const r = box.getBoundingClientRect(), on = r.width > 0, out = matchMedia('(pointer:coarse)').matches ? 12 : 7, k = 2, q = 9;
      const mid = getComputedStyle(host).alignItems === 'center', side = free ? o.sides() : '';
      for (const d in grips) {
        const s = grips[d].style, show = on && (free ? d === side : (!x || d.length === 1 && 'ew'.includes(d)) && (mid || !d.includes('n')));
        s.display = show ? 'block' : 'none'; if (!show) continue;
        const v = d.includes('n') ? -1 : d.includes('s') ? 1 : 0, u = d.includes('w') ? -1 : d.includes('e') ? 1 : 0, c = u && v;
        s.left = (u < 0 ? r.left - out : u > 0 ? r.right - (c ? q : k) : r.left + q) + 'px';
        s.top = (v < 0 ? r.top - out : v > 0 ? r.bottom - (c ? q : k) : r.top + q) + 'px';
        s.width = (u ? out + (c ? q : k) : Math.max(0, r.width - 2 * q)) + 'px';
        s.height = (v ? out + (c ? q : k) : Math.max(0, r.height - 2 * q)) + 'px';
      }
    }
    const fit = () => { if (!box.isConnected) return; const s = now || kept(); if (box.offsetWidth) set(s[0], s[1]); place() };

    function down(e, d) {
      if (e.button) return;
      e.preventDefault(); e.stopPropagation();
      if (e.timeStamp - last < 400) { last = 0; keep(0, 0); fit(); return }
      last = e.timeStamp;
      const r = box.getBoundingClientRect(), k = kept(), x0 = e.clientX, y0 = e.clientY;
      const u = d.includes('w') ? -1 : d.includes('e') ? 1 : 0, v = d.includes('n') ? -1 : d.includes('s') ? 1 : 0;
      const fx = free ? 1 : 2, fy = !free && getComputedStyle(host).alignItems === 'center' ? 2 : 1;      // a centred window grows on both sides
      const cover = document.createElement('div');           // over framed pages, which would take the pointer's moves
      cover.style.cssText = 'position:fixed;inset:0;z-index:2147483647;touch-action:none;cursor:' + CUR[d] + '-resize'; document.body.append(cover);
      const mv = ev => {
        if (ev.pointerId !== e.pointerId) return;
        const m = room(), dx = (ev.clientX - x0) * u * fx, dy = (ev.clientY - y0) * v * fy;
        if (!now && Math.abs(dx) + Math.abs(dy) < 3) return;
        now = [u ? Math.round(Math.max(1, Math.min(m[0], r.width + dx))) : k[0], v ? Math.round(Math.max(1, Math.min(m[1], r.height + dy))) : k[1]];
        last = 0; set(now[0], now[1]); place();
      };
      const up = ev => {
        if (ev.pointerId !== e.pointerId) return;
        const eat = c => c.stopPropagation(); addEventListener('click', eat, true); setTimeout(() => removeEventListener('click', eat, true), 0);      // the click a drag ends with would close a panel
        cover.remove(); removeEventListener('pointermove', mv); removeEventListener('pointerup', up); removeEventListener('pointercancel', up);
        if (!now) return;
        // back at the usual size on a side: nothing to keep there
        const n = now; set(0, n[1]); if (u && n[0] <= Math.ceil(box.getBoundingClientRect().width)) n[0] = 0;
        set(n[0], 0); if (v && n[1] <= Math.ceil(box.getBoundingClientRect().height)) n[1] = 0;
        now = null; keep(n[0], n[1]); fit();
      };
      addEventListener('pointermove', mv); addEventListener('pointerup', up); addEventListener('pointercancel', up);
    }

    for (const d in CUR) {
      const g = document.createElement('div'); g.className = 'vewg'; g.dataset.d = d; g.title = TIP;
      g.style.cssText = 'position:fixed;display:none;touch-action:none;z-index:' + (free ? 41 : 3) + ';cursor:' + CUR[d] + '-resize';
      g.addEventListener('pointerdown', e => down(e, d));
      ['mousedown', 'click'].forEach(t => g.addEventListener(t, e => e.stopPropagation()));       // not a click on the backdrop, which closes
      grips[d] = g; host.append(g);
    }
    const ro = new ResizeObserver(fit); ro.observe(box); ro.observe(host);
    new MutationObserver(place).observe(box, { attributes: true, attributeFilter: ['style', 'class'] });
    host.addEventListener('scroll', place, { passive: true });
    const rs = () => { if (box.isConnected) fit(); else removeEventListener('resize', rs) }; addEventListener('resize', rs);
    box.__win = k => { key = k; fit() };
    fit();
  };
})();
