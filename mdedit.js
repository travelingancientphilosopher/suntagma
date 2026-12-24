/* mdedit.js --- the Markdown source of a chapter, made readable: colours for headings, notes, citations and comments,
   line numbers, the words each comment is about in yellow, and parts of the file folded to one line.

   It is a plain <textarea> with a coloured copy of the same text drawn underneath (same font, same wrapping), so typing,
   undo, spelling and selection are the browser's own. Folding swaps a block (a <!-- REVIEW … --> thread, the front matter,
   a footnote's text, a reference-list div) for one marker line in the textarea; value() puts the blocks back, so the file is
   written exactly as it was unless a marker was edited or deleted (deleting a marker deletes what it stands for).

   ⌘-click (Ctrl-click elsewhere) follows a comment's yellow words to its thread, the words quoted in the thread back to
   the text, and a note's [^mark] to its text and back. A small arrow at the end of a thread's first line, or of a note's
   text, does the same; it shows only while the caret or the pointer is there, and is never part of the text.

   MDEd.mount(textarea, {onInput}) -> {value(), set(text), insert(str), fold(kinds), folds(), redraw(),
                                       topKey(), goKey(key), keyOf(str)}
   Also: lines() how many lines the file has, goLine(n) goes to line n of the file (a folded block it is in opens).
   With opts.lacks(keys) -> Promise of those keys the bibliography file does not have, citations of them are red;
   opts.onMissing(keys) hears of them, missing() lists them, showMissing() goes to the next one, recheck() asks anew.

   MDEd.lineNumbers(on) shows or hides the line numbers of every editor on the page, and remembers it; with no argument it
   says whether they are shown. They are the file's own numbers: a folded block counts as all the lines it stands for.
*/
(function () {
  'use strict';
  const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const REVIEW = /<!--\s*REVIEW(?:-AUTHOR)?\b[\s\S]*?-->/g;
  const MARK = /(?:💬|⚙|¶|📚) [^\n]*?⁣(\d+)⁣/g;
  const ONE_MARK = /^(💬|⚙|¶|📚) [^\n]*?⁣(\d+)⁣$/;
  const A0 = '', A1 = '';                   // around a comment's words while painting (removed again)

  function summary(block) {
    const lines = block.split('\n');
    const who = [];
    lines.forEach(l => { const m = l.match(/^\s*-\s+\*\*(.+?)\*\*/); if (m) who.push(m[1]); });
    const head = lines.find(l => /^\s*-\s+\*\*/.test(l)) || '';
    const done = /\[RESOLVED\]/.test(head);
    const first = head.replace(/^\s*-\s+\*\*.+?\*\*\s*(\([^)]*\))?\s*(\[RESOLVED\])?\s*:?\s*/, '').trim();
    const anchor = anchorOf(block);
    const n = Math.max(0, who.length - 1);
    let t = (who[0] || 'Comment') + (anchor ? ' on “' + anchor.slice(0, 40) + (anchor.length > 40 ? '…' : '') + '”' : '') + ': ' + first.slice(0, 60) + (first.length > 60 ? '…' : '');
    if (n) t += ' · ' + n + ' repl' + (n > 1 ? 'ies' : 'y');
    if (done) t += ' · resolved';
    return t.replace(/-->/g, '');
  }
  function occOf(block) { const m = (block.split('\n')[0] || '').match(/anchored to:\s*".*"\s*\((\d+)\)\s*$/); return m ? +m[1] : 1; }
  function anchorOf(block) { return ((block.split('\n')[0] || '').match(/anchored to:\s*"(.*)"(?:\s*\(\d+\))?\s*$/) || (block.split('\n')[0] || '').match(/anchored to:\s*"([^"]*)"/) || [])[1] || ''; }
  const clip = (s, n) => { s = s.replace(/\s+/g, ' ').replace(/-->/g, '').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };

  // ---- the blocks that fold: kinds 'cm' (comment threads), 'fm' (front matter), 'fn' (footnote text), 'refs' (reference divs)
  function foldText(t, kinds, store) {
    const put = (icon, label, raw) => { store.push(raw); return icon + ' ' + label + ' \u2063' + store.length + '\u2063'; };   // the number between invisible separators: no indent, nothing to wrap
    if (kinds.fm) t = t.replace(/^---\n[\s\S]*?\n(?:---|\.\.\.)(?=\n|$)/, m => {
      // what a reader wants to know at a glance: the title and the stage; the other fields are counted
      const val = k => ((m.match(new RegExp('^' + k + ':[ \\t]*(.*)$', 'm')) || [])[1] || '').replace(/^["']|["']$/g, '').trim();
      const keys = [...m.matchAll(/^([A-Za-z][\w-]*):/gm)].map(x => x[1]);
      const t = val('title').replace(/\s*\/\/\s*/g, ' '), st = val('status');
      return put('⚙', 'Details · ' + clip(t || 'untitled', 40) + (st ? ' · ' + st : '') + ' · ' + keys.length + ' fields', m);
    });
    if (kinds.cm) t = t.replace(REVIEW, m => put('💬', summary(m), m));
    if (kinds.fn) {                                       // a note's text: its line, and the indented lines that continue it
      const L = t.split('\n'), out = [];
      for (let i = 0; i < L.length; i++) {
        const m = L[i].match(/^\[\^([^\]\s]+)\]:/);
        if (!m) { out.push(L[i]); continue; }
        let j = i + 1;
        while (j < L.length && (/^(\t| {2,})\S/.test(L[j]) || (L[j].trim() === '' && j + 1 < L.length && /^(\t| {4,})\S/.test(L[j + 1])))) j++;
        const raw = L.slice(i, j).join('\n');
        out.push(put('¶', 'Note [^' + m[1] + ']: ' + clip(raw.replace(/^\[\^[^\]]+\]:\s*/, ''), 60), raw)); i = j - 1;
      }
      t = out.join('\n');
    }
    if (kinds.refs) t = t.replace(/^(:{3,})\s*\{#(refs[\w-]*)[^}\n]*\}[^\n]*\n[\s\S]*?\n\1[ \t]*(?=\n|$)/gm, (m, f, id) =>
      put('📚', 'Reference list ' + id.replace(/^refs_?/, '').replace(/_/g, ' ') + ' (' + (m.split('\n').length - 2) + ' lines)', m));
    return t;
  }
  function unfoldText(t, store) {
    let prev;
    do { prev = t; t = t.replace(MARK, (m, n) => store[+n - 1] !== undefined ? store[+n - 1] : m); } while (t !== prev);
    return t;
  }

  // the citations of a file: [{at, key}], at = where the @ is. Not those in the front matter, comments, code or signatures
  const bareKey = k => k.replace(/[.:;,#$%&+?~\/-]+$/, '');
  function cites(t) {
    const blank = s => s.replace(/[^\n]/g, ' ');
    t = t.replace(/^---\n[\s\S]*?\n(?:---|\.\.\.)(?=\n|$)/, blank).replace(/<!--[\s\S]*?(?:-->|$)/g, blank)
      .replace(/^(```+|~~~+)[^\n]*\n[\s\S]*?\n\1[^\n]*$/gm, blank).replace(/`[^`\n]+`/g, blank).replace(/\{>>[\s\S]*?<<\}/g, blank);
    return [...t.matchAll(/(^|[^\p{L}\p{N}_\\.@\/])(-?)@([A-Za-z0-9_][\w:.#$%&+?~\/-]*)/gu)].map(x => ({ at: x.index + x[1].length + x[2].length, key: bareKey(x[3]) }));
  }
  // in a painted line, the keys the bibliography file does not have
  const markMissing = (h, miss) => h.replace(/@([A-Za-z0-9_](?:[\w:.#$%+?~\/-]|&amp;)*)/g, (a, k) => {
    const c = bareKey(k.replace(/&amp;/g, '&')); return miss.has(c) ? '<span class=t-miss>@' + esc(c) + '</span>' + k.slice(esc(c).length) : a;
  });
  // how many more lines of the file a line on screen stands for (0 unless it is a folded block)
  const hidden = (l, store) => l.indexOf('\u2063') < 0 ? 0 : unfoldText(l, store || []).split('\n').length - 1;

  // one line of Markdown, coloured (escaped first, then marked up: none of the marks change the width of a character)
  function inline(s) {
    return esc(s)
      // suggestions (CriticMarkup): added, deleted, replaced, and the signature after them
      .replace(/\{~~(.*?)~&gt;(.*?)~~\}/g, '<span class=t-crit>{~~</span><span class=t-del>$1</span><span class=t-crit>~&gt;</span><span class=t-ins>$2</span><span class=t-crit>~~}</span>')
      .replace(/\{\+\+(.*?)\+\+\}/g, '<span class=t-crit>{++</span><span class=t-ins>$1</span><span class=t-crit>++}</span>')
      .replace(/\{--(.*?)--\}/g, '<span class=t-crit>{--</span><span class=t-del>$1</span><span class=t-crit>--}</span>')
      .replace(/(\{&gt;&gt;.*?&lt;&lt;\})/g, '<span class=t-csig>$1</span>')
      .replace(/(==[^=\n]+==)/g, '<span class=t-mark>$1</span>')        // the spans below put "=" in the line
      .replace(/(\[\^[^\]\s]+\])/g, '<span class=t-fn>$1</span>')
      .replace(/(\[-?@[^\]]+\])/g, '<span class=t-cite>$1</span>')
      .replace(/(^|[\s(])(-?@[A-Za-z0-9_][\w:.#$%&\-+?\/]*[A-Za-z0-9_])/g, '$1<span class=t-cite>$2</span>')
      // a language span, a cross-reference (a link to #id, a marked place []{#pg-…}), other links, and {attributes}
      .replace(/\[([^\]\n]*)\](\{lang=[^}\n]*\})/g, '<span class=t-lang>[$1]</span><span class=t-attr>$2</span>')
      .replace(/(\[[^\]\n]*\]\(#[^)\s]+\))/g, '<span class=t-xref>$1</span>')
      .replace(/(\[\]\{#[^}\n]+\})/g, '<span class=t-xref>$1</span>')
      .replace(/(\[[^\]\n]*\]\((?:https?:|mailto:)[^)\s]+\))/g, '<span class=t-link>$1</span>')
      .replace(/(^|[\s(])(https?:\/\/[^\s)<]+)/g, '$1<span class=t-link>$2</span>')
      .replace(/(\])(\{[#.][^}\n]*\})/g, '$1<span class=t-attr>$2</span>')
      .replace(/(\*\*[^*\n]+\*\*)/g, '<span class=t-b>$1</span>')
      .replace(/(^|[^*\w])(\*[^*\s][^*\n]*\*)(?!\*)/g, '$1<span class=t-i>$2</span>')
      .replace(/(&lt;!--.*?--&gt;)/g, (m, c) => '<span class=' + (/^&lt;!--\s*REVIEW/.test(c) ? 't-cm' : 't-hc') + '>' + c + '</span>')
      .replace(//g, '<span class=t-anc>').replace(//g, '</span>');
  }

  // where each comment's words are: the anchor text, searched for backwards from the thread (straight or curly quotes alike)
  const normQ = s => s.replace(/[‘’‛′]/g, "'").replace(/[“”„″]/g, '"');
  function anchors(text, store) {
    const out = [], blank = x => x.replace(/[^\n]/g, ' ');
    const nt = normQ(text.replace(REVIEW, blank).replace(/^💬 [^\n]*$/gm, blank));   // not in another comment that quotes the same words
    const each = (pos, block, n) => {
      let a = normQ(anchorOf(block)).replace(/\s*(\.\.\.|…)\s*$/, '');
      if (a.length < 3) return;
      let at = nt.lastIndexOf(a, pos);
      if (at < 0) { const short = a.slice(0, 40); at = nt.lastIndexOf(short, pos); if (at >= 0) a = short; }
      if (at < 0) return;
      const occ = occOf(block);
      if (occ > 1) {   // "(2)": the second time the words occur in their paragraph, counted from its start
        const p0 = Math.max(0, nt.lastIndexOf('\n\n', at) + 2), lo = nt.toLowerCase(), al = a.toLowerCase();
        let k = lo.indexOf(al, p0);
        for (let o = 1; o < occ && k >= 0; o++) { const k2 = lo.indexOf(al, k + 1); if (k2 < 0 || k2 >= pos) break; k = k2; }
        if (k >= 0 && k < pos) at = k;
      }
      out.push({ s: at, e: at + a.length, cm: pos, n });
    };
    REVIEW.lastIndex = 0; let m;
    while ((m = REVIEW.exec(text))) each(m.index, m[0], 0);
    const mk = /^💬 [^\n]*?⁣(\d+)⁣$/gm;
    while ((m = mk.exec(text))) { const b = store[+m[1] - 1]; if (b) each(m.index, b, +m[1]); }
    return out;
  }

  function paint(text, store) { return paintLines(text, store).join(''); }
  // one string per line (a <div>): the editor redraws only the lines that changed
  function paintLines(text, store, miss) {
    const ranges = anchors(text, store || []);
    const lines = text.split('\n');
    let yaml = lines[0] === '---', inCm = false, inHc = false, out = [], off = 0;
    lines.forEach((l0, i) => {
      // the comment words on this line, wrapped in placeholders that inline() turns into a yellow span
      let l = l0;
      const here = ranges.filter(r => r.s < off + l0.length && r.e > off).sort((a, b) => b.s - a.s);
      here.forEach(r => { const a = Math.max(0, r.s - off), b = Math.min(l0.length, r.e - off); l = l.slice(0, b) + A1 + l.slice(b); l = l.slice(0, a) + A0 + l.slice(a); });
      off += l0.length + 1;
      let cls = '', html;
      if (yaml) {
        cls = 'l-yaml'; html = esc(l0).replace(/^(\s*-?\s*)([\w-]+)(:)/, '$1<span class=t-key>$2</span>$3');
        if (i > 0 && (l0 === '---' || l0 === '...')) yaml = false;
      } else if (inCm || /^\s*<!--\s*REVIEW/.test(l0)) {
        cls = 'l-cm'; html = inCm ? esc(l0) : esc(l0).replace(/(anchored to:\s*)(".*")/, '$1<span class=t-cmq>$2</span>'); inCm = !/-->/.test(l0);
      } else if (inHc || (/^\s*<!--/.test(l0) && !/-->/.test(l0) && !ONE_MARK.test(l0))) {
        // any other HTML comment over several lines: a note to self that is not printed, in grey
        cls = 'l-hc'; html = esc(l0); inHc = !/-->/.test(l0);
      } else if (ONE_MARK.test(l0)) {
        cls = 'l-fold' + (/^⚙ /.test(l0) ? ' l-fm' : ''); const m = l0.match(/^(.*?)( ?\u2063\d+\u2063)$/);
        html = '<span class=t-fold>' + esc(m[1]) + '</span><span class=t-hid>' + esc(m[2]) + '</span>';
      } else if (/^#{1,6}\s/.test(l0)) {
        cls = 'l-h'; html = inline(l);
      } else if (/^\[\^[^\]]+\]:/.test(l0)) {
        cls = 'l-fndef'; html = inline(l).replace(/^(<span class=t-anc>)?<span class=t-fn>(.*?)<\/span>:/, '$1<span class=t-fnd>$2:</span>');
      } else if (/^:{3,}/.test(l0)) {
        cls = 'l-div'; html = esc(l0);
      } else if (/^>\s?/.test(l0)) {
        cls = 'l-q'; html = inline(l);
      } else html = inline(l);
      if (miss && miss.size && html.indexOf('@') >= 0 && !/^l-(yaml|cm|hc|div|fold)/.test(cls)) html = markMissing(html, miss);
      // the gutter's fold toggle: ▸ on a folded line, ▾ on the first line of a block that can fold
      const can = ONE_MARK.test(l0) ? 'open' : (i === 0 && l0 === '---') || /^\s*<!--\s*REVIEW/.test(l0) || /^\[\^[^\]]+\]:/.test(l0) || /^:{3,}\s*\{#refs/.test(l0) ? (ONE_MARK.test(l0) ? 'open' : 'fold') : '';
      // a folded block: the numbering goes on after the lines it stands for
      const more = hidden(l0, store);
      out.push('<div class="ln ' + cls + (can ? ' can-' + can : '') + '">' + (can ? '<span class=fg>' + (can === 'open' ? '▸' : '▾') + '</span>' : '') + (html || '') + '​' + (more ? '<i style="counter-increment:ln ' + more + '"></i>' : '') + '</div>');
    });
    // a note mark with no text for it, and a note's text with no mark left: both drawn in red
    const def = new Set(), used = new Set(); let m;
    const reD = /^(?:¶ Note )?\[\^([^\]\s]+)\]/gm; while ((m = reD.exec(text))) def.add(m[1]);
    const reU = /\[\^([^\]\s]+)\](?!:)/g; while ((m = reU.exec(text))) { const ls = text.lastIndexOf('\n', m.index - 1) + 1; if (!(ls === m.index && /^:/.test(text.slice(m.index + m[0].length))) && !/^¶ Note $/.test(text.slice(ls, m.index))) used.add(m[1]); }
    return out.map(h => h.indexOf('t-fn') < 0 ? h : h.replace(/<span class=t-fn>\[\^([^\]\s]+)\]<\/span>/g, (a, k) => def.has(k) ? a : '<span class="t-fn t-nodef">[^' + k + ']</span>')
      .replace(/<span class=t-fnd>\[\^([^\]\s]+)\]:<\/span>/g, (a, k) => used.has(k) ? a : '<span class="t-fnd t-orph">[^' + k + ']:</span>'));
  }

  // a paragraph's first words, letters only: how a place in the Markdown and the same place in the typeset text find each other
  function keyOf(s, md) {
    if (md) s = s.replace(/\[\^[^\]\s]+\](:)?/g, ' ').replace(/\[-?@[^\]]*\]/g, ' ').replace(/(^|[\s(])-?@[\w:.#$%&\-+?\/]+/g, ' ').replace(/^\s*(#{1,6}|>|[-*+]|\d+[.)])\s+/, '').replace(/<!--[\s\S]*?(-->|$)/g, ' ');
    const w = normQ(s).toLowerCase().match(/[\p{L}]+/gu) || [];
    return w.slice(0, 8).join(' ');
  }
  const sameKey = (a, b) => { if (!a || !b) return false; const x = a.split(' '), y = b.split(' '), n = Math.min(6, x.length, y.length); return n >= 3 && x.slice(0, n).join(' ') === y.slice(0, n).join(' '); };

  // ---- line numbers on or off, for every Markdown view of the app
  const HERE = [], NONUM = 'mde-nonum', root = document.documentElement;
  try { root.classList.toggle(NONUM, localStorage.getItem('ve-mdlines') === '0'); } catch (e) { /* ignore */ }
  function lineNumbers(on) {
    if (on !== undefined) {
      const back = HERE.map(f => f());               // the lines wrap anew: the one at the top of the window stays there
      root.classList.toggle(NONUM, !on); back.forEach(f => f());
      try { localStorage.setItem('ve-mdlines', on ? '1' : '0'); } catch (e) { /* ignore */ }
    }
    return !root.classList.contains(NONUM);
  }

  function mount(ta, opts) {
    opts = opts || {};
    const wrap = document.createElement('div'); wrap.className = 'mde';
    const pre = document.createElement('div'); pre.className = 'mde-hl'; pre.setAttribute('aria-hidden', 'true');
    ta.parentNode.insertBefore(wrap, ta); wrap.append(pre, ta); ta.classList.add('mde-ta');
    ta.setAttribute('wrap', 'soft'); ta.spellcheck = true;
    ta.setAttribute('autocorrect', 'off'); ta.setAttribute('autocapitalize', 'off');
    // the Markdown stays literal: undo the Mac's smart quotes and dashes ("--" -> "—") as they come in (the desktop app
    // also turns the Mac's substitutions off for its pages; this is for a plain browser)
    let lastKey = '', hy = 0, hy0 = 0;   // hy: hyphen keys in a row; hy0: the run just before this key
    ta.addEventListener('keydown', e => { if (e.key.length !== 1) return; lastKey = e.key; if (e.key === '-') hy++; else { hy0 = hy; hy = 0; } });
    ta.addEventListener('input', e => {
      if (!/^insert(Text|ReplacementText)$/.test(e.inputType || '')) return;
      const at = ta.selectionStart, ch = ta.value[at - 1];
      if (ta.selectionEnd !== at || !ch) return;
      let put = null;
      if (/[‘’]/.test(ch) && lastKey === "'") put = "'";
      else if (/[“”]/.test(ch) && lastKey === '"') put = '"';
      else if (ch === '\u2026' && lastKey === '.') put = '...';            // a text replacement's ellipsis
      else if (/[—–]/.test(ch) && hy >= 2) put = '-'.repeat(Math.min(3, hy));
      else if (/[—–]/.test(ta.value[at - 2] || '') && lastKey !== '-' && hy0 >= 2) {   // the Mac swaps "--" once the next letter comes
        ta.setRangeText('-'.repeat(Math.min(3, hy0)), at - 2, at - 1, 'preserve'); hy0 = 0; return;   // the caret moves along
      }
      if (put === null) return;
      ta.setRangeText(put, at - 1, at, 'end');
    });
    // [words] that are not a link, a span, a note or a citation are printed as they are: once the next character shows
    // nothing follows them ((url), {attributes}, [ref], :), the brackets are escaped (\[words\]), as pandoc writes them
    ta.addEventListener('input', e => {
      if (!/^insert(Text|ReplacementText)$/.test(e.inputType || '')) return;
      const v = ta.value, at = ta.selectionStart; if (ta.selectionEnd !== at || at < 2 || v[at - 2] !== ']' || v[at - 3] === '\\') return;
      if ('([{:]'.includes(v[at - 1])) return;
      const ls = v.lastIndexOf('\n', at - 2) + 1; let o = -1, depth = 0;
      for (let i = at - 3; i >= ls; i--) { const c = v[i]; if (v[i - 1] === '\\') continue; if (c === ']') depth++; else if (c === '[') { if (depth) depth--; else { o = i; break; } } }
      if (o < 0 || v[o - 1] === '!' || v[o - 1] === ']') return;
      const inner = v.slice(o + 1, at - 2);
      if (!inner.trim() || /^[\^@-]/.test(inner) || /(^|[;\s])-?@[\w]/.test(inner) || /^[xX ]$/.test(inner)) return;
      if (new RegExp('^\\[' + inner.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\]:', 'mi').test(v)) return;   // a reference link defined elsewhere
      ta.setRangeText('\\]', at - 2, at - 1, 'preserve'); ta.setRangeText('\\[', o, o + 1, 'preserve');
      ta.setSelectionRange(at + 2, at + 2);
    });
    // "Plain quotes and dashes" (the Tidy menu): curly quotes and real dashes typed or pasted become " ' -- ---
    let ins0 = -1;
    ta.addEventListener('beforeinput', () => { ins0 = Math.min(ta.selectionStart, ta.selectionEnd); });
    ta.addEventListener('input', e => {
      if (!opts.plain || !opts.plain() || ins0 < 0 || !/^insert(Text|ReplacementText|FromPaste|FromDrop)$/.test(e.inputType || '')) return;
      const b = ta.selectionEnd, t = ta.value.slice(ins0, b);
      const t2 = t.replace(/[“”„]/g, '"').replace(/[‘’‚]/g, "'").replace(/—/g, '---').replace(/–/g, '--');
      if (t2 !== t) ta.setRangeText(t2, ins0, b, 'end');
    });
    let store = [], kinds = { cm: true }, raf = 0, miss = new Set();
    // redraw: only the lines that changed are replaced (a whole long file each keystroke made typing pause)
    let shown = null;
    const draw = () => {
      raf = 0; const L = paintLines(ta.value, store, miss);
      if (!shown || pre.children.length !== shown.length) { pre.innerHTML = L.join(''); shown = L; arrows(); return; }
      let a = 0; while (a < L.length && a < shown.length && L[a] === shown[a]) a++;
      let e1 = shown.length - 1, e2 = L.length - 1; while (e1 >= a && e2 >= a && shown[e1] === L[e2]) { e1--; e2--; }
      for (let i = e1; i >= a; i--) pre.children[i].remove();
      if (e2 >= a) { const tmp = document.createElement('div'); tmp.innerHTML = L.slice(a, e2 + 1).join(''); const ref = pre.children[a] || null; while (tmp.firstChild) pre.insertBefore(tmp.firstChild, ref); }
      shown = L; arrows();
    };
    const later = () => { if (!raf) raf = requestAnimationFrame(draw); };
    ta.addEventListener('input', () => { later(); hidePop(); scanSoon(); opts.onInput && opts.onInput(); });
    new ResizeObserver(later).observe(wrap);

    const any = () => Object.values(kinds).some(Boolean);
    function set(t) { store = []; ta.value = any() ? foldText(t, kinds, store) : t; draw(); mAt = -1; scan(true); }
    function value() { return unfoldText(ta.value, store); }
    function fold(k) {
      if (typeof k === 'boolean') k = Object.assign({}, kinds, { cm: k });
      const v = value(), key = topKey();
      kinds = Object.assign({}, k); set(v);
      if (key) goKey(key, true);
    }

    // ---- places: line of a character, scrolling a line into view, the line at the top of the window
    const lineOf = i => ta.value.slice(0, i).split('\n').length - 1;
    const startOf = n => { let i = 0; for (let k = 0; k < n; k++) { i = ta.value.indexOf('\n', i) + 1; if (!i) return ta.value.length; } return i; };
    // what scrolls: the box the editor is in (a side of a translation), or null for the page
    function scroller() {
      let s = wrap.parentElement; while (s && s !== document.body && !(/auto|scroll/.test(getComputedStyle(s).overflowY) && s.scrollHeight > s.clientHeight)) s = s.parentElement;
      return s === document.body ? null : s;
    }
    function reveal(el, quiet, top) {
      const s = scroller(), y = top !== undefined ? top : s ? s.getBoundingClientRect().top + s.clientHeight / 3 : innerHeight / 3;
      (s || window).scrollBy({ top: el.getBoundingClientRect().top - y, behavior: quiet ? 'auto' : 'smooth' });
    }
    function show(i, quiet, top) {
      const ln = pre.children[lineOf(i)]; if (!ln) return;
      reveal(ln, quiet, top);
      try { ta.focus({ preventScroll: true }); ta.setSelectionRange(i, i); } catch (e) { /* ignore */ }
      if (!quiet) { ln.classList.remove('flash'); void ln.offsetWidth; ln.classList.add('flash'); setTimeout(() => ln.classList.remove('flash'), 1600); }
    }
    function topLine(y0) {
      const kids = pre.children, y = y0 || 60;
      let lo = 0, hi = kids.length - 1;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (kids[mid].getBoundingClientRect().bottom < y) lo = mid + 1; else hi = mid; }
      return lo;
    }
    HERE.push(() => {
      const s = scroller(), ln = pre.children[topLine(s ? s.getBoundingClientRect().top + 1 : 0)]; if (!ln) return () => {};
      const y = ln.getBoundingClientRect().top;
      return () => { arrows(); const d = ln.getBoundingClientRect().top - y; if (d) { if (s) s.scrollTop += d; else scrollBy(0, d); } };
    });
    // the first paragraph at the top of the window (or holding the caret, if it is in view), as a key
    function topKey(y0) {
      const lines = ta.value.split('\n');
      let n = topLine(y0);
      if (document.activeElement === ta) { const c = lineOf(ta.selectionStart), r = pre.children[c] && pre.children[c].getBoundingClientRect(); if (r && r.top > 0 && r.bottom < innerHeight) n = c; }
      for (let k = n; k < lines.length && k < n + 40; k++) { const key = keyOf(lines[k], true); if (key.split(' ').length >= 3 && !ONE_MARK.test(lines[k]) && !/^\s*<!--/.test(lines[k])) return key; }
      return '';
    }
    function goKey(key, quiet, top) {
      const lines = ta.value.split('\n');
      for (let k = 0; k < lines.length; k++) if (sameKey(keyOf(lines[k], true), key)) { show(startOf(k), quiet, top); return true; }
      return false;
    }

    // ---- unfolding one marker: double click, or "Open" in the jump menu
    function openMarker(a, b, n) {
      ta.setSelectionRange(a, b); ta.setRangeText(store[n - 1], a, b, 'start');
      store[n - 1] = undefined; ta.setSelectionRange(a, a); draw(); opts.onInput && opts.onInput();
    }
    function markerAt(p) {
      const v = ta.value, a = v.lastIndexOf('\n', p - 1) + 1, b = v.indexOf('\n', p) < 0 ? v.length : v.indexOf('\n', p);
      const m = v.slice(a, b).match(ONE_MARK);
      return m && store[+m[2] - 1] !== undefined ? { a, b, n: +m[2], kind: m[1] } : null;
    }
    ta.addEventListener('dblclick', () => { const m = markerAt(ta.selectionStart); if (m) { hidePop(); openMarker(m.a, m.b, m.n); } });

    // ---- line n of the file: which line on screen it is now, after opening the folded blocks it is in
    function lineFor(n) {
      for (;;) {
        const L = ta.value.split('\n'); let i = 0, at = 1, more = hidden(L[0], store);
        while (i < L.length - 1 && n > at + more) { at += more + 1; i++; more = hidden(L[i], store); }
        const mk = more ? markerAt(startOf(i)) : null; if (!mk) return i;
        openMarker(mk.a, mk.b, mk.n);
      }
    }
    const goLine = n => show(startOf(lineFor(Math.max(1, n))));

    // ---- cited works that the bibliography file does not have
    const HAVE = new Map(); let missList = [], mTimer = 0, mSeq = 0, mAt = -1, mLeft = false;
    const scanSoon = () => { if (!opts.lacks) return; clearTimeout(mTimer); mTimer = setTimeout(scan, 700); };
    async function scan(anew) {
      clearTimeout(mTimer); if (!opts.lacks) return;
      anew = anew === true; if (anew) HAVE.clear();
      const my = ++mSeq, keys = [...new Set(cites(value()).map(c => c.key))];
      // a new key still being typed is left alone until the caret leaves it
      let typing = null; const p = ta.selectionStart, b = document.activeElement === ta && !anew && ta.value.slice(0, p).match(/@([\w:.#$%&+?~\/-]*)$/);
      if (b) typing = bareKey(b[1] + ta.value.slice(p).match(/^[\w:.#$%&+?~\/-]*/)[0]);
      const want = keys.filter(k => !HAVE.has(k) && k !== typing); mLeft = typing !== null && !HAVE.has(typing);
      try { const no = new Set(want.length ? await opts.lacks(want) : await []); want.forEach(k => HAVE.set(k, !no.has(k))); } catch (e) { return; }
      if (my !== mSeq) return;
      const list = keys.filter(k => HAVE.get(k) === false), other = list.join(' ') !== missList.join(' ');
      if (other) { missList = list; miss = new Set(list); draw(); }
      if ((other || anew) && opts.onMissing) opts.onMissing(list);
    }
    ['blur', 'keyup', 'click'].forEach(ev => ta.addEventListener(ev, () => { if (mLeft) scanSoon(); }));
    function showMissing() {
      const full = value(), C = cites(full).filter(c => miss.has(c.key)); if (!C.length) return false;
      const c = C[mAt = (mAt + 1) % C.length], ls = full.lastIndexOf('\n', c.at - 1) + 1, before = full.slice(ls, c.at);
      const i = lineFor(full.slice(0, c.at).split('\n').length), ln = pre.children[i], name = '@' + c.key;
      const nth = [...before.matchAll(/@([A-Za-z0-9_][\w:.#$%&+?~\/-]*)/g)].filter(x => bareKey(x[1]) === c.key).length;
      const sp = [...ln.querySelectorAll('.t-miss')].filter(x => x.textContent === name)[nth] || ln, at = startOf(i) + before.length;
      reveal(sp); try { ta.focus({ preventScroll: true }); ta.setSelectionRange(at, at); } catch (e) { /* ignore */ }
      sp.classList.remove('flash'); void sp.offsetWidth; sp.classList.add('flash'); setTimeout(() => sp.classList.remove('flash'), 1600);
      return true;
    }

    // ---- the gutter: a click beside the line numbers folds a block or opens a folded line
    function lineAtY(y) {
      const kids = pre.children; let lo = 0, hi = kids.length - 1;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (kids[mid].getBoundingClientRect().bottom < y) lo = mid + 1; else hi = mid; }
      return lo;
    }
    function blockEnd(L, i) {                         // the last line of the block that starts at line i, or -1
      const l = L[i];
      if (i === 0 && l === '---') { for (let j = 1; j < L.length; j++) if (L[j] === '---' || L[j] === '...') return j; return -1; }
      if (/^\s*<!--\s*REVIEW/.test(l)) { for (let j = i; j < L.length; j++) if (/-->/.test(L[j])) return j; return -1; }
      if (/^\[\^[^\]]+\]:/.test(l)) { let j = i + 1; while (j < L.length && (/^(\t| {2,})\S/.test(L[j]) || (L[j].trim() === '' && j + 1 < L.length && /^(\t| {4,})\S/.test(L[j + 1])))) j++; return j - 1; }
      const f = l.match(/^(:{3,})\s*\{#refs/); if (f) { for (let j = i + 1; j < L.length; j++) if (new RegExp('^' + f[1] + '\\s*$').test(L[j])) return j; return -1; }
      return -1;
    }
    function foldAt(i) {
      const L = ta.value.split('\n'), e = blockEnd(L, i); if (e < 0) return false;
      const a = startOf(i), raw = L.slice(i, e + 1).join('\n'), b = a + raw.length;
      const k = i === 0 && L[0] === '---' ? { fm: true } : /^\s*<!--/.test(L[i]) ? { cm: true } : /^\[\^/.test(L[i]) ? { fn: true } : { refs: true };
      const n0 = store.length, folded = foldText(raw, k, store);
      if (folded === raw) { store.length = n0; return false; }
      ta.setRangeText(folded, a, b, 'start'); ta.setSelectionRange(a, a); draw(); opts.onInput && opts.onInput(); return true;
    }
    const padL = () => parseFloat(getComputedStyle(ta).paddingLeft) || 50;
    ta.addEventListener('mousedown', e => {
      const r = ta.getBoundingClientRect(); if (e.button !== 0 || e.clientX - r.left > padL() - 4) return;
      const i = lineAtY(e.clientY), ln = pre.children[i]; if (!ln || !(ln.classList.contains('can-fold') || ln.classList.contains('can-open'))) return;
      e.preventDefault(); hidePop();
      if (ln.classList.contains('can-open')) { const a = startOf(i), m = markerAt(a); if (m) openMarker(m.a, m.b, m.n); }
      else foldAt(i);
    });
    ta.addEventListener('mousemove', e => {
      const r = ta.getBoundingClientRect(); let on = false;
      if (e.clientX - r.left < padL() - 4) { const ln = pre.children[lineAtY(e.clientY)]; on = !!ln && (ln.classList.contains('can-fold') || ln.classList.contains('can-open')); }
      if (!on && (e.metaKey || e.ctrlKey)) on = !!jumps(spanAt(e.clientX, e.clientY));   // ⌘ held over something it follows
      ta.style.cursor = on ? 'pointer' : '';
    });
    document.addEventListener('keyup', e => { if (e.key === 'Meta' || e.key === 'Control') ta.style.cursor = ''; });

    // ---- the jump menu: a click on a citation or a cross-reference; also when words have several comments to choose from
    const pop = document.createElement('div'); pop.className = 'mde-jump'; pop.setAttribute('role', 'menu'); document.body.appendChild(pop);
    function hidePop() { pop.classList.remove('on'); }
    document.addEventListener('mousedown', e => { if (!pop.contains(e.target)) hidePop(); }, true);
    ta.addEventListener('keydown', e => { if (e.key === 'Escape' && pop.classList.contains('on')) { e.preventDefault(); hidePop(); } });
    // ---- ⌘B, ⌘I, ⌘K as in the Edit view (and iA Writer): wrap the selection in ** / * or make it a link; again takes the marks off.
    // With nothing selected, an empty pair goes in with the caret inside; pressed again just before its closing marks, it steps out.
    // Typed through the browser (insertText), so ⌘Z undoes it.
    const put = (a, b, t, s0, s1) => { ta.focus(); ta.setSelectionRange(a, b); if (!document.execCommand('insertText', false, t)) ta.setRangeText(t, a, b, 'end'); ta.setSelectionRange(s0, s1); ta.dispatchEvent(new Event('input', { bubbles: true })); };
    const stars = (v, i, dir) => { let n = 0; while (v[dir < 0 ? i - 1 - n : i + n] === '*') n++; return n; };
    function wrapMark(m) {
      const v = ta.value, a = ta.selectionStart, b = ta.selectionEnd, L = m.length, has = n => m === '**' ? n >= 2 : n === 1 || n === 3;
      if (a === b) {
        if (v.slice(a, a + L) === m && has(stars(v, a, 1))) { ta.setSelectionRange(a + L, a + L); return; }   // step out of the pair
        put(a, a, m + m, a + L, a + L); return;
      }
      const sel = v.slice(a, b);
      if (sel.length > 2 * L && sel.startsWith(m) && sel.endsWith(m) && has(stars(sel, 0, 1)) && has(stars(sel, sel.length, -1))) { put(a, b, sel.slice(L, -L), a, b - 2 * L); return; }
      if (v.slice(a - L, a) === m && v.slice(b, b + L) === m && has(stars(v, a, -1)) && has(stars(v, b, 1))) { put(a - L, b + L, sel, a - L, b - L); return; }
      const lead = sel.match(/^\s*/)[0].length, trail = sel.match(/\s*$/)[0].length, core = sel.slice(lead, sel.length - trail);   // spaces stay outside the marks
      put(a, b, sel.slice(0, lead) + m + core + m + sel.slice(sel.length - trail), a + lead + L, a + lead + L + core.length);
    }
    function linkMark() {
      const v = ta.value, a = ta.selectionStart, b = ta.selectionEnd, sel = v.slice(a, b);
      if (/^https?:\/\/\S+$/.test(sel)) { put(a, b, '[](' + sel + ')', a + 1, a + 1); return; }
      put(a, b, '[' + sel + ']()', a + sel.length + 3, a + sel.length + 3);
    }
    ta.addEventListener('keydown', e => {
      if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if (k === 'b') { e.preventDefault(); wrapMark('**'); } else if (k === 'i') { e.preventDefault(); wrapMark('*'); } else if (k === 'k') { e.preventDefault(); linkMark(); }
    });
    function menu(x, y, items) {
      pop.innerHTML = '';
      items.forEach(([t, f]) => { const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.textContent = t; b.onclick = e => { e.preventDefault(); hidePop(); f(); }; pop.append(b); });
      pop.style.left = Math.max(8, Math.min(x, innerWidth - 260)) + 'px'; pop.style.top = (y + 6) + 'px'; pop.classList.add('on');
    }
    // the coloured span under the pointer (the textarea lies on top: look underneath for a moment)
    function spanAt(x, y) {
      ta.style.pointerEvents = 'none'; pre.style.pointerEvents = 'auto';
      let el = null; try { el = document.elementFromPoint(x, y); } finally { ta.style.pointerEvents = ''; pre.style.pointerEvents = ''; }
      return el && el.closest ? el.closest('.t-cite,.t-fn,.t-fnd,.t-anc,.t-fold,.t-cmq,.l-cm,.t-xref') : null;
    }
    // where a cross-reference's #id is in this file: a note's text (#fn-KEY), a marked place ([]{#pg-KEY}), a heading
    // ({#id}, or the id pandoc gives its words)
    function xrefTarget(id) {
      const v = ta.value, rx = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      let m = /^fn-(.+)$/.exec(id);
      if (m) { const d = findDef(m[1]); return d >= 0 ? { at: d, what: 'note ' + m[1] } : null; }
      m = /^(?:pgs|pg|pp)-(.+)$/.exec(id); const key = m ? m[1] : id;
      const i = v.search(new RegExp('\\[\\]\\{#pg-' + rx(key) + '\\}'));
      if (i >= 0) return { at: v.lastIndexOf('\n', i) + 1, what: 'the marked place' };
      const seen = {}; let off = 0, inFm = /^---\n/.test(v), inCm = false;
      for (const [n, l] of v.split('\n').entries()) {
        const at = off; off += l.length + 1;
        if (inFm) { if (n > 0 && /^(---|\.\.\.)\s*$/.test(l)) inFm = false; continue; }
        if (inCm) { if (/-->/.test(l)) inCm = false; continue; }
        if (/^\s*<!--/.test(l) && !/-->/.test(l)) { inCm = true; continue; }
        const h = l.match(/^(#{1,6})\s+(.*?)\s*(\{([^}~+=>-][^}]*)\})?\s*$/); if (!h) continue;
        const a = (h[4] || '').match(/#([\w:.-]+)/); let hid = a ? a[1] : (window.XRef ? XRef.autoId(h[2]) : '');
        if (hid in seen) hid = hid + '-' + (++seen[hid]); else seen[hid] = 0;
        if (hid === key || hid === id) return { at, what: 'the heading' };
      }
      return null;
    }
    const findMark = k => { const v = ta.value, re = new RegExp('\\[\\^' + k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\](?!:)', 'g'); let m; while ((m = re.exec(v))) { const ls = v.lastIndexOf('\n', m.index - 1) + 1; if (!/^\[\^[^\]]+\]:/.test(v.slice(ls, m.index + m[0].length + 1)) || ls !== m.index) return m.index; } return -1; };
    const findDef = k => { const v = ta.value, d = v.search(new RegExp('^\\[\\^' + k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\]:', 'm')); if (d >= 0) return d; return v.search(new RegExp('^¶ Note \\[\\^' + k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\]', 'm')); };
    // ---- from a comment to its words, from a note's text to its mark, and the other way round
    const CMD = /Mac|iP(hone|ad|od)/.test(navigator.platform) ? '⌘-click' : 'Ctrl-click';
    // the first line of the thread or note text that line i belongs to, or -1
    function blockOf(i) {
      const K = pre.children, is = (n, c) => !!K[n] && K[n].classList.contains(c);
      if (is(i, 'l-cm')) { while (i > 0 && !is(i, 'can-fold') && is(i - 1, 'l-cm')) i--; return i; }
      return is(i, 'l-fndef') || is(i, 'l-fold') ? i : -1;
    }
    // where the thread or note starting at line i leads: {at, end, tip}, or null (its words or mark are gone)
    function backFrom(i) {
      const v = ta.value, a = startOf(i), b = v.indexOf('\n', a), l = v.slice(a, b < 0 ? v.length : b);
      const n = l.match(/^(?:¶ Note )?\[\^([^\]\s]+)\]:/);
      if (n) { const m = findMark(n[1]); return m < 0 ? null : { from: a, at: m, end: m, tip: 'Go to where note ' + n[1] + ' is marked (or ' + CMD + ' its name)' }; }
      const c = /^💬 /.test(l) ? a : /^\s*<!--\s*REVIEW/.test(l) ? a + l.indexOf('<!--') : -1;
      const h = c < 0 ? null : anchors(v, store).find(x => x.cm === c);
      return h ? { from: a, at: h.s, end: h.e, tip: 'Go to the words this comment is about (or ' + CMD + ' the quoted words)' } : null;
    }
    // the character of the text under the pointer, in span sp (the selection does not say: a ⌘-click may leave it as it was)
    function charOf(sp, x, y) {
      const ln = sp.closest('.ln'), r = document.createRange(), at = startOf([].indexOf.call(pre.children, ln));
      const w = document.createTreeWalker(ln, NodeFilter.SHOW_TEXT); let n, off = 0;
      while ((n = w.nextNode())) {
        if (n.parentNode.className === 'fg') continue;             // the fold toggle is not text
        if (sp.contains(n)) for (let i = 0; i < n.length; i++) {
          r.setStart(n, i); r.setEnd(n, i + 1);
          for (const q of r.getClientRects()) if (x >= q.left && x <= q.right && y >= q.top - 4 && y <= q.bottom + 4) return at + off + i;
        }
        off += n.length;
      }
      return ta.selectionStart;
    }
    const goBack = t => { show(t.at); try { ta.setSelectionRange(t.at, t.end); } catch (e) { /* ignore */ } };
    // what ⌘-click on a coloured span does: a list of [label, action], or null; p is the character clicked
    function jumps(sp, p) {
      if (!sp) return null;
      const c = sp.classList;
      if (c.contains('t-anc')) {
        if (p === undefined) return [];
        const hit = anchors(ta.value, store).filter(a => p >= a.s && p < a.e);
        return hit.length ? hit.map(h => ['💬 ' + clip(summary(h.n ? store[h.n - 1] : ta.value.slice(h.cm, ta.value.indexOf('-->', h.cm) + 3)), 60), () => show(h.cm)]) : null;
      }
      if (c.contains('t-fn')) { const d = findDef(sp.textContent.replace(/^\[\^|\]$/g, '')); return d < 0 ? null : [['↓ Go to the note', () => show(d)]]; }
      if (!c.contains('t-cmq') && !c.contains('t-fnd') && !c.contains('t-fold')) return null;
      const t = backFrom([].indexOf.call(pre.children, sp.closest('.ln')));
      return t ? [[(t.at < t.from ? '↑' : '↓') + (c.contains('t-fnd') ? ' Go to where the note is marked' : ' Go to the words'), () => goBack(t)]] : null;
    }
    // the arrows: one for the block under the pointer, one for the block with the caret. They lie over the editor, not in it
    const arrow = () => {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'mde-go'; b.tabIndex = -1; b.at = -1;
      b.onmousedown = e => e.preventDefault(); b.onclick = () => { const t = b.at < 0 ? null : backFrom(b.at); if (t) goBack(t); };
      wrap.append(b); return b;
    };
    const goPtr = arrow(), goCar = arrow(); let ptrAt = -1;
    function place(b, i) {
      const t = i < 0 ? null : backFrom(i), ln = pre.children[i]; b.at = i; b.classList.toggle('on', !!t); if (!t) return;
      b.textContent = t.at < t.from ? '↑' : '↓'; b.title = t.tip; b.setAttribute('aria-label', t.tip);
      const r = document.createRange(); r.selectNodeContents(ln.querySelector('.t-fold') || ln);
      const q = [...r.getClientRects()].filter(x => x.height).pop(), w = wrap.getBoundingClientRect(); if (!q) { b.classList.remove('on'); return; }
      b.style.left = Math.min(q.right - w.left - wrap.clientLeft + 3, wrap.clientWidth - 17) + 'px';   // a full line: in the margin
      b.style.top = (q.top + q.height / 2 - w.top - wrap.clientTop) + 'px';
    }
    const caretAt = () => document.activeElement === ta && ta.selectionStart === ta.selectionEnd ? blockOf(lineOf(ta.selectionStart)) : -1;
    function arrows() { const c = caretAt(); place(goPtr, ptrAt = Math.min(ptrAt, pre.children.length - 1) < 0 ? -1 : blockOf(ptrAt)); place(goCar, c === ptrAt ? -1 : c); }
    let arT = 0; const arrowsSoon = () => { if (!arT) arT = requestAnimationFrame(() => { arT = 0; const c = caretAt(); if (goCar.at !== (c === ptrAt ? -1 : c)) place(goCar, c === ptrAt ? -1 : c); }); };
    wrap.addEventListener('mousemove', e => { const i = blockOf(lineAtY(e.clientY)); if (i !== ptrAt) { place(goPtr, ptrAt = i); arrowsSoon(); } });
    wrap.addEventListener('mouseleave', () => { if (ptrAt >= 0) { place(goPtr, ptrAt = -1); arrowsSoon(); } });
    ['keyup', 'click', 'focus', 'blur', 'select'].forEach(ev => ta.addEventListener(ev, arrowsSoon));
    document.addEventListener('selectionchange', () => { if (document.activeElement === ta) arrowsSoon(); });
    // after following a cross-reference: a button back to it, for a while
    function backPill(from) {
      let b = document.querySelector('.mde-back'); if (b) b.remove();
      b = document.createElement('button'); b.type = 'button'; b.className = 'mde-back'; b.textContent = '↩ Back to the cross-reference';
      b.onmousedown = e => e.preventDefault(); b.onclick = () => { b.remove(); show(from); };
      document.body.append(b); setTimeout(() => b.remove(), 12000);
    }
    ta.addEventListener('click', e => {
      const cmd = e.metaKey || e.ctrlKey;
      if (e.detail > 1 || (!cmd && ta.selectionStart !== ta.selectionEnd)) return;   // ⌘-click also on words that are selected
      const sp = spanAt(e.clientX, e.clientY); if (!sp) return;
      const r = sp.getBoundingClientRect(), x = e.clientX, y = r.bottom;
      if (sp.classList.contains('t-cite') && opts.editEntry) {     // a citation: its bibliography entry, to read or correct
        const keys = [...new Set([...sp.textContent.matchAll(/@\{?([\w:.#$%&+?<>~\/-]+[\w])/g)].map(m => m[1]))];
        if (keys.length) menu(x, y, keys.map(k => [miss.has(k) ? '＋ Add ' + k + ' to the bibliography…' : '✎ Edit the bibliography entry ' + k, () => opts.editEntry(k)]));
        return;
      }
      if (sp.classList.contains('t-xref')) {         // a cross-reference: go to what it points to (and back again)
        const m = /\]\(#([^)\s]+)\)/.exec(sp.textContent); if (!m) return;
        const t = xrefTarget(decodeURIComponent(m[1])), from = ta.selectionStart;
        if (t) menu(x, y, [[(t.at < from ? '↑' : '↓') + ' Go to ' + t.what, () => {
          show(t.at); backPill(from);
        }]]);
        else menu(x, y, [['Nothing in this file is called #' + m[1] + ' (it may be in another chapter)', () => {}]]);
        return;
      }
      // comments and notes: ⌘-click follows them at once, a plain click only places the caret (a finger has no ⌘: it gets the menu)
      const touch = e.pointerType === 'touch', fold = sp.classList.contains('t-fold');
      if (cmd || (touch && !fold && !sp.classList.contains('t-fn'))) {
        const J = jumps(sp, charOf(sp, e.clientX, e.clientY));
        if (J && J.length === 1 && cmd) { hidePop(); J[0][1](); return; }
        if (J && J.length) { menu(x, y, J); return; }
      }
      if (ta.selectionStart !== ta.selectionEnd) return;
      const mk = markerAt(ta.selectionStart);
      if (mk) { hidePop(); openMarker(mk.a, mk.b, mk.n); }   // a folded line opens with one click
    });

    // ---- typing @ suggests bibliography entries: their key, author and year, and title
    const ac = document.createElement('div'); ac.className = 'mde-ac'; ac.setAttribute('role', 'listbox'); document.body.appendChild(ac);
    let acHits = [], acSel = 0, acAt = -1, acSeq = 0;
    const acClose = () => { ac.classList.remove('on'); acAt = -1; };
    function caretXY(pos) {                            // where the caret is: its line in the coloured copy, then the words before it
      const v = ta.value, li = v.slice(0, pos).split('\n').length - 1, ls = v.lastIndexOf('\n', pos - 1) + 1, ln = pre.children[li];
      if (!ln) { const r = ta.getBoundingClientRect(); return { x: r.left + 60, y: r.top + 20 }; }
      const r = ln.getBoundingClientRect(), cs = getComputedStyle(ln), m = document.createElement('div');
      m.style.cssText = 'position:fixed;visibility:hidden;white-space:pre-wrap;overflow-wrap:break-word;left:' + r.left + 'px;top:' + r.top + 'px;width:' + r.width + 'px;font:' + cs.font + ';line-height:' + cs.lineHeight;
      m.textContent = v.slice(ls, pos); const sp = document.createElement('span'); sp.textContent = '\u200b'; m.append(sp); document.body.append(m);
      const q = sp.getBoundingClientRect(); m.remove(); return { x: q.left, y: q.bottom };
    }
    function acDraw() {
      ac.innerHTML = ''; if (!acHits.length) { acClose(); return; }
      acHits.forEach((h, i) => { const d = document.createElement('div'); d.className = 'mde-ac-it' + (i === acSel ? ' on' : ''); d.setAttribute('role', 'option');
        const a = document.createElement('b'); a.textContent = h.label || h.key; const t = document.createElement('span'); t.textContent = h.title || ''; const k = document.createElement('code'); k.textContent = '@' + h.key;
        d.append(a, t, k); d.onmousedown = e => { e.preventDefault(); acSel = i; acPick(); }; ac.append(d); });
      ac.classList.add('on');
    }
    function acPick() {
      const h = acHits[acSel]; if (!h || acAt < 0) return acClose();
      const end = ta.selectionStart; ta.setRangeText('@' + h.key, acAt, end, 'end'); acClose(); draw(); opts.onInput && opts.onInput();
    }
    ta.addEventListener('input', () => {
      if (!opts.search) return;
      const p = ta.selectionStart, ls = ta.value.lastIndexOf('\n', p - 1) + 1, before = ta.value.slice(ls, p);
      const m = before.match(/(^|[\s\[;(-])@([\w:.\/-]*)$/);
      if (!m) return acClose();
      acAt = p - m[2].length - 1; const q = m[2], seq = ++acSeq;
      if (q.length < 1) { acHits = []; ac.innerHTML = '<div class=mde-ac-h>Type a name, a year or words of the title…</div>'; ac.classList.add('on'); }
      else Promise.resolve(opts.search(q)).then(hits => { if (seq !== acSeq || acAt < 0) return; acHits = (hits || []).slice(0, 8); acSel = 0; acDraw(); });
      const xy = caretXY(p); ac.style.left = Math.max(8, Math.min(xy.x, innerWidth - 470)) + 'px'; ac.style.top = (xy.y + 4) + 'px';
    });
    ta.addEventListener('keydown', e => {
      if (!ac.classList.contains('on')) return;
      if (e.key === 'ArrowDown' && acHits.length) { e.preventDefault(); acSel = (acSel + 1) % acHits.length; acDraw(); }
      else if (e.key === 'ArrowUp' && acHits.length) { e.preventDefault(); acSel = (acSel + acHits.length - 1) % acHits.length; acDraw(); }
      else if ((e.key === 'Enter' || e.key === 'Tab') && acHits.length) { e.preventDefault(); e.stopPropagation(); acPick(); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); acClose(); }
    }, true);
    ta.addEventListener('blur', () => setTimeout(acClose, 150));
    ta.addEventListener('scroll', acClose);

    // ---- a note's text: shown and edited in a small card when the pointer rests on its [^mark] in the text
    const esc2 = k => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    // where note k's definition is: its lines (with any indented continuation), or the folded line standing for it
    function defRange(k) {
      const v = ta.value;
      let a = v.search(new RegExp('^\\[\\^' + esc2(k) + '\\]:', 'm'));
      if (a < 0) {
        a = v.search(new RegExp('^¶ Note \\[\\^' + esc2(k) + '\\]', 'm')); if (a < 0) return null;
        const b = v.indexOf('\n', a) < 0 ? v.length : v.indexOf('\n', a), m = v.slice(a, b).match(ONE_MARK);
        if (!m || store[+m[2] - 1] === undefined) return null;
        return { a, b, n: +m[2], raw: store[+m[2] - 1] };
      }
      const L = v.slice(a).split('\n'); let j = 1;
      while (j < L.length && (/^( {2,}|\t)\S/.test(L[j]) || (L[j].trim() === '' && j + 1 < L.length && /^( {2,}|\t)\S/.test(L[j + 1])))) j++;
      const raw = L.slice(0, j).join('\n');
      return { a, b: a + raw.length, n: 0, raw };
    }
    const defText = raw => raw.replace(/^\[\^[^\]]+\]:[ \t]*/, '').replace(/\n( {4}|\t)/g, '\n');
    const fp = document.createElement('div'); fp.className = 'mde-fnpop'; document.body.appendChild(fp);
    let fpKey = null, fpT = 0, fpHide = 0;
    const fpClose = () => { fp.classList.remove('on'); fpKey = null; };
    function fpOpen(sp) {
      const k = sp.textContent.replace(/^\[\^|\]$/g, ''); if (fpKey === k && fp.classList.contains('on')) return;
      const d = defRange(k); fpKey = k; fp.innerHTML = '';
      const h = document.createElement('div'); h.className = 'h'; const b = document.createElement('b'); b.textContent = 'Note ' + k; h.append(b);
      const goTo = () => { const r = defRange(k); fpClose(); if (!r) return; if (r.n) openMarker(r.a, r.b, r.n); show(r.a + (r.n ? 0 : ('[^' + k + ']: ').length)); };   // a folded note opens, ready to edit
      const go = document.createElement('button'); go.type = 'button'; go.className = 'lk'; go.textContent = '↓ Go to the note'; go.onclick = goTo;
      const p = document.createElement('p'); p.className = d ? 'pv' : 'none';
      p.textContent = d ? defText(d.raw).replace(/\s+/g, ' ').trim() || '(empty)' : 'This mark has no note text: no line starting [^' + k + ']: was found. Add one, or delete the mark.';
      if (d) { h.append(go); p.title = 'Go to the note to edit it'; p.onclick = goTo; }
      fp.append(h, p);
      const r = sp.getBoundingClientRect();
      fp.style.left = Math.max(8, Math.min(r.left - 20, innerWidth - 448)) + 'px'; fp.classList.add('on');
      const hgt = fp.offsetHeight; fp.style.top = (r.bottom + 6 + hgt > innerHeight - 8 ? Math.max(8, r.top - hgt - 6) : r.bottom + 6) + 'px';
    }
    ta.addEventListener('mousemove', e => {
      clearTimeout(fpT); const x = e.clientX, y = e.clientY;
      fpT = setTimeout(() => { const sp = spanAt(x, y); if (sp && sp.classList.contains('t-fn')) { clearTimeout(fpHide); fpOpen(sp); } else if (fp.classList.contains('on') && !fp.contains(document.activeElement)) fpHide = setTimeout(fpClose, 250); }, 280);
    });
    ta.addEventListener('mouseleave', () => { clearTimeout(fpT); if (fp.classList.contains('on') && !fp.contains(document.activeElement)) fpHide = setTimeout(fpClose, 350); });
    fp.addEventListener('mouseenter', () => clearTimeout(fpHide));
    fp.addEventListener('mouseleave', () => { if (!fp.contains(document.activeElement)) fpHide = setTimeout(fpClose, 350); });
    document.addEventListener('mousedown', e => { if (fp.classList.contains('on') && !fp.contains(e.target)) fpClose(); }, true);
    ta.addEventListener('input', fpClose); addEventListener('scroll', () => { if (!fp.contains(document.activeElement)) fpClose(); }, { passive: true });

    // ---- a new note: its name first (fn1, fn2… offered), then its text where this chapter keeps notes:
    // under the paragraph, if notes already follow their paragraphs here, else at the end
    function noteBelow() {                               // do some notes stand before body text that follows them?
      const L = ta.value.split('\n'); let seenDef = false;
      for (let i = 0; i < L.length; i++) {
        const l = L[i];
        if (/^\[\^[^\]]+\]:/.test(l) || /^¶ Note /.test(l)) { seenDef = true; continue; }
        if (!seenDef || !l.trim() || /^( {2,}|\t)/.test(l) || /^\s*<!--/.test(l) || /^:{3,}/.test(l)) continue;
        if (/^#{1,6}\s/.test(l) && /^#{1,6}\s+(References|Bibliography|Works cited|Notes)\b/i.test(l)) continue;
        return true;
      }
      return false;
    }
    function addNote(name, at) {
      const v0 = ta.value; ta.setRangeText('[^' + name + ']', at, at, 'end');
      const v = ta.value, def = '[^' + name + ']: ';
      let pos;
      if (noteBelow()) {
        let e = v.indexOf('\n\n', at); if (e < 0) e = v.length;
        // after the notes that already follow this paragraph
        for (;;) { const nx = v.slice(e).match(/^\n+(?=\[\^[^\]]+\]:|¶ Note )/); if (!nx) break; let f = v.indexOf('\n\n', e + nx[0].length); while (f >= 0 && /^\n\n( {2,}|\t)\S/.test(v.slice(f, f + 8))) f = v.indexOf('\n\n', f + 2); e = f < 0 ? v.length : f; }
        ta.setRangeText('\n\n' + def, e, e, 'end'); pos = e + 2 + def.length;
      } else {
        const t = v.replace(/\s*$/, ''); ta.value = t + '\n\n' + def; pos = ta.value.length;
      }
      void v0; draw(); opts.onInput && opts.onInput(); show(pos); ta.setSelectionRange(pos, pos);
      return pos;
    }
    function newNote() {
      const v = ta.value, used = new Set([...v.matchAll(/\[\^([^\]\s]+)\]/g)].map(m => m[1]).concat(store.filter(Boolean).flatMap(r => [...r.matchAll(/\[\^([^\]\s]+)\]/g)].map(m => m[1]))));
      let k = 1; while (used.has('fn' + k)) k++;
      const at = ta.selectionEnd, xy = caretXY(at);
      fp.innerHTML = ''; fpKey = '#new';
      const h = document.createElement('div'); h.className = 'h'; const b = document.createElement('b'); b.textContent = 'New note'; h.append(b);
      const lab = document.createElement('label'); lab.textContent = 'Its name in the Markdown (letters, digits, - or _)';
      const inp = document.createElement('input'); inp.value = 'fn' + k; inp.spellcheck = false;
      const err = document.createElement('p'); err.className = 'none';
      const row = document.createElement('div'); row.className = 'row'; const hint = document.createElement('span');
      hint.textContent = noteBelow() ? 'Its text goes under this paragraph, as in the rest of the text' : 'Its text goes at the end of the document';
      const no = document.createElement('button'); no.type = 'button'; no.textContent = 'Cancel';
      const ok = document.createElement('button'); ok.type = 'button'; ok.className = 'pri'; ok.textContent = 'Add the note';
      const go = () => {
        const n = inp.value.trim();
        if (!/^[\w-]+$/u.test(n)) { err.textContent = 'Use letters, digits, - or _ only, no spaces.'; return; }
        if (used.has(n)) { err.textContent = 'There is already a note [^' + n + ']: choose another name.'; return; }
        fpClose(); addNote(n, at);
      };
      ok.onclick = go; no.onclick = () => { fpClose(); ta.focus(); };
      inp.onkeydown = e => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); go(); } else if (e.key === 'Escape') { e.preventDefault(); no.click(); } };
      row.append(hint, no, ok); fp.append(h, lab, inp, err, row);
      fp.style.left = Math.max(8, Math.min(xy.x - 20, innerWidth - 448)) + 'px'; fp.style.top = Math.min(xy.y + 6, innerHeight - 190) + 'px'; fp.classList.add('on');
      setTimeout(() => { inp.focus(); inp.select(); }, 0);
    }

    function insert(str) {
      ta.focus();
      const b = ta.selectionEnd;                         // after any selected words, never in place of them
      ta.setRangeText(str, b, b, 'end'); draw(); opts.onInput && opts.onInput();
    }
    return { value, set, insert, newNote, fold, folds: () => Object.assign({}, kinds), folded: () => any(), textarea: ta, redraw: draw, topKey, goKey, keyOf,
      lines: () => value().split('\n').length, goLine, missing: () => missList.slice(), showMissing, recheck: () => scan(true) };
  }

  // a small "insert a citation" box for the Markdown view: the same search as the editor's + Citation
  function citeBox(anchor, search, done, newEntry) {
    const old = document.getElementById('mdecite'); if (old) old.remove();
    const p = document.createElement('div'); p.id = 'mdecite'; p.className = 'mde-pop';
    p.innerHTML = '<h4>Insert a citation</h4><input type=text placeholder="Search author, title or key…"><input type=text placeholder="Pages or section (optional), e.g. 12--14"><div class=hits></div><div class=row></div>';
    document.body.appendChild(p);
    const r = anchor.getBoundingClientRect();
    p.style.left = Math.max(8, Math.min(r.left, innerWidth - 440)) + 'px'; p.style.top = (r.bottom + 6) + 'px';
    const [q, loc] = p.querySelectorAll('input'), hits = p.querySelector('.hits'), row = p.querySelector('.row');
    const close = () => { p.remove(); document.removeEventListener('mousedown', out, true); };
    const out = e => { if (!p.contains(e.target)) close(); };
    document.addEventListener('mousedown', out, true);
    const pick = key => { close(); done('[@' + key + (loc.value.trim() ? ', ' + loc.value.trim() : '') + ']'); };
    if (newEntry) { const b = document.createElement('button'); b.type = 'button'; b.className = 'alt'; b.textContent = '＋ New bibliography entry…'; b.onclick = () => newEntry(q.value, pick); row.append(b); }
    const sp = document.createElement('span'); sp.style.flex = '1'; const no = document.createElement('button'); no.type = 'button'; no.className = 'alt'; no.textContent = 'Cancel'; no.onclick = close; row.append(sp, no);
    let seq = 0, tm;
    const run = async () => {
      const my = ++seq; let res = [];
      try { res = await search(q.value); } catch (e) { hits.textContent = 'The search did not work.'; return; }
      if (my !== seq) return; hits.innerHTML = '';
      if (!res.length) { hits.innerHTML = '<div class=sub>' + (q.value ? 'Nothing found in the bibliography.' : 'Start typing to search.') + '</div>'; return; }
      res.forEach(h => { const d = document.createElement('div'); d.className = 'hit'; d.innerHTML = '<b></b> <i></i>'; d.firstChild.textContent = h.label; d.lastChild.textContent = h.title || ''; d.onclick = () => pick(h.key); hits.append(d); });
    };
    q.oninput = () => { clearTimeout(tm); tm = setTimeout(run, 160); };
    p.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } if (e.key === 'Enter' && e.target === q) { const h = hits.querySelector('.hit'); if (h) { e.preventDefault(); h.click(); } } });
    q.focus(); run();
  }

  // the typeset side of the same thing: the key of the paragraph at the top of a page, and scrolling a page to a key
  function blocksOf(root) { return [...root.querySelectorAll('p,h1,h2,h3,h4,h5,h6,li,blockquote>p')].filter(b => !b.closest('.footnotes,.fnote,#fnlayer,#cmlayer,.csl-bib-body,#refs,nav')); }
  function pageTopKey(root, y0) {
    const y = y0 || 60;
    for (const b of blocksOf(root)) { const r = b.getBoundingClientRect(); if (r.bottom > y && r.height) { const k = keyOf(b.textContent, false); if (k.split(' ').length >= 3) return { key: k, top: Math.max(r.top, y) }; } }
    return null;
  }
  function pageGoKey(root, key, top) {
    for (const b of blocksOf(root)) if (sameKey(keyOf(b.textContent, false), key)) { const r = b.getBoundingClientRect(); scrollBy(0, r.top - (top !== undefined ? top : innerHeight / 3)); return b; }
    return null;
  }

  const CSS = `
.mde{position:relative;counter-reset:ln;font:14px/1.65 ui-monospace,Menlo,monospace;background:#fff;border:1px solid #E3DED3;border-radius:10px}
.mde-hl,.mde-ta{margin:0;box-sizing:border-box;padding:16px 18px 40vh 4.2em;font:inherit;white-space:pre-wrap;overflow-wrap:break-word;word-break:normal;tab-size:4;letter-spacing:0}
.mde-hl{color:#23272B;pointer-events:none}
.mde-ta{position:absolute;inset:0;width:100%;height:100%;border:0;background:transparent;color:transparent;caret-color:#1B1F23;resize:none;outline:none;overflow:hidden}
.mde-ta::selection{background:rgba(31,92,115,.22);color:transparent}
.mde .ln{position:relative;min-height:1.65em;border-radius:3px;transition:background .4s}.mde .ln::before{counter-increment:ln;content:counter(ln);position:absolute;left:-4.2em;width:3em;text-align:right;color:#B5AFA2;font-size:11.5px}
.mde .fg{position:absolute;left:-13px;top:0;width:11px;text-align:center;font-size:10px;color:#B5AFA2;line-height:inherit}.mde .ln.can-open .fg{color:#9A7B2E}.mde .ln.l-fm .fg{left:-28px}.mde .ln.l-fm::before{visibility:hidden}
.mde-nonum .mde .ln::before{display:none}.mde-nonum .mde-hl,.mde-nonum .mde-ta{padding-left:2.4em}
.mde .ln.flash{background:#FFE9B8}
.mde .l-yaml{color:#5E656C}.mde .t-key{color:#1F5C73}
.mde .l-h{color:#123E4F;font-weight:700}
.mde .t-fn,.mde .t-fnd{color:#2F5D8A;background:#E6EEF7;border-radius:3px}.mde .t-fnd{font-weight:700}.mde .t-fn.t-nodef,.mde .t-fnd.t-orph{color:#A33B0E;background:#FBE3DC;text-decoration:underline wavy #D9673A;text-underline-offset:3px}
.mde .t-cite{color:#6B3FA0;background:#F1EAF8;border-radius:3px}
.mde .t-miss{color:#9A3412;background:#FDF0E8;border-radius:2px;text-decoration:underline dashed #E39B73 1.5px;text-underline-offset:3px;transition:background .4s}.mde .t-miss.flash{background:#FFD9A0}.mde .t-hc .t-miss{color:inherit;background:none;text-decoration:none}
.mde .t-ins{color:#1E6B34;background:#E3F3E6;border-radius:2px}.mde .t-del{color:#9B2C2C;background:#FBE8E8;text-decoration:line-through;border-radius:2px}
.mde .t-crit{color:#8A9096}.mde .t-csig{color:#9AA0A6}
.mde .t-lang{color:#7A4B12}.mde .t-attr{color:#9AA0A6}.mde .t-xref{color:#0F6B6B;background:#E2F2F1;border-radius:3px}.mde .t-link{color:#1F5C73;text-decoration:underline;text-decoration-color:#9CC3D1}
.mde .t-i{font-style:italic}.mde .t-b{font-weight:700}.mde .t-mark{background:#FFE08A;border-radius:2px}
.mde .l-hc,.mde .t-hc{color:#8A9096;font-style:italic}
.mde .t-anc{background:#FCE7A6;border-bottom:2px solid #E2B64A}
.mde .l-cm,.mde .t-cm{color:#8A6A1F;background:#FFF8E6}
.mde .l-fold{color:#6B5A2A;cursor:pointer}.mde .t-fold{background:#F4EFE2;border-radius:4px;box-shadow:inset 0 0 0 1px #E6DCC4}.mde .t-hid{color:transparent}
/* the folded front matter: a card across the line, not a chip floating in the middle */
.mde .l-fold.l-fm{z-index:0;color:#4A4030}.mde .l-fold.l-fm::after{content:'';position:absolute;z-index:-1;top:0;bottom:0;left:-12px;right:-6px;background:#F6F2E7;box-shadow:inset 3px 0 0 #C9B88A,inset 0 0 0 1px #E6DCC4;border-radius:6px}.mde .l-fm .t-fold{background:none;box-shadow:none;font-weight:600}
.mde .l-div{color:#8A9096}
.mde .l-q{color:#3B434B}
.mde-ac{position:fixed;z-index:62;display:none;width:460px;max-width:calc(100vw - 16px);background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.16);padding:4px;font:13px system-ui}.mde-ac.on{display:block}
.mde-ac-it{display:grid;grid-template-columns:auto 1fr;gap:0 8px;padding:5px 9px;border-radius:7px;cursor:pointer}.mde-ac-it b{font-weight:600;color:#23272B;white-space:nowrap}.mde-ac-it span{color:#5E656C;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mde-ac-it code{grid-column:1/-1;font:11.5px ui-monospace,Menlo,monospace;color:#6B3FA0}.mde-ac-it.on,.mde-ac-it:hover{background:#EEF5F8}.mde-ac-h{color:#7A8088;padding:6px 9px}
.mde .t-cite{cursor:pointer}
.mde-go{position:absolute;z-index:1;display:none;box-sizing:border-box;width:16px;height:18px;margin:0;padding:0;transform:translateY(-50%);border:0;border-radius:4px;background:none;color:#A39C8C;font:12px/18px system-ui;text-align:center;cursor:pointer;user-select:none;-webkit-user-select:none}.mde-go.on{display:block}.mde-go:hover{color:#1F5C73;background:#EEF5F7}
.mde-jump{position:fixed;z-index:61;display:none;flex-direction:column;min-width:200px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.16);padding:4px;font:13px system-ui}.mde-jump.on{display:flex}
.mde-back{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:61;border:1px solid #C9D9DF;background:#fff;color:#1F5C73;border-radius:99px;padding:6px 14px;font:600 12.5px system-ui;box-shadow:0 6px 18px rgba(0,0,0,.14);cursor:pointer}.mde-back:hover{background:#EEF5F7}
.mde-jump button{text-align:left;border:0;background:none;border-radius:7px;padding:6px 10px;font:13px system-ui;color:#23272B;cursor:pointer}.mde-jump button:hover{background:#F1EEE6}
.mde-fnpop{position:fixed;z-index:63;display:none;width:430px;max-width:calc(100vw - 16px);background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.18);padding:10px 12px;font:13.5px/1.45 system-ui;color:#23272B}.mde-fnpop.on{display:block}
.mde-fnpop .h{display:flex;align-items:center;gap:8px;margin-bottom:6px}.mde-fnpop .h b{font-weight:600}.mde-fnpop .lk{margin-left:auto;border:0;background:none;color:#1F5C73;font:13px system-ui;cursor:pointer;padding:2px 4px;border-radius:5px}.mde-fnpop .lk:hover{background:#EEF5F8}
.mde-fnpop textarea,.mde-fnpop input{width:100%;box-sizing:border-box;font:14px/1.45 Georgia,serif;border:1px solid #D6CFC0;border-radius:6px;padding:6px 8px;resize:vertical}.mde-fnpop input{font:14px ui-monospace,Menlo,monospace}
.mde-fnpop label{display:block;color:#5E656C;font-size:12.5px;margin-bottom:4px}.mde-fnpop .none{color:#8A4B12;margin:4px 0;font-size:12.5px}.mde-fnpop .none:empty{display:none}
.mde-fnpop .pv{margin:0;font:14px/1.45 Georgia,serif;color:#3B434B;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;cursor:pointer}.mde-fnpop .pv:hover{color:#1F5C73}
.mde-fnpop .row{display:flex;align-items:center;gap:8px;margin-top:8px}.mde-fnpop .row span{color:#7A8088;font-size:12px;margin-right:auto}.mde-fnpop button:not(.lk){font:600 13px system-ui;border:1px solid #D6CFC0;background:#fff;border-radius:7px;padding:5px 12px;cursor:pointer;color:#1F5C73}
.mde-fnpop button.pri{background:#1F5C73;border-color:#1F5C73;color:#fff}.mde-fnpop button.pri:disabled{opacity:.45;cursor:default}
.mde-pop{position:fixed;z-index:60;width:430px;max-width:calc(100vw - 16px);background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.18);padding:10px 12px;font:13.5px/1.45 system-ui}
.mde-pop h4{margin:0 0 8px;font:600 13px system-ui}.mde-pop input{width:100%;box-sizing:border-box;font:14px system-ui;border:1px solid #D6CFC0;border-radius:6px;padding:6px 8px;margin-bottom:6px}
.mde-pop .hits{max-height:260px;overflow:auto;margin:4px 0}.mde-pop .hit{padding:5px 6px;border-radius:6px;cursor:pointer}.mde-pop .hit:hover{background:#EEF5F8}.mde-pop .hit i{color:#5E656C}
.mde-pop .sub{color:#5E656C;padding:4px 6px}.mde-pop .row{display:flex;gap:6px;margin-top:6px}.mde-pop button{font:13px system-ui;border:1px solid #D6CFC0;background:#fff;border-radius:6px;padding:4px 10px;cursor:pointer}
`;
  const st = document.createElement('style'); st.textContent = CSS; document.head.appendChild(st);
  window.MDEd = { mount, lineNumbers, citeBox, paint, summary, keyOf, pageTopKey, pageGoKey, foldText: (t, k) => { const s = []; return { text: foldText(t, k, s), store: s }; }, unfoldText };
})();
