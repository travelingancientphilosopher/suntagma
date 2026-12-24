// Node tests for the plain part of bibedit.js (the Fields view's BibLaTeX <-> readable text). Run by test_bibtext.py.
const B = require('../bibedit.js');
let fails = 0;
const eq = (a, b, m) => { if (JSON.stringify(a) !== JSON.stringify(b)) { fails++; console.log('FAIL ' + m + '\n  got  ' + JSON.stringify(a) + '\n  want ' + JSON.stringify(b)); } };
const d = s => B.decode(s);

eq(d("Lind\\'en").html, 'Lindén', 'accent without braces');
eq(d("Lind{\\'e}n, G{\\\"o}ran"), { html: 'Lindén, Göran', ok: true, braced: false }, 'braced accents are not protection');
eq(d("{\\L}ukasz \\c{C}elik \\v Sm\\'{\\i}d \\aa{} \\ss").html, 'Łukasz Çelik Šmíd å ß', 'letters and accents');
eq(d("Review of {{V. Hladk\\'y}}, \\emph{{The Philosophy}}"), { html: 'Review of V. Hladký, <i>The Philosophy</i>', ok: true, braced: true }, 'italics and protection');
eq(d("{\\it Republic} and \\textbf{bold}").html, '<i>Republic</i> and <b>bold</b>', 'old-style italics');
eq(d('A \\& B --- 120--45~x').html, 'A &amp; B — 120–45 x', 'specials and dashes');
eq(d('$x^2$').ok, false, 'maths is left to Advanced');
eq(d('\\foo{x}').ok, false, 'an unknown command is left to Advanced');
eq(d('{unbalanced').ok, false, 'unbalanced braces');

eq(B.encodeText('A & B — 50% #1 a_b'), 'A \\& B --- 50\\% \\#1 a\\_b', 'typed text escaped');
eq(B.encodeText('Lindén'), 'Lindén', 'accents stay letters');
eq(B.decodePeople("Lind{\\'e}n, G{\\\"o}ran and {{British Academy}} and Marlow, Theresa"), { text: 'Lindén, Göran\n{British Academy}\nMarlow, Theresa', ok: true }, 'people, one per line');
eq(B.encodePeople('Lindén, Göran\n{British Academy}\n\nMarlow, Theresa'), 'Lindén, Göran and {British Academy} and Marlow, Theresa', 'people back');
eq(B.decodePeople('family=Long, given=A. and Smith, J.').ok, false, 'extended names are left to Advanced');

const T = v => ({ nodeType: 3, nodeValue: v });
const E = (tag, kids) => ({ nodeType: 1, tagName: tag, style: {}, childNodes: kids });
const title = E('DIV', [T('Review of V. Hladký, '), E('I', [T('The Philosophy of Gemistos Plethon: Platonism in Late Byzantium')])]);
eq(B.encodeRich(title, false, { start: true }), 'Review of V. Hladký, \\emph{The Philosophy of Gemistos Plethon: Platonism in Late Byzantium}', 'italics back to \\emph');
eq(B.encodeRich(title, true, { start: true }), 'Review of {{V. Hladký}}, \\emph{The {{Philosophy}} of {{Gemistos Plethon}}: Platonism in {{Late Byzantium}}}', 'capitals kept');
eq(B.protect('A History of (Greek) Philosophy'), 'A {{History}} of ({{Greek}}) {{Philosophy}}', 'leading punctuation stays outside the braces');

// a round trip through the Fields view changes nothing it can show
["Lind{\\'e}n", "\\emph{Republic} and A \\& B", 'Plain title, 120--45'].forEach(s => {
  const h = d(s).html.replace(/<i>(.*?)<\/i>/g, '\u0001$1\u0002');
  const back = B.encodeText(h.replace(/&amp;/g, '&')).replace(/\u0001/g, '\\emph{').replace(/\u0002/g, '}');
  eq(B.decode(back).html, d(s).html, 'same text after a round trip: ' + s);
});

if (fails) { console.log(fails + ' failed'); process.exit(1); } else console.log('ok');
