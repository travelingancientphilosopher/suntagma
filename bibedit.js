/* bibedit.js --- one editor for one bibliography entry, used everywhere (Bibliography page, Read view, cite picker).

   BibEd.config({v, token})                      once per page
   BibEd.modal({key | new:true, chapter, cite, ref, text, onSaved(r)})
   BibEd.mount(host, {same options})             inline (e.g. inside a list row)
   BibEd.parse(raw) / BibEd.ser(b)               text <-> {type,key,fields:[{n,v,k}]}
   BibEd.decode(tex) / BibEd.encodeText(t)       BibLaTeX field text <-> what a reader sees (accents, italics, dashes)

   Three views of one entry:
     Fields     plain and friendly: accents as letters, italics shown as italics (⌘I), one person per line, dashes as
                dashes; nothing of LaTeX to learn. A field written in LaTeX this view cannot show plainly stays read-only
                here (Advanced edits it). Only fields you change are rewritten, the rest is kept exactly as in the file.
     Advanced   every field as BibLaTeX text (what the file holds).
     BibLaTeX   the whole entry as text, to paste or write by hand.
   Above them a lookup bar: a DOI, an ISBN, some words of the author and title, a reference as printed, or a whole
   @type{...} entry. A key that is cited but not in the .bib opens as a new entry for that key, offering a copy from the
   reference libraries (Settings) when one has it. Saving uses the same validated, backed-up path (/bib/save-json). */
