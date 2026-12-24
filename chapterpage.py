"""chapterpage.py --- one page per chapter: everything about it in one place.

Reached from the Chapters list. It brings together what used to be spread over several tabs: reading and editing, open
items and problems, what others changed since you last looked, comparisons with earlier versions, importing a returned
Word file, exporting, and the recent history of the chapter.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import paths as P
from texchars import dashes

import checks as CK
import conflicts as CF
import seen as SN
import undo as UN


def _clean(t: str) -> str:
    return dashes(re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", t or "")))


def row_for(S, root: Path, cid: str) -> dict | None:
    import todo as TD
    return next((c for c in TD.report(S, root)["chapters"] if c["id"] == cid), None)


def _log(root: Path, cid: str, n: int = 8) -> list[tuple[str, str, int]]:
    if not SN.is_git(root):
        return []
    r = SN._git(root, ["log", f"-{n}", "--format=%an\x1f%s\x1f%at", "--", P.chapter_rel(root, cid)])
    out = []
    for ln in r.stdout.splitlines():
        a = ln.split("\x1f")
        if len(a) == 3:
            out.append((a[0], a[1], int(a[2] or 0)))
    return out


def page(S, v: dict, cid: str) -> tuple[int, bytes]:
    import issues as IS
    e = S.e
    root = Path(v["path"])
    p = P.chapter_file(root, cid)
    if not S.ID_RE.match(cid) or not p.exists():
        return 404, S.page("Not found", S.nav(v, "chapters") + "<h1>No such chapter</h1>")
    q = "?v=" + e(v["name"])
    row = row_for(S, root, cid) or {"id": cid}
    title = _clean(row.get("short_title") or row.get("title") or cid)
    full = _clean(row.get("title") or "")
    raw = p.read_bytes().decode("utf-8")
    found = IS.collect(root, cid, False, CK.bib_keys(root))
    problems = [x for x in found["checks"] if x["kind"] != "conflict"]
    n_conf = CF.counts(root).get(cid, 0)
    SN.init(root)
    new = SN.summary(root, cid)
    ncom, nhl, ntodo = len(found["comments"]), len(found["highlights"]), len(found["todos"])

    # --- header and the main actions (in the workspace the chapter header above the frame shows these, so they hide)
    import overview as OV
    lab, dot, bg, fg = OV.stage(row.get("status"), root)[:4]
    pill = f"<span class=cppill style='background:{bg};color:{fg}'><i style='background:{dot}'></i>{e(lab)}</span>"
    nopen = ncom + nhl + ntodo + len(problems)
    vq = f"&v={e(v['name'])}"
    head = (f"<div class=cphead><p class=cpback><a href='/{q}'>← All chapters</a></p><h1>{e(row.get('number') or '')}{'. ' if row.get('number') else ''}{e(title)}</h1>"
            f"<p class=sub>{e(', '.join(row.get('authors') or []))}</p>"
            f"<div class=cpacts><a class=big href='/write/{e(cid)}{q}'>Write</a><a class=alt href='/read/{e(cid)}{q}'>Review</a>"
            f"<a class=alt href='/issues?chapter={e(cid)}{vq}'>Comments{f' ({nopen})' if nopen else ''}</a>"
            f"<a class=alt href='/asks?chapter={e(cid)}{vq}'>Asks for the author</a><a class=alt href='/layout/{e(cid)}{q}'>Layout</a></div></div>")

    # --- what needs attention now
    cards = []
    if n_conf:
        cards.append(f"<div class='cpnote bad'><b>{n_conf} place{'s' if n_conf != 1 else ''} to settle.</b> Two versions of the same passage. "
                     f"<a href='/conflicts{q}'>Settle {'them' if n_conf != 1 else 'it'} →</a></div>")
    if new:
        cc = new["count"]
        cards.append(f"<div class='cpnote new'><b>New from {e(SN.names(new['people']))}</b> <span class=by>({e(SN.ago(new['last']))})</span><br>"
                     f"{e(SN.words(cc))}<div class=cpbtns><a class=btn href='/changes/{e(cid)}?since=seen{vq}'>See what changed</a>"
                     f"<form method=post action='/seen/mark{q}' style='display:inline'><input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=chapter value='{e(cid)}'><input type=hidden name=back value='/chapter/{e(cid)}'><button class=alt>Mark as seen</button></form></div></div>")
    if problems:
        items = "".join(f"<li>{e(x['text'])}</li>" for x in problems[:4])
        more = f"<li class=by>… and {len(problems) - 4} more</li>" if len(problems) > 4 else ""
        cards.append(f"<div class='cpnote warn'><b>{len(problems)} thing{'s' if len(problems) != 1 else ''} to check</b><ul>{items}{more}</ul>"
                     f"<a href='/issues?kind=check&chapter={e(cid)}{vq}'>Fix them under Mistakes →</a></div>")
    attention = "".join(cards) or "<p class=cpok>Nothing needs attention in this chapter.</p>"

    # --- about: stage, people, size, and the details editor
    facts = [("Stage", pill), ("Authors", e(", ".join(row.get("authors") or [])) or "<span class=by>none listed</span>")]
    if full and full.lower() != title.lower():
        facts.append(("Full title", e(full)))
    if row.get("words_total"):
        facts.append(("Length", f"{row['words_total']:,} words" + (f" <span class=by>({row.get('words', 0):,} in the text, {row.get('words_notes') or 0:,} in notes)</span>" if row.get("words_notes") else "")))
    if row.get("review_comments"):
        facts.append(("Open comments", f"<a href='/read/{e(cid)}?cm=1{vq}' title='Show them in the text'>{row['review_comments']}</a>"))
    if row.get("last_sent"):
        facts.append(("Last sent", e(row["last_sent"])))
    about = ("<dl class=cpdl>" + "".join(f"<dt>{k}</dt><dd>{x}</dd>" for k, x in facts) + "</dl>"
             "<div class=cpbtns><button type=button class=alt id=cdet>Edit title, authors, abstract…</button>"
             "<button type=button class=alt id=cnoc title='Works listed in this chapter’s bibliography without being cited in the text'>Listed works…</button></div>")

    # --- open items
    def stat(n, one, many=None):
        return f"<span class='cpchip{' on' if n else ''}'><b>{n}</b> {one if n == 1 else (many or one + 's')}</span>"
    open_items = (f"<div class=cpchips>{stat(ncom, 'comment thread')}{stat(nhl, 'highlight')}{stat(ntodo, 'TODO', 'TODOs')}{stat(len(problems), 'check')}</div>"
                  + (f"<a class=cpgo href='/issues?chapter={e(cid)}{vq}'>Go through them →</a>" if nopen else "<span class=by>All clear.</span>"))

    # --- compare
    cmp_links = []
    if new:
        cmp_links.append((f"/changes/{e(cid)}?since=seen{vq}", "Since I last looked", ""))
    if row.get("snapshots"):
        cmp_links.append((f"/changes/{e(cid)}?since=sent{vq}", "Since it was last sent out", e(row.get("last_sent") or "")))
    if row.get("baseline"):
        cmp_links.append((f"/changes/{e(cid)}?since=baseline{vq}", "Since the last recorded version", ""))
    cmp_links.append((f"/versions/{e(cid)}{q}", "Any earlier version…", ""))
    compare = "<div class=cplinks>" + "".join(f"<a href='{h}'><span>{t}</span><span class=by>{d}</span></a>" for h, t, d in cmp_links) + "</div>"

    # --- recent activity
    import versions as VS
    tl = [t for t in VS.timeline(root, cid) if t["kind"] != "now"][:8]
    kinds = {"baseline": "recorded", "sent": "sent out", "git": ""}
    acts_rows = "".join(
        f"<tr class=vrow data-href='/read/{e(cid)}{q}&rev={e(t['id'])}'><td class=by>{e(SN.ago(int(t['when'])))}</td><td>{e(t['who'])}</td>"
        f"<td><a href='/read/{e(cid)}{q}&rev={e(t['id'])}'>{e(t['title'])}</a>{' <span class=by>· ' + kinds[t['kind']] + '</span>' if kinds[t['kind']] else ''}</td></tr>"
        for t in tl)
    mine = [x for x in UN.recent(root, 200) if x.get("chapter") == cid][:4]
    mine_rows = "".join(f"<tr><td class=by>{e(SN.ago(x['ts']))}</td><td colspan=2>{e(x['action'].replace(' of ' + cid, ''))}{' <span class=by>(undone)</span>' if x.get('undone') else ''}</td></tr>" for x in mine)
    history = (("<p class=by style='margin:-4px 0 6px'>Open one to read it as it was, compare it with now, or export it.</p><table class=cptab><tbody>" + acts_rows + "</tbody></table>"
                 f"<p><a class=cpgo href='/history{q}&t=c:{e(cid)}'>All versions →</a></p>")
               if acts_rows else "<p class=by>No saved versions of this chapter yet.</p>")
    changes_here = (f"<h3>Your recent edits</h3><table class=cptab><tbody>{mine_rows}</tbody></table><p><a class=cpgo href='/history{q}&t=c:{e(cid)}'>All edits, with Undo →</a></p>" if mine_rows else "")

    css = ("<style>main{max-width:1040px}html.emb .cphead{display:none}"
           ".cphead h1{margin-bottom:2px}.cpback{margin:0 0 10px}.cpacts{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 22px}"
           ".cpacts a{text-decoration:none;padding:6px 14px;border-radius:8px;border:1px solid #1F5C73;font-size:14px}.cpacts a.big{background:#1F5C73;color:#fff}.cpacts a.alt{background:#fff;color:#1F5C73}"
           ".cpgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}@media(max-width:820px){.cpgrid{grid-template-columns:1fr}}"
           ".cpcard{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px 18px}.cpcard.wide{grid-column:1/-1}"
           ".cpcard h2{margin:0 0 10px;font:600 12px system-ui;letter-spacing:.06em;text-transform:uppercase;color:#5E656C}.cpcard h3{font:600 13px system-ui;margin:14px 0 6px;color:#3B434B}"
           ".cpnote{border-radius:9px;padding:9px 12px;margin:0 0 8px}.cpnote.bad{background:#FBE6DA}.cpnote.new{background:#E8F1F4}.cpnote.warn{background:#FFF6E0}.cpnote ul{margin:6px 0 6px 18px;padding:0}"
           ".cpok{margin:0;color:#2F6B3A}.cpbtns{display:flex;gap:8px;margin-top:10px;align-items:center;flex-wrap:wrap}"
           ".cpbtns button.alt,.cpnote button.alt{background:#fff;color:#1F5C73;border:1px solid #CFC8B8;font-weight:500;padding:5px 12px;font-size:13.5px}.cpbtns a.btn{background:#1F5C73;color:#fff;border-radius:8px;padding:5px 12px;text-decoration:none;font-size:13.5px;font-weight:600}"
           ".cppill{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;padding:1px 10px;border-radius:99px}.cppill i{width:7px;height:7px;border-radius:50%}"
           ".cpdl{display:grid;grid-template-columns:110px 1fr;gap:6px 12px;margin:0}.cpdl dt{color:#5E656C;font-size:13.5px}.cpdl dd{margin:0}"
           ".cpchips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}.cpchip{font-size:13px;padding:2px 10px;border-radius:99px;background:#F1EEE7;color:#5E656C}.cpchip.on{background:#FFF1BF;color:#6B5200}"
           ".cpgo{font-weight:600;text-decoration:none}.cplinks a{display:flex;justify-content:space-between;gap:10px;padding:7px 10px;margin:0 -10px;border-radius:8px;text-decoration:none}.cplinks a:hover{background:#F5F2EA}"
           ".cptab tr.vrow{cursor:pointer}.cptab tr.vrow:hover td{background:#F5F2EA}.cptab tr.vrow a{color:inherit;text-decoration:none}"
           ".cptab{width:100%;border-collapse:collapse;font-size:13.5px}.cptab td{padding:5px 6px;border-top:1px solid #F0ECE3;vertical-align:top}.cptab td.by{white-space:nowrap}</style>")
    body = (S.nav(v, "chapters") + css + head +
            "<div class=cpgrid>"
            f"<section class=cpcard><h2>Needs attention</h2>{attention}</section>"
            f"<section class=cpcard><h2>About this chapter</h2>{about}</section>"
            f"<section class=cpcard><h2>Still open</h2>{open_items}</section>"
            f"<section class=cpcard><h2>Compare with earlier</h2>{compare}</section>"
            f"<section class='cpcard wide'><h2>Saved versions</h2>{history}{changes_here}</section></div><script>document.querySelectorAll('tr.vrow').forEach(r=>r.onclick=ev=>{{if(!ev.target.closest('a'))r.querySelector('a').click()}})</script>"
            "<script src='/static/bibedit.js'></script><script src='/static/stages.js'></script><script src='/static/details.js'></script><script src='/static/nocite.js'></script>"
            f"<script>Details.config({{v:{json.dumps(v['name'])},token:{json.dumps(S.TOKEN)}}});document.getElementById('cdet').onclick=ev=>{{ev.preventDefault();Details.chapter({json.dumps(cid)})}};"
            f"Nocite.config({{v:{json.dumps(v['name'])},token:{json.dumps(S.TOKEN)}}});document.getElementById('cnoc').onclick=ev=>{{ev.preventDefault();Nocite.open({json.dumps(cid)})}}</script>")
    return 200, S.page(title, body)
