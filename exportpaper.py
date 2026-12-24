"""exportpaper.py --- the Export page of a paper: the same builds as a volume's chapter builds (exports.py runs them),
without the whole-volume choices and the chapter list. A paper is a project with one chapter, `paper`."""
from __future__ import annotations

import time
from pathlib import Path

import exports as X
import paths as P

LABELS = {"pdf": "PDF", "author": "Word file (clean)", "internal": "Word file with all comments", "tracked": "Word file with tracked changes"}


def page(S, v) -> bytes:
    root = Path(v["path"])
    styles = X._styles(S, root)
    cur = styles["current"]
    copts = "".join(f"<option value='{S.e(c['file'])}'>{S.e(c['title'])}{' (the paper’s style)' if c['file'] == cur else ''}</option>"
                    for c in styles["styles"] if c["class"] == "in-text" and not c["dependent"])
    kopts = "".join(f"<option value='{k}'>{S.e(LABELS.get(k, lab))}</option>" for k, (lab, _t, scope, _o) in X.KINDS.items() if scope != "volume")
    jobs = X.jobs_of(root)[:8]
    recent = "".join(f"<tr><td><a href='/job/{j['id']}?v={S.e(v['name'])}'>{S.e(j['title'])}</a></td><td>{S.e(j['status'])}</td>"
                     f"<td class=by>{time.strftime('%H:%M', time.localtime(j['started']))}</td></tr>" for j in jobs)
    body = ("<h1>Export</h1><p class=sub>Makes a PDF or Word file of the paper with its own layout (Layout page); the file lands in "
            "<span class=mono>build/</span> and can be opened or shown in Finder when it is done.</p>"
            f"<form method=post action='/export/run?v={S.e(v['name'])}'><input type=hidden name=token value='{S.TOKEN}'>"
            f"<input type=hidden name=chapter value='{P.PAPER_ID}'>"
            f"<div class=opt><label for=kind>What to make</label><select name=kind id=kind>{kopts}</select></div>"
            "<p style='margin:10px 0 0'><label style='display:inline-flex;gap:8px;align-items:center'><input type=checkbox name=noabstract value=1 style='width:auto'> "
            "Leave out the abstract</label></p>"
            "<details class=adv><summary>Advanced options</summary><div class=opt style='margin-top:12px'>"
            f"<label for=csl>Citation style for this export only</label><select name=csl id=csl><option value=''>the paper’s style ({S.e(Path(cur).stem)})</option>{copts}</select>"
            "</div><p class=by style='margin-bottom:0'>The paper’s own style is set under Settings. Only in-text (author-date, numeric) styles work.</p></details>"
            "<div class=row><button>Make it</button></div></form>"
            + (f"<h2>Recent builds</h2><table class=recent><tbody>{recent}</tbody></table>" if recent else ""))
    return X.page(S, v, "Export", body)
