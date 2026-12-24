// Node tests for the pure part of richedit.js (parse / serialize). Run by test_richedit.py.
const R = require('../richedit.js');
let fails = 0;
const eq = (a, b, m) => { if (a !== b) { fails++; console.log('FAIL ' + m + '\n  got  ' + JSON.stringify(a) + '\n  want ' + JSON.stringify(b)); } };
const rt = (md) => eq(R.serialize(R.parse(md)), md, 'round trip: ' + md);

// things that must come back exactly
[
  'Plain words, with a comma.',
  'An *emphasised* word and a **bold** one and ==a highlight== and x^th^.',
  'A ~~struck~~ word and a {~~old~>new~~} suggestion.',
  '**bold with *nested em* inside**',
  'A note.[^genres-ref] And another[^2].',
  'See [@ross1924, 2.420--1] and [@a; @b, 3--4] and [@x (here 1047--9)].',
  'A [link text](#fn-new35) and [pp. 3](#pp-mp-wisdom) too.',
  'Dash---and en--dash, 12--14.',
  'Escapes: \\[pagan\\] and \\@Tomas and 5\\*3 and \\(x\\) and \\.',
  'Spans: []{#pg-limbs} here and [mark]{.mark} there.',
  'Code `make link-citations` and <span class="x">html</span> and $x^2$.',
  'snake_case and a_b c_d stay as they are',
  'Quotes “curly” and ‘single’ and don\'t.',
  'Line one\nline two of the same paragraph.',
  'A hard break\\\nafter a backslash, and another  \nafter two spaces.',
].forEach(rt);
eq(R.parse('a\\\nb').map(n => n.t).join(','), 'text,br,text', 'a backslash line break is its own node');

// typed text is escaped so it cannot turn into markup
eq(R.serialize([{ t: 'text', v: 'a*b [x] a==b <i> `c` ^d^ ~e~ $f$' }]), 'a\\*b \\[x\\] a\\=\\=b \\<i\\> \\`c\\` \\^d\\^ \\~e\\~ \\$f\\$', 'typed text escaped');
eq(R.serialize([{ t: 'text', v: 'mail me @home and a@b' }]), 'mail me \\@home and a@b', '@ only escaped at a word start');
eq(R.serialize([{ t: 'text', v: 'a_b and _c' }]), 'a_b and \\_c', '_ only escaped when not inside a word');

// formatting wraps the words, not the spaces around them
eq(R.serialize([{ t: 'text', v: 'x' }, { t: 'strong', c: [{ t: 'text', v: ' hi ' }] }, { t: 'text', v: 'y' }]), 'x **hi** y', 'spaces move outside the marks');
eq(R.serialize([{ t: 'em', c: [{ t: 'text', v: '   ' }] }]), '   ', 'an empty emphasis disappears');
eq(R.serialize([{ t: 'em', c: [{ t: 'text', v: 'a' }] }, { t: 'em', c: [{ t: 'text', v: 'b' }] }]), '*ab*', 'neighbouring emphases merge');
eq(R.serialize([{ t: 'link', url: 'http://x', c: [{ t: 'text', v: 'a ] b' }] }]), '[a \\] b](http://x)', ']  inside link text escaped');

// characters without the backslash the editor would give them: shown and typed around like text, given back as written
['(Bertolini 1985, ==[others]==).', '(cod. 181 [= Test. III, lines 81--91]; cf. @halloran2024 5)', '==[Discuss either here, or below (esp. De Princ.).]==',
  '*Life* (*Vita*) [or: *Philosophical History* (*Philosophos*)]', '5 * 3 = 15', 'a lone * star and a ~ and $5', 'text with [ lone bracket', 'a == b', 'x < y > z', '[a][b] and [c]',
  '_Ingest_ underscore emphasis, __bold__, _a *b* c_', 'snake_ and _case', 'H~2~O and x^2^', 'Costs $5 and $6.', 'Words <!-- or also 200? a > b --> after', '[N]{#fn-b} but [some *words*]{#pg-x} and [Name]{.smallcaps}',
  'A picture ![the *stele*](figures/a.png){width=50%} here, <https://plato.stanford.edu>.', '#not a heading', '**unclosed and *so on'].forEach(md => { eq(R.roundTrips(md), true, 'editable: ' + md); rt(md); });
eq(R.parse('_a_ b').map(n => n.t + (n.m || '')).join(','), 'em_,text', 'underscore italics are italics, and remember the _');
eq(R.serialize([{ t: 'em', m: '_', c: [{ t: 'text', v: 'a' }] }, { t: 'text', v: 'b' }]), '*a*b', '_ cannot stand against a letter');
eq(R.parse('a <!-- b > c --> d').map(n => n.t).join(','), 'text,raw,text', 'an HTML comment is one piece');
eq(R.parse('Costs $5 and $6.').some(n => n.t === 'raw'), false, 'two prices are not a formula');

eq(R.parse('a ~~b~~ c').map(n => n.t).join(','), 'text,strike,text', 'strikethrough is its own node');

// the tree
const t = R.parse('a *b* [^n1] [@k]');
eq(t.map(n => n.t).join(','), 'text,em,text,fn,text,cite', 'node types');

// author-in-text citations are chips too, given back as written; an e-mail address is not one
['see @mejer1978.', 'as @long1964 [p. 3] says', 'and -@x', 'In [1.3](#1.3): @a_b'].forEach(rt);
eq(R.parse('see @mejer1978.').map(n => n.t).join(','), 'text,cite,text', 'in-text citation node');
eq(R.parse('mail a@b.com').map(n => n.t).join(','), 'text', 'an e-mail address stays text');
if (fails) { console.log(fails + ' failed'); process.exit(1); }
console.log('ok');
// older text with \[ … ] (a bare closing bracket) still opens as text in Edit
eq(R.roundTrips("ourselves \\[*scil.* Christians]'."), true, 'mixed brackets round trip');