(function () {
  const CFG = { v: '', token: '' };
  const TYPES = ['article', 'book', 'mvbook', 'inbook', 'incollection', 'collection', 'mvcollection', 'proceedings', 'inproceedings', 'thesis', 'report', 'online', 'unpublished', 'misc', 'booklet', 'reference', 'inreference'];
  const TYPE_NAMES = { article: 'Journal article', book: 'Book', mvbook: 'Book in several volumes', inbook: 'Part of a book', incollection: 'Chapter in an edited book', collection: 'Edited book', mvcollection: 'Edited book in several volumes', proceedings: 'Conference proceedings', inproceedings: 'Conference paper', thesis: 'Thesis', report: 'Report', online: 'Web page', unpublished: 'Unpublished work', misc: 'Other', booklet: 'Booklet', reference: 'Reference work', inreference: 'Entry in a reference work' };
  const COMMON = ['author', 'editor', 'translator', 'title', 'subtitle', 'shorttitle', 'booktitle', 'maintitle', 'journaltitle', 'date', 'year', 'origdate', 'volume', 'number', 'issue', 'series', 'edition', 'pages', 'publisher', 'location', 'institution', 'type', 'note', 'doi', 'url', 'urldate', 'isbn', 'issn', 'langid', 'keywords', 'annote', 'pagetotal'];
  const NAMES = { author: 'Author', editor: 'Editor', translator: 'Translator', bookauthor: 'Author of the book', title: 'Title', subtitle: 'Subtitle', shorttitle: 'Short title', booktitle: 'Book title', booksubtitle: 'Book subtitle', maintitle: 'Title of the whole work', journaltitle: 'Journal', journal: 'Journal', date: 'Date', year: 'Year', origdate: 'First published', volume: 'Volume', number: 'Number', issue: 'Issue', series: 'Series', edition: 'Edition', pages: 'Pages', publisher: 'Publisher', location: 'Place', address: 'Place', institution: 'Institution', school: 'University', type: 'Kind', note: 'Note', addendum: 'Addendum', doi: 'DOI', url: 'Web address', urldate: 'Visited', isbn: 'ISBN', issn: 'ISSN', langid: 'Language', keywords: 'Keywords', annote: 'Private note', pagetotal: 'Number of pages', eventtitle: 'Conference', howpublished: 'How published', titleaddon: 'After the title' };
  NAMES.volumes = NAMES.volumes || 'Number of volumes'; NAMES.organization = NAMES.organization || 'Organisation';
  // The Fields view shows what this kind of work needs, filled in or not (an empty one is simply left out of the file);
  // other fields the entry has follow, and the rest are in Advanced
  const ESSENTIAL = {
    article: ['author', 'title', 'journaltitle', 'volume', 'number', 'date', 'pages', 'doi'],
    book: ['author', 'title', 'editor', 'translator', 'edition', 'series', 'location', 'publisher', 'date'],
    mvbook: ['author', 'title', 'editor', 'volumes', 'series', 'location', 'publisher', 'date'],
    inbook: ['author', 'title', 'booktitle', 'bookauthor', 'editor', 'location', 'publisher', 'date', 'pages'],
    incollection: ['author', 'title', 'editor', 'booktitle', 'series', 'location', 'publisher', 'date', 'pages'],
    collection: ['editor', 'title', 'series', 'location', 'publisher', 'date'],
    mvcollection: ['editor', 'title', 'volumes', 'series', 'location', 'publisher', 'date'],
    proceedings: ['editor', 'title', 'eventtitle', 'location', 'publisher', 'date'],
    inproceedings: ['author', 'title', 'editor', 'booktitle', 'location', 'publisher', 'date', 'pages'],
    thesis: ['author', 'title', 'type', 'institution', 'location', 'date'],
    report: ['author', 'title', 'type', 'number', 'institution', 'location', 'date'],
    online: ['author', 'title', 'organization', 'date', 'url', 'urldate'],
    unpublished: ['author', 'title', 'howpublished', 'note', 'date'],
    misc: ['author', 'title', 'howpublished', 'date', 'note'],
    booklet: ['author', 'title', 'howpublished', 'location', 'date'],
    reference: ['editor', 'title', 'edition', 'location', 'publisher', 'date'],
    inreference: ['author', 'title', 'editor', 'booktitle', 'location', 'publisher', 'date', 'pages']
  };
  const essentials = t => ESSENTIAL[String(t || '').toLowerCase()] || ['author', 'title', 'date'];
  const LONG = new Set(['title', 'subtitle', 'booktitle', 'maintitle', 'note', 'annote', 'keywords', 'abstract', 'author', 'editor', 'translator']);
  const PROTECT = new Set(['title', 'subtitle', 'booktitle', 'maintitle', 'shorttitle', 'series']);
  const PEOPLE = new Set(['author', 'editor', 'translator', 'bookauthor', 'editora', 'editorb', 'editorc', 'commentator', 'annotator', 'introduction', 'foreword', 'afterword', 'holder']);
  const RICH = new Set(['title', 'subtitle', 'booktitle', 'booksubtitle', 'maintitle', 'mainsubtitle', 'shorttitle', 'series', 'journaltitle', 'journal', 'journalsubtitle', 'eventtitle', 'note', 'addendum', 'howpublished', 'titleaddon', 'origtitle', 'reprinttitle']);
  const VERB = new Set(['doi', 'url', 'urldate', 'date', 'year', 'origdate', 'eventdate', 'isbn', 'issn', 'eprint', 'eprinttype', 'file', 'langid', 'keywords', 'crossref', 'xref', 'ids', 'related', 'entryset', 'pagetotal', 'volume', 'number', 'issue', 'edition', 'annote', 'abstract']);
  const HINT = {
    author: 'Separate people with “and”: Marlow, Theresa and Park, Ji-Yeon',
    editor: 'Separate people with “and”', title: 'Protect capitals with double braces: A {{History}} of {{Philosophy}}',
    pages: 'Use -- between numbers: 120--145', date: 'YYYY or YYYY-MM-DD', year: 'Four digits, e.g. 1999 (add a letter for 1999a only in the key)',
    doi: 'Just 10.xxxx/…, without https://doi.org/', isbn: 'With or without hyphens', url: 'Starts with https://', journaltitle: 'Full journal name', location: 'Place of publication'
  };
  const SHINT = {
    author: 'One person per line: Surname, Given names. A body or institution in braces: {British Academy}',
    editor: 'One person per line: Surname, Given names', translator: 'One person per line: Surname, Given names',
    title: 'As it should print, with its accents. Select words and press ⌘I for italics, or right-click for bold, small capitals and plain text', booktitle: 'The title of the book the chapter is in',
    pages: 'For example 120–45', date: 'A year, or a full date such as 2016-05-01; several years: 1882/1895', year: 'For example 2016',
    doi: 'For example 10.1017/abc123 (a whole doi.org link is fine too)', url: 'The full address, starting https://', journaltitle: 'The journal’s full name',
    location: 'Where it was published, e.g. Oxford', urldate: 'When you looked at it: 2026-12-16', origdate: 'Year of the first edition'
  };
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const kindOf = n => { n = n.toLowerCase(); return PEOPLE.has(n) ? 'people' : n === 'pages' ? 'pages' : RICH.has(n) ? 'rich' : VERB.has(n) ? 'verb' : 'text'; };

  // ---- BibLaTeX text <-> what a reader sees ----------------------------------------------------------------------
  const ACC = { "'": '́', '`': '̀', '^': '̂', '"': '̈', '~': '̃', '=': '̄', '.': '̇', u: '̆', v: '̌', H: '̋', c: '̧', k: '̨', r: '̊', d: '̣', b: '̱' };
  const LET = { aa: 'å', AA: 'Å', o: 'ø', O: 'Ø', ss: 'ß', ae: 'æ', AE: 'Æ', oe: 'œ', OE: 'Œ', l: 'ł', L: 'Ł', i: 'ı', j: 'ȷ', dh: 'ð', DH: 'Ð', th: 'þ', TH: 'Þ', ng: 'ŋ', NG: 'Ŋ', textendash: '–', textemdash: '—', ldots: '…', dots: '…', textellipsis: '…', S: '§', P: '¶', textquoteleft: '‘', textquoteright: '’', textquotedblleft: '“', textquotedblright: '”', guillemotleft: '«', guillemotright: '»', textdegree: '°', dag: '†', ddag: '‡', copyright: '©', textbackslash: '\\' };
  const ITAL = new Set(['emph', 'textit', 'mkbibemph', 'textsl', 'mkbibitalic']), BOLD = new Set(['textbf', 'mkbibbold']), SC = new Set(['textsc']);
  /* decode(tex) -> {html, ok, braced}: html shows accents as letters and \emph{..} as <i>; ok is false when something
     (maths, an unknown command, unbalanced braces) cannot be shown plainly; braced: capitals were protected with { } */
  function decode(s) {
    s = String(s == null ? '' : s); let ok = true, braced = false, i = 0;
    const accent = (cmd, base) => ((base === '\\i' || base === 'ı') ? 'i' : base === '\\j' ? 'j' : base) + ACC[cmd];
    function arg() {                                   // what an accent applies to: {e}, e, \i
      while (s[i] === ' ') i++;
      if (s[i] === '{') { const m = /^\{(\\[ij]|[A-Za-z])\}/.exec(s.slice(i)); if (m) { i += m[0].length; return m[1]; } return null; }
      if (s[i] === '\\' && /[ij]/.test(s[i + 1] || '') && !/[A-Za-z]/.test(s[i + 2] || '')) { i += 2; return '\\' + s[i - 1]; }
      if (/[A-Za-z]/.test(s[i] || '')) return s[i++];
      return null;
    }
    function group(depth) {
      let out = '';
      while (i < s.length) {
        const c = s[i];
        if (c === '}') { i++; if (depth) return out; ok = false; continue; }
        if (c === '{') {
          i++;
          const m = /^\\(it|em|itshape|sl|bf|bfseries|sc|scshape)(?![A-Za-z])\s*/.exec(s.slice(i));
          if (m) { i += m[0].length; const h = group(depth + 1); out += /^b/.test(m[1]) ? '<b>' + h + '</b>' : /^sc/.test(m[1]) ? '<span class=sc>' + h + '</span>' : '<i>' + h + '</i>'; continue; }
          if (s[i] !== '\\') braced = true;            // {\'e} and {\o} are spellings of a letter, not protection
          out += group(depth + 1); continue;
        }
        if (c === '\\') {
          const nx = s[i + 1] || '';
          if (ACC[nx] && !/[A-Za-z]/.test(nx)) { i += 2; const b = arg(); if (b == null) { ok = false; continue; } out += esc(accent(nx, b).normalize('NFC')); continue; }
          if (nx && '&%$#_{}'.includes(nx)) { out += esc(nx); i += 2; continue; }
          if (nx && ',;:! '.includes(nx)) { out += ' '; i += 2; continue; }
          const m = /^[A-Za-z]+/.exec(s.slice(i + 1));
          if (!m) { ok = false; out += esc(c); i++; continue; }
          const name = m[0]; i += 1 + name.length;
          if (ACC[name]) { const b = arg(); if (b != null) { out += esc(accent(name, b).normalize('NFC')); continue; } ok = false; out += esc('\\' + name); continue; }
          if (LET[name] != null) { if (s.startsWith('{}', i)) i += 2; else if (s[i] === ' ') i++; out += esc(LET[name]); continue; }
          if (ITAL.has(name) || BOLD.has(name) || SC.has(name)) { while (s[i] === ' ') i++; if (s[i] !== '{') { ok = false; continue; } i++; const h = group(depth + 1); out += ITAL.has(name) ? '<i>' + h + '</i>' : SC.has(name) ? '<span class=sc>' + h + '</span>' : '<b>' + h + '</b>'; continue; }
          ok = false; out += esc('\\' + name); continue;
        }
        if (c === '$') ok = false;
        if (s.startsWith('---', i)) { out += '—'; i += 3; continue; }
        if (s.startsWith('--', i)) { out += '–'; i += 2; continue; }
        if (c === '~') { out += ' '; i++; continue; }
        out += esc(c); i++;
      }
      if (depth) ok = false;
      return out;
    }
    const html = group(0);
    return { html, ok, braced };
  }
  const unhtml = h => String(h).replace(/<[^>]+>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&');
  // typed text -> BibLaTeX: specials escaped, dashes and no-break spaces in their LaTeX spelling; accents stay letters (biber reads UTF-8)
  const encodeText = t => String(t).replace(/[\\&%$#_{}]/g, c => c === '\\' ? '\\textbackslash{}' : '\\' + c).replace(/—/g, '---').replace(/–/g, '--').replace(/ /g, '~').replace(/​/g, '');
  // runs of capitalised words in {{ }} so the citation style cannot lower-case them (not the first word, nor after a colon)
  const SMALL = new Set('a an and as at but by for from in into of on or the to with vs de la le'.split(' '));
  function protectRun(t, st) {
    const out = []; let run = [], pre = '';
    const flush = () => { if (run.length) { out.push(pre + '{{' + run.join(' ') + '}}'); run = []; pre = ''; } };
    for (const w of t.split(' ')) {
      const core = w.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
      const cap = core && /\p{Lu}/u.test(core[0]) && !SMALL.has(core.toLowerCase()) && !st.start && !/[{}\\]/.test(w);
      if (cap) {
        const m = /^([^\p{L}\p{N}]*)(.*?)([^\p{L}\p{N}]*)$/u.exec(w); let mid = m[2], trail = m[3];
        if (m[1]) { flush(); pre = m[1]; }
        if (/^[’']/.test(trail)) { mid += trail[0]; trail = trail.slice(1); }
        if (trail === '.' && mid.length <= 2) { mid += '.'; trail = ''; }      // an initial: "V. Hladký" stays one run
        run.push(mid); if (trail) { flush(); out[out.length - 1] += trail; }
      } else { flush(); out.push(w); }
      if (w) st.start = /:$/.test(w);
    }
    flush(); return out.join(' ');
  }
  function protect(t) { if (t.includes('{{')) return t; return protectRun(t, { start: true }); }
  // a rich field (contenteditable) -> BibLaTeX
  function encodeRich(node, prot, st) {
    let out = '';
    node.childNodes.forEach(ch => {
      if (ch.nodeType === 3) { const t = encodeText(ch.nodeValue); out += prot ? protectRun(t, st) : t; return; }
      if (ch.nodeType !== 1) return;
      const tg = ch.tagName; if (tg === 'BR') { out += ' '; return; }
      const inner = encodeRich(ch, prot, st), fs = ch.style || {};
      if (!inner.trim()) { out += inner; return; }
      if (tg === 'I' || tg === 'EM' || fs.fontStyle === 'italic') out += '\\emph{' + inner + '}';
      else if (tg === 'B' || tg === 'STRONG' || /bold|[6-9]00/.test(fs.fontWeight || '')) out += '\\textbf{' + inner + '}';
      else if ((ch.classList && ch.classList.contains('sc')) || fs.fontVariant === 'small-caps') out += '\\textsc{' + inner + '}';
      else out += inner + (tg === 'DIV' || tg === 'P' ? ' ' : '');
    });
    return out;
  }
  // people: "A and B" at brace depth 0
  function splitPeople(raw) {
    const out = []; let d = 0, last = 0;
    for (let i = 0; i < raw.length; i++) {
      const c = raw[i];
      if (c === '{') d++; else if (c === '}') d--;
      else if (!d && /\s/.test(c)) { const m = /^\s+and\s+/.exec(raw.slice(i)); if (m) { out.push(raw.slice(last, i)); i += m[0].length - 1; last = i + 1; } }
    }
    out.push(raw.slice(last)); return out.map(x => x.trim()).filter(Boolean);
  }
  const wrapped = p => { if (!/^\{[\s\S]*\}$/.test(p)) return false; let d = 0; for (let i = 0; i < p.length; i++) { if (p[i] === '{') d++; else if (p[i] === '}') { d--; if (!d && i < p.length - 1) return false; } } return true; };
  // {lines, inst, ok}: one person per line; a body or institution keeps its braces so it is not read as Surname, Given
  function decodePeople(raw) {
    let ok = true; const inst = new Set();
    const lines = splitPeople(raw).map(p => {
      if (/(^|,)\s*(family|given|prefix)\s*=/.test(p)) ok = false;
      const w = wrapped(p), d = decode(w ? p.replace(/^\{+|\}+$/g, '') : p);
      if (!d.ok || /<[ib]>/.test(d.html)) ok = false;
      const t = unhtml(d.html); if (w) inst.add(t); return w ? '{' + t + '}' : t;
    });
    return { text: lines.join('\n'), ok };
  }
  function encodePeople(text) {
    return text.split('\n').map(l => l.trim()).filter(Boolean).map(l => wrapped(l) ? '{' + encodeText(l.replace(/^\{+|\}+$/g, '')) + '}' : encodeText(l)).join(' and ');
  }
  const encodePages = t => String(t).trim().replace(/\s*[-–—]+\s*/g, '--');

  const CSS = `
.be-ov{position:fixed;inset:0;background:rgba(30,30,30,.45);z-index:300;display:flex;align-items:flex-start;justify-content:center;overflow:auto;padding:36px 12px}
.be-box,.be-in{font:14px/1.45 system-ui,-apple-system,sans-serif;color:#25282B}
.be-box{background:#fff;border-radius:12px;width:min(760px,100%);padding:20px 24px;box-shadow:0 12px 40px rgba(0,0,0,.28)}
.be-in{background:#FBFAF6;border:1px solid #D7D0BE;border-radius:10px;padding:14px 18px;margin:6px 0 10px}
.be h2{font:600 19px/1.3 Georgia,serif;margin:0 0 2px}.be .sub{color:#5B636B;margin:0 0 10px}
.be .mono{font-family:ui-monospace,Menlo,monospace}
.be input,.be textarea,.be select{font:inherit;border:1px solid #CFC8B8;border-radius:6px;padding:5px 8px;background:#fff;box-sizing:border-box;max-width:100%}
.be textarea{width:100%;resize:vertical}.be textarea.src{font:13px/1.5 ui-monospace,Menlo,monospace;min-height:240px}
.be .fg{display:grid;grid-template-columns:130px 1fr 26px;gap:6px 10px;align-items:start;margin-top:8px}
.be .fgsep{grid-column:1/-1;margin:10px 0 0;padding-top:8px;border-top:1px solid #E6E1D6;font-size:12px;color:#6B7178;text-transform:uppercase;letter-spacing:.04em}
.be .fg label{padding-top:6px;color:#4A4F55;font-weight:600;font-size:13px}.be .fg input{width:100%}
.be .fg.adv label{font-family:ui-monospace,Menlo,monospace;font-weight:500}
.be .fg .hint{grid-column:2/3;color:#7A8088;font-size:12px;margin:-3px 0 2px}
.be .fg .hint label{font-weight:400;padding:0;color:#5B636B;font-size:12px;cursor:pointer}.be .fg .hint input{width:auto;margin:0 4px 0 0;vertical-align:-1px}
.be .ri{border:1px solid #CFC8B8;border-radius:6px;padding:5px 8px;background:#fff;min-height:1.45em;outline:none;font:15px/1.45 Georgia,serif;white-space:pre-wrap;word-break:break-word}
.be .ri .sc{font-variant:small-caps}.be-fm{position:fixed;z-index:10001;background:#fff;border:1px solid #CFC8B8;border-radius:8px;box-shadow:0 6px 24px rgba(0,0,0,.14);padding:4px;min-width:170px;font:13px/1.3 -apple-system,system-ui,sans-serif}.be-fm button{display:flex;justify-content:space-between;gap:16px;width:100%;border:0;background:none;padding:6px 10px;border-radius:5px;text-align:left;cursor:pointer;color:#1B2228;font:inherit}.be-fm button:hover{background:#E8F0F3}.be-fm kbd{color:#8A9096;font:inherit}.be-fm hr{border:0;border-top:1px solid #EEE9DF;margin:4px 0}
.be .ri:focus,.be input:focus,.be textarea:focus,.be select:focus{border-color:#1F5C73;box-shadow:0 0 0 3px rgba(31,92,115,.15);outline:none}
.be .rawv{border:1px dashed #CFC8B8;border-radius:6px;padding:5px 8px;background:#FAF8F3;color:#5B636B;font-size:12.5px;word-break:break-word}
.be .x{border:0;background:none;color:#A33B0E;font-size:18px;cursor:pointer;padding:0;opacity:.55}.be .x:hover{opacity:1}
.be .tabs{display:inline-flex;gap:0;margin:12px 0 4px;background:#EFEBE2;border-radius:7px;padding:2px}.be .tabs button{font:13px system-ui;color:#25282B;border:0;background:none;border-radius:5px;padding:3px 12px;cursor:pointer}.be .tabs button.on{background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.12);font-weight:600}
.be .look{display:flex;gap:8px;margin:10px 0 4px;flex-wrap:wrap}.be .look input{flex:1;min-width:240px}
.be .btn{font:14px system-ui;border:0;background:#1F5C73;color:#fff;border-radius:7px;padding:6px 14px;cursor:pointer}.be .btn.alt{background:#fff;color:#1F5C73;border:1px solid #1F5C73}.be .btn.sm{padding:2px 9px;font-size:12.5px}
.be .btn:disabled{opacity:.38;cursor:default}
.be .foot{display:flex;gap:10px;align-items:center;margin-top:14px;flex-wrap:wrap}.be .sp{flex:1}
.be .cand{border:1px solid #E1DACA;border-radius:8px;padding:7px 10px;margin:6px 0;display:flex;gap:10px;justify-content:space-between;align-items:center;background:#fff}
.be .cand.lib{background:#F3F8F4;border-color:#BFD9C5}
.be .cand small{color:#7A8088}
.be .prev{margin-top:10px;padding:8px 12px;background:#FAF8F3;border-radius:8px;font:15px/1.5 Georgia,serif;text-indent:-1.7em;padding-left:2.4em}
.be .err{color:#A33B0E}.be .okm{color:#1B6B30}.be .issues{margin:8px 0;padding:6px 12px;background:#FBF0D3;border-radius:8px;color:#6B4E08;font-size:13px}
.be .issues.bad{background:#F8E0D6;color:#7A2A0A}
.be details.help{margin:12px 0 0;font-size:13px;color:#3B4147}.be details.help summary{cursor:pointer;color:#1F5C73;font-weight:600}
.be details.help code{background:#F1EEE5;padding:0 4px;border-radius:3px}.be details.help li{margin:3px 0}
.be .keyrow{display:flex;gap:8px;align-items:center;margin:6px 0}.be .keyrow input{width:240px}.be .keyrow label{color:#4A4F55;font-weight:600;font-size:13px}.be .keyrow .hint{color:#8A5A12;font-size:12px;margin:0}.be .keyrow .rc{display:inline-flex;gap:4px;align-items:center;color:#1B2228;margin-left:4px}
`;

  function css() {
    if (document.getElementById('be-css')) return;
    const s = document.createElement('style'); s.id = 'be-css'; s.textContent = CSS; document.head.appendChild(s);
  }

  function parse(raw) {
    const m = raw.match(/^\s*@(\w+)\s*[{(]\s*([^,\s]*)\s*,/); if (!m) return null;
    let i = m[0].length; const f = [], s = raw;
    while (i < s.length) {
      while (i < s.length && /[\s,]/.test(s[i])) i++;
      if (s[i] === '}' || s[i] === ')' || i >= s.length) break;
      const nm = /^[\w:-]+/.exec(s.slice(i)); if (!nm) break; i += nm[0].length;
      while (/\s/.test(s[i])) i++; if (s[i] !== '=') break; i++; while (/\s/.test(s[i])) i++;
      let val, kind;
      if (s[i] === '{') { let d = 0, j = i; for (; j < s.length; j++) { if (s[j] === '{' && s[j - 1] !== '\\') d++; else if (s[j] === '}' && s[j - 1] !== '\\') { d--; if (!d) break } } val = s.slice(i + 1, j); i = j + 1; kind = 'b' }
      else if (s[i] === '"') { let j = i + 1; while (j < s.length && !(s[j] === '"' && s[j - 1] !== '\\')) j++; val = s.slice(i + 1, j); i = j + 1; kind = 'q' }
      else { const t = /^[^,}\s]+/.exec(s.slice(i)); val = t ? t[0] : ''; i += val.length; kind = 'r' }
      f.push({ n: nm[0], v: val, k: kind });
    }
    return { type: m[1].toLowerCase(), key: m[2], fields: f };
  }
  const ser = b => '@' + b.type + '{' + b.key + ',\n' + b.fields.filter(f => f.v !== '').map(f => '  ' + f.n + ' = ' + (f.k === 'r' ? f.v : f.k === 'q' ? '"' + f.v + '"' : '{' + f.v + '}') + ',\n').join('') + '}';

  async function post(url, data) {
    const r = await fetch(url + '?v=' + encodeURIComponent(CFG.v), { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams(Object.assign({ token: CFG.token }, data)) });
    return r.json();
  }
  async function get(url) { const r = await fetch(url + (url.includes('?') ? '&' : '?') + 'v=' + encodeURIComponent(CFG.v)); return r.json() }

  const HELP = `<details class=help><summary>BibLaTeX tips (Advanced and BibLaTeX views)</summary><ul>
<li><b>Capital letters</b> the style might lower-case go in double braces: <code>A {{History}} of {{Philosophy}}</code>. “Protect capitals” does it for you; in Fields, “Keep capitals as typed”.</li>
<li><b>Accents</b> can be typed as letters (é, ö, ł); <code>Lind{\\'e}n</code> works too. <b>Italics</b>: <code>\\emph{Republic}</code>.</li>
<li><b>People</b>: <code>Surname, Given</code>, several joined by <code>and</code>: <code>Marlow, Theresa and Park, Ji-Yeon</code>. A body or institution in double braces: <code>{{Oxford University Press}}</code>.</li>
<li><b>Pages</b> with two hyphens: <code>120--145</code>. <b>&amp;</b> must be written <code>\\&amp;</code>.</li>
<li><b>DOI</b>: only <code>10.xxxx/…</code>. <b>Dates</b>: <code>year = {1999}</code> or <code>date = {1999-05-01}</code>.</li>
<li><b>Chapter in a book</b>: type <code>incollection</code> with <code>booktitle</code> and <code>editor</code>. <b>Article</b>: <code>journaltitle</code>, <code>volume</code>, <code>number</code>.</li>
<li>An old edition: <code>origdate</code> for the first publication. A translator: <code>translator</code>.</li><li>A work published over several years: <code>date = {1882/1895}</code> (a slash, not a dash, and in <code>date</code>, not <code>year</code>); citations show 1882–1895.</li></ul></details>`;

  // right-click in a rich field (title etc.): italics, bold, small capitals, plain text
  function fmtMenu(e, el) {
    const sel = getSelection(); if (!sel.rangeCount || !el.contains(sel.anchorNode)) return;
    e.preventDefault(); document.querySelectorAll('.be-fm').forEach(m => m.remove());
    const r0 = sel.getRangeAt(0).cloneRange(), m = document.createElement('div'); m.className = 'be-fm'; m.setAttribute('role', 'menu');
    const close = () => { m.remove(); document.removeEventListener('mousedown', out, true); document.removeEventListener('keydown', esc1, true) };
    const out = ev => { if (!m.contains(ev.target)) close() }, esc1 = ev => { if (ev.key === 'Escape') { ev.preventDefault(); close() } };
    const back = () => { el.focus({ preventScroll: true }); const s = getSelection(); s.removeAllRanges(); s.addRange(r0) };
    const scOf = n => { n = n && (n.nodeType === 1 ? n : n.parentElement); return n && n.closest ? n.closest('.sc') : null };
    const items = [['Italic', '⌘I', () => document.execCommand('italic')], ['Bold', '⌘B', () => document.execCommand('bold')],
      ['Small capitals', '', () => { const r = getSelection().getRangeAt(0), sc = scOf(r.commonAncestorContainer);
        if (sc && el.contains(sc)) { sc.replaceWith(...sc.childNodes); return } if (r.collapsed) return;
        const sp = document.createElement('span'); sp.className = 'sc'; sp.append(r.extractContents()); r.insertNode(sp); r.selectNodeContents(sp) }],
      null, ['Plain text', '', () => { const r = getSelection().getRangeAt(0); if (r.collapsed) return; const t = document.createTextNode(r.toString()); r.deleteContents(); r.insertNode(t);
        let p = t.parentElement; while (p && p !== el && el.contains(p)) { const q = p.parentElement; if (/^(I|EM|B|STRONG)$/.test(p.tagName) || p.classList.contains('sc')) { const a = p.cloneNode(false), b2 = p.cloneNode(false); let n = p.firstChild; while (n && n !== t) { const x = n.nextSibling; a.append(n); n = x } n = t.nextSibling; while (n) { const x = n.nextSibling; b2.append(n); n = x } if (a.textContent) p.before(a); p.before(t); if (b2.textContent) p.after(b2); p.remove() } p = t.parentElement === q ? q : t.parentElement }
        const rr = document.createRange(); rr.selectNodeContents(t); const s = getSelection(); s.removeAllRanges(); s.addRange(rr) }]];
    items.forEach(it => { if (!it) { m.append(document.createElement('hr')); return }
      const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.innerHTML = '<span>' + it[0] + '</span><kbd>' + it[1] + '</kbd>';
      b.onmousedown = ev => ev.preventDefault(); b.onclick = () => { close(); back(); it[2](); el.oninput && el.oninput() }; m.append(b) });
    document.body.append(m); const w = m.offsetWidth, h = m.offsetHeight;
    m.style.left = Math.min(e.clientX, innerWidth - w - 8) + 'px'; m.style.top = Math.min(e.clientY, innerHeight - h - 8) + 'px';
    setTimeout(() => { document.addEventListener('mousedown', out, true); document.addEventListener('keydown', esc1, true) }, 0);
  }
  function build(host, o) {
    css();
    let isNew = !!o.new, missing = false;
    let B = null, md5 = '', auto = false, replace = '', bibName = 'the bibliography', recite = true;
    let mode = (() => { try { return localStorage.getItem('ve-bibmode') === 'adv' ? 'adv' : 'fields'; } catch (e) { return 'fields'; } })();
    const ST = new WeakMap();                          // field -> {kind, prot} for the Fields view
    const root = host;
    const $ = s => root.querySelector(s);
    function shell() {
      root.innerHTML = '<div class=be><h2 id=be-h>' + (isNew ? 'New entry' : 'Edit entry') + '</h2><p class=sub id=be-sub></p>' +
        '<div class=look><input id=be-q placeholder="Paste a reference as printed, its BibLaTeX, or a DOI, ISBN, or author and title" value="' + esc(o.q || o.ref || '') + '"><button type=button class="btn alt" id=be-find>Look up</button>' + (isNew ? '<button type=button class="btn alt" id=be-draft title="Turn a reference typed in the usual way into an entry">From typed reference</button>' : '') + '</div>' +
        '<div id=be-cands></div><div id=be-body></div><div id=be-issues></div>' + HELP + '<div id=be-pv></div>' +
        '<div class=foot><span id=be-msg></span><span class=sp></span><label id=be-verwrap style="display:none"><input type=checkbox id=be-ver> checked against the source (drop the AUTO-GENERATED flag)</label>' +
        '<button type=button class="btn alt" id=be-prev disabled title="How it will print in the bibliography">Preview</button><button type=button class="btn alt" id=be-cancel>Cancel</button><button type=button class=btn id=be-save disabled>Save</button></div></div>';
      root.querySelector('.be').dataset.ready = '1';
      $('#be-cancel').onclick = () => o.onClose && o.onClose();       // wired before anything is loaded, so it always works
    }
    const hasContent = () => !!B && B.fields.some(f => String(f.v).trim());
    function buttons() {
      const on = hasContent();
      $('#be-prev').disabled = !on; $('#be-save').disabled = !on;
      $('#be-save').textContent = 'Save to ' + bibName;
    }
    const sync = () => { const t = $('#be-src'); if (t && mode === 'src') { const nb = parse(t.value); if (nb) B = nb } const k = $('#be-key'); if (k && B) B.key = k.value.trim() };

    // ---- the Fields view: one field
    function fieldState(f) {
      let st = ST.get(f); if (st) return st;
      const kind = kindOf(f.n);
      st = { kind, ok: true, prot: PROTECT.has(f.n.toLowerCase()) };
      if (kind === 'people') { const d = decodePeople(f.v); st.ok = d.ok; st.text = d.text; }
      else if (kind === 'verb') st.text = f.v;
      else { const d = decode(f.v); st.ok = d.ok && (kind === 'rich' || !/<[ib]>/.test(d.html)); st.html = d.html; st.text = unhtml(d.html); if (f.v.trim()) st.prot = st.prot && d.braced; }
      ST.set(f, st); return st;
    }
    function encodeField(f, elm) {
      const st = fieldState(f);
      if (st.kind === 'rich') return encodeRich(elm, st.prot, { start: true }).replace(/\s+/g, ' ').trim();
      if (st.kind === 'people') return encodePeople(elm.value);
      if (st.kind === 'pages') return encodePages(elm.value);
      if (st.kind === 'verb') { let v = elm.value.trim(); if (f.n.toLowerCase() === 'doi') v = v.replace(/^(https?:\/\/(dx\.)?doi\.org\/|doi:\s*)/i, ''); return v; }
      return encodeText(elm.value.trim());
    }
    function simpleRow(f, i) {
      const n = f.n.toLowerCase(), st = fieldState(f), name = NAMES[n] || f.n;
      let ctl;
      if (!st.ok) ctl = '<div class="rawv mono" title="Edit it in Advanced">' + esc(f.v) + '</div>';
      else if (st.kind === 'rich') ctl = '<div class=ri contenteditable=true spellcheck=true data-s="' + i + '">' + st.html + '</div>';
      else if (st.kind === 'people') ctl = '<textarea data-s="' + i + '" rows="' + Math.max(1, Math.min(6, st.text.split('\n').length)) + '" spellcheck=false>' + esc(st.text) + '</textarea>';
      else ctl = '<input data-s="' + i + '" value="' + esc(st.text) + '"' + (st.kind === 'verb' ? ' spellcheck=false' : '') + (f.ghost && !f.v ? ' placeholder="not filled in"' : '') + '>';
      let hint = !st.ok ? 'Written in LaTeX this view cannot show plainly. <a href="#" data-adv>Edit it in Advanced</a>' : esc(SHINT[n] || '');
      if (st.ok && PROTECT.has(n)) hint += (hint ? ' · ' : '') + '<label title="Puts {{ }} around capitalised words so the citation style cannot lower-case them"><input type=checkbox data-k="' + i + '"' + (st.prot ? ' checked' : '') + '>Keep capitals as typed</label>';
      return '<label>' + esc(name) + '</label>' + ctl + '<button type=button class=x data-d="' + i + '" title="Remove this field">&times;</button>' +
        (hint ? '<span></span><div class=hint>' + hint + '</div><span></span>' : '');
    }
    function drawBody() {
      if (!B) return;
      const used = new Set(B.fields.map(f => f.n.toLowerCase()));
      const keyrow = '<div class=keyrow><label for=be-key>Key</label><input id=be-key class=mono value="' + esc(B.key) + '"' + (isNew ? (missing ? ' title="The key the text cites; keep it so the citation finds this entry"' : '') : ' title="What the text cites. Changing it renames the entry; citations of the old key then need changing too"') + '><div id=be-keynote class=hint></div></div>';
      const tabs = '<div class=tabs role=tablist><button type=button data-m=fields class="' + (mode === 'fields' ? 'on' : '') + '">Fields</button><button type=button data-m=adv class="' + (mode === 'adv' ? 'on' : '') + '" title="Every field as BibLaTeX, as the file holds it">Advanced</button><button type=button data-m=src class="' + (mode === 'src' ? 'on' : '') + '" title="The whole entry as BibLaTeX text: paste or write one by hand">BibLaTeX</button></div>';
      const typeSel = '<select id=be-type>' + TYPES.concat(TYPES.includes(B.type) ? [] : [B.type]).map(t => '<option value="' + t + '"' + (t === B.type ? ' selected' : '') + '>' + esc(mode === 'fields' ? (TYPE_NAMES[t] || t) : t) + '</option>').join('') + '</select><span></span>';
      const addSel = '<label>Add a field</label><select id=be-add><option value="">choose…</option>' + COMMON.filter(x => !used.has(x)).map(x => '<option value="' + x + '">' + esc(mode === 'fields' ? (NAMES[x] || x) : x) + '</option>').join('') + '</select><span></span>';
      let inner;
      if (mode !== 'fields') B.fields = B.fields.filter(f => f.v !== '' || f.add);   // empty slots belong to the Fields view
      if (mode === 'fields') {
        const ess = essentials(B.type), has = n => B.fields.some(f => f.n.toLowerCase() === n && (f.v !== '' || f.ghost || f.add));
        B.fields = B.fields.filter(f => f.v !== '' || f.add || (f.ghost && ess.includes(f.n.toLowerCase())));    // empty slots of another kind of work go
        ess.forEach(n => { if (!has(n) && !(n === 'date' && has('year'))) B.fields.push({ n, v: '', k: 'b', ghost: true }) });
        const rank = f => { const r = ess.indexOf(f.n.toLowerCase()); return r < 0 ? (f.n.toLowerCase() === 'year' ? ess.indexOf('date') : -1) : r; };
        const idx = B.fields.map((f, i) => i), main = idx.filter(i => rank(B.fields[i]) >= 0).sort((x, y) => rank(B.fields[x]) - rank(B.fields[y]) || x - y),
          rest = idx.filter(i => rank(B.fields[i]) < 0);
        inner = '<div class="fg simple"><label>Kind of work</label>' + typeSel + main.map(i => simpleRow(B.fields[i], i)).join('') +
          (rest.length ? '<div class=fgsep>Also in this entry</div>' + rest.map(i => simpleRow(B.fields[i], i)).join('') : '') + addSel + '</div>';
      }
      else if (mode === 'adv') inner = '<div class="fg adv"><label>type</label>' + typeSel +
        B.fields.map((f, i) => '<label>' + esc(f.n) + '</label>' + (LONG.has(f.n.toLowerCase()) || f.v.length > 60 ? '<textarea data-i="' + i + '" spellcheck=false rows="' + Math.min(5, Math.max(1, Math.ceil(f.v.length / 70))) + '">' + esc(f.v) + '</textarea>' : '<input data-i="' + i + '" spellcheck=false value="' + esc(f.v) + '">') +
          '<button type=button class=x data-d="' + i + '" title="Remove this field">&times;</button>' +
          (HINT[f.n.toLowerCase()] || PROTECT.has(f.n.toLowerCase()) ? '<span></span><div class=hint>' + esc(HINT[f.n.toLowerCase()] || '') + (PROTECT.has(f.n.toLowerCase()) ? ' <a href="#" data-p="' + i + '">Protect capitals</a>' : '') + '</div><span></span>' : '')).join('') + addSel + '</div>';
      else inner = '<textarea class=src id=be-src spellcheck=false placeholder="@book{key,\n  author = {Surname, Given},\n  title = {Title},\n  year = {2024},\n}">' + esc(ser(B)) + '</textarea>';
      $('#be-body').innerHTML = keyrow + tabs + inner;
      root.querySelectorAll('.tabs button').forEach(b => b.onclick = () => { sync(); if (mode === 'src' && !parse($('#be-src').value) && $('#be-src').value.trim()) { $('#be-msg').innerHTML = '<span class=err>That is not a BibLaTeX entry yet: it starts @type{key, …}</span>'; return; } mode = b.dataset.m; if (mode !== 'src') { try { localStorage.setItem('ve-bibmode', mode); } catch (e) { } } B.fields.forEach(f => ST.delete(f)); drawBody() });
      root.querySelectorAll('[data-i]').forEach(el => el.oninput = () => { const f = B.fields[+el.dataset.i]; f.v = el.value; ST.delete(f); buttons(); });
      root.querySelectorAll('[data-s]').forEach(el => {
        const f = B.fields[+el.dataset.s];
        el.oninput = () => { f.v = encodeField(f, el); buttons(); };
        if (el.classList.contains('ri')) {
          el.onkeydown = e => {
            if (e.key === 'Enter') { e.preventDefault(); return; }
            if ((e.metaKey || e.ctrlKey) && /^[ib]$/i.test(e.key)) { e.preventDefault(); document.execCommand(e.key.toLowerCase() === 'i' ? 'italic' : 'bold'); el.oninput(); }
          };
          el.oncontextmenu = e => fmtMenu(e, el);
          el.onpaste = e => {                          // keep italics from Word or a web page, nothing else
            e.preventDefault(); const h = e.clipboardData.getData('text/html'), t = e.clipboardData.getData('text/plain');
            if (h) { const d = document.createElement('div'); d.innerHTML = h; d.querySelectorAll('span[style*="italic"]').forEach(n => { const i = document.createElement('i'); i.textContent = n.textContent; n.replaceWith(i) });
              const out = []; const walk = n => n.childNodes.forEach(c => { if (c.nodeType === 3) out.push(esc(c.nodeValue)); else if (c.nodeType === 1) { if (/^(I|EM)$/.test(c.tagName)) out.push('<i>' + esc(c.textContent) + '</i>'); else if (!/^(STYLE|SCRIPT|META|TITLE)$/.test(c.tagName)) walk(c); } }); walk(d);
              document.execCommand('insertHTML', false, out.join('').replace(/\s+/g, ' ')); }
            else document.execCommand('insertText', false, t.replace(/\s+/g, ' '));
          };
        }
      });
      root.querySelectorAll('[data-k]').forEach(el => el.onchange = () => { const f = B.fields[+el.dataset.k]; fieldState(f).prot = el.checked; const ed = root.querySelector('[data-s="' + el.dataset.k + '"]'); if (ed) f.v = encodeField(f, ed); });
      root.querySelectorAll('[data-adv]').forEach(a => a.onclick = e => { e.preventDefault(); mode = 'adv'; drawBody(); });
      root.querySelectorAll('[data-d]').forEach(el => el.onclick = () => { sync(); B.fields.splice(+el.dataset.d, 1); drawBody() });
      root.querySelectorAll('[data-p]').forEach(el => el.onclick = e => { e.preventDefault(); sync(); const f = B.fields[+el.dataset.p]; f.v = protect(f.v); drawBody() });
      const af = $('#be-add'); if (af) af.onchange = () => { if (af.value) { sync(); B.fields.push({ n: af.value, v: '', k: 'b', add: true }); drawBody(); const l = [...root.querySelectorAll('[data-i],[data-s]')].pop(); l && l.focus() } };
      const bt = $('#be-type'); if (bt) bt.onchange = () => { B.type = bt.value; if (mode === 'fields') { sync(); drawBody(); } };   // the fields this kind of work needs
      // the Key box and the key in the BibLaTeX text are one: a change to either shows in the other
      const KEYRE = /^(\s*@\w+\s*[{(]\s*)([^,\s]*)/;
      const keyNote = () => { const n = $('#be-keynote'); if (!n) return; const k = B ? B.key : ''; if (!(replace && k && k !== replace)) { n.textContent = ''; return; }
        n.innerHTML = 'Renames ' + esc(replace) + ' to ' + esc(k) + '. <label class=rc><input type=checkbox id=be-recite' + (recite ? ' checked' : '') + '> Change @' + esc(replace) + ' to @' + esc(k) + ' in the text too</label>';
        $('#be-recite').onchange = e => { recite = e.target.checked; }; };
      const ki = $('#be-key');
      const src = $('#be-src'); if (src) src.oninput = () => { const nb = parse(src.value); if (nb) { const k = B && B.key; B = nb; if (!nb.key && k) B.key = k; } else if (!src.value.trim()) B = { type: B ? B.type : 'book', key: B ? B.key : '', fields: [] }; const m = KEYRE.exec(src.value); if (m && ki && ki.value !== m[2]) { ki.value = m[2]; if (B) B.key = m[2]; } keyNote(); buttons(); };
      if (ki) ki.oninput = () => { const k = ki.value.trim(); if (B) B.key = k; if (src && KEYRE.test(src.value)) src.value = src.value.replace(KEYRE, (a, p) => p + k); keyNote(); buttons(); };
      keyNote();
      $('#be-verwrap').style.display = auto ? '' : 'none';
      buttons(); checkIssues();
    }
    let ct = 0;
    async function checkIssues() {
      const my = ++ct; if (!B || !hasContent()) { $('#be-issues').innerHTML = ''; return; }
      const j = await post('/bib/check-one', { entry: ser(B) }).catch(() => null); if (my !== ct || !j) return;
      const bad = (j.issues || []).filter(i => i.sev !== 'info'), inf = (j.issues || []).filter(i => i.sev === 'info');
      const all = bad.concat(inf).filter(i => !(mode === 'fields' && /\{\{ \}\}/.test(i.msg)));   // the Fields view has its own capitals switch
      $('#be-issues').innerHTML = all.length ? '<div class="issues ' + (bad.some(i => i.sev === 'bad') ? 'bad' : '') + '"><b>Worth a look:</b> ' + all.map((i, n) => esc(i.msg) + (i.fix ? ' <a href="#" data-fix="' + n + '">' + esc(i.fix.label || 'Fix') + '</a>' : '')).join(' · ') + '</div>' : '';
      root.querySelectorAll('[data-fix]').forEach(a => a.onclick = e => {      // a one-click fix the check proposes (e.g. a year range moved to date)
        e.preventDefault(); sync(); const fx = all[+a.dataset.fix].fix; if (!fx || !B) return;
        const rm = new Set((fx.remove || []).map(x => x.toLowerCase()));
        B.fields = B.fields.filter(f => !rm.has(f.n.toLowerCase()));
        for (const [k, v] of Object.entries(fx.set || {})) { const f = B.fields.find(x => x.n.toLowerCase() === k); if (f) { f.v = v; ST.delete(f); } else B.fields.push({ n: k, v: v, k: 'b' }) }
        drawBody();
      });
    }
    function load(raw) { B = parse(raw || ''); if (!B) { B = { type: 'book', key: '', fields: [{ n: 'author', v: '', k: 'b' }, { n: 'title', v: '', k: 'b' }, { n: 'year', v: '', k: 'b' }] } } auto = /AUTO-GENERATED/.test(raw || ''); }
    function keepKey(nb) {                             // an entry from a lookup or a paste keeps the key the text cites
      if (!isNew || missing) { const was = nb.key; nb.key = B.key || o.key || nb.key; return was && was !== nb.key ? was : ''; }
      if (B && B.key && o.key) nb.key = o.key; return '';
    }
    function candidates(hits) {
      $('#be-cands').innerHTML = hits.map((h, i) => '<div class=cand><span>' + esc(h.label) + ' <small>· ' + esc(h.source) + '</small></span><button type=button class="btn sm" data-c="' + i + '">Use this</button></div>').join('');
      root.querySelectorAll('[data-c]').forEach(b => b.onclick = () => {
        const h = hits[+b.dataset.c]; const nb = parse(h.entry); if (!nb) return;
        keepKey(nb);
        const keep = (B ? B.fields.filter(f => ['annote', 'keywords', 'note', 'langid'].includes(f.n.toLowerCase()) && f.v) : []);
        nb.fields = nb.fields.concat(keep.filter(f => !nb.fields.some(x => x.n === f.n)));
        B = nb; $('#be-cands').innerHTML = '<p class=okm>Filled in from ' + esc(h.source) + ' — read it against your source, then save.</p>'; if (mode === 'src') mode = 'fields'; drawBody();
      });
    }
    // A pasted, formatted reference ("Surname, I. (Year) Title. Place: Publisher.") rather than a DOI, an ISBN or a few words
    function looksTyped(q) {
      if (/10\.\d{4,9}\//.test(q)) return false;                       // a DOI: the lookup does better
      const digits = q.replace(/[\s-]/g, ''); if (/^(97[89])?\d{9}[\dXx]$/.test(digits)) return false;
      return q.length >= 35 && /\b(1[5-9]|20)\d{2}[a-z]?\b/.test(q) && /[.,:]/.test(q);
    }
    function usePasted(q) {                            // a whole @type{key, ...} entry pasted in the lookup box
      const nb = parse(q); if (!nb) { $('#be-cands').innerHTML = '<p class=err>That looks like BibLaTeX but could not be read: it should start @type{key, and close with }.</p>'; return; }
      const was = keepKey(nb); if (!nb.key && o.key) nb.key = o.key;
      B = nb; auto = /AUTO-GENERATED/.test(q); if (mode === 'src') mode = 'fields'; drawBody(); $('#be-q').value = '';
      $('#be-cands').innerHTML = '<p class=okm>Read from the BibLaTeX you pasted' + (was ? ' (its key ' + esc(was) + ' became ' + esc(nb.key) + ', the key the text cites)' : '') + '. Check it, then save.</p>';
    }
    async function find() {
      const q = $('#be-q').value.trim(); if (!q) return;
      if (/^@\w+\s*[{(]/.test(q)) { usePasted(q); return; }
      const typed = isNew && looksTyped(q);
      $('#be-cands').innerHTML = '<p class=sub>Looking…</p>';
      let drafted = false;
      if (typed) {                                                         // read the reference itself, then look for a cleaner match online
        const d = await post('/bib/draft', { text: q }).catch(() => null);
        if (d && d.ok) { const k = B && B.key; load(d.bibtex); if (k && (o.key || missing)) B.key = k; if (mode === 'src') mode = 'fields'; drawBody(); drafted = true; }
      }
      const j = await get('/bib/lookup?q=' + encodeURIComponent(q)).catch(e => ({ ok: false, error: String(e) }));
      if (!j.ok) {
        $('#be-cands').innerHTML = drafted ? '<p class=okm>Fields read from your reference. Check them against the source (the online lookup found nothing).</p>' : '<p class=err>' + esc(j.error || 'Nothing found.') + '</p>';
        return;
      }
      candidates(j.hits);
      if (drafted) $('#be-cands').insertAdjacentHTML('afterbegin', '<p class=okm>Fields read from your reference (see Fields). These online matches may be cleaner. Use one only if it is the same work.</p>');
    }
    // Pasting from Word or a web page: keep italics as *...* so titles of books and journals are recognized
    function pasteRich(e) {
      const plainT = e.clipboardData && e.clipboardData.getData('text/plain');
      if (plainT && /^\s*@\w+\s*[{(]/.test(plainT)) { e.preventDefault(); $('#be-q').value = plainT.trim(); usePasted(plainT.trim()); return; }
      const h = e.clipboardData && e.clipboardData.getData('text/html'); if (!h) return;
      const div = document.createElement('div'); div.innerHTML = h;
      div.querySelectorAll('i,em').forEach(n => n.replaceWith('*' + n.textContent + '*'));
      div.querySelectorAll('span[style*="italic"]').forEach(n => n.replaceWith('*' + n.textContent + '*'));
      const t = div.textContent.replace(/\*\s*\*/g, '').replace(/\s+/g, ' ').trim(); if (!t || !/\*/.test(t)) return;
      e.preventDefault(); const el = e.target;
      el.setRangeText(t, el.selectionStart, el.selectionEnd, 'end');
    }
    async function offerLibrary(key) {                 // a cited key that a reference library (e.g. the Zotero export) has
      const j = await get('/bib/lib-find?keys=' + encodeURIComponent(key)).catch(() => null);
      if (!j || !j.ok) return;
      const hit = j.found && j.found[key];
      if (!hit) { if (!j.libraries) $('#be-cands').innerHTML = '<p class=sub>Tip: add your Zotero library (a Better BibTeX .bib export) in App settings → Reference libraries, and cited works can be copied from it in one click.</p>'; return; }
      $('#be-cands').innerHTML = '<div class="cand lib"><span>In your library <b>' + esc(hit.lib) + '</b>: ' + esc(hit.label) + (hit.title ? ' <small>· ' + esc(hit.title) + '</small>' : '') + '</span><button type=button class="btn sm" id=be-adopt>Copy it into ' + esc(bibName) + '</button></div>';
      $('#be-adopt').onclick = async () => {
        const r = await post('/bib/adopt-many', { keys: key });
        if (r && r.ok && r.added && r.added.length) { $('#be-msg').innerHTML = '<span class=okm>Copied from ' + esc(hit.lib) + '.</span>'; o.onSaved && o.onSaved({ ok: true, key }); }
        else $('#be-msg').innerHTML = '<span class=err>' + esc((r && r.error) || 'Not copied') + '</span>';
      };
    }
    async function start() {
      shell();
      const info = await get('/bib/lib-find?keys=' + encodeURIComponent(o.key || '')).catch(() => null);
      if (info && info.bib) bibName = info.bib;
      const sub = $('#be-sub');
      if (isNew) {
        sub.innerHTML = o.cite ? 'for the citation <b>' + esc(o.cite) + '</b>' + (o.chapter ? ' in ' + esc(o.chapter) : '') : 'Look it up, paste a reference or its BibLaTeX, or fill in the fields.';
        const seed = o.text || (o.key ? '@book{' + o.key + ',\n  author = {},\n  title = {},\n  year = {},\n}' : '');
        load(seed || ''); if (!seed) B.key = '';
        drawBody();
        if (o.ref) { const d = await post('/bib/draft', { text: o.ref }).catch(() => null); if (d && d.ok) { load(d.bibtex); if (o.key) B.key = o.key; drawBody(); $('#be-cands').innerHTML = '<p class=okm>Drafted from the typed reference. Check it, or use “Look up” for a better match.</p>' } }
        else if (o.key) offerLibrary(o.key);
      } else {
        const j = await get('/bib/show-json?key=' + encodeURIComponent(o.key));
        if (!j.raw) {                                  // cited, but not in the .bib: add it here instead of a dead end
          isNew = true; missing = true; $('#be-h').textContent = 'Add to the bibliography';
          sub.innerHTML = '<span class=mono>' + esc(o.key) + '</span> is cited but not in ' + esc(bibName) + ' yet. Copy it from your library, look it up, paste its BibLaTeX, or fill in the fields.';
          load('@book{' + o.key + ',\n  author = {},\n  title = {},\n  year = {},\n}'); drawBody(); offerLibrary(o.key);
        } else {
          sub.innerHTML = '<span class=mono>' + esc(o.key) + '</span> in ' + esc(bibName);
          md5 = j.md5; replace = j.key; load(j.raw); drawBody();
        }
      }
      $('#be-find').onclick = find;
      const qi = $('#be-q'), fb = $('#be-find');
      qi.addEventListener('paste', pasteRich);
      qi.addEventListener('input', () => { fb.textContent = /^\s*@\w/.test(qi.value) ? 'Use' : 'Look up'; });
      qi.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); find() } };
      const dr = $('#be-draft'); if (dr) dr.onclick = async () => {
        const t = $('#be-q').value.trim(); if (!t) { $('#be-cands').innerHTML = '<p class=err>Paste the typed reference in the box first.</p>'; return }
        const d = await post('/bib/draft', { text: t }); if (d.ok) { const k = B && B.key; load(d.bibtex); if (missing && k) B.key = k; if (mode === 'src') mode = 'fields'; drawBody(); $('#be-cands').innerHTML = '<p class=okm>Drafted — check it against the source.</p>' } else $('#be-cands').innerHTML = '<p class=err>' + esc(d.error || 'No draft.') + '</p>';
      };
      $('#be-prev').onclick = async () => { sync(); if (!hasContent()) return; $('#be-pv').innerHTML = '<div class=prev>…</div>'; const j = await post('/bib/preview', { entry: ser(B) }); $('#be-pv').innerHTML = j.html ? '<div class=prev>' + j.html + '</div>' : '<p class=err>' + esc(j.error || 'no preview') + '</p>' };
      $('#be-save').onclick = async () => {
        sync(); if (!hasContent()) return; if (!B.key) { $('#be-msg').innerHTML = '<span class=err>Give the entry a key (for example surname and year).</span>'; return }
        const j = await post('/bib/save-json', { entry: ser(B), replace: replace, md5: md5, verified: (auto && $('#be-ver') && $('#be-ver').checked) ? '1' : '', recite: recite && replace && B.key !== replace ? '1' : '' });
        if (!j.ok) { $('#be-msg').innerHTML = '<span class=err>' + esc(j.error || 'not saved') + '</span>'; return }
        const rc = j.recited; if (j.key) replace = j.key; $('#be-msg').innerHTML = '<span class=okm>Saved.' + (rc ? (rc.n ? ' Changed ' + rc.n + ' citation' + (rc.n > 1 ? 's' : '') + ' in the text (undo from History).' : ' The text did not cite it.') : '') + '</span>'; o.onSaved && o.onSaved(Object.assign({ key: B.key }, j));
      };
    }
    start();
    return { getMd: () => (sync(), B ? ser(B) : '') };
  }

  const BibEd = {
    config(c) { Object.assign(CFG, c) },
    parse, ser, protect, decode, encodeText, decodePeople, encodePeople, encodeRich, injectCSS: css,
    mount(host, o) { return build(host, o || {}) },
    modal(o) {
      css(); o = o || {};
      const ov = document.createElement('div'); ov.className = 'be-ov'; const box = document.createElement('div'); box.className = 'be-box';
      ov.appendChild(box); document.body.appendChild(ov); if (window.veWin) veWin(box, 'entry', { axis: 'x' });
      const close = () => { ov.remove(); document.removeEventListener('keydown', onkey) };
      const onkey = e => { if (e.key === 'Escape' && !e.target.closest('input,textarea,select,[contenteditable]')) close() };
      document.addEventListener('keydown', onkey);
      ov.addEventListener('mousedown', e => { if (e.target === ov) close() });
      const oo = Object.assign({}, o, { onClose: () => { close(); o.onClose && o.onClose() }, onSaved: r => { o.onSaved && o.onSaved(r); setTimeout(close, 400) } });
      return build(box, oo);
    }
  };
  if (typeof window !== 'undefined') window.BibEd = BibEd;
  if (typeof module !== 'undefined' && module.exports) module.exports = BibEd;
})();
