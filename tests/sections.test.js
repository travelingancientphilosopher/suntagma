// The folded list of sections in the sidebar, and its search (run by test_sections.py).
const assert = require('assert'), S = require('../sections.js');
const secs = n => Array.from({ length: n }, (_, i) => ({ id: String(i + 1), k: 'p', t: 'On virtue ' + (i + 1), o: 'Περὶ ψυχῆς' }));
const say = (rows, cur) => S.fold(rows, cur).map(x => x.gap ? '…' + x.gap : rows[x].id).join(' ');
const P = secs(205);
assert.equal(say(P, 79), '1 …77 79 80 81 …123 205');
assert.equal(say(P, 0), '1 2 3 4 5 …199 205');
assert.equal(say(P, 204), '1 …199 201 202 203 204 205');
for (let i = 0; i < 205; i++) { assert.equal(S.fold(P, i).length, 7); assert(S.fold(P, i).includes(i)) }   // always the same height
assert.equal(say(secs(7), 3), '1 2 3 4 5 6 7');
// two books of ten sections: the heading of the book being read, and one that falls between the sections shown
const B = [{ id: 'b1', k: 'h', lv: 1 }, ...secs(10), { id: 'b2', k: 'h', lv: 1 }, ...secs(10).map(r => ({ ...r, id: '2.' + r.id }))];
assert.equal(say(B, 5), 'b1 1 …2 4 5 6 …13 2.10');
assert.equal(say(B, 10), 'b1 1 …7 9 10 b2 2.1 …8 2.10');
assert.equal(say(B, 16), '1 …9 b2 …3 2.4 2.5 2.6 …3 2.10');
const ids = q => S.search(P, q).map(i => P[i].id);
assert.deepEqual(ids('80').slice(0, 1), ['80']); assert.equal(ids('ψυχησ').length, 205); assert.equal(ids('nothing').length, 0);
console.log('ok');
