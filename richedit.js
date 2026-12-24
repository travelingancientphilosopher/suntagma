/* richedit.js --- the visual paragraph editor.

   A paragraph is edited as formatted text (bold, italic, highlight, links, footnote marks, citations) in a box that
   looks like the page. The file keeps its Markdown: parse() turns the Markdown of one paragraph into a small tree,
   serialize() turns the tree back. Before the visual editor opens, the app checks that serialize(parse(md)) gives back
   exactly md; if it does not (a construction this editor does not know), the paragraph opens as source text instead,
   so nothing is ever rewritten by accident.

   Used by the Read view (reader.py). The pure part (parse / serialize) also runs under Node for the tests. */
(function (root) {
  'use strict';
  const DASH = { '--': '\u2013', '---': '\u2014', '...': '\u2026' };   // how -- --- ... are drawn (the file keeps them)

  // ------------------------------------------------------------------------------------------ Markdown <-> tree --
  // Characters that are written with a backslash when they are plain text, and read back without it.
  const ALWAYS = new Set('\\*[]<>`^~$'.split(''));      // [ and ] both, as pandoc writes them
  const DECODE = new Set();                          // every \x in the file stays as it is (an 'esc' mark), so reading and writing is exact
  const PUNCT = /[!-\/:-@\[-`{-~]/;
  const isWord = (c) => !!c && /[\p{L}\p{N}]/u.test(c);
  // a character that typed text would get a backslash for (escText), standing in the file without one: "[others]", "5 * 3"
  const bare = (s, i) => { const c = s[i], p = s[i - 1], n = s[i + 1]; return ALWAYS.has(c) || (c === '@' && !isWord(p)) || (c === '_' && !(isWord(p) && isWord(n))) || (c === '=' && (p === '=' || n === '=')) || (c === '#' && i === 0); };

  function matchClose(s, i, open, close) {          // s[i] == open; index of the matching close, or -1
    let d = 0;
    for (let j = i; j < s.length; j++) {
      const c = s[j];
      if (c === '\\') { j++; continue; }
      if (c === open) d++;
      else if (c === close && --d === 0) return j;
    }
    return -1;
  }

  function P(s, i, stop) {                           // parse until `stop` (a closing marker) or the end
    const nodes = [];
    let buf = '';
    const flush = () => { if (buf) { nodes.push({ t: 'text', v: buf }); buf = ''; } };
    while (i < s.length) {
      if (stop && s.startsWith(stop, i) && i > 0 && !/\s/.test(s[i - 1]) && !(stop === '*' && s[i + 1] === '*') && !(stop[0] === '_' && isWord(s[i + stop.length])) && !(stop === '_' && s[i + 1] === '_')) {
        flush();
        return { nodes, i: i + stop.length, closed: true };
      }
      const c = s[i], rest = s.slice(i);
      let m;
      // a line break inside a paragraph: a backslash or two spaces at the end of the line
      if (c === '\\' && s[i + 1] === '\n') { flush(); nodes.push({ t: 'br', v: '\\\n' }); i += 2; continue; }
      if (c === ' ' && (m = /^ {2,}\n/.exec(rest))) { flush(); nodes.push({ t: 'br', v: m[0] }); i += m[0].length; continue; }
      if (c === '\\' && i + 1 < s.length && PUNCT.test(s[i + 1])) {
        const d = s[i + 1];
        if (DECODE.has(d)) buf += d; else { flush(); nodes.push({ t: 'esc', v: d }); }
        i += 2; continue;
      }
      // a note mark; "[^n2]:" at the start of a line is a note's text instead, but after a word ("epitaph[^n2]:") a mark
      if (c === '[' && (m = /^\[\^([^\]\s]+)\]/.exec(rest)) && !(rest[m[0].length] === ':' && (i === 0 || s[i - 1] === '\n'))) { flush(); nodes.push({ t: 'fn', key: m[1] }); i += m[0].length; continue; }
      if (c === '[' && (m = /^\[[^\[\]]*@[^\[\]]*\]/.exec(rest)) && !/^\[[^\]]*\]\(/.test(rest)) { flush(); nodes.push({ t: 'cite', v: m[0] }); i += m[0].length; continue; }
      // an author-in-text citation, @key or @key [p. 3] (pandoc): a chip like the bracketed kind, given back as written
      if ((c === '@' || (c === '-' && s[i + 1] === '@')) && !/[\p{L}\p{N}_]/u.test(s[i - 1] || '') && (m = /^-?@[A-Za-z0-9_](?:[\w:.#$%&\-+?<>~\/]*[A-Za-z0-9_])?(?: \[[^\[\]\n]*\](?!\())?/.exec(rest))) { flush(); nodes.push({ t: 'cite', v: m[0] }); i += m[0].length; continue; }
      if (c === '[') {
        const j = matchClose(s, i, '[', ']');
        if (j > 0 && s[j + 1] === '(') {
          const k = matchClose(s, j + 1, '(', ')');
          if (k > 0) {
            flush();
            nodes.push({ t: 'link', url: s.slice(j + 2, k), c: P(s.slice(i + 1, j), 0, null).nodes });
            i = k + 1; continue;
          }
        }
        if (j > 0 && s[j + 1] === '{') {
          const k = s.indexOf('}', j + 1);
          const lg = k > 0 && /^\{lang="?([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)"?\}$/.exec(s.slice(j + 1, k + 1));
          if (lg && j > i + 1) { flush(); nodes.push({ t: 'lang', lang: lg[1], attr: s.slice(j + 1, k + 1), c: P(s.slice(i + 1, j), 0, null).nodes }); i = k + 1; continue; }
          // a span with one class, as an apparatus lemma [word]{.lem}: typed into like text, the class kept
          const cl = k > 0 && /^\{\.([A-Za-z][\w-]*)\}$/.exec(s.slice(j + 1, k + 1));
          if (cl && j > i + 1) { flush(); nodes.push({ t: 'lang', lang: '', cls: cl[1], attr: s.slice(j + 1, k + 1), c: P(s.slice(i + 1, j), 0, null).nodes }); i = k + 1; continue; }
          // any other marked words ([words]{#pg-x}, [words]{.smallcaps #y}): the words are text, the marking is kept as written
          if (k > 0 && j > i + 1 && /^\{\s*[#.\w]/.test(s.slice(j + 1)) && !/#fn-/.test(s.slice(j + 1, k))) { flush(); nodes.push({ t: 'lang', lang: '', cls: 'mk', attr: s.slice(j + 1, k + 1), c: P(s.slice(i + 1, j), 0, null).nodes }); i = k + 1; continue; }
          if (k > 0) { flush(); nodes.push({ t: 'raw', v: s.slice(i, k + 1) }); i = k + 1; continue; }
        }
      }
      // a picture: ![caption](file){width=50%}
      if (c === '!' && s[i + 1] === '[') {
        const j = matchClose(s, i + 1, '[', ']'), k = j > 0 && s[j + 1] === '(' ? matchClose(s, j + 1, '(', ')') : -1;
        if (k > 0) { const at = /^\{[^}\n]*\}/.exec(s.slice(k + 1)), e = k + 1 + (at ? at[0].length : 0); flush(); nodes.push({ t: 'raw', v: s.slice(i, e) }); i = e; continue; }
      }
      // * and _ both make italics (** and __ bold); which one the file uses is kept (m)
      if (c === '*' || c === '=' || c === '^' || c === '~' || (c === '_' && !isWord(s[i - 1]))) {
        const mk = (c === '*' || c === '_') && s[i + 1] === c ? c + c : (c === '=' ? (s[i + 1] === '=' ? '==' : '') : c === '~' && s[i + 1] === '~' ? '~~' : c);
        if (mk && i + mk.length < s.length && !/\s/.test(s[i + mk.length]) && (mk.length > 1 || s[i + 1] !== c)) {
          const r = P(s, i + mk.length, mk);
          const inner = r.closed ? r.nodes : null;
          const flat = inner ? inner.map(n => n.v || '').join('') : '';
          if (inner && inner.length && !((mk === '^' || mk === '~') && /\s/.test(flat))) {
            flush();
            const nd = { t: { '**': 'strong', '__': 'strong', '*': 'em', '_': 'em', '==': 'mark', '~~': 'strike', '~': 'sub' }[mk] || 'sup', c: inner };
            if (c === '_') nd.m = mk;
            nodes.push(nd);
            i = r.i; continue;
          }
        }
      }
      if (c === '`' && (m = /^(`+)[^`]/.exec(rest))) {
        const e = s.indexOf(m[1], i + m[1].length);
        if (e > 0) { flush(); nodes.push({ t: 'raw', v: s.slice(i, e + m[1].length) }); i = e + m[1].length; continue; }
      }
      if (c === '<' && (m = /^<!--[\s\S]*?-->/.exec(rest))) { flush(); nodes.push({ t: 'raw', v: m[0] }); i += m[0].length; continue; }   // a plain HTML comment
      if (c === '<' && (m = /^<[A-Za-z\/!][^>]*>/.exec(rest))) { flush(); nodes.push({ t: 'raw', v: m[0] }); i += m[0].length; continue; }
      // CriticMarkup suggestions, each with its signature if it has one: {++new++}{>>@Name 2026-12-06<<}
      if (c === '{' && (m = /^\{(\+\+|--|~~)([\s\S]*?)(\+\+|--|~~)\}/.exec(rest)) && m[1] === m[3] && m[2]) {
        // its signature {>>@Name date<<} and/or a plain comment {>>why<<} right after belong to it (kept verbatim in a)
        const sig = /^(?:\{>>@[^<]*<<\})?(?:[ \t]*\{>>(?!@)[\s\S]*?<<\})?/.exec(rest.slice(m[0].length)), a = sig ? sig[0] : '';
        flush();
        if (m[1] === '~~') {
          const x = m[2].indexOf('~>');
          if (x < 0) { nodes.push({ t: 'raw', v: m[0] }); i += m[0].length; continue; }
          nodes.push({ t: 'del', a, c: P(m[2].slice(0, x), 0, null).nodes }, { t: 'ins', a, c: P(m[2].slice(x + 2), 0, null).nodes });
        } else nodes.push({ t: m[1] === '++' ? 'ins' : 'del', a, c: P(m[2], 0, null).nodes });
        i += m[0].length + a.length; continue;
      }
      if (c === '{' && (m = /^\{>>[\s\S]*?<<\}/.exec(rest))) { flush(); nodes.push({ t: 'raw', v: m[0] }); i += m[0].length; continue; }   // a comment on its own
      if (c === '{' && (m = /^\{[^}]*\}/.exec(rest))) { flush(); nodes.push({ t: 'raw', v: m[0] }); i += m[0].length; continue; }
      if (c === '$' && (m = /^\$(?!\s)[^$\n]*[^\s$\\]\$(?!\d)/.exec(rest))) { flush(); nodes.push({ t: 'raw', v: m[0] }); i += m[0].length; continue; }
      if (c === '-' && s.startsWith('---', i)) { flush(); nodes.push({ t: 'dash', v: '---' }); i += 3; continue; }
      if (c === '-' && s.startsWith('--', i)) { flush(); nodes.push({ t: 'dash', v: '--' }); i += 2; continue; }
      if (c === '.' && s.startsWith('...', i)) { flush(); nodes.push({ t: 'dash', v: '...' }); i += 3; continue; }   // drawn …, kept as ...
      if (bare(s, i)) { flush(); nodes.push({ t: 'lit', v: c }); i++; continue; }
      buf += c; i++;
    }
    flush();
    return { nodes, i, closed: false };
  }

  function parse(md) { return P(md, 0, null).nodes; }

  function langName(c) { return ({ grc: 'Ancient Greek', el: 'Greek', la: 'Latin', ar: 'Arabic', he: 'Hebrew', syr: 'Syriac', de: 'German', fr: 'French', it: 'Italian' })[c] || 'Language ' + c; }
  function normalize(nodes) {                       // merge neighbours, drop empties
    const out = [];
    for (const n0 of nodes) {
      const n = Object.assign({}, n0);
      if (n.c) { n.c = normalize(n.c); if (!n.c.length) continue; }
      if (n.t === 'text' && !n.v) continue;
      const p = out[out.length - 1];
      if (p && n.t === 'text' && p.t === 'text') { p.v += n.v; continue; }
      if (p && n.c && p.t === n.t && n.t !== 'link' && (p.m || '') === (n.m || '') && (p.a || '') === (n.a || '') && (p.attr || '') === (n.attr || '')) { p.c = normalize(p.c.concat(n.c)); continue; }
      out.push(n);
    }
    return out;
  }

  function escText(t, st) {
    let o = '';
    for (let k = 0; k < t.length; k++) {
      const c = t[k], prev = k ? t[k - 1] : st.last, next = t[k + 1];
      if (ALWAYS.has(c)) o += '\\' + c;
      else if (c === '@' && !isWord(prev)) o += '\\@';
      else if (c === '_' && !(isWord(prev) && isWord(next))) o += '\\_';
      else if (c === '=' && (prev === '=' || next === '=')) o += '\\=';
      else if (c === '#' && !st.last && k === 0) o += '\\#';
      else o += c;
    }
    return o;
  }

  function ser(nodes, st) {
    let out = '';
    const emit = (s) => { out += s; if (s) st.last = s[s.length - 1]; };
    const wrap = (mark, inner) => {
      const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(inner);
      return m[2] ? m[1] + mark + m[2] + mark + m[3] : inner;
    };
    for (const n of nodes) {
      switch (n.t) {
        case 'text': emit(escText(n.v, st)); break;
        case 'esc': emit('\\' + n.v); break;
        case 'lit': case 'dash': case 'raw': case 'cite': case 'br': emit(n.v); break;
        case 'fn': emit('[^' + n.key + ']'); break;
        case 'lang': { const inner = ser(n.c, { last: '', inLink: st.inLink }); if (inner) emit('[' + inner + ']' + (n.attr || '{lang=' + n.lang + '}')); break; }
        case 'link': { const was = st.inLink; st.inLink = true; const inner = ser(n.c, st); st.inLink = was; emit('[' + inner + '](' + n.url + ')'); break; }
        case 'ins': case 'del': {
          const inner = ser(n.c, { last: '', inLink: st.inLink });
          if (!inner) break;
          const nx = nodes[nodes.indexOf(n) + 1];
          if (n.t === 'del' && nx && nx.t === 'ins' && nx.a === n.a) { const two = ser(nx.c, { last: '', inLink: st.inLink }); if (two) { emit('{~~' + inner + '~>' + two + '~~}' + n.a); nx.done = true; break; } }
          if (n.done) { delete n.done; break; }
          emit((n.t === 'ins' ? '{++' : '{--') + inner + (n.t === 'ins' ? '++}' : '--}') + n.a); break;
        }
        case 'strong': case 'em': case 'mark': case 'sup': case 'sub': case 'strike': {
          let mk = { strong: '**', em: '*', mark: '==', sup: '^', sub: '~', strike: '~~' }[n.t];
          // _x_ stays _x_, unless a letter now stands right against it, where only * works
          if (n.m && !isWord(st.last)) { const nx = nodes[nodes.indexOf(n) + 1]; if (!(nx && nx.t === 'text' && isWord(nx.v[0]))) mk = n.m; }
          const inner = ser(n.c, { last: '', inLink: st.inLink });
          emit(n.t === 'sup' || n.t === 'sub' ? mk + inner.replace(/\s+/g, '') + mk : wrap(mk, inner));
          break;
        }
      }
    }
    return out;
  }

  function serialize(nodes) { return ser(normalize(nodes), { last: '' }); }

  // \] and ] read the same (the editor writes \], older text often has a bare ])
  function roundTrips(md) { const n = t => t.replace(/\\\]/g, ']'); try { return n(serialize(parse(md))) === n(md); } catch (e) { return false; } }

  // ----------------------------------------------------------------------------------------------- the editor ---
  const CSS = `
.re{border:1px solid #CFC8B8;border-radius:8px;background:#fff;position:relative}
.re .rbar{display:flex;gap:4px;flex-wrap:wrap;align-items:center;padding:5px 6px;border-bottom:1px solid #E7E1D3;background:#FAF8F3;border-radius:8px 8px 0 0}
.re .rbar button{font:14px system-ui;min-width:30px;height:28px;border:1px solid #CFC8B8;background:#fff;border-radius:6px;cursor:pointer;padding:0 8px;color:#23282D}
.re .rbar button:hover{background:#EEF4F6}.re .rbar button.on{background:#1F5C73;color:#fff;border-color:#1F5C73}
.re .rbar .sp{flex:1}.rmenu{position:fixed;z-index:200;min-width:180px;background:rgba(250,249,246,.99);border:1px solid #D6CFC0;border-radius:9px;box-shadow:0 10px 30px rgba(0,0,0,.18);padding:5px;font:13.5px system-ui;color:#23272B}.rmenu button{display:flex;align-items:center;width:100%;border:0;background:none;text-align:left;padding:5px 10px;border-radius:5px;font:inherit;color:inherit;cursor:default}.rmenu button:hover:not(:disabled){background:#1F5C73;color:#fff}.rmenu button.on{font-weight:600}.rmenu button.on:before{content:'✓';margin-left:-4px;width:14px}.rmenu button:disabled{color:#A9AEB3}.rmenu .k{margin-left:auto;padding-left:18px;color:#8A9096}.rmenu hr{border:0;border-top:1px solid #E3DED3;margin:4px 6px}.rmenu .h{font-size:11.5px;color:#8A9096;padding:3px 10px 1px}.rbar button.ic{display:inline-flex;align-items:center;justify-content:center;gap:1px;padding:0 5px}.rbar button.ic .cv{opacity:.6}.rbar .rlead{display:contents}.re .rbody s{text-decoration-thickness:1.5px}.re .rbar .sep{width:1px;height:20px;background:#DDD6C6;margin:0 3px}
.re .rbody{min-height:110px;max-height:46vh;overflow:auto;padding:10px 12px;font:17px/1.6 Georgia,serif;outline:none;white-space:pre-wrap;word-break:break-word}
.re .rbody:empty:before{content:attr(data-ph);color:#999}
.re .rbody mark{background:#FFE98A;padding:0 1px}.re .rbody a{color:#1F5C73;text-decoration:underline}
.re .rbody sup{font-size:.7em}
ins.sug{text-decoration:none;color:#17451F;background:#E3F2E5;border-bottom:2px solid #3E8A4A}del.sug{color:#7A1F12;text-decoration:line-through;text-decoration-color:#C0392B;background:#FBEAE7}
.re .rfn,.re .rci,.re .rraw{display:inline-block;font:12px/1.5 system-ui;border-radius:10px;padding:0 7px;margin:0 1px;cursor:pointer;white-space:nowrap;vertical-align:baseline;user-select:all}
.re .rfn{background:#E3EEF2;color:#1F5C73;border:1px solid #B9D3DC}
.re .rci{background:#EEF1E4;color:#44541A;border:1px solid #CBD6A6;white-space:normal}
.re .rci.miss{background:#FBEDE4;color:#9A3412;border:1px dashed #E3A27E}.wci.miss{color:#9A3412;text-decoration:underline wavy #E3A27E 1px;text-underline-offset:3px}.re .rpop .lab.miss{color:#9A3412}
.re .rlang,.rlang{text-decoration:underline dotted #8AA9B5;text-underline-offset:3px}.rlang.lem{text-decoration:underline dotted #7B5BA6 2px;text-underline-offset:4px}.re .rlang.ed,.rlang.ed{font:600 11px/1.3 system-ui;color:#7A5A1E;background:#F6EEDC;border-radius:4px;padding:1px 4px;text-decoration:none;vertical-align:.12em}
.re .rraw.rcmt{background:#FFF7DD;border:1px solid #EAD9A0;padding:0 4px;font:12px/1.5 system-ui;cursor:pointer;vertical-align:.15em}.re .rraw.rcmt::before{content:'💬'}.re .rraw.rcmt.on{outline:2px solid #C9A227}
.re .rraw{background:#F0EEE8;color:#6B665A;border:1px dashed #C9C2B1;font-family:ui-monospace,Menlo,monospace;font-size:11px;cursor:default}
.re .rraw.rcode{background:#F1EEE6;border:0;border-radius:4px;color:#3B434B;font:.86em/1.4 ui-monospace,Menlo,monospace;padding:0 4px;white-space:pre-wrap;display:inline}.re .rraw.rurl{background:none;border:0;padding:0;margin:0;font:inherit;color:#1F5C73;text-decoration:underline;white-space:normal;overflow-wrap:anywhere;display:inline}
.re .rraw.rimg{background:none;border:0;padding:0;font:13px system-ui}.re .rraw.rimg img{max-width:100%;max-height:60vh;vertical-align:middle}.re .rraw.rmath{background:none;border:0;padding:0 1px;font:italic 1em 'STIX Two Math','Cambria Math',Georgia,serif;color:inherit}
.rlang.smallcaps{font-variant:small-caps;text-decoration:none}.rlang.underline,.rlang.ul{text-decoration:underline solid 1px}.rlang.mark{background:#FFE98A;text-decoration:none}.re .rbody sub{font-size:.7em}
.re .rbody [data-dash]{user-select:all}
.re textarea.rsrc{width:100%;box-sizing:border-box;border:0;outline:none;padding:10px 12px;font:14px/1.5 ui-monospace,Menlo,monospace;min-height:150px;resize:vertical;border-radius:0 0 8px 8px}
.re .rnote{padding:6px 12px;font:13px system-ui;color:#7A4A00;background:#FFF6E0;border-bottom:1px solid #EFD9A0}
.re .rpop{position:absolute;z-index:5;background:#fff;border:1px solid #B9B2A0;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.22);padding:10px 12px;width:min(440px,92%);font:13px/1.4 system-ui;color:#23282D}
.re .rpop h4{margin:0 0 6px;font-size:13px}.re .rpop .row{display:flex;gap:6px;align-items:center;margin-top:8px}.re .rpop .sp{flex:1}
.re .rpop input[type=text]{width:100%;box-sizing:border-box;font:14px system-ui;border:1px solid #CFC8B8;border-radius:6px;padding:5px 8px}
.re .rpop button{font:13px system-ui;border:1px solid #1F5C73;background:#1F5C73;color:#fff;border-radius:6px;padding:3px 12px;cursor:pointer}
.re .rpop button.alt{background:#fff;color:#1F5C73}.re .rpop button.bad{background:#fff;color:#A33B0E;border-color:#A33B0E}
.re .rpop .hits{max-height:190px;overflow:auto;margin-top:6px}.re .rpop .hit{padding:4px 6px;border-radius:6px;cursor:pointer}.re .rpop .hit:hover{background:#EEF4F6}
.re .rpop .hit b{font-weight:600}.re .rpop .hit i{color:#6B665A;font-style:normal}.re .rpop .lab{color:#44541A;margin:4px 0}
.re .rpop .sub{color:#6B665A;font-size:12px;margin-top:4px}
`;
  function injectCSS() {
    if (typeof document === 'undefined' || document.getElementById('re-css')) return;
    const st = document.createElement('style'); st.id = 're-css'; st.textContent = CSS; document.head.appendChild(st);
  }

  // "Suggested by Anna, 5 Dec" from {.tracked-ins author="Anna" date="2026-12-05"}
  function sigOf(a) {                                // {>>@Nora Halvorsen 2026-12-05<<}{>>why<<} -> {who, date, note}
    const m = /^\s*\{>>@\s*(.*?)\s*(\d{4}-\d{2}-\d{2})?\s*<<\}/.exec(a || ''), n = /\{>>(?!@)([\s\S]*?)<<\}$/.exec(a || '');
    return { who: m ? m[1] : '', date: m ? m[2] || '' : '', note: n ? n[1].trim() : '' };
  }
  function sugTitle(n) {
    const g = sigOf(n.a);
    return (n.t === 'ins' ? 'Suggested addition' : 'Suggested deletion') + (g.who ? ' by ' + g.who : '') + (g.date ? ', ' + g.date : '') + (g.note ? '\n' + g.note : '');
  }
  /* The formatting icons (16px line drawings), shared by every page that shows the bar: RichEd.icon(name) */
  const ICONS = {
    body: '<path d="M7 13V3h4M9.5 3v10M7 3a3 3 0 0 0 0 6"/>',
    heading: '<path d="M2.5 3v10M9 3v10M2.5 8H9"/>',   // body text: a plain H; in a heading headLevel() adds its number
    list: '<path d="M6 4h8M6 8h8M6 12h8"/><circle cx="2.5" cy="4" r=".7"/><circle cx="2.5" cy="8" r=".7"/><circle cx="2.5" cy="12" r=".7"/>',
    olist: '<path d="M6.5 4h7.5M6.5 8h7.5M6.5 12h7.5M2 3l1-.6V6M1.8 9.4c.3-.5 1.8-.6 1.8.4 0 .8-1.8 1.4-1.8 2.2h1.9"/>',
    quote: '<path d="M3 11c0-3 1-5 3-6M9 11c0-3 1-5 3-6"/><path d="M3 11h2.5v2.5H3zM9 11h2.5v2.5H9z"/>',
    bold: '<path d="M4.5 3h4a2.5 2.5 0 0 1 0 5h-4zM4.5 8h4.8a2.5 2.5 0 0 1 0 5H4.5z" stroke-width="1.9"/>',
    italic: '<path d="M7 3h5M4 13h5M9.5 3 6.5 13"/>',
    strike: '<path d="M3 8h10M11 4.5C10.3 3.6 9.2 3 8 3 6.3 3 5 4 5 5.3M5 11.5c.7.9 1.8 1.5 3 1.5 1.7 0 3-1 3-2.3"/>',
    mark: '<path d="M10 2.5 13.5 6 7 12.5H3.5V9z"/><path d="M2.5 14.5h11" stroke="#E2B33C" stroke-width="2.2"/>',
    sup: '<path d="M2.5 6l6 7M8.5 6l-6 7M11 2.5c.3-.6 1-1 1.6-1 .8 0 1.4.5 1.4 1.3 0 1.3-3 2-3 3.7h3"/>',
    link: '<path d="M6.5 9.5a3 3 0 0 0 4.2 0l2.1-2.1a3 3 0 0 0-4.2-4.2l-.9.9M9.5 6.5a3 3 0 0 0-4.2 0L3.2 8.6a3 3 0 0 0 4.2 4.2l.9-.9"/>',
    note: '<path d="M3 12h7M3 9h10M3 6h7"/><path d="M12.5 1.5v4M10.5 3.5h4"/>',
    cite: '<path d="M3 3.5h4v4H5c0 2-1 3-2 3.5M9 3.5h4v4h-2c0 2-1 3-2 3.5"/>',
    table: '<rect x="2.5" y="3" width="11" height="10" rx="1"/><path d="M2.5 6.5h11M2.5 10h11M7 3v10"/>',
    ref: '<path d="M9 3h4v4M13 3 7.5 8.5M11 9.5V13H3V5h3.5"/>',
    comment: '<path d="M2.5 3.5h11v7H8l-3 2.5v-2.5H2.5z"/>',
    caret: '<path d="M5 6.5 8 9.5 11 6.5"/>',
  };
  function icon(name) { return '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || '') + '</svg>'; }

  /* The heading button shows the level of the heading the cursor is in: H1 … H6, or a plain H (0) */
  const DIGITS = ['', 'M12 8.7l1.6-1.2V13', 'M11.6 8.8c.2-.8.8-1.3 1.6-1.3.9 0 1.6.6 1.6 1.4 0 1.5-3.2 2.3-3.2 4.1h3.3', 'M11.7 7.5h3l-1.7 2.1c1.1 0 1.9.7 1.9 1.7S14.1 13 13.2 13c-.7 0-1.3-.3-1.6-.9',
    'M14 13V7.5l-2.7 3.8h3.9', 'M14.6 7.5h-2.5l-.3 2.5c.4-.3.8-.4 1.3-.4 1 0 1.7.7 1.7 1.7S14.1 13 13.1 13c-.7 0-1.2-.2-1.6-.7', 'M14.3 7.5c-1.5.4-2.7 1.9-2.7 3.7M13.2 9.7a1.65 1.65 0 1 0 0 3.3 1.65 1.65 0 0 0 0-3.3'];
  function headLevel(b, n) {
    n = DIGITS[n] ? +n : 0; if (!b || b.dataset.level === String(n)) return;
    b.dataset.level = n; b.firstElementChild.innerHTML = ICONS.heading + (n ? '<path stroke-width="1.3" d="' + DIGITS[n] + '"/>' : '');
    b.setAttribute('aria-label', n ? 'Heading ' + n : 'Heading');
  }

  const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };

  function citeLabel(raw, labels) {                 // "[@a, p. 3; @b]" -> "Author 1999, p. 3; Other 2001"
    const parts = String(raw).replace(/^\[|\]$/g, '').split(';').map(one => {
      const m = /^(.*?)-?@([A-Za-z0-9_][\w:.#$%&\-+?<>~\/]*)(.*)$/s.exec(one);
      if (!m) return one.trim();
      const k = m[2].replace(/[.:;,]+$/, ''), rest = m[2].slice(k.length) + m[3], pre = m[1].trim();
      return (pre ? pre + ' ' : '') + (labels[k] || k) + rest.replace(/\s+$/, '').replace(/---/g, '\u2014').replace(/--/g, '\u2013');
    });
    return parts.join('; ') || raw;
  }
  const citeKeys = raw => { const out = []; String(raw || '').replace(/-?@([A-Za-z0-9_][\w:.#$%&\-+?<>~\/]*)/g, (m, k) => { k = k.replace(/[.:;,]+$/, ''); if (!out.includes(k)) out.push(k); return m; }); return out; };
  // a citation chip: its label, and a highlight when a key is not in the bibliography (labels only has the keys it has)
  function markCite(c, labels) {
    const raw = c.dataset.raw || '', miss = citeKeys(raw).filter(k => !(k in labels));
    c.textContent = citeLabel(raw, labels);
    c.classList.toggle('miss', miss.length > 0);
    c.title = miss.length ? 'Not in the bibliography: ' + miss.join(', ') + ' (click to add it)' : raw + (c.classList.contains('wci') ? '' : ' (click to change)');
  }

  /* RichEd.mount(host, opts) -> controller
       opts.md        the Markdown of the paragraph (without the heading marks / note label)
       opts.labels    {citekey: "Author 1999"}            (names shown in citation chips)
       opts.notes     {key: {md}}                         (existing notes the paragraph refers to)
       opts.keys      [keys already used in the chapter]  (to invent a new note key)
       opts.search    async (q) => [{key, label, title}]  (bibliography search)
       opts.allowNote false inside a note (notes do not nest)
       opts.compact   a smaller box (notes)
     controller: getMd(), notesState(), isRich(), setMode('rich'|'source'), onChange(fn), focus() */
  function mount(host, opts) {
    injectCSS();
    opts = Object.assign({ labels: {}, notes: {}, keys: [], allowNote: true }, opts);
    const labels = opts.labels;
    const notes = {};                               // key -> {md, orig, added}
    Object.keys(opts.notes).forEach(k => { notes[k] = { md: opts.notes[k].md, orig: opts.notes[k].md, added: false }; });
    const dropped = new Set();
    let mode = 'rich', listeners = [], savedRange = null, pop = null;
    const box = el('div', 're');
    const bar = el('div', 'rbar');
    const body = el('div', 'rbody'); body.contentEditable = 'true'; body.spellcheck = true; body.dataset.ph = 'Write here…';
    const src = el('textarea', 'rsrc'); src.spellcheck = true; src.style.display = 'none';
    const msg = el('div', 'rnote'); msg.style.display = 'none';
    box.append(bar, msg, body, src); host.innerHTML = ''; host.appendChild(box);

    const changed = () => listeners.forEach(f => f());
    const btn = (label, title, fn, cls) => { const b = el('button', cls || '', typeof label === 'string' ? label : null); if (label && label.icon) { b.innerHTML = icon(label.icon) + (label.caret ? '<svg class="cv" width="8" height="8" viewBox="4 4 8 8" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">' + ICONS.caret + '</svg>' : ''); b.classList.add('ic'); b.setAttribute('aria-label', title.split(/[(:.]/)[0].trim()); } b.type = 'button'; b.title = title; b.onmousedown = e => e.preventDefault(); b.onclick = e => { e.preventDefault(); fn(); }; bar.appendChild(b); return b; };
    const sep = () => bar.appendChild(el('span', 'sep'));

    // ---- tree -> DOM
    function build(nodes, parent) {
      for (const [ix, n] of nodes.entries()) {
        let e;
        switch (n.t) {
          case 'text': n.v.split('\u00a0').forEach((v, k) => { if (k) parent.appendChild(nbsp()); smartText(v, parent); }); continue;
          case 'br': e = el('br'); e.dataset.br = n.v; break;
          case 'em': e = el('em'); if (n.m) e.dataset.mk = n.m; build(n.c, e); break;
          case 'strong': e = el('strong'); if (n.m) e.dataset.mk = n.m; build(n.c, e); break;
          case 'mark': e = el('mark'); build(n.c, e); break;
          case 'sup': e = el('sup'); build(n.c, e); break;
          case 'sub': e = el('sub'); build(n.c, e); break;
          case 'lit': e = el('span', '', n.v); e.dataset.lit = n.v; break;
          case 'strike': e = el('s'); build(n.c, e); break;
          case 'lang': e = el('span', 'rlang' + (n.cls ? ' rcls ' + n.cls : '')); if (n.lang) e.lang = n.lang; e.dataset.lang = n.lang; e.dataset.attr = n.attr || ''; e.title = n.cls ? (n.cls === 'lem' ? 'A lemma of the apparatus' : n.cls === 'ed' ? 'Page or line of another edition' : 'Marked ' + n.attr) : langName(n.lang) + ' (marked by hand)'; build(n.c, e); break;
          case 'link': e = el('a'); e.dataset.url = n.url; e.title = n.url; build(n.c, e); break;
          case 'ins': case 'del': e = el(n.t, 'sug'); e.dataset.a = n.a; e.title = sugTitle(n);
            if (sigOf(n.a).note && !(n.t === 'del' && nodes[ix + 1] && nodes[ix + 1].t === 'ins' && nodes[ix + 1].a === n.a)) e.classList.add('hasnote');   // 💬 after it
            if (n.t === 'del') e.contentEditable = 'false'; build(n.c, e); break;
          case 'fn': e = el('span', 'rfn', opts.fnLabel ? opts.fnLabel(n.key) : '✎ note'); e.contentEditable = 'false'; e.dataset.key = n.key; e.title = 'Click to read or edit this footnote'; break;
          case 'cite': e = el('span', 'rci'); e.contentEditable = 'false'; e.dataset.raw = n.v; markCite(e, labels); break;
          case 'esc': e = el('span', '', n.v); e.dataset.esc = '1'; break;
          case 'dash': e = el('span', '', DASH[n.v] || '–'); e.dataset.dash = n.v; e.contentEditable = 'false'; break;
          default: {
            const cm = /^\{>>(?!@)([\s\S]*?)<<\}$/.exec(n.v) || /^<!--([\s\S]*?)-->$/.exec(n.v), tx = cm ? cm[1].trim() : n.v;
            const sp = cm ? null : special(n.v); if (sp) { e = sp; e.contentEditable = 'false'; e.dataset.raw = n.v; break; }
            e = el('span', cm ? 'rraw rcmt' : 'rraw', cm ? '' : tx.length > 40 ? tx.slice(0, 38) + '…' : tx); e.contentEditable = 'false'; e.dataset.raw = n.v; e.title = cm ? 'Comment: ' + tx : 'Kept exactly as written: ' + n.v;
          }
        }
        parent.appendChild(e);
      }
    }
    // code, web addresses, pictures and formulas as they read; the file keeps them as written (data-raw)
    function special(v) {
      let m, e;
      if ((m = /^(`+)([\s\S]+)\1$/.exec(v))) { e = el('span', 'rraw rcode', m[2].trim()); e.title = 'Code (edit it in the Markdown view)'; return e; }
      if ((m = /^<((?:https?:\/\/|mailto:)[^>\s]+|[^>\s@]+@[^>\s@]+)>$/.exec(v))) { e = el('span', 'rraw rurl', m[1]); e.title = m[1]; return e; }
      if ((m = /^!\[([\s\S]*)\]\(\s*<?([^\s)>]+)>?[^)]*\)(?:\{[^}]*\})?$/.exec(v))) {
        e = el('span', 'rraw rimg'); e.title = 'Picture: ' + m[2]; const im = el('img'); im.alt = m[1] || m[2]; im.src = opts.imgUrl ? opts.imgUrl(m[2]) : m[2]; e.append(im); return e; }
      if (/^\$[^$]/.test(v)) { e = el('span', 'rraw rmath', v.slice(1, -1)); e.title = 'Formula: ' + v; return e; }
      return null;
    }
    // a no-break space written in the file (n.\u00a033) is kept as one; a no-break space typed into the box by the browser is not
    function nbsp() { const e = el('span', 'rnb', '\u00a0'); e.dataset.nb = '1'; e.contentEditable = 'false'; e.title = 'No-break space'; return e; }
    // straight quotes shown curly, as pandoc (+smart) prints them; the file keeps ' and " (data-q, like the dashes)
    function smartText(v, parent) {
      if (!/['"]/.test(v)) { parent.appendChild(document.createTextNode(v)); return; }
      let buf = '', before = (parent.textContent || '').slice(-1);
      const flush = () => { if (buf) { parent.appendChild(document.createTextNode(buf)); buf = ''; } };
      for (const ch of v) {
        if (ch === "'" || ch === '"') {
          const prev = buf ? buf.slice(-1) : before, open = !prev || /[\s(\[{\u2014\u2013\/\u2018\u201c-]/.test(prev);
          const q = el('span', 'rq', ch === "'" ? (open ? '\u2018' : '\u2019') : (open ? '\u201c' : '\u201d'));
          q.dataset.q = ch; q.contentEditable = 'false'; flush(); parent.appendChild(q); before = q.textContent;
        } else buf += ch;
      }
      flush();
    }
    // once the whole paragraph is drawn: each quote looks at the character really before it, across the edges of
    // suggestions, italics and links (while drawing, an element's text before it is not in place yet)
    function fixQuotes(root) {
      if (!root.querySelector || !root.querySelector('.rq')) return;
      let prev = '';
      const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, { acceptNode: n => n.nodeType === 3 || n.classList.contains('rq') ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP });
      for (let n = w.nextNode(); n; n = w.nextNode()) {
        if (n.nodeType === 3) { if (n.nodeValue) prev = n.nodeValue.slice(-1); continue; }
        const open = !prev || /[\s(\[{\u2014\u2013\/\u2018\u201c-]/.test(prev), sq = n.dataset.q === "'";
        n.textContent = sq ? (open ? '\u2018' : '\u2019') : (open ? '\u201c' : '\u201d'); prev = n.textContent;
      }
    }
    // ---- DOM -> tree
    function read(node) {
      const out = [];
      node.childNodes.forEach(ch => {
        if (ch.nodeType === 3) { out.push({ t: 'text', v: ch.nodeValue.replace(/ /g, ' ').replace(/​/g, '') }); return; }
        if (ch.nodeType !== 1) return;
        const d = ch.dataset || {}, tg = ch.tagName;
        // a letter typed right against one of these can land inside its span: it is plain text
        if (d.esc !== undefined) ch.textContent.split('').forEach(c => out.push(PUNCT.test(c) ? { t: 'esc', v: c } : { t: 'text', v: c }));
        else if (d.lit) { let k = 0; ch.textContent.split('').forEach(c => out.push(c === d.lit && !k++ ? { t: 'lit', v: c } : { t: 'text', v: c })); }
        else if (d.dash) out.push({ t: 'dash', v: d.dash });
        else if (d.nb) out.push({ t: 'text', v: '\u00a0' });
        else if (d.q) out.push({ t: 'text', v: d.q });
        else if (ch.classList.contains('rfn')) out.push({ t: 'fn', key: d.key });
        else if (ch.classList.contains('rci')) out.push({ t: 'cite', v: d.raw });
        else if (ch.classList.contains('rraw')) out.push({ t: 'raw', v: d.raw });
        else if (tg === 'B' || tg === 'STRONG') out.push({ t: 'strong', m: d.mk, c: read(ch) });
        else if (tg === 'I' || tg === 'EM') out.push({ t: 'em', m: d.mk, c: read(ch) });
        else if (tg === 'MARK') out.push({ t: 'mark', c: read(ch) });
        else if (ch.classList.contains('rlang')) out.push({ t: 'lang', lang: d.lang || '', attr: d.attr || '', c: read(ch) });
        else if (tg === 'SUP') out.push({ t: 'sup', c: read(ch) });
        else if (tg === 'SUB') out.push({ t: 'sub', c: read(ch) });
        else if (tg === 'S' || tg === 'STRIKE') out.push({ t: 'strike', c: read(ch) });
        else if (tg === 'A') out.push({ t: 'link', url: d.url || ch.getAttribute('href') || '', c: read(ch) });
        else if ((tg === 'INS' || tg === 'DEL') && d.a !== undefined) out.push({ t: tg === 'INS' ? 'ins' : 'del', a: d.a, c: read(ch) });
        // a line break: kept as written; one typed with Shift-Return becomes a backslash break. The <br> a browser
        // leaves at the very end of a block is not one
        else if (tg === 'BR') { if (d.br || ch.nextSibling) out.push({ t: 'br', v: d.br || '\\\n' }); }
        else out.push(...read(ch));
      });
      return out;
    }

    function showRich(md) {
      body.innerHTML = '';
      build(parse(md), body);
    }
    function richMd() { return serialize(read(body)); }

    // ---- modes
    function toSource(why) {
      if (mode === 'rich') src.value = richMd();
      mode = 'source';
      body.style.display = 'none'; src.style.display = ''; src.style.height = Math.min(480, Math.max(150, src.scrollHeight + 4)) + 'px';
      msg.style.display = why ? '' : 'none'; msg.textContent = why || '';
      modeBtn.textContent = 'Visual'; modeBtn.title = 'Back to the formatted view';
      bar.querySelectorAll('button[data-fmt]').forEach(b => b.disabled = true);
      closePop(); changed();
    }
    function toRich() {
      const md = src.value;
      if (!roundTrips(md)) {
        msg.style.display = ''; msg.textContent = 'This paragraph uses Markdown that the visual editor does not handle, so it stays as source text.';
        return false;
      }
      mode = 'rich'; showRich(md);
      src.style.display = 'none'; body.style.display = ''; msg.style.display = 'none';
      modeBtn.textContent = 'Source'; modeBtn.title = 'Show the Markdown text';
      bar.querySelectorAll('button[data-fmt]').forEach(b => b.disabled = false);
      changed(); return true;
    }

    // ---- formatting
    function rangeIn() {
      const s = window.getSelection();
      if (s && s.rangeCount && body.contains(s.anchorNode)) return s.getRangeAt(0);
      return savedRange && body.contains(savedRange.startContainer) ? savedRange : null;
    }
    function closestIn(node, tags) {
      for (let n = node; n && n !== body; n = n.parentNode) if (n.nodeType === 1 && tags.includes(n.tagName)) return n;
      return null;
    }
    function unwrap(e) { const p = e.parentNode; while (e.firstChild) p.insertBefore(e.firstChild, e); p.removeChild(e); }
    function toggle(tags, make) {
      if (mode !== 'rich') return;
      const r0 = rangeIn(); if (!r0) return;
      const r = r0.cloneRange(); body.focus({ preventScroll: true });
      if (!r.collapsed && !r.toString().replace(/\u200b/g, '').trim()) r.collapse(false);   // only spaces selected: as if nothing were
      const on = closestIn(r.commonAncestorContainer, tags);
      if (r.collapsed) { typingToggle(r, on, make); return; }
      if (on) { unmark(on, r); }
      else if (!r.collapsed) {
        const e = make(), frag = r.extractContents();
        e.appendChild(frag); r.insertNode(e);
        const s = window.getSelection(); s.removeAllRanges(); const nr = document.createRange(); nr.selectNodeContents(e); s.addRange(nr);
      }
      body.normalize(); changed(); refreshState(); body.dispatchEvent(new Event('input', { bubbles: true }));   // the page saves on input
    }
    // un-italicize only the selected words, as a word processor does: the rest of the phrase stays italic
    function unmark(on, r) {
      const cut = (a, b) => { const x = document.createRange(); x.setStart(a[0], a[1]); x.setEnd(b[0], b[1]); const f = x.extractContents(); if (!f.textContent.replace(/\u200b/g, '')) return null; const e = on.cloneNode(false); e.appendChild(f); return e; };
      const pre = cut([on, 0], [r.startContainer, r.startOffset]), post = cut([r.endContainer, r.endOffset], [on, on.childNodes.length]);
      if (pre) on.parentNode.insertBefore(pre, on); if (post) on.parentNode.insertBefore(post, on.nextSibling);
      const kids = [...on.childNodes]; unwrap(on);
      if (kids.length) { const s = window.getSelection(), nr = document.createRange(); nr.setStartBefore(kids[0]); nr.setEndAfter(kids[kids.length - 1]); s.removeAllRanges(); s.addRange(nr); }
    }
    // ⌘I (⌘B, or a format button) with nothing selected: what you type next is italic (or stops being italic) from
    // the cursor on, as in a word processor. A zero-width space holds the place; reading the text drops it.
    function typingToggle(r, on, make) {
      const Z = '\u200b', s = window.getSelection(), put = (node, off) => { const nr = document.createRange(); nr.setStart(node, off); nr.collapse(true); s.removeAllRanges(); s.addRange(nr); };
      if (!on) { const e = make(), t = document.createTextNode(Z); e.appendChild(t); r.insertNode(e); put(t, 1); }
      else {
        const tail = document.createRange(); tail.setStart(r.startContainer, r.startOffset); tail.setEnd(on, on.childNodes.length);
        const rest = tail.extractContents(), t = document.createTextNode(Z);
        on.parentNode.insertBefore(t, on.nextSibling);
        if (!rest.textContent.replace(/\u200b/g, '')) {           // at the end: spaces after the last word are not italic
          const w = document.createTreeWalker(on, NodeFilter.SHOW_TEXT); let last = null; while (w.nextNode()) last = w.currentNode;
          const m = last && /[\s\u00a0]+$/.exec(last.nodeValue);
          if (m && last.nodeValue.length > m[0].length) { last.nodeValue = last.nodeValue.slice(0, m.index); t.nodeValue = m[0] + Z; }
        }
        if (rest.textContent.replace(/\u200b/g, '')) { const e2 = on.cloneNode(false); e2.appendChild(rest); t.parentNode.insertBefore(e2, t.nextSibling); }
        if (!on.textContent.replace(/\u200b/g, '')) on.remove();
        put(t, t.nodeValue.length);
      }
      changed(); refreshState();
    }
    const fmt = (label, title, tags, make, cls) => { const b = btn(label, title, () => toggle(tags, make), cls); b.dataset.fmt = tags[0]; return b; };
    /* the inline tools, in iA Writer's order: Bold · Italic · Strikethrough · Highlight · Superscript | Link · Footnote ·
       Citation. A page puts its block tools (Body, Heading, List, Quote) before them and Table after (bar.prepend /
       ED.button). Marking a language is in the right-click menu: markLang(code) */
    const lead = el('span', 'rlead'); bar.appendChild(lead);
    const bB = fmt({ icon: 'bold' }, 'Bold (⌘B)', ['B', 'STRONG'], () => el('strong'));
    const bI = fmt({ icon: 'italic' }, 'Italic (⌘I)', ['I', 'EM'], () => el('em'));
    const bX = fmt({ icon: 'strike' }, 'Strikethrough (~~words~~)', ['S', 'STRIKE'], () => el('s'));
    const bH = fmt({ icon: 'mark' }, 'Highlight: mark these words for attention (==highlight==)', ['MARK'], () => el('mark'));
    const bS = fmt({ icon: 'sup' }, 'Superscript', ['SUP'], () => el('sup'));
    sep();
    const bL = btn({ icon: 'link' }, 'Link (⌘K): make the selected words a link', () => linkPop()); bL.dataset.fmt = 'A';
    function markLang(code, name) {
      if (mode !== 'rich') return false; const r0 = rangeIn(); if (!r0) return false; body.focus({ preventScroll: true });
      let on = r0.commonAncestorContainer; on = on.nodeType === 1 ? on : on.parentElement; on = on && on.closest('.rlang:not(.rcls)');
      if (on && body.contains(on)) unwrap(on);
      if (code && !r0.collapsed) { const e = el('span', 'rlang'); e.lang = code; e.dataset.lang = code; e.dataset.attr = '{lang=' + code + '}'; e.title = (name || langName(code)) + ' (marked by hand)'; e.appendChild(r0.extractContents()); r0.insertNode(e); }
      body.normalize(); changed(); refreshState(); body.dispatchEvent(new Event('input', { bubbles: true }));   // the page saves on input
      return true;
    }
    let bF = null;
    if (opts.allowNote) { bF = btn({ icon: 'note' }, 'Footnote (⌥⌘F): insert one at the cursor', () => newNote()); bF.dataset.fmt = 'fn'; }
    const bC = btn({ icon: 'cite' }, 'Citation (⌥⌘C): insert one from the bibliography', () => citePop(null)); bC.dataset.fmt = 'cite';
    bar.appendChild(el('span', 'sp'));
    const modeBtn = btn('Source', 'Show the Markdown text', () => { if (mode === 'rich') toSource(); else toRich(); });
    if (opts.multi) modeBtn.style.display = 'none';      // the document has its own Markdown view
    function refreshState() {
      const r = rangeIn(); if (!r) return;
      const n = r.commonAncestorContainer;
      bB.classList.toggle('on', !!closestIn(n, ['B', 'STRONG'])); bI.classList.toggle('on', !!closestIn(n, ['I', 'EM']));
      bH.classList.toggle('on', !!closestIn(n, ['MARK'])); bS.classList.toggle('on', !!closestIn(n, ['SUP'])); bX.classList.toggle('on', !!closestIn(n, ['S', 'STRIKE'])); bL.classList.toggle('on', !!closestIn(n, ['A']));
    }

    // ---- popovers
    function closePop() { if (pop) { pop.remove(); pop = null; } }
    function place(p, anchor) {
      const hb = box.getBoundingClientRect(), ab = anchor ? anchor.getBoundingClientRect() : { left: hb.left + 20, bottom: hb.top + 60 };
      p.style.left = Math.max(4, Math.min(ab.left - hb.left, hb.width - 450)) + 'px';
      p.style.top = (ab.bottom - hb.top + 6) + 'px';
    }
    function openPop(anchor, title) {
      closePop(); pop = el('div', 'rpop'); pop.appendChild(el('h4', '', title)); box.appendChild(pop); place(pop, anchor);
      pop.onmousedown = e => { if (!e.target.closest('input,textarea,[contenteditable="true"]')) e.preventDefault(); };
      return pop;
    }
    function rememberRange() { const s = window.getSelection(); if (s.rangeCount && body.contains(s.anchorNode)) savedRange = s.getRangeAt(0).cloneRange(); }
    document.addEventListener('selectionchange', () => { if (box.isConnected) { rememberRange(); refreshState(); } });

    function insertAtCaret(node) {
      let r = rangeIn();                          // before focusing: focusing moves the caret to the start
      if (!r) { r = document.createRange(); r.selectNodeContents(body); r.collapse(false); }
      r = r.cloneRange(); body.focus({ preventScroll: true });
      r.collapse(false); r.insertNode(node);
      const nr = document.createRange(); nr.setStartAfter(node); nr.collapse(true);
      const s = window.getSelection(); s.removeAllRanges(); s.addRange(nr); savedRange = nr.cloneRange();
      body.normalize(); changed();
    }

    function linkPop() {
      if (mode !== 'rich') return;
      const r = rangeIn(); if (!r) return;
      const cur = closestIn(r.commonAncestorContainer, ['A']);
      if (!cur && r.collapsed) { flash('Select the words to link first.'); return; }
      const range = r.cloneRange();
      const p = openPop(cur, cur ? 'Link' : 'Link the selected words to…');
      const inp = el('input'); inp.type = 'text'; inp.placeholder = 'https://…'; inp.value = cur ? cur.dataset.url : ''; p.appendChild(inp);
      const row = el('div', 'row'); const ok = el('button', '', 'Apply'), no = el('button', 'alt', 'Cancel');
      row.append(ok, el('span', 'sp')); if (cur) { const rm = el('button', 'bad', 'Remove link'); rm.onclick = () => { unwrap(cur); closePop(); changed(); }; row.append(rm); } row.append(no); p.appendChild(row);
      ok.onclick = () => {
        const url = inp.value.trim(); if (!url) return;
        if (cur) { cur.dataset.url = url; cur.title = url; }
        else { const a = el('a'); a.dataset.url = url; a.title = url; a.appendChild(range.extractContents()); range.insertNode(a); }
        body.normalize(); closePop(); changed();
      };
      no.onclick = closePop; inp.focus(); inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); ok.onclick(); } };
    }
    function flash(t) { msg.style.display = ''; msg.textContent = t; setTimeout(() => { if (msg.textContent === t) msg.style.display = 'none'; }, 2600); }

    async function relabel(key) {
      try {
        const r = await opts.search(key), h = (r || []).find(x => x.key === key && !x.lib);
        if (h) { labels[key] = h.label; box.querySelectorAll('.rci').forEach(c => markCite(c, labels)); changed(); }
      } catch (e) { /* the old label stays */ }
    }
    function citePop(chip) {
      if (mode !== 'rich') return;
      if (!chip) rememberRange();
      const p = openPop(chip, chip ? 'Citation' : 'Insert a citation');
      if (chip) {
        const raw = el('input'); raw.type = 'text'; raw.value = chip.dataset.raw; p.appendChild(raw);
        const lab = el('div', 'lab'), showLab = v => { const miss = citeKeys(v).filter(k => !(k in labels)); lab.textContent = citeLabel(v, labels) + (miss.length ? ' — ' + (miss.length > 1 ? 'these keys are' : 'this key is') + ' not in the bibliography' : ''); lab.classList.toggle('miss', miss.length > 0); };
        showLab(chip.dataset.raw); p.appendChild(lab);
        raw.oninput = () => showLab(raw.value);
        p.appendChild(el('div', 'sub', 'Written as in the file: [@key, pages]. Several sources: [@a, 12; @b, 40].'));
        if (opts.editEntry) {
          const keys = []; chip.dataset.raw.replace(/@([A-Za-z0-9_][\w:.#$%&\-+?<>~\/]*)/g, (m, k) => { k = k.replace(/[.:;,]+$/, ''); if (!keys.includes(k)) keys.push(k); return m; });
          const er = el('div', 'row');
          keys.forEach(k => { const miss = !(k in labels); const b = el('button', 'alt', miss ? '＋ Add ' + k + ' to the bibliography…' : '✎ Edit entry ' + labels[k]); b.type = 'button'; b.title = miss ? 'Copy it from your library, look it up, or paste its BibLaTeX' : 'Correct this work in the bibliography'; b.onclick = () => { closePop(); opts.editEntry(k, () => relabel(k)); }; er.appendChild(b); });
          p.appendChild(er);
        }
        const row = el('div', 'row'); const ok = el('button', '', 'Apply'), rm = el('button', 'bad', 'Remove'), no = el('button', 'alt', 'Cancel'); row.append(ok, rm, el('span', 'sp'), no); p.appendChild(row);
        ok.onclick = () => { let v = raw.value.trim(); if (!/^\[.*\]$/.test(v) && !/^-?@[^\s;,\[\]]+(?: \[[^\[\]]*\])?$/.test(v)) v = '[' + v.replace(/^\[|\]$/g, '') + ']'; chip.dataset.raw = v; markCite(chip, labels); closePop(); changed(); };
        rm.onclick = () => { chip.remove(); closePop(); changed(); }; no.onclick = closePop; raw.focus();
        return;
      }
      const q = el('input'); q.type = 'text'; q.placeholder = 'Search author, title or key…'; p.appendChild(q);
      const loc = el('input'); loc.type = 'text'; loc.placeholder = 'Pages or section (optional), e.g. 12--14'; loc.style.marginTop = '6px'; p.appendChild(loc);
      const hits = el('div', 'hits'); p.appendChild(hits);
      const row = el('div', 'row'); const no = el('button', 'alt', 'Cancel');
      if (opts.newEntry) {
        const ne = el('button', 'alt', '＋ New bibliography entry…'); ne.type = 'button'; ne.title = 'Add a work that is not in the bibliography yet (look it up by DOI, ISBN or title)';
        ne.onclick = () => opts.newEntry(q.value, async key => {
          try { const r = await opts.search(key); const h = (r || []).find(x => x.key === key); labels[key] = h ? h.label : key; } catch (e) { labels[key] = key; }
          const raw = '[@' + key + (loc.value.trim() ? ', ' + loc.value.trim() : '') + ']';
          const c = el('span', 'rci'); c.contentEditable = 'false'; c.dataset.raw = raw; markCite(c, labels);
          closePop(); insertAtCaret(c);
        });
        row.appendChild(ne);
      }
      row.append(el('span', 'sp'), no); p.appendChild(row); no.onclick = closePop;
      let seq = 0;
      const run = async () => {
        const my = ++seq; let res = [];
        try { res = await opts.search(q.value); } catch (e) { hits.textContent = 'The search did not work.'; return; }
        if (my !== seq) return;
        hits.innerHTML = '';
        if (!res.length) { hits.appendChild(el('div', 'sub', q.value ? 'Nothing found in the bibliography.' : 'Start typing to search.')); return; }
        res.forEach(h => {
          const d = el('div', 'hit'); const b = el('b', '', h.label); d.append(b, document.createTextNode(' '), el('i', '', h.title || ''));
          if (h.lib) { const s = el('span', 'sub', ' — from ' + h.lib + ', added to the bibliography when chosen'); s.style.display = 'block'; d.append(s); }
          d.onclick = async () => {
            if (h.lib && h.adopt) { const ok = await h.adopt(); if (!ok) { hits.textContent = 'It could not be copied into the bibliography.'; return; } }
            labels[h.key] = h.label;
            const raw = '[@' + h.key + (loc.value.trim() ? ', ' + loc.value.trim() : '') + ']';
            const c = el('span', 'rci'); c.contentEditable = 'false'; c.dataset.raw = raw; markCite(c, labels);
            closePop(); insertAtCaret(c);
          };
          hits.appendChild(d);
        });
      };
      let tm; q.oninput = () => { clearTimeout(tm); tm = setTimeout(run, 160); }; q.focus(); run();
    }

    // ---- footnotes
    function newKey() {
      const used = new Set(opts.keys.concat(Object.keys(notes)));
      let n = 1; while (used.has('n' + n)) n++;
      return 'n' + n;
    }
    function newNote() {
      if (mode !== 'rich') return;
      rememberRange();
      const key = newKey();
      notes[key] = { md: '', orig: null, added: true };
      const c = el('span', 'rfn', '✎ note'); c.contentEditable = 'false'; c.dataset.key = key; c.title = 'Click to read or edit this footnote';
      insertAtCaret(c); notePop(c);
    }
    function notePop(chip) {
      const key = chip.dataset.key;
      if (!notes[key]) notes[key] = { md: '', orig: '', added: false, missing: true };
      const p = openPop(chip, 'Footnote');
      const h = el('div'); p.appendChild(h);
      const ed = mount(h, { md: notes[key].md, labels, search: opts.search, editEntry: opts.editEntry, newEntry: opts.newEntry, allowNote: false, compact: true });
      ed.onChange(() => { notes[key].md = ed.getMd(); changed(); });
      setTimeout(() => ed.focus(), 0);
      const row = el('div', 'row'); const done = el('button', '', 'Done'), rm = el('button', 'bad', 'Remove this footnote'); row.append(done, el('span', 'sp'), rm); p.appendChild(row);
      done.onclick = closePop;
      rm.onclick = () => { if (notes[key].added) delete notes[key]; else dropped.add(key); chip.remove(); closePop(); changed(); };
      if (notes[key].missing) p.appendChild(el('div', 'sub', 'This note has no text in the chapter yet. Write it above.'));
    }

    // ---- events
    body.addEventListener('click', e => {
      const f = e.target.closest('.rfn'), c = e.target.closest('.rci'), a = e.target.closest('a');
      if (f) { e.preventDefault(); notePop(f); } else if (c) { e.preventDefault(); citePop(c); } else if (a) { e.preventDefault(); rememberRange(); linkPop(); }
    });
    body.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !opts.multi) { e.preventDefault(); return; }
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey) {
        const k = e.key.toLowerCase();
        if (k === 'b') { e.preventDefault(); toggle(['B', 'STRONG'], () => el('strong')); }
        else if (k === 'i') { e.preventDefault(); toggle(['I', 'EM'], () => el('em')); }
        else if (k === 'k') { e.preventDefault(); linkPop(); }
      }
      if (e.key === 'Escape' && pop) { e.stopPropagation(); closePop(); }
    });
    // macOS's own "smart dashes" turn a typed -- into an em dash (—) inside the page. Pandoc reads -- as an en dash and
    // --- as an em dash, so a dash the Mac put in place of typed hyphens becomes those hyphens again (drawn – or —).
    // A dash typed as a dash (⌥- or ⌥⇧-) is left alone: no hyphens were typed just before it.
    // three full stops typed are drawn as an ellipsis (…) and stay ... in the file, as -- and --- do
    body.addEventListener('input', () => {
      if (mode !== 'rich') return;
      const sel = window.getSelection(); if (!sel.rangeCount) return;
      const r = sel.getRangeAt(0), t = r.startContainer; if (t.nodeType !== 3 || !r.collapsed) return;
      const upto = t.nodeValue.slice(0, r.startOffset);
      if (!/\.\.\.$/.test(upto) || /\.\.\.\.$/.test(upto)) return;
      const mid = t.splitText(upto.length - 3), rest = mid.splitText(3);
      const d = el('span', '', '\u2026'); d.dataset.dash = '...'; d.contentEditable = 'false'; mid.replaceWith(d);
      const nr = document.createRange(); nr.setStart(rest, 0); nr.collapse(true); sel.removeAllRanges(); sel.addRange(nr); changed();
    });
    let hyRun = 0, hyLast = 0;
    body.addEventListener('keydown', e => {
      if (e.key === '-' && !e.altKey && !e.metaKey && !e.ctrlKey) hyRun++;
      else if (!['Shift', 'Alt', 'Meta', 'Control', 'CapsLock'].includes(e.key)) { hyLast = hyRun; hyRun = 0; }
    }, true);
    body.addEventListener('input', () => {
      const n = Math.max(hyRun, hyLast); if (n < 2 || mode !== 'rich') return;
      const sel = window.getSelection(); if (!sel.rangeCount) return;
      const r = sel.getRangeAt(0), t = r.startContainer; if (t.nodeType !== 3) return;
      const upto = t.nodeValue.slice(0, r.startOffset);
      // no smart dashes (Windows, Linux, or turned off): the typed -- shown as – at once, and a third - makes it —
      let pv = t.previousSibling; while (pv && pv.nodeType === 3 && !pv.nodeValue) pv = pv.previousSibling;
      if (/--$/.test(upto) || (/^\u200b?-$/.test(upto) && pv && pv.dataset && pv.dataset.dash === '--')) {
        if (!/--$/.test(upto)) { const p = pv; p.dataset.dash = '---'; p.textContent = '\u2014'; t.nodeValue = t.nodeValue.slice(upto.length); }
        else {
          const start = upto.length - 2, mid = t.splitText(start), rest = mid.splitText(2);
          const d = el('span', '', '\u2013'); d.dataset.dash = '--'; d.contentEditable = 'false'; mid.replaceWith(d);
          const nr = document.createRange(); nr.setStart(rest, 0); nr.collapse(true); sel.removeAllRanges(); sel.addRange(nr); changed(); return;
        }
        const nr = document.createRange(); nr.setStart(t, 0); nr.collapse(true); sel.removeAllRanges(); sel.addRange(nr); changed(); return;
      }
      const i = Math.max(upto.lastIndexOf('\u2014'), upto.lastIndexOf('\u2013'));
      if (i < 0 || upto.length - i > 3) return;
      hyRun = hyLast = 0;
      const after = t.splitText(i), restNode = after.splitText(1), v = n >= 3 ? '---' : '--';
      const d = el('span', '', v === '---' ? '\u2014' : '\u2013'); d.dataset.dash = v; d.contentEditable = 'false';
      after.replaceWith(d);
      const nr = document.createRange(); nr.setStart(restNode, upto.length - i - 1); nr.collapse(true); sel.removeAllRanges(); sel.addRange(nr);
      changed();
    });
    body.addEventListener('paste', e => {
      e.preventDefault();
      const raw = (e.clipboardData || window.clipboardData).getData('text/plain');
      if (opts.multi && /\n\s*\n/.test(raw.trim())) {       // several paragraphs: each becomes its own
        const esc = x => x.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const ps = raw.trim().split(/\n\s*\n/).map(x => esc(x.replace(/\s*\n\s*/g, ' ')));
        document.execCommand('insertHTML', false, ps.map(x => '<p>' + x + '</p>').join(''));
        return;
      }
      const t = raw.replace(/\s*\n\s*/g, ' ');
      document.execCommand('insertText', false, t);
    });
    body.addEventListener('drop', e => e.preventDefault());
    body.addEventListener('input', () => { closePop(); changed(); });
    src.addEventListener('input', () => changed());
    document.addEventListener('mousedown', e => { if (pop && !pop.contains(e.target) && !e.target.closest('.rfn,.rci,.rbar')) closePop(); });

    // ---- start: visual if the text survives the round trip, otherwise source
    const md0 = opts.md || '';
    src.value = md0;
    if (roundTrips(md0)) { showRich(md0); }
    else { mode = 'source'; body.style.display = 'none'; src.style.display = ''; modeBtn.textContent = 'Visual'; bar.querySelectorAll('button[data-fmt]').forEach(b => b.disabled = true);
      msg.style.display = ''; msg.textContent = 'This paragraph uses Markdown that the visual editor does not handle, so it is shown as source text. Nothing is changed unless you edit it.'; }

    return {
      body, bar, box,
      /* the continuous document (Write mode) builds and reads its own blocks with these */
      draw(md, parent) { build(parse(md || ''), parent); fixQuotes(parent); return parent; },
      mdOf(node) { return serialize(read(node)); },
      /* a piece of inline Markdown (a link, a marker) at the caret */
      insertMd(md) { const tmp = document.createElement('span'); build(parse(md), tmp); const nodes = [...tmp.childNodes]; if (!nodes.length) return;
        const w = document.createElement('span'); nodes.forEach(n => w.append(n)); insertAtCaret(w); const last = w.lastChild; w.replaceWith(...w.childNodes);
        const r = document.createRange(); r.setStartAfter(last); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); savedRange = r.cloneRange(); changed(); },
      button: btn, separator: sep, lead, markLang,
      /* the language of the words at the caret ('' when none is marked) */
      langAt() { const r = rangeIn(); if (!r) return ''; let n = r.commonAncestorContainer; n = n.nodeType === 1 ? n : n.parentElement; n = n && n.closest('.rlang:not(.rcls)'); return n && body.contains(n) ? n.dataset.lang || '' : ''; },
      newNote: () => newNote(), citation: () => citePop(null),
      getMd() { return mode === 'rich' ? richMd() : src.value; },
      isRich() { return mode === 'rich'; },
      setMode(m) { if (m === 'source' && mode === 'rich') toSource(); else if (m === 'rich' && mode === 'source') toRich(); },
      onChange(f) { listeners.push(f); },
      focus() { (mode === 'rich' ? body : src).focus({ preventScroll: true }); },
      /* the notes the user touched: {edited:{key:md}, added:[{key,md}], dropped:[key]} (only keys still referenced) */
      notesState() {
        const md = this.getMd(), used = new Set();
        md.replace(/\[\^([^\]\s]+)\]/g, (m, k, i) => { if (!(md[i + m.length] === ':' && (i === 0 || md[i - 1] === '\n'))) used.add(k); return m; });
        const edited = {}, added = [], drop = [];
        Object.keys(notes).forEach(k => {
          const n = notes[k];
          if (!used.has(k)) { if (!n.added) drop.push(k); return; }
          if (n.added) added.push({ key: k, md: n.md });
          else if (n.md !== n.orig) edited[k] = n.md;
        });
        dropped.forEach(k => { if (!used.has(k) && !drop.includes(k)) drop.push(k); });
        return { edited, added, dropped: drop };
      },
    };
  }

  /* RichEd.render(parent, md, labels, fnLabel) --- the same Markdown drawn read-only (the Write page's text between edits):
     notes become a superscript from fnLabel(key), citations their "Author 1999" label, kept-as-is code a quiet chip */
  function render(parent, md, labels, fnLabel) {
    injectCSS();
    labels = labels || {};
    const draw = (nodes, into) => {
      for (const n of nodes) {
        let e;
        switch (n.t) {
          case 'text': into.appendChild(document.createTextNode(n.v)); continue;
          case 'esc': case 'lit': into.appendChild(document.createTextNode(n.v)); continue;
          case 'dash': into.appendChild(document.createTextNode(DASH[n.v] || '–')); continue;
          case 'br': into.appendChild(el('br')); continue;
          case 'em': e = el('em'); draw(n.c, e); break;
          case 'strong': e = el('strong'); draw(n.c, e); break;
          case 'mark': e = el('mark'); draw(n.c, e); break;
          case 'sup': e = el('sup'); draw(n.c, e); break;
          case 'sub': e = el('sub'); draw(n.c, e); break;
          case 'strike': e = el('s'); draw(n.c, e); break;
          case 'lang': e = el('span', 'rlang' + (n.cls ? ' rcls ' + n.cls : '')); if (n.lang) e.lang = n.lang; draw(n.c, e); break;
          case 'link': e = el('a'); e.href = n.url; e.title = n.url; e.target = '_blank'; draw(n.c, e); break;
          case 'ins': case 'del': e = el(n.t, 'sug'); e.title = sugTitle(n); draw(n.c, e); break;
          case 'fn': e = el('sup', 'wfn', fnLabel ? fnLabel(n.key) : '*'); e.dataset.key = n.key; break;
          case 'cite': e = el('span', 'wci'); e.dataset.raw = n.v; markCite(e, labels); break;
          default: if (/^<!--/.test(n.v)) continue;   // a plain comment is not printed
            e = el('span', 'wraw', n.v.length > 40 ? n.v.slice(0, 38) + '…' : n.v); e.title = n.v;
        }
        into.appendChild(e);
      }
    };
    draw(parse(md || ''), parent);
    return parent;
  }

  /* RichEd.popMenu(anchor, items, opts) --- a small menu under a button (Heading ▾, List ▾) or beside a menu row
     (Mark language ▸): items [{label, on, fn, key, off}] or null for a line. Clicks keep the caret where it was. */
  function popMenu(anchor, items, o) {
    o = o || {}; injectCSS();
    document.querySelectorAll('.rmenu' + (o.sub ? '.sub' : '')).forEach(m => m.remove());
    const m = el('div', 'rmenu' + (o.sub ? ' sub' : '')); m.setAttribute('role', 'menu');
    items.forEach(it => {
      if (!it) { m.appendChild(el('hr')); return; }
      if (it.head) { m.appendChild(el('div', 'h', it.head)); return; }
      const b = el('button', it.on ? 'on' : '', it.label); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.disabled = !!it.off;
      if (it.style) b.style.cssText = it.style;
      if (it.key) b.appendChild(el('span', 'k', it.key));
      b.onmousedown = e => e.preventDefault();
      b.onclick = e => { e.stopPropagation(); close(); it.fn && it.fn(); };
      m.appendChild(b);
    });
    document.body.appendChild(m);
    const r = anchor.getBoundingClientRect(), w = m.offsetWidth, h = m.offsetHeight;
    let x = o.sub ? r.right - 2 : r.left, y = o.sub ? r.top - 5 : r.bottom + 4;
    if (x + w > innerWidth - 6) x = o.sub ? r.left - w + 2 : innerWidth - w - 6;
    if (y + h > innerHeight - 6) y = Math.max(6, innerHeight - h - 6);
    m.style.left = x + 'px'; m.style.top = y + 'px';
    function close() { m.remove(); document.removeEventListener('mousedown', out, true); document.removeEventListener('keydown', esc, true); if (o.onClose) o.onClose(); }
    function out(e) { if (!m.contains(e.target) && e.target !== anchor && !anchor.contains(e.target) && !e.target.closest('.rmenu')) close(); }
    function esc(e) { if (e.key === 'Escape') { e.stopPropagation(); close(); } }
    setTimeout(() => { document.addEventListener('mousedown', out, true); document.addEventListener('keydown', esc, true); }, 0);
    m.close = close; return m;
  }

  /* the languages offered by "Mark language ▸": the project's own first (codes), then the usual ones */
  function langItems(codes, cur, mark, ask) {
    const seen = new Set(), out = [];
    (codes || []).concat(['grc', 'la', 'he']).forEach(c => { if (!c || seen.has(c) || /^en/.test(c)) return; seen.add(c); out.push({ label: langName(c), on: cur === c, fn: () => mark(c) }); });
    out.push(null, { label: 'Other language…', fn: ask }, { label: 'None (plain text)', off: !cur, fn: () => mark('') });
    return out;
  }

  const api = { parse, serialize, roundTrips, mount, render, sigOf, icon, headLevel, langName, popMenu, langItems };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.RichEd = api;
  // typed dashes as they print, for text only shown (comments, notes on suggestions); the file keeps --- and --
  api.dashes = t => String(t || '').replace(/(^|[^-!{])(-{2,3})(?![-}>])/g, (m, a, d) => a + (d.length === 3 ? '\u2014' : '\u2013'));
})(typeof window !== 'undefined' ? window : globalThis);
