/* stages.js --- the project's stages edited in a window: rename, recolor, reorder, add, remove, and who each one waits on.
   StageEd.open({v, token, onSaved(result, moves)})   the window (used by the stage menu in the shell and by the details windows)
   StageEd.chips(host, stages, current, pick)         the row of stages to choose from (a translated part's details)
   Saved in stages.yaml (overview.save_stages); the status values in the files change only when a stage in use is removed. */
(function () {
  const CSS = `.sg-ov{position:fixed;inset:0;background:rgba(30,30,30,.35);z-index:10050;display:flex;align-items:center;justify-content:center;padding:16px}
.sg{background:#F9F7F2;border-radius:14px;box-shadow:0 18px 60px rgba(0,0,0,.3);width:min(540px,100%);max-height:88vh;display:flex;flex-direction:column;font:14px/1.45 system-ui;color:#23272B;text-align:left}
.sg h2{font:600 17px system-ui;margin:0;padding:18px 20px 2px}.sg p{color:#5E656C;font-size:13px;margin:0;padding:0 20px 12px}
.sg .l{flex:1 1 auto;overflow:auto;padding:0 20px 4px}.sg .r{background:#fff;border:1px solid #E3DED3;border-radius:9px;margin-bottom:6px;padding:5px 8px}.sg .r.drag{opacity:.4}.sg .r.to{border-color:#1F5C73}
.sg .m{display:flex;align-items:center;gap:8px}.sg .h{cursor:grab;color:#A59E90;padding:0 2px;-webkit-user-select:none;user-select:none}
.sg .m .c{width:22px;height:22px;flex:none;border:0;background:none;padding:5px;border-radius:6px;cursor:pointer}.sg .m .c:hover{background:#F1EEE6}.sg .c i,.sg .sw i{display:block;width:12px;height:12px;border-radius:50%}
.sg input{flex:1;min-width:0;width:auto;font:14px system-ui;border:1px solid transparent;border-radius:6px;padding:3px 6px;background:none;color:inherit}.sg input:hover,.sg input:focus{border-color:#D6CFC0;outline:none}
.sg select{font:13px system-ui;border:1px solid #E3DED3;border-radius:6px;background:#fff;color:#3B434B;padding:3px 4px;width:auto;flex:none}
.sg .x{border:0;background:none;color:#8A9096;cursor:pointer;font-size:16px;line-height:1;border-radius:6px;padding:3px 7px}.sg .x:hover{background:#FBEDE8;color:#A33B0E}
.sg .sw{display:flex;flex-wrap:wrap;gap:2px;padding:4px 0 2px 26px}.sg .sw button{border:0;background:none;padding:5px;border-radius:6px;cursor:pointer}.sg .sw button:hover{background:#F1EEE6}.sg .sw button.on{box-shadow:0 0 0 1.5px #1F5C73 inset}
.sg .mv{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:2px 4px 2px 26px;font-size:13px}.sg .mv button{border:0;background:none;color:#1F5C73;cursor:pointer;font:13px system-ui;padding:2px 4px}
.sg .hd{display:flex;gap:8px;font-size:11.5px;color:#7A8088;padding:0 36px 3px 0;justify-content:flex-end}.sg .hd span{width:118px}.sg .m select{width:118px}
.sg .add{border:0;background:none;color:#1F5C73;font:13px system-ui;cursor:pointer;padding:4px 2px 8px}
.sg .f{display:flex;gap:8px;align-items:center;padding:12px 20px;border-top:1px solid #ECE7DC}.sg .f .sp{flex:1}.sg .err{color:#A33B0E;font-size:13px;flex:1}
.sg .f button{font:14px system-ui;border-radius:8px;padding:6px 14px;cursor:pointer;border:1px solid #D6CFC0;background:#fff;color:#3B434B}.sg .f button.ok{background:#1F5C73;border-color:#1F5C73;color:#fff;font-weight:600}
.sg-chips{display:flex;flex-wrap:wrap;gap:6px}.sg-chips button{display:inline-flex;align-items:center;gap:6px;border:1px solid #E3DED3;background:#fff;border-radius:99px;padding:3px 11px;font:13px system-ui;color:#3B434B;cursor:pointer}
.sg-chips button i{width:8px;height:8px;border-radius:50%}.sg-chips button.on{font-weight:600;box-shadow:0 0 0 2px currentColor inset}.sg-chips button.ed{border-color:transparent;background:none;color:#1F5C73}.sg-chips button.ed:hover{background:#EEF5F8}`;
  function css() { if (document.getElementById('sg-css')) return; const s = document.createElement('style'); s.id = 'sg-css'; s.textContent = CSS; document.head.append(s) }
  const el = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; if (t === 'button') e.type = 'button'; return e };
  const WAITS = [['nobody', 'No one'], ['me', 'Me'], ['other', 'Someone else']];
  const slug = s => s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^[^a-z]+|-+$/g, '');

  async function open(o) {
    css(); const vq = o.v ? 'v=' + encodeURIComponent(o.v) : '';
    let D; try { D = await (await fetch('/stages?n=1&' + vq)).json() } catch (e) { D = { ok: false } }
    if (!D.ok) return;
    const list = D.stages.map(s => Object.assign({}, s)), all = new Set(list.map(s => s.id)), gone = {};       // gone: a removed stage still in use -> where its files go
    const paper = D.kind === 'paper', facing = D.kind === 'facing', noun = n => paper ? 'The paper is' : n + (facing ? (n > 1 ? ' parts or chapters are' : ' part or chapter is') : (n > 1 ? ' chapters are' : ' chapter is'));
    const ov = el('div', 'sg-ov'), box = el('div', 'sg'); box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-label', 'Stages'); ov.append(box);
    const L = el('div', 'l'), err = el('span', 'err'); err.setAttribute('role', 'alert'); let pal = -1, before = JSON.stringify(list);
    const close = () => { ov.remove(); document.removeEventListener('keydown', key, true) };
    const leave = async () => { if (JSON.stringify(list) !== before && window.ask && !await window.ask('Close without saving the stages?', 'Close')) return; close() };
    const key = e => { if (e.key !== 'Escape' || document.querySelector('.ask-ov')) return; e.preventDefault(); e.stopImmediatePropagation(); leave() };
    const move = (f, t) => { if (t < 0 || t >= list.length || f === t) return; const [m] = list.splice(f, 1); list.splice(t, 0, m); pal = -1; draw() };
    const live = () => list.filter(s => !s.out);
    function draw() {
      L.innerHTML = ''; const hd = el('div', 'hd'); hd.append(el('span', '', 'Waiting on')); L.append(hd);
      list.forEach((st, i) => {
        const r = el('div', 'r'), m = el('div', 'm'); L.append(r); r.append(m);
        if (st.out) {                                      // removed, but files are at it: where do they go?
          const mv = el('div', 'mv'); mv.append(el('span', '', noun(st.n) + ' at “' + st.label + '”. Move ' + (paper || st.n === 1 ? 'it' : 'them') + ' to'));
          const s = el('select'); s.setAttribute('aria-label', 'Move to'); live().forEach(x => { const op = el('option', '', x.label || '(no name)'); op.value = x.id; s.append(op) });
          if (!live().some(x => x.id === gone[st.id])) gone[st.id] = (live()[0] || {}).id; s.value = gone[st.id]; s.onchange = () => { gone[st.id] = s.value };
          const back = el('button', '', 'Keep the stage'); back.onclick = () => { delete st.out; delete gone[st.id]; draw() }; mv.append(s, back); r.append(mv); m.remove(); return;
        }
        const h = el('span', 'h', '⋮⋮'); h.title = 'Drag to reorder (or ⌥↑ and ⌥↓ in the name)'; r.draggable = false; h.onmousedown = () => { r.draggable = true }; h.onmouseup = () => { r.draggable = false };
        const c = el('button', 'c'); c.title = 'Color'; c.setAttribute('aria-label', 'Color of ' + (st.label || 'this stage')); const dot = el('i'); dot.style.background = D.colors[st.color]; c.append(dot); c.onclick = () => { pal = pal === i ? -1 : i; draw() };
        const lb = el('input'); lb.value = st.label; lb.placeholder = 'Name of the stage'; lb.setAttribute('aria-label', 'Name');
        lb.oninput = () => { st.label = lb.value; if (st.fresh) { let k = slug(lb.value) || 'stage', n = 2; const b = k; while (all.has(k) || list.some(x => x !== st && x.id === k)) k = b + '-' + n++; st.id = k } };
        lb.onkeydown = e => { if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) { e.preventDefault(); const t = i + (e.key === 'ArrowUp' ? -1 : 1); if (t < 0 || t >= list.length) return; move(i, t); const f = L.querySelectorAll('.r')[t].querySelector('input'); f && f.focus() } };
        const w = el('select'); w.title = 'Who a stage waits on: “Me” puts it in To do, “Someone else” under Waiting on others'; w.setAttribute('aria-label', 'Waiting on'); WAITS.forEach(([k, t]) => { const op = el('option', '', t); op.value = k; w.append(op) }); w.value = st.waits; w.onchange = () => { st.waits = w.value };
        const x = el('button', 'x', '×'); x.title = 'Remove this stage'; x.setAttribute('aria-label', 'Remove'); x.onclick = () => { err.textContent = ''; if (live().length < 2) { err.textContent = 'Keep at least one stage'; return } pal = -1; if (st.n) st.out = true; else list.splice(i, 1); draw() };
        m.append(h, c, lb, w, x);
        if (pal === i) { const sw = el('div', 'sw'); Object.entries(D.colors).forEach(([k, v]) => { const b = el('button', k === st.color ? 'on' : ''); b.title = k.replace('-', ' '); b.setAttribute('aria-label', b.title); const d = el('i'); d.style.background = v; b.append(d); b.onclick = () => { st.color = k; pal = -1; draw() }; sw.append(b) }); r.append(sw) }
        r.ondragstart = e => { r.classList.add('drag'); e.dataTransfer.setData('text/plain', String(i)); e.dataTransfer.effectAllowed = 'move' }; r.ondragend = () => { r.classList.remove('drag'); r.draggable = false };
        r.ondragover = e => { e.preventDefault(); r.classList.add('to') }; r.ondragleave = () => r.classList.remove('to'); r.ondrop = e => { e.preventDefault(); const f = parseInt(e.dataTransfer.getData('text/plain'), 10); if (!isNaN(f)) move(f, i); else draw() };
      });
      const a = el('button', 'add', '＋ Add a stage'); a.onclick = () => { const used = new Set(list.map(s => s.color)); list.push({ id: '', label: '', color: Object.keys(D.colors).find(k => !used.has(k)) || 'purple', waits: 'nobody', n: 0, fresh: true }); pal = -1; draw(); const q = L.querySelectorAll('input'); q[q.length - 1].focus() }; L.append(a);
    }
    const f = el('div', 'f'), no = el('button', '', 'Cancel'), ok = el('button', 'ok', 'Save'); f.append(err, no, ok);
    box.append(el('h2', '', 'Stages'), el('p', '', 'For this project. “Me” puts a stage in To do; “Someone else” lists it there under Waiting on others.'), L, f);
    no.onclick = leave; ov.addEventListener('mousedown', e => { if (e.target === ov) leave() }); document.addEventListener('keydown', key, true);
    ok.onclick = async () => {
      if (live().some(s => !s.label.trim())) { err.textContent = 'A stage has no name'; return }
      const moves = Object.assign({}, gone); ok.disabled = true; err.textContent = '';
      let j; try {
        if (window.__flush) await window.__flush();         // what is being typed goes to the file first
        j = await (await fetch('/stages-save?' + vq, { method: 'POST', body: new URLSearchParams({ token: o.token, data: JSON.stringify(live().map(s => ({ id: s.id, label: s.label, color: s.color, waits: s.waits }))), moves: JSON.stringify(moves) }) })).json();
      } catch (e) { j = { ok: false, error: 'The app did not answer' } }
      ok.disabled = false; if (!j.ok) { err.textContent = j.error || 'Not saved'; return }
      close(); if (o.onSaved) o.onSaved(j, moves);
    };
    draw(); document.body.append(ov); if (window.veWin) veWin(box, 'stages'); const first = L.querySelector('input'); if (first) first.focus();
  }

  function chips(host, stages, cur, pick, edit) {
    css(); host.classList.add('sg-chips'); host.innerHTML = '';
    stages.forEach(s => { const on = s.id === cur, b = el('button', on ? 'on' : ''); b.setAttribute('aria-pressed', on); const d = el('i'); d.style.background = s.dot; b.append(d, s.label); if (on) { b.style.color = s.fg; b.style.background = s.bg } b.onclick = () => pick(s.id); host.append(b) });
    if (edit) { const e = el('button', 'ed', 'Edit stages…'); e.onclick = edit; host.append(e) }
  }
  window.StageEd = { open, chips };
})();
