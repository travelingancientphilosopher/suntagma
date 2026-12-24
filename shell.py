"""shell.py --- the single-window workspace.

    /workspace        one window per volume or paper: a sidebar (Overview, To do, the chapters by part; a paper's outline),
                      a top bar (back, forward, the chapter's mode switch Write / Review / Changes / Layout, Go to, Sync,
                      running jobs), a chapter header (stage, authors, words; Bring in Word file, Send to author) and the
                      page itself in a frame. The modes are pages of their own: Write = writer.py (the whole text, editable), Review = Read
                      view, Changes = the changes view, Layout = Export for that chapter. The other tools are under More. Every existing page is shown in the frame unchanged (it hides its own
                      top navigation when it sees it is framed, see ui.js), so the app also still works in a plain browser tab.
    /shell/data       what the sidebar and the top bar show: chapters, open items, save state, running jobs
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import paths as P
from texchars import dashes
import who as WHO
import wording as WD

_CACHE: dict[str, tuple[float, dict]] = {}


def _title(c: dict) -> str:
    return dashes(re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", c.get("short_title") or c.get("title") or c.get("id") or "")))


def _outline(root: Path) -> list[dict]:
    """The paper's headings (levels 1-3), with the ids pandoc gives them, for the sidebar."""
    try:
        md = P.chapter_file(root, P.PAPER_ID).read_text(encoding="utf-8")
    except OSError:
        return []
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    import critic                                   # open suggestions: the headings as they are now (the old wording)
    md = re.sub(r"\{>>.*?<<\}", "", critic.decide_all(md, False), flags=re.S)
    md = re.sub(r"\A\s*---\n.*?\n(?:---|\.\.\.)\s*\n", "", md, flags=re.S)
    out = []
    for m in re.finditer(r"^(#{1,3})[ \t]+(.+?)[ \t]*(?:\{([^}]*)\})?[ \t]*$", md, re.M):
        t = re.sub(r"[*_`]|\[\^[^\]]*\]", "", m.group(2)).strip()
        ident = re.search(r"#([\w:.-]+)", m.group(3) or "")
        auto = re.sub(r"^[^a-z]+", "", re.sub(r"[^\w\s.-]", "", t.lower()).strip().replace(" ", "-"))
        out.append({"level": len(m.group(1)), "title": t, "id": ident.group(1) if ident else (auto or "section")})
    return out


def data(S, v: dict, fresh: bool = False) -> dict:
    root = Path(v["path"])
    key = f"{root}\n{WHO.user()}"
    now = time.time()
    if not fresh and key in _CACHE and now - _CACHE[key][0] < 12:
        base = _CACHE[key][1]
    else:
        import todo as TD
        rep = TD.report(S, root, fresh)
        base = {"chapters": [], "title": v["name"]}
        if rep.get("chapters"):
            for c in rep["chapters"]:
                if c.get("status") == "missing":
                    continue
                n = sum((c.get(k) or 0) for k in ("review_comments", "highlights", "todos", "unlinked_citations"))
                import overview as OV
                lab, dot, bg, fg = OV.stage(c.get("status"), root)
                base["chapters"].append({"id": c["id"], "number": c.get("number") or "", "title": _title(c), "status": c.get("status") or "",
                                         "open": n, "part": c.get("part") or "", "kind": c.get("kind") or "", "stage": lab, "dot": dot, "bg": bg, "fg": fg,
                                         "authors": [str(a) for a in (c.get("authors") or [])], "words": c.get("words_total") or 0,
                                         "wtext": c.get("words") or 0, "wnotes": c.get("words_notes") or 0, "wbib": c.get("words_bib") or 0, "comments": c.get("review_comments") or 0, "last_sent": c.get("last_sent") or ""})
        try:                                             # a returned Word file still to bring in: Changes mode opens its review
            import imports as IM
            ready = {}
            for e in IM.load_log(root):
                if e.get("state") == "ready":
                    ready[e.get("chapter")] = e["id"]
            for c in base["chapters"]:
                c["imp"] = ready.get(c["id"], "")
        except Exception:                                # noqa: BLE001
            pass
        vol = rep.get("volume") or {}
        base["editors"] = [str(x) for x in (vol.get("editors") or [])]
        base["paper"] = P.is_paper(root)
        if P.is_facing(root):                            # a facing translation: the book in its contents.yaml order
            try:
                import facing as FC
                base["facing"] = FC.sidebar(root)
                st = FC.FM.settings(root)
                base["sides"] = {"left": st["left-name"], "right": st["right-name"]}
                for x, e in zip(base["facing"], FC.FM.read_contents(root)):
                    if e.kind == "facing":
                        try:
                            x["words"] = FC.word_counts(root, e.target, S.tool_env(root))
                        except OSError:                  # no pandoc: the book is still listed, without this part's length
                            pass
                import people as PE                      # the people of either side, not only the volume's editors
                base["editors"] = PE.names(root)
            except Exception:                            # noqa: BLE001
                base["facing"] = []
        if base["paper"]:
            base["outline"] = _outline(root)
            if base["chapters"]:
                base["title"] = base["chapters"][0]["title"]
        try:
            import seen as SN
            base["new"] = sorted(SN.all_new(root))
        except Exception:                                  # noqa: BLE001
            base["new"] = []
        try:
            import yamledit as Y
            tp = P.toc_file(root)
            lines = tp.read_text(encoding="utf-8").split("\n") if tp.exists() else []
            vb = next((x for x in Y.entries(lines) if x["key"] == "volume"), None)
            if vb:
                t = next((x for x in Y.entries(lines, 2, vb["start"] + 1, vb["end"]) if x["key"] == "title"), None)
                if t and t["value"] and not base.get("paper"):
                    base["title"] = dashes(t["value"])
        except Exception:                                  # noqa: BLE001
            pass
        _CACHE[key] = (now, base)
    out = dict(base)
    try:
        out["conflicts"] = sum(S.CF.counts(root).values())
    except Exception:                                      # noqa: BLE001
        out["conflicts"] = 0
    sync = {"git": bool(v.get("git")), "dirty": 0, "ahead": 0, "behind": 0, "branch": ""}
    if v.get("git"):
        try:
            sync["dirty"] = len([1 for c, _ in S.V.porcelain(root) if not c.startswith("?")])
            ab = S.V.ahead_behind(root)
            if ab:
                sync["ahead"], sync["behind"] = ab[0], ab[1]
            import remotes as RM
            sync["web"] = RM.web_link(root)
            sync["branch"] = S.V.git(["rev-parse", "--abbrev-ref", "HEAD"], root).stdout.strip()
        except Exception:                                  # noqa: BLE001
            pass
    out["sync"] = sync
    import todo as TD
    out["todo"] = TD.count(S, v)
    out["volumes"] = [x["name"] for x in S.volumes()] if not S.ROOT_OVERRIDE else []
    out["current"] = v["name"]
    import exports as X
    out["jobs"] = [{"id": j["id"], "title": j["title"], "status": j["status"], "rc": j["rc"]}
                   for j in X.jobs_of(root)[:5] if j["status"] == "running" or time.time() - (j["ended"] or 0) < 90]
    out["ok"] = True
    return out


CSS = """
:root{--ac:#1F5C73;--line:#E3DED3;--mut:#5E656C;--bg:#FBFAF7;--side:#F3F0E8}
*{box-sizing:border-box}html,body{margin:0;height:100%;font:14px/1.45 -apple-system,system-ui,'Segoe UI',sans-serif;color:#23272B;background:var(--bg)}
button{font:inherit;cursor:pointer}
#app{display:grid;grid-template-columns:var(--sw,264px) minmax(0,1fr);grid-template-rows:48px auto 1fr;height:100vh}
#side{position:relative;grid-row:1/4;background:var(--side);border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
#vt{padding:14px 16px 10px;cursor:pointer}#vt .t{font:600 15px/1.25 Georgia,'Source Serif 4',serif;color:#1B1F23}#vt small{display:block;font:12px system-ui;color:var(--mut);margin-top:3px}
#vsw{margin-top:6px;max-width:100%;font:12px system-ui;color:var(--mut);background:transparent;border:1px solid var(--line);border-radius:6px;padding:2px 4px}
#nav{flex:1;overflow:auto;padding:2px 10px 10px}
#nav h4{font:600 11px system-ui;letter-spacing:.06em;text-transform:uppercase;color:var(--mut);margin:16px 8px 4px}#nav h4.hed{display:flex;align-items:center}#nav h4.hed .ed{margin-left:auto;text-transform:none;letter-spacing:0;font-weight:500;font-size:12px;color:var(--ac);cursor:pointer;opacity:0;padding:0 4px;border-radius:5px}#nav:hover h4.hed .ed{opacity:.85}#nav h4.hed .ed:hover{background:#EAE5D8;opacity:1}
.it{display:flex;align-items:center;gap:8px;padding:5px 8px;border-radius:7px;color:#23272B;text-decoration:none;cursor:pointer;line-height:1.3}
.it:hover{background:#EAE5D8}.it.on{background:#DCE9EE;color:#123E4F;font-weight:600}.it.sub.cur{background:#F8E7CF;color:#7A4A0E}.it.sub.cur:hover{background:#F3DDBE}
.it .n{width:18px;text-align:right;color:var(--mut);font-size:12px;flex:none;font-weight:400}.it .t{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.it.sub{padding-left:calc(8px + var(--lv,0)*14px);font-size:13.5px}
#secs{margin:1px 0 6px}#secs input{display:block;width:calc(100% - 26px);margin:4px 0 5px 26px;font:12.5px system-ui;padding:3px 8px;border:1px solid var(--line);border-radius:7px;background:#FBFAF7;color:#23272B;outline:none}#secs input:focus{border-color:#9DBFCB;background:#fff}
#secs .l{overflow-y:auto;overscroll-behavior:contain}.it.sec{align-items:baseline;padding:3px 8px 3px 26px;font-size:13px}.it.sec .n{width:calc(var(--nw,3ch) + 4px);text-align:left;font-variant-numeric:tabular-nums;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.it.sec.un .t{color:#8A9096}.it.sec.cur{background:#F8E7CF;color:#7A4A0E}.it.sec.cur .n,.it.sec.cur .t{color:inherit}.it.sec.cur:hover{background:#F3DDBE}.it.sec.hd{font-weight:600;padding-top:7px}.it.sec.hd .n{display:none}.it.sec.hd .t{padding-left:calc(var(--lv,0)*10px)}
.it.sec.sb{font-size:12.5px;color:var(--mut)}.it.sec.sb .t{padding-left:calc(var(--lv,0)*10px)}.it.sec.gap{padding-top:0;padding-bottom:0;line-height:1.2}#secs .none{padding:4px 8px 4px 26px;font-size:12.5px;color:var(--mut)}
.secarrow{cursor:pointer;border-radius:4px;text-align:center!important}.secarrow:hover{background:rgba(31,92,115,.14)}
.dot{width:8px;height:8px;border-radius:50%;flex:none;background:#CFC8B8}#nav a.it.isnew .t{font-weight:650}
.cnt{font-size:11.5px;background:#F6DCCD;color:#7A3410;border-radius:99px;padding:0 7px;flex:none;font-weight:400}.cnt.warn{background:#F3C9C0;color:#7A1F12}.cnt.ac{background:var(--ac);color:#fff}.cnt.nw{background:#DCE9EE;color:#123E4F}
#pbn{border:0;background:none;padding:0;font:inherit;color:inherit;text-align:left;cursor:pointer}#pbn:hover{color:#1F5C73;text-decoration:underline}
#pbox{position:relative;padding:0 8px 12px;margin:0 0 8px;border-bottom:1px solid var(--line);color:var(--mut);font-size:12.5px}
#pcm{white-space:nowrap}#vwc,#pcm{border:0;background:none;padding:0;margin-top:2px;font:inherit;color:var(--mut);cursor:pointer;text-decoration:underline dotted;text-underline-offset:3px}#vwc:hover,#pcm:hover{color:#1F5C73}
#vwcm{position:absolute;left:4px;right:4px;top:100%;z-index:40;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.16);padding:8px 10px;display:none;font-size:12.5px;color:#3B434B;max-height:60vh;overflow:auto}#vwcm.on{display:block}
#vwcm .r{display:flex;gap:10px;padding:2px 0}#vwcm .r>:first-child{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#vwcm .r b{font-weight:600}#vwcm .by{color:#8A9096;font-size:11.5px;margin:4px 0 6px}#vwcm .ch{border-top:1px solid #ECE7DC;padding-top:4px}#vwcm .og{margin-top:4px}#vwcm .r.c{color:#5E656C}
#tools{border-top:1px solid var(--line);padding:6px 10px 10px;position:relative}
#more{position:absolute;bottom:44px;left:10px;right:10px;background:#fff;border:1px solid #CFC8B8;border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.18);padding:6px;display:none;z-index:30}#more.on{display:block}
#top{grid-column:2;grid-row:1;display:flex;align-items:center;gap:10px;padding:0 14px;border-bottom:1px solid var(--line);background:var(--side)}
#top>button{border:1px solid transparent;background:none;color:#3B434B;border-radius:7px;padding:4px 9px}#top>button:hover:not([disabled]){background:#EAE5D8}#top>button[disabled]{opacity:.35;cursor:default}
#ttl{flex:1;min-width:0;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:0 4px}#ttl span{font-weight:400;color:var(--mut)}
#modes{display:none;background:#E7E2D6;border-radius:9px;padding:3px;gap:2px}#modes.on{display:flex}
#modes button{border:0;background:none;padding:4px 13px;border-radius:7px;color:#3B434B}#modes button:hover{background:#EFEBE2}#modes button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}
#srch{display:flex;justify-content:space-between;gap:14px;border:1px solid #D6CFC0;background:#fff;border-radius:8px;padding:5px 12px;color:var(--mut);min-width:120px;text-align:left;flex:none}#srch kbd{font:11px system-ui;color:#8A9096}
#ppl{display:none;border:0;background:transparent;padding:2px 3px;border-radius:16px;cursor:pointer;align-items:center}#ppl.on{display:flex}#ppl:hover,#ppl[aria-expanded=true]{background:#DCE9EE}
#ppl i{width:24px;height:24px;border-radius:50%;color:#fff;font:700 10px/24px system-ui;font-style:normal;text-align:center;border:2px solid #F3F0E8;margin-left:-7px;position:relative}#ppl i:first-child{margin-left:0}#ppl i.nw::after{content:'';position:absolute;top:-1px;right:-1px;width:7px;height:7px;border-radius:50%;background:#E0782F;border:1.5px solid #F3F0E8}#ppl i.more{background:#C9C2B3;color:#3B434B}
#ppop{right:150px;width:360px;font-size:13.5px;overflow:hidden}#ppop .hd{display:flex;align-items:baseline;gap:8px;padding:12px 14px 8px}#ppop .hd b{font-size:14px}#ppop .hd span{color:#5E656C;font-size:12px}#ppop .hd button{margin-left:auto;border:0;background:none;font-size:18px;line-height:1;color:#8A9096;cursor:pointer}
#ppop .pp{display:flex;gap:10px;padding:10px 14px;border-top:1px solid #F0ECE3}#ppop .av{flex:none;width:30px;height:30px;border-radius:50%;color:#fff;font:700 11.5px/30px system-ui;text-align:center}
#ppop .pp .nm{display:flex;gap:6px;align-items:baseline;flex-wrap:wrap}#ppop .pp .rl,#ppop .pp .em,#ppop .pp .dt{color:#5E656C;font-size:12px}#ppop .pp .em{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#ppop .pp .hw{margin-top:3px;font-size:12px}
#ppop .pp .ac{display:flex;gap:12px;margin-top:5px}#ppop .pp .ac a{color:#1F5C73;font-size:12.5px;cursor:pointer;text-decoration:none}#ppop .pp .ac a:first-child{font-weight:600}#ppop .pp .ac a:hover{text-decoration:underline}
#ppop .pp .ac a.ed{font-weight:400!important;color:#5E656C}#ppop{max-height:calc(100vh - 80px);overflow-y:auto!important}#ppop .pf{padding:12px 14px;border-top:1px solid #F0ECE3;background:#FBFAF6}#ppop .pf label{display:grid;grid-template-columns:78px 1fr;gap:8px;align-items:center;margin:0 0 6px}#ppop .pf label span{color:#5E656C;font-size:12.5px}#ppop .pf input,#ppop .pf select{font:13px system-ui;border:1px solid #D6CFC0;border-radius:6px;padding:4px 8px;background:#fff;width:100%;box-sizing:border-box;min-width:0}#ppop .pf input[readonly]{background:none;border-color:transparent}#ppop .pf .nt{font-size:12px;color:#5E656C;margin-left:86px}#ppop .pf .er{font-size:12.5px;color:#A33B0E}#ppop .pf .bt{display:flex;gap:8px;margin-top:8px}#ppop .pf button{border:1px solid #D6CFC0;background:#fff;border-radius:6px;padding:4px 12px;font-size:12.5px;cursor:pointer}#ppop .pf button.pr{border-color:#1F5C73;background:#1F5C73;color:#fff}#ppop .pf button.rm{border-color:transparent;background:none;color:#A33B0E;padding:4px 0}
#ppop .ft{display:flex;gap:8px;align-items:center;padding:10px 14px;background:#F8F6F1;border-top:1px solid #E3DED3}#ppop .ft button{border:1px solid #D6CFC0;background:#fff;border-radius:6px;padding:4px 10px;font-size:12.5px;cursor:pointer}#ppop .ft button.pr{border-color:#1F5C73;background:#1F5C73;color:#fff}#ppop .ft span{margin-left:auto;color:#5E656C;font-size:12px}
#ppop .inv{display:none;gap:6px;padding:8px 14px;border-top:1px solid #E3DED3;background:#F8F6F1}#ppop .inv.on{display:flex}#ppop .inv input{flex:1;border:1px solid #D6CFC0;border-radius:6px;padding:4px 8px;font:inherit;font-size:13px}#ppop .inv button{border:0;background:#1F5C73;color:#fff;border-radius:6px;padding:4px 10px;font-size:12.5px}#ppop .msg{padding:0 14px 8px;font-size:12px;color:#5E656C;background:#F8F6F1}
#sy{display:flex;align-items:center;gap:7px;color:#4A5158;padding:3px 4px 3px 10px;border:1px solid var(--line);border-radius:8px;background:#fff;white-space:nowrap}
#sy button{border:0;background:var(--ac);color:#fff;font-weight:600;padding:4px 12px;border-radius:6px}#sy button:hover{background:#174A5E}
.led{width:9px;height:9px;border-radius:50%;background:#5EA06A}.led.d{background:#D9A520}.led.b{background:#4F84B3}
#jobs{display:none;align-items:center;gap:7px;border:1px solid #B9D3DC;background:#E8F1F4;border-radius:8px;padding:3px 10px;cursor:pointer;color:#134558;max-width:260px;overflow:hidden;white-space:nowrap}
#jobs span{min-width:0;overflow:hidden;text-overflow:ellipsis}#jobs i{width:12px;height:12px;border:2px solid var(--ac);border-top-color:transparent;border-radius:50%;animation:sp .8s linear infinite;flex:none}@keyframes sp{to{transform:rotate(360deg)}}
#jobs.done i,#jobs.fail i{animation:none;border-color:#3E8A4A;background:#3E8A4A}#jobs.fail i{border-color:#A33B0E;background:#A33B0E}
#tlbar{display:none}html.desk #tlbar{display:block;height:40px;flex:none}html.desk #vt{padding-top:2px}html.desk #app.noside #top{padding-left:86px}@media(max-width:820px){html.desk #top{padding-left:86px}}#app.noside{grid-template-columns:0 minmax(0,1fr)}#app.noside #side{display:none}
#app.focus{grid-template-columns:0 minmax(0,1fr)}#app.focus #side{display:none}#app.focus #top{display:none}#app.focus{grid-template-rows:40px auto 1fr}#app.focus .vf{grid-column:2;grid-row:2/4}#app.fc #top #focb{display:flex}#focx{position:fixed;top:8px;right:14px;z-index:70;display:none;align-items:center;gap:8px;font:12px system-ui;color:#A3A8AD;opacity:.55;transition:opacity .2s}#app.focus~#focx,#focx.on{display:flex}#focx:hover{opacity:1}#focx button{font:12px system-ui;color:#5E656C;background:rgba(250,248,243,.9);border:1px solid #DDD6C6;border-radius:6px;padding:2px 9px;cursor:pointer}#focx button:hover{background:#fff;color:#123E4F}html.desk #focx{top:15px}#fdrag{position:fixed;left:0;right:0;top:0;height:40px;z-index:69;display:none}html.desk #app.focus~#fdrag{display:block}
#top .ic{display:flex;align-items:center;justify-content:center;border:0;background:none;color:#3B434B;border-radius:7px;padding:5px 7px}#top .ic:hover{background:#EAE5D8}#top .ic[aria-pressed=true]{background:#DCE9EE;color:#123E4F}
#ttl .pill{font-size:12px;font-weight:400;padding:1px 8px;border-radius:99px;margin-left:8px}#top{-webkit-user-select:none;user-select:none;cursor:default}#top input{-webkit-user-select:text;user-select:text;cursor:text}#ttl .pill{cursor:pointer;border:0;font:inherit;font-size:12px;display:inline-flex;align-items:center;gap:4px}#ttl .pill:hover{filter:brightness(.96)}#ttl .pill::after{content:'';width:0;height:0;border:4px solid transparent;border-top-color:currentColor;border-bottom:0;opacity:.6;margin-left:1px}#stpop{min-width:210px;padding:6px}#stpop a{display:flex;align-items:center;gap:9px;padding:6px 10px;border-radius:7px;color:#23272B;text-decoration:none;cursor:pointer}#stpop a:hover{background:#F1EEE6}#stpop a i{width:9px;height:9px;border-radius:50%;flex:none}#stpop a.on{font-weight:600}#stpop a.on::after{content:'✓';margin-left:auto;color:#1F5C73}#stpop hr{border:0;border-top:1px solid #E6E1D6;margin:5px 4px}#stpop a.ed{color:#4A5158}
#sysh{position:fixed;inset:0;background:rgba(30,30,30,.35);z-index:60;display:none;align-items:center;justify-content:center}#sysh.on{display:flex}
#sysh .b{background:#F9F7F2;border-radius:14px;box-shadow:0 18px 60px rgba(0,0,0,.3);width:min(560px,94vw);max-height:86vh;overflow:auto;padding:20px 22px}
#sysh h2{font:600 17px system-ui;margin:0 0 4px}#sysh h3{font:600 12px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C;margin:14px 0 6px}
#sysh p{color:#5E656C;font-size:13px;margin:0 0 10px}#sysh ul{margin:0 0 6px;padding-left:18px;font-size:13px;line-height:1.6}
#sysh label.r{display:flex;align-items:baseline;gap:8px;padding:5px 8px;background:#fff;border:1px solid #E3DED3;border-radius:8px;margin-bottom:4px;font-size:13px;cursor:pointer}
#sysh label.r input{flex:none;position:relative;top:1px}#sysh label.r .t{min-width:0}#sysh label.r .t i{display:block;font-style:normal;color:#5E656C;font-size:12px;overflow-wrap:anywhere}
#sysh .fl{margin:0 0 8px 26px;display:none}#sysh .all .fl{display:block}#sysh .fl label{display:flex;align-items:baseline;gap:7px;padding:2px 0;font-size:12px;cursor:pointer}#sysh .fl code{word-break:break-all}#sysh .fl small{margin-left:auto;color:#5E656C;white-space:nowrap}
#sysh .b{position:relative;display:flex;flex-direction:column}#sysh .in{flex:1 0 auto}#sysh button.lk.wb{position:absolute;top:20px;right:22px}
#sysh button.lk{border:0;background:none;color:var(--ac);font:13px system-ui;padding:2px 0;cursor:pointer}#sysh button.lk:hover{text-decoration:underline}
#sysh label.r code{font-size:12.5px;word-break:break-all}#sysh label.r small{margin-left:auto;color:#8A8F94;white-space:nowrap}
#sysh input.msg{width:100%;box-sizing:border-box;margin-top:4px;padding:6px 8px;border:1px solid #D6CFC0;border-radius:7px;font:13px system-ui}
#sysh .f{display:flex;gap:8px;align-items:center;margin-top:4px;flex:none}#sysh .f .sp{flex:1}
#sysh button.p{border:0;background:var(--ac);color:#fff;font-weight:600;border-radius:7px;padding:6px 14px;cursor:pointer}#sysh button.p:disabled{opacity:.5;cursor:default}
#sysh button.s{border:1px solid #D6CFC0;background:#fff;border-radius:7px;padding:6px 12px;cursor:pointer}#sysh .err{color:#A33;font-size:13px}
#top .tb{border:0;background:none;color:#3B434B;border-radius:7px;padding:5px 9px;white-space:nowrap}#top .tb:hover{background:#EAE5D8}#top .tb[aria-pressed=true],#top .tb[aria-expanded=true]{background:#DCE9EE;color:#123E4F;font-weight:600}
#top .rvo{display:none}#app.rv #top .rvo{display:flex}#top .cho{display:none}#app.ch #top .cho{display:flex}#app.fc #top #moreb{display:flex}#top #panb{display:none!important}
#send,#viewb{display:none!important}   /* Send to author is in the ··· menu; the view options are on the page's chips */
#send{border:0;background:var(--ac);color:#fff;font-weight:600;border-radius:7px;padding:5px 12px;white-space:nowrap}#send:hover{background:#174A5E}
.pop{position:absolute;top:44px;z-index:40;background:#fff;border:1px solid #D6CFC0;border-radius:12px;box-shadow:0 12px 36px rgba(0,0,0,.16);display:none}.pop.on{display:block}
#vpop .lab{display:flex;align-items:center}#vpop .xa{margin-left:auto;display:flex;gap:2px}#vpop .xa button{display:inline-flex;align-items:center;gap:3px;border:0;background:none;color:#1F5C73;font:500 11.5px system-ui;padding:2px 6px;border-radius:6px;cursor:pointer}#vpop .xa button:hover{background:#E6F0F3}#vpop{right:150px;width:300px;padding:14px;flex-direction:column;gap:14px}#vpop.on{display:flex}#vpop .lab{font-size:12px;font-weight:600;color:var(--mut);margin-bottom:6px}
#vpop .seg{display:flex;background:#EEEAE1;border-radius:8px;padding:2px;gap:2px}#vpop .seg button{flex:1;border:0;border-radius:6px;padding:5px 6px;background:transparent;color:#4A5158}#vpop .seg button.on{background:#fff;color:#123E4F;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}#vpop label{display:flex;gap:8px;align-items:center;margin-top:8px}#vpop .note{font-size:12px;color:var(--mut)}#vpop .act{border:1px solid #D6CFC0;background:#fff;border-radius:7px;padding:5px 10px;text-align:left}
#mpop{right:12px;min-width:240px;padding:6px}#mpop hr{border:0;border-top:1px solid #ECE7DC;margin:5px 4px}#mpop .mrow{display:flex;align-items:center;gap:10px;padding:4px 10px;font-size:13px;color:#4A5158}#mpop .mrow>span:first-child{flex:1}#mpop .seg{display:flex;background:#EEEAE1;border-radius:7px;padding:2px;gap:2px}#mpop .seg button{border:0;border-radius:5px;padding:3px 8px;background:transparent;color:#4A5158;font:12px system-ui;cursor:pointer}#mpop .seg button.on{background:#fff;color:#1F2328;box-shadow:0 1px 2px rgba(0,0,0,.12)}#mpop a{display:block;padding:7px 10px;border-radius:7px;color:#23272B;text-decoration:none;cursor:pointer}#mpop a:hover{background:#F1EEE6}
#top{position:relative;gap:6px}#ttl{flex:1 1 160px;min-width:120px}#sytx{max-width:170px;overflow:hidden;text-overflow:ellipsis}@media(max-width:1560px){#sytx{display:none}#srch{min-width:0}#srch .w{display:none}}@media(max-width:1180px){#app.rv #srch{display:none}}
iframe.vf{grid-column:2;grid-row:2/4;width:100%;height:100%;border:0;background:var(--bg);display:block;min-height:0}iframe.vf.back{visibility:hidden}#prog{grid-column:2;grid-row:2;align-self:start;height:2px;background:#1F5C73;width:0;opacity:0;z-index:5;transition:width 2.5s cubic-bezier(.1,.7,.3,1),opacity .2s}#prog.on{width:85%;opacity:1}
html.busy,html.busy *{cursor:progress!important}
#sheet{position:fixed;inset:0;background:rgba(30,30,30,.35);z-index:60;display:none;align-items:center;justify-content:center;padding:4vh 20px}#sheet .b{position:relative;width:min(860px,100%);height:min(760px,92vh);background:#F9F7F2;border-radius:14px;box-shadow:0 18px 60px rgba(0,0,0,.3);overflow:hidden}#sheet iframe{position:absolute;inset:0;border:0;width:100%;height:100%}#sheet .x{position:absolute;top:10px;right:12px;z-index:2;border:0;background:none;font-size:22px;line-height:1;color:#5E656C;cursor:pointer}
#dropov{position:fixed;inset:0;z-index:70;display:none;align-items:center;justify-content:center;background:rgba(31,92,115,.16);border:3px dashed #1F5C73}#dropov .b{background:#fff;border-radius:14px;padding:22px 30px;box-shadow:0 12px 40px rgba(0,0,0,.2);display:flex;flex-direction:column;gap:4px;text-align:center;font-size:15px;pointer-events:none}#dropov .b span{color:#5E656C;font-size:13.5px}
#pal{position:fixed;inset:0;background:rgba(30,30,30,.35);z-index:50;display:none;align-items:flex-start;justify-content:center;padding-top:14vh}
#pal .b{background:#fff;border-radius:12px;width:min(560px,92vw);box-shadow:0 14px 48px rgba(0,0,0,.3);overflow:hidden}
#pal input{width:100%;border:0;border-bottom:1px solid var(--line);padding:14px 16px;font:16px system-ui;outline:none}
#pl{max-height:50vh;overflow:auto;padding:6px}#pl .p{padding:7px 10px;border-radius:7px;cursor:pointer;display:flex;gap:10px}#pl .p.on{background:#DCE9EE}#pl .p small{margin-left:auto;color:#8A9096}
#mini{position:fixed;top:48px;right:16px;z-index:55;display:none;align-items:center;gap:6px;background:#fff;border:1px solid #D6CFC0;border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.14);padding:6px 8px;font:13px system-ui}#mini.on{display:flex}#mini label{color:#4A5158;white-space:nowrap}#mini input{font:14px system-ui;border:1px solid #D6CFC0;border-radius:6px;padding:4px 8px;width:230px}#mini button{border:0;background:none;border-radius:6px;padding:3px 8px;cursor:pointer;color:#23272B}#mini button:hover{background:#EAE5D8}#mini button.pri{background:#1F5C73;color:#fff}#mini .mm{color:#5E656C;min-width:0}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#1B1F23;color:#fff;padding:8px 16px;border-radius:99px;display:none;z-index:60}#toast button{border:0;background:none;color:#9CD0E4;font:inherit;font-weight:600;margin-left:10px;padding:0;cursor:pointer}
@media(max-width:820px){#app,#app.noside{grid-template-columns:1fr}#side{display:none}#top,iframe.vf,#prog{grid-column:1}}
"""

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>%APP%</title><style>%CSS%</style>
<div id=app>
<aside id=side><div id=tlbar data-tauri-drag-region></div><div id=vt></div><div id=nav></div>
<div id=tools><div id=more role=menu></div><a class=it id=morebtn><span class=n>⋯</span><span class=t>More</span></a></div></aside>
<header id=top data-tauri-drag-region=deep><button class=ic id=sideb type=button title="Show or hide the sidebar (⌘\\)" aria-label="Sidebar" aria-pressed=true><svg width=18 height=18 viewBox="0 0 18 18" fill=none stroke=currentColor stroke-width=1.5 aria-hidden=true><rect x=2 y=3 width=14 height=12 rx=2></rect><path d="M7 3v12"></path></svg></button><button id=bk title="Back (⌘[)" disabled>←</button><button id=fw title="Forward (⌘])" disabled>→</button><div id=ttl></div>
 <nav id=modes aria-label=Mode><button data-m=text title="Read or edit the text (⌘1)">Text</button><button data-m=changes title="⌘2">Changes</button><button data-m=layout title="⌘3">Layout</button></nav>
 <button type=button class="tb rvo" id=viewb aria-expanded=false aria-haspopup=dialog>View ▾</button><button type=button class="tb rvo" id=focb aria-pressed=false title="Focus: only the text (⇧⌘F)">Focus</button><button type=button class="ic rvo" id=panb aria-pressed=true title="Show or hide the side panel: notes, comments, suggestions (⌥⌘\\)" aria-label="Side panel"><svg width=18 height=18 viewBox="0 0 18 18" fill=none stroke=currentColor stroke-width=1.5 aria-hidden=true><rect x=2 y=3 width=14 height=12 rx=2></rect><path d="M11 3v12"></path></svg></button><div id=jobs></div><button id=srch type=button title="Go to a chapter, a page or an action (⌘K)"><span class=w>Go to…</span> <kbd>⌘K</kbd></button>
 <button type=button id=ppl aria-haspopup=dialog aria-expanded=false title="Who works on this chapter"></button><div class=pop id=ppop role=dialog aria-label="People"></div><div id=sy><span class=led id=led></span><span id=sytx></span><button id=syb type=button>Sync</button></div><button type=button class="tb cho" id=moreb aria-expanded=false aria-haspopup=menu title="Details, comments, asks for the author, bring in a Word file" style="font-weight:700">···</button><button type=button class=cho id=send>Send to author…</button><div class=pop id=vpop role=dialog aria-label="View options"></div><div class=pop id=mpop role=menu></div><div class=pop id=stpop role=menu></div></header><div id=sysh role=dialog aria-modal=true aria-label="Sync"><div class=b id=syb2></div></div>
<iframe id=view name=view class=vf aria-label="page"></iframe><div id=prog></div>
</div><div id=fdrag data-tauri-drag-region></div><div id=focx><span id=focv></span><button type=button id=focxb title="Back to the panels (Esc or ⇧⌘F)">Exit Focus · Esc</button></div>
<div id=pal><div class=b><input id=pi placeholder="Go to a chapter, a page, or an action…" autocomplete=off><div id=pl></div></div></div>
<div id=sheet role=dialog aria-modal=true><div class=b><button class=x type=button aria-label=Close onclick="unsheet()">×</button><iframe title="dialog"></iframe></div></div>
<div id=dropov><div class=b><b>Drop the returned Word file</b><span id=dropto></span></div></div>
<div id=mini role=dialog aria-label=Find><label id=mlab for=mi>Find</label><input id=mi autocomplete=off><span class=mm id=mmsg></span><span id=mbtns></span><button type=button id=mx aria-label=Close>×</button></div><div id=toast></div>
<form id=syf method=post target=view style="display:none"><input type=hidden name=token value="%TOKEN%"><input type=hidden name=commit value=1></form>
<script src=/static/sections.js></script><script src=/static/stages.js></script>
<script>
const V=%V%,TOKEN="%TOKEN%";const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const withV=u=>{if(!V)return u;const h=u.indexOf('#'),p=h<0?u:u.slice(0,h),f=h<0?'':u.slice(h);return p+(p.includes('?')?'&':'?')+'v='+encodeURIComponent(V)+f};   // ?v= before any #heading, or the server never sees it
let view=$('#view');let D=null,jobSeen={},CUR=null,MODE=null;
// the More menu: only what has no place of its own (Dec 17). The rest is elsewhere: references and layout in the sidebar,
// history in Saved versions, other projects in File ▸ Open Recent, and every page in ⌘K
const TOOLS=[['Contents: parts and order','/toc','≡','vol'],['Export the whole volume…','/layout?volume=1','⇩','vol'],['Export the whole book','/facing-layout','⇩','facing'],['Import Word or PDF','/import','⇪'],['Spelling and style','/spelling','Aa'],['Project settings','/settings','⚙'],['App settings','/app-settings','⚙','web'],['Help','/help','?']];
function web(){return D&&D.sync&&D.sync.web&&D.sync.web.url?D.sync.web:null}   // the shared copy's page: {url, name}
function go(u){if(/^https?:/.test(u)){fetch('/open-url?u='+encodeURIComponent(u));return}if(/^\\/(new|volumes|app-settings|setup)(?:[?#]|$)/.test(u)){sheet(u);return}
 // what is being typed is saved before the next page reads the file (a frame swapped out does not always say it is leaving)
 const n=go.n=(go.n||0)+1;let k=null;try{const w=view.contentWindow;if(w&&w.__flush)k=w.__flush()}catch(e){}
 if(!k||!k.then){go1(u);return}
 let late=0;Promise.race([k.catch(()=>false),new Promise(r=>late=setTimeout(()=>r('late'),4000))]).then(ok=>{clearTimeout(late);if(n!==go.n)return;
  if((ok===false||ok==='late')&&go.held!==u){go.held=u;setTimeout(()=>{if(go.held===u)go.held=null},15000);toast('Your last words are not saved yet, so this page stays open. Choose it again to leave without them.');return}go.held=null;go1(u)})}
let LASTCH='';   // Layout, chosen where no chapter is open: the one looked at last
function go1(u){if(LASTCH&&chap(LASTCH)&&(u==='/layout'||u==='/layout?volume=1'))u+=(u.includes('?')?'&':'?')+'chapter='+encodeURIComponent(LASTCH);
 const f=document.createElement('iframe');f.className='vf back';f.setAttribute('aria-label','page');f.src=withV(u);f.addEventListener('load',()=>loaded(f));
 if(PEND)PEND.remove();PEND=f;view.after(f);clearTimeout(go.t);go.t=setTimeout(()=>{if(PEND===f)$('#prog').classList.add('on')},250)}
let PEND=null,HIST=[],HI=-1,HNAV=false;
// Waiting shown the same way everywhere: the thin bar under the toolbar and a busy pointer, whenever something the person
// started (a click or a key, here or in the page) takes longer than a moment: a request to the app, or the page itself
// sending a form. Background checks (the 20 s refresh) do not count. Pages report theirs with {busy:±1} or {busy:'nav'}.
let BUSY=0,FBUSY=0,LASTIN=0,LASTEND=0;
function busy(d){BUSY=Math.max(0,BUSY+d);const on=BUSY+FBUSY>0;clearTimeout(busy.t);
 if(on)busy.t=setTimeout(()=>{if(BUSY+FBUSY>0){$('#prog').classList.add('on');document.documentElement.classList.add('busy')}},250);
 else{LASTEND=Date.now();document.documentElement.classList.remove('busy');if(!PEND)$('#prog').classList.remove('on')}}
addEventListener('pointerdown',()=>LASTIN=Date.now(),true);addEventListener('keydown',()=>LASTIN=Date.now(),true);
{const F=window.fetch.bind(window);window.fetch=(...a)=>{const n=Date.now(),mine=n-LASTIN<1500||BUSY>0||n-LASTEND<300;if(!mine)return F(...a);busy(1);return F(...a).finally(()=>busy(-1))}}
addEventListener('message',e=>{if(e.origin!==location.origin||!e.data||e.data.busy==null)return;
 if(e.data.busy==='nav'){if(e.source===view.contentWindow){FBUSY=1;busy(0);clearTimeout(busy.n);busy.n=setTimeout(()=>{FBUSY=0;busy(0)},60000)}}else{FBUSY=Math.max(0,FBUSY+(+e.data.busy||0));busy(0)}});
// pages inside call this for their own links, so every move uses the frame behind (no blank page in between)
window.__go=u=>go(u.replace(/([?&])v=[^&#]*&?/,'$1').replace(/[?&](?=#|$)/,''));
// Open and New are dialogs: in the desktop app a window of their own, in a browser a box above the page
if(window.__desktop)document.documentElement.classList.add('desk');
function sheet(u){if(window.__desktop){location.href='/desktop/sheet?p='+encodeURIComponent(withV(u));return}
 const o=$('#sheet');o.querySelector('iframe').src=withV(u);o.style.display='flex';veWin(o.querySelector('.b'),u.split(/[?#]/)[0].slice(1))}   // each page has its own size (winsize.js)
function unsheet(){const o=$('#sheet');o.style.display='none';o.querySelector('iframe').src='about:blank'}
// ---- a chapter and its four modes
function modeUrl(id,m){const c=chap(id)||{};const e=encodeURIComponent(id);
 if(m==='write')return '/write/'+e;if(m==='changes'&&c.imp)return '/import/review/'+c.imp;if(m==='changes')return '/changes/'+e+'?since='+((D&&D.new||[]).includes(id)?'seen':'last');   // new from others, or since the last saved version
 if(m==='layout')return '/layout/'+e;if(m==='details')return '/chapter/'+e;return '/read/'+e}
// Text mode is one mode with two states: Read (the typeset page, comments and highlights) and Edit (the continuous editor)
function textState(){return LS.get('ve-text','read')}
function openChapter(id,m){m=m||'text';if(id&&id.startsWith('f:')){const e=encodeURIComponent(id.slice(2));go(m==='changes'?'/facing-changes/'+e:m==='layout'?'/facing-layout?part='+e:'/facing/'+e);return}if(m==='text')m='review';   // a chapter always opens read-only; Edit text unlocks itelse if(m==='read')m='review';else if(m==='edit')m='write';
 if(m==='review'||m==='write')LS.set('ve-text',m==='write'?'edit':'read');go(modeUrl(id,m))}
// a text at its open comments: where it is already open (Read, Edit or a translation's part) the page itself shows them
function showComments(id){try{const w=view.contentWindow;if(CUR===id&&(MODE==='review'||MODE==='write')&&w.__cmGo&&w.__cmGo())return}catch(e){}
 go((id.startsWith('f:')?'/facing/'+encodeURIComponent(id.slice(2)):'/read/'+encodeURIComponent(id))+'?cm=1')}
window.openChapter=openChapter;window.showComments=showComments;window.refreshShell=()=>refresh(true);
function chap(id){return D&&D.chapters.find(c=>c.id===id)}
function modeOf(p){const fm=p.match(/^\\/facing(-changes)?\\/([^/?#]+)/)||p.match(/^\\/facing-layout\\?(?:.*&)?part=([^&]+)/);if(fm){const st=decodeURIComponent(fm[fm.length-1]);return ['f:'+st,fm[1]&&fm.length===3?'changes':/^\\/facing-layout/.test(p)?'layout':'review']}const m=p.match(/^\\/(read|changes|versions|chapter|write|layout)\\/([^/?#]+)/);if(m)return [decodeURIComponent(m[2]),m[1]==='write'?'write':m[1]==='layout'?'layout':m[1]==='read'?(/[?&]view=md/.test(p)?'write':(/[?&]rev=/.test(p)?'changes':'review')):(m[1]==='chapter'?'details':'changes')];
 const x=p.match(/^\\/(?:asks|issues|import)\\?(?:.*&)?chapter=([^&]+)/);if(x)return [decodeURIComponent(x[1]),null];const ir=p.match(/^\\/import\\/review\\/([0-9a-f]+)/);if(ir&&D){const c=D.chapters.find(c=>c.imp===ir[1]);if(c)return [c.id,'changes']}return [null,null]}
$$('#modes button').forEach(b=>b.onclick=()=>{if(CUR)openChapter(CUR,b.dataset.m)});
function header(){if(CUR&&CUR.startsWith('f:')){$('#modes').classList.add('on');$$('#modes button').forEach(b=>b.classList.toggle('on',b.dataset.m===(MODE==='review'?'text':MODE)));$('#app').classList.remove('ch','rv','wr');$('#app').classList.add('fc');if(!focusable())focus(false,true);else if($('#app').classList.contains('focus'))try{view.contentWindow.postMessage({focus:true},location.origin)}catch(e){};$('#mpop').classList.remove('on');people();return}$('#app').classList.remove('fc');const c=chap(CUR);if(c)LASTCH=CUR;people();const tm=MODE==='review'||MODE==='write';$('#modes').classList.toggle('on',!!c);$$('#modes button').forEach(b=>b.classList.toggle('on',b.dataset.m===(tm?'text':MODE)));
 if(c&&tm)LS.set('ve-text',MODE==='write'?'edit':'read');
 $('#app').classList.toggle('ch',!!c);$('#app').classList.toggle('rv',!!c&&(tm||MODE==='changes'));$('#app').classList.toggle('wr',!!c&&MODE==='write');if(!(c&&tm))focus(false,true);else if($('#app').classList.contains('focus'))try{view.contentWindow.postMessage({focus:true},location.origin)}catch(e){}
 if(!c){$('#mpop').classList.remove('on');return}const e=encodeURIComponent(CUR);
 $('#send').textContent=D.paper?'Send to…':'Send to author…';$('#send').onclick=()=>{const w=view.contentWindow;if(MODE==='layout'&&w.sendOpen)w.sendOpen();else go('/layout/'+e+'?send=1')};
 const m=$('#mpop');m.innerHTML='';const a=(t,u)=>{const x=document.createElement('a');x.setAttribute('role','menuitem');x.textContent=t;x.onclick=()=>{m.classList.remove('on');$('#moreb').setAttribute('aria-expanded','false');go(u)};m.append(x)};
 {const x=document.createElement('a');x.setAttribute('role','menuitem');x.textContent='Send to…';x.style.fontWeight='600';x.onclick=()=>{m.classList.remove('on');$('#moreb').setAttribute('aria-expanded','false');$('#send').click()};m.append(x);m.append(document.createElement('hr'))}
 a('Details','/chapter/'+e);{const x=document.createElement('a');x.setAttribute('role','menuitem');x.textContent='People…';x.onclick=ev=>{ev.stopPropagation();pplOpen()};m.append(x)}a('Comments','/issues?kind=comment&chapter='+e);if(!D.paper)a('Asks for the author','/asks?chapter='+e);a('Bring in a Word file…','/import');
 if(MODE==='review'){const x=document.createElement('a');x.setAttribute('role','menuitem');x.textContent='Listed works…';x.onclick=()=>{m.classList.remove('on');try{view.contentWindow.Nocite.open(CUR)}catch(z){}};m.append(x)}
 if(MODE==='review'||MODE==='write'||MODE==='changes'){m.append(document.createElement('hr'));const o=vget();
  [['Text size','size',[['s','S'],['m','M'],['l','L']]],['Line length','width',[['n','Narrow'],['m','Medium'],['w','Wide']]]].forEach(([lab,k,opts])=>{const r=document.createElement('div');r.className='mrow';r.innerHTML='<span></span><span class=seg></span>';r.firstChild.textContent=lab;
   opts.forEach(([v,t])=>{const b=document.createElement('button');b.type='button';b.textContent=t;b.className=vget()[k]===v?'on':'';b.onclick=ev=>{ev.stopPropagation();vset(k,v);r.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b))};r.lastChild.append(b)});m.append(r)})}
 // the chapter's facts: the page shows them in a card beside its title (ui.js)
 try{view.contentWindow.postMessage({info:{id:c.id,words:c.words,comments:c.comments,sent:c.last_sent,stage:c.stage,bg:c.bg,fg:c.fg}},location.origin)}catch(z){}}
// a translation's ··· : the part's own menu (the page gives it) and the same Text size / Line length rows as a chapter's
function fcMenu(){const m=$('#mpop');m.innerHTML='';const close=()=>{m.classList.remove('on');$('#moreb').setAttribute('aria-expanded','false')};let its=[];try{its=view.contentWindow.__moreItems()||[]}catch(z){}
 its.forEach(x=>{if(!x){if(m.lastChild&&m.lastChild.tagName!=='HR')m.append(document.createElement('hr'));return}const a=document.createElement('a');a.setAttribute('role',x.on===undefined?'menuitem':'menuitemcheckbox');a.textContent=(x.on===undefined?'':(x.on?'✓ ':'   '))+x.label;if(x.title)a.title=x.title;a.onclick=()=>{close();x.fn()};m.append(a)});
 {const x=document.createElement('a');x.setAttribute('role','menuitem');x.textContent='People…';x.onclick=ev=>{ev.stopPropagation();pplOpen()};m.append(x)}
 if(m.lastChild&&m.lastChild.tagName!=='HR')m.append(document.createElement('hr'));sizeRows(m)}
function sizeRows(m){[['Text size','size',[['s','S'],['m','M'],['l','L']]],['Line length','width',[['n','Narrow'],['m','Medium'],['w','Wide']]]].forEach(([lab,k,opts])=>{const r=document.createElement('div');r.className='mrow';r.innerHTML='<span></span><span class=seg></span>';r.firstChild.textContent=lab;
  opts.forEach(([v,t])=>{const b=document.createElement('button');b.type='button';b.textContent=t;b.className=vget()[k]===v?'on':'';b.onclick=ev=>{ev.stopPropagation();vset(k,v);r.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b))};r.lastChild.append(b)});m.append(r)})}
// the desktop app's menus: what does not apply to the page in view is grayed out (the app keeps a list per window)
function menuOff(){const fc=!!(CUR&&CUR.startsWith('f:')),ch=!!CUR&&!fc,text=MODE==='review'||MODE==='write',edit=ch&&MODE==='write',rv=$('#app').classList.contains('rv'),off=[];
 const no=(c,...ids)=>{if(c)off.push(...ids)};
 no(!CUR,'mode:text','mode:changes','mode:layout');no(!(ch&&text),'mode:toggle');
 no(!edit,'insert:note','insert:cite','insert:xref','insert:table','insert:grc','insert:suggest');
 no(!(ch&&(text||MODE==='changes')),'insert:comment');no(!(ch&&text)&&!(fc&&MODE==='review'),'insert:markdown');
 no(!focusable(),'focus');no(!rv&&!(fc&&MODE==='review'),'panel','view:res','view:size=s','view:size=m','view:size=l','view:width=n','view:width=m','view:width=w');
 no(!ch,'chapter:send','chapter:import','chapter:details');no(!CUR,'chapter:stage','chapter:compare');
 no(HI<=0,'back');no(HI>=HIST.length-1,'forward');no(!(D&&D.new&&D.new.length),'newfromothers');
 return off.join(',')}
function menuSync(){if(!window.__desktop)return;clearTimeout(menuSync.t);menuSync.t=setTimeout(()=>{const o=menuOff();if(o===menuSync.last)return;menuSync.last=o;location.href='/desktop/menus?off='+encodeURIComponent(o)},250)}
// ---- sidebar (Cmd-Backslash), focus (⌃⌘F) and the View options of Review mode; each remembered in this window's storage
const LS={get:(k,d)=>{try{const v=localStorage.getItem(k);return v===null?d:v}catch(e){return d}},set:(k,v)=>{try{localStorage.setItem(k,v)}catch(e){}}};
// the sidebar shown or hidden; in the desktop app the window's left edge moves with it (the text stays where it is)
let SFOLD=false;   // folded only for as long as the Send panel of Layout is open in a narrow window; the choice is not kept
function sendFold(on){const a=$('#app');if(on&&!a.classList.contains('noside')&&innerWidth<1500&&innerWidth>820){SFOLD=true;a.classList.add('noside');$('#sideb').setAttribute('aria-pressed',false)}
 else if(!on&&SFOLD){SFOLD=false;a.classList.remove('noside');$('#sideb').setAttribute('aria-pressed',true)}}
function side(on,init){SFOLD=false;if(on===undefined)on=$('#app').classList.contains('noside');const was=!$('#app').classList.contains('noside');
 if(!init&&was!==on&&window.__desktop&&!$('#app').classList.contains('focus')&&innerWidth>820){const sw=Math.round($('#side').getBoundingClientRect().width||parseInt(getComputedStyle(document.documentElement).getPropertyValue('--sw'))||264);
  location.href='/desktop/side?d='+(on?sw:-(sw||264))}
 $('#app').classList.toggle('noside',!on);$('#sideb').setAttribute('aria-pressed',on);LS.set('ve-side',on?'1':'0');if(on)focus(false)}
// Focus: only the text (Text or Markdown, editing or reading): no sidebar, top bar or formatting row; an empty strip at the
// top (40px, #fdrag) keeps the text clear of the Mac's window buttons and of Exit Focus, and moves the window; notes at the foot,
// comments as pop-ups, the word count at the bottom. In the desktop app the window narrows to the text and comes back after
function focusable(){return $('#app').classList.contains('rv')||!!(CUR&&CUR.startsWith('f:')&&(MODE==='text'||MODE==='review'))}
function focus(on,quiet){if(on===undefined)on=!$('#app').classList.contains('focus');if(on&&!focusable())on=false;const was=$('#app').classList.contains('focus');$('#app').classList.toggle('focus',on);$('#focb').setAttribute('aria-pressed',on);
 if(!quiet||!on)try{view.contentWindow.postMessage({focus:on},location.origin)}catch(e){}
 if(was!==on&&window.__desktop){const w=CUR&&CUR.startsWith('f:')?1180:860;location.href='/desktop/focus?on='+(on?1:0)+'&w='+w}}
$('#focxb').onclick=()=>focus(false);
// the side panel (notes, comments, suggestions) in Text and Changes: shown or hidden, remembered like the other View options
function panel(on){if($('#app').classList.contains('fc')){try{const w=view.contentWindow;w.sideSet(w.document.body.classList.contains('noside'))}catch(e){}return}const o=vget();if(on===undefined)on=o.place==='hidden';vset('place',on?'side':'hidden');panDraw()}
function panDraw(){const b=$('#panb');if(b)b.setAttribute('aria-pressed',vget().place!=='hidden')}
$('#panb').onclick=()=>panel();
side(LS.get('ve-side','1')==='1',true);$('#sideb').onclick=()=>side();window.veGrip&&veGrip($('#side'),'ve-sw','right',180,480);$('#focb').onclick=()=>focus();
const VDEF={fn:'end',cm:'popup',res:'0',size:'m',width:'m',place:'side'};
function vget(){let o={};try{o=JSON.parse(LS.get('ve-review','{}'))}catch(e){}return Object.assign({},VDEF,o)}
function vset(k,v){const o=vget();o[k]=v;LS.set('ve-review',JSON.stringify(o));try{view.contentWindow.postMessage({view:o},location.origin)}catch(e){}vdraw();panDraw()}
panDraw();addEventListener('storage',e=>{if(e.key==='ve-review')panDraw()});
function vdraw(){const o=vget(),p=$('#vpop');p.innerHTML='';
 const seg=(lab,k,opts)=>{const w=document.createElement('div');w.innerHTML='<div class=lab></div><div class=seg></div>';w.firstChild.textContent=lab;
  opts.forEach(([v,t])=>{const b=document.createElement('button');b.type='button';b.textContent=t;b.className=o[k]===v?'on':'';b.setAttribute('aria-pressed',o[k]===v);b.onclick=()=>vset(k,v);w.lastChild.append(b)});p.append(w);return w};
 {const pw=seg('Notes and comments','place',[['side','Side panel'],['hidden','Hidden']]);   // one place for them (Dec 17): the side panel, or none; the notes' text is always at the foot
 const l=document.createElement('label');l.innerHTML='<input type=checkbox> Show resolved comments';l.firstChild.checked=o.res==='1';l.firstChild.onchange=e=>vset('res',e.target.checked?'1':'0');pw.append(l);}
 seg('Text size','size',[['s','Small'],['m','Medium'],['l','Large']]);seg('Line length','width',[['n','Narrow'],['m','Medium'],['w','Wide']]);
 const n=document.createElement('div');n.className='note';n.textContent='Remembered for every chapter. Also in the View menu.';p.append(n)}
$('#viewb').onclick=e=>{e.stopPropagation();const p=$('#vpop'),on=!p.classList.contains('on');vdraw();p.classList.toggle('on',on);$('#viewb').setAttribute('aria-expanded',on);$('#mpop').classList.remove('on')};
$('#vpop').addEventListener('click',e=>e.stopPropagation());
$('#moreb').onclick=e=>{e.stopPropagation();const m=$('#mpop'),on=!m.classList.contains('on');if(on&&$('#app').classList.contains('fc'))fcMenu();m.classList.toggle('on',on);$('#moreb').setAttribute('aria-expanded',on);$('#vpop').classList.remove('on')};
document.addEventListener('click',e=>{if(!e.target.closest('.pop')&&!e.target.closest('#tools'))closePops()});
// popovers and menus close on a click anywhere else (a click into the page frame blurs this window) and on Esc
// ---- people: who works on this chapter (or the volume), from the files and the Git history (people.py); no live presence
let PPL=null,PPLFOR=null,PPLALL=false;   // PPLALL: opened from the sidebar, so for the whole project whatever chapter is open
async function people(force){if(!D||!D.ok){$('#ppl').classList.remove('on');return}const k=PPLALL&&!D.paper?'':D.paper?(D.chapters[0]||{}).id||'':CUR&&!CUR.startsWith('f:')?CUR:'';if(PPL&&PPLFOR===k&&!force){pplBtn();return}PPLFOR=k;
 try{const j=await (await fetch(withV('/people'+(k?'?chapter='+encodeURIComponent(k):'')))).json();if(PPLFOR!==k)return;PPL=j}catch(e){PPL=null}pplBtn()}
function pplBtn(){const b=$('#ppl');const o=PPL&&PPL.ok?PPL.people.filter(p=>!p.me):[];b.classList.toggle('on',o.length>0);b.innerHTML='';
 o.slice(0,3).forEach(p=>{const i=document.createElement('i');i.textContent=p.ini;i.style.background=p.color;if(p.new)i.className='nw';b.append(i)});
 if(o.length>3){const i=document.createElement('i');i.className='more';i.textContent='+'+(o.length-3);b.append(i)}
 b.title=pplWhere()+': '+o.map(p=>p.name).join(', ')}
function pplWhere(){return D.paper?'On this paper':PPLFOR?'On this chapter':D.facing?'On this translation':'In this volume'}
function pplPop(ed,focus){const P=$('#ppop'),J=PPL;if(!J||!J.ok)return;P.innerHTML='';const esc=t=>String(t||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
 const hd=document.createElement('div');hd.className='hd';hd.innerHTML='<b>'+pplWhere()+'</b><span>'+J.people.length+' '+(J.people.length===1?'person':'people')+(J.repo?' · shared on GitHub':'')+'</span><button type=button aria-label=Close>×</button>';
 hd.lastChild.onclick=()=>closePops();P.append(hd);
 J.people.forEach(p=>{if(ed===p.name){P.append(pplForm(p,focus));return}const r=document.createElement('div');r.className='pp';
  r.innerHTML='<span class=av style="background:'+esc(p.color)+'">'+esc(p.ini)+'</span><div style="flex:1;min-width:0"><div class=nm><b>'+esc(p.name)+'</b><span class=rl>'+esc(p.role)+(p.aff?' · '+esc(p.aff):'')+'</span></div>'+(p.email?'<div class=em>'+esc(p.email)+'</div>':'')+'<div class=hw>'+esc(p.how)+'</div>'+(p.detail?'<div class=dt>'+esc(p.detail)+'</div>':'')+'<div class=ac></div></div>';
  const ac=r.querySelector('.ac');
  if(!p.me&&PPLFOR&&p.changed){const a=document.createElement('a');a.textContent='Show their changes';a.onclick=()=>{closePops();go('/changes/'+encodeURIComponent(CUR)+'?since='+(p.new?'seen':'baseline'))};ac.append(a)}
  const act=(t,fn,c)=>{const a=document.createElement('a');a.textContent=t;a.setAttribute('role','button');a.tabIndex=0;if(c)a.className=c;a.onclick=fn;a.onkeydown=e=>{if(e.key==='Enter')fn()};ac.append(a)};
  if(!p.me&&p.email)act('Email',()=>{location.href='mailto:'+encodeURIComponent(p.email).replace('%40','@')});   // opens their mail program (main.rs navigate)
  if(!p.me&&!p.email)act('Add email…',()=>pplPop(p.name,'email'));
  act('Edit',()=>pplPop(p.name),'ed');
  P.append(r)});
 if(ed==='')P.append(pplForm(null));
 const ft=document.createElement('div');ft.className='ft';P.append(ft);
 if(ed!==''){const b=document.createElement('button');b.textContent='Add someone…';b.onclick=()=>pplPop('');ft.append(b)}
 const inv=document.createElement('div');inv.className='inv';inv.innerHTML='<input placeholder="Their GitHub name" aria-label="GitHub name"><button type=button>Invite</button>';const msg=document.createElement('div');msg.className='msg';
 if(J.repo){const b=document.createElement('button');b.textContent='Invite…';b.title='Give someone access to the shared copy on GitHub';b.onclick=()=>{inv.classList.toggle('on');inv.querySelector('input').focus()};ft.append(b);
  const m=document.createElement('button');m.textContent='Manage access';m.onclick=()=>{const a=document.createElement('a');a.href=J.manage;a.target='_blank';a.rel='noopener';document.body.append(a);a.click();a.remove()};ft.append(m)}
 const s=document.createElement('span');s.textContent=J.synced||'';ft.append(s);P.append(inv,msg);
 const send=async()=>{const w=inv.querySelector('input').value.trim();if(!w)return;msg.textContent='Inviting…';
  try{const j=await (await fetch(withV('/people/invite'),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({token:TOKEN,who:w})})).json();
   msg.textContent=j.ok?w+': '+j.msg+'. GitHub emails them the invitation.':(j.error||'Not invited');if(j.ok)inv.querySelector('input').value=''}catch(e){msg.textContent='Not invited'}};
 inv.querySelector('button').onclick=send;inv.querySelector('input').onkeydown=e=>{if(e.key==='Enter')send()}}
// add or change one person, in the panel itself (people.py save / remove)
function pplForm(p,focus){const J=PPL,f=document.createElement('form');f.className='pf';const au=p?p.kinds.includes('author'):false,FA=J.facing;
 const row=(l,k,v,ph)=>{const w=document.createElement('label');const s=document.createElement('span');s.textContent=l;const i=document.createElement('input');i.name=k;i.value=v||'';i.placeholder=ph||'';i.autocomplete='off';i.spellcheck=false;w.append(s,i);f.append(w);return i};
 const pick=(l,k,opts,v)=>{const w=document.createElement('label');const s=document.createElement('span');s.textContent=l;const i=document.createElement('select');i.name=k;opts.forEach(([x,t])=>{const o=document.createElement('option');o.value=x;o.textContent=t;i.append(o)});if(v)i.value=v;w.append(s,i);f.append(w);return i};
 const nm=row('Name','name',p&&p.name),em=row('Email','email',p&&p.email);em.type='email';f.noValidate=true;
 if(p&&p.commits){nm.readOnly=true;nm.title='This name goes with their saved versions'}
 const sides=FA&&!PPLFOR?[['right',FA[1]+' (translation)'],['left',FA[0]+' (original)'],['both','Both sides']]:null;let as=null;
 if(!p)as=pick('Role','as',(sides||(PPLFOR?[['author',D.paper?'Author (named on the paper)':'Author of this chapter']]:[])).concat(D.paper?[]:sides?[]:[['editor','Volume editor']],[['other','Collaborator (not printed)']]));
 else if(sides&&p.side)as=pick('Works on','as',sides,p.side);
 const af=row('Affiliation','aff',p&&p.aff),afw=af.parentElement;
 const wk=p&&p.me?null:pick('Works with','works',[['word','Word files from you'],['git','The shared copy (Git)']],p?p.works:'word');
 const note=document.createElement('div');note.className='nt';
 const upd=()=>{afw.style.display=(p?au:as.value==='author')?'':'none';note.textContent=wk&&wk.value==='git'&&!(p&&p.commits)?(J.repo?'This is only a note for you. To give them access on GitHub, use Invite below.':'This is only a note for you. It does not give anyone access.'):''};f.addEventListener('change',upd);upd();f.append(note);
 const er=document.createElement('div');er.className='er';const bt=document.createElement('div');bt.className='bt';const B=(t,c,fn)=>{const b=document.createElement('button');b.type=fn?'button':'submit';b.textContent=t;b.className=c;if(fn)b.onclick=fn;bt.append(b);return b};
 const post=async(u,d)=>{er.textContent='';const all=PPLALL;try{const w=pageWin();if(w&&w.__flush)await w.__flush()}catch(e){}
  let j;try{j=await (await fetch(withV(u),{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(Object.assign({token:TOKEN,chapter:PPLFOR||''},d))})).json()}catch(e){j={ok:false,error:'Not saved'}}
  if(!j.ok){er.textContent=j.error||'Not saved';return}
  try{const w=view.contentWindow;if(w.peopleChanged)w.peopleChanged();else if(j.printed)w.location.reload()}catch(e){}   // the page shows the authors; Layout, who it can be sent to
  await refresh(true);PPLALL=all;await people(true);pplPop();$('#ppop').classList.add('on')};
 if(p&&!p.me)B('Remove…','rm',()=>{const pr=au?'Their name is no longer printed on the '+(D.paper?'paper':'chapter')+'. ':p.kinds.includes('editor')?'They are no longer named as an editor of the volume. ':'';
  f.innerHTML='';const q=document.createElement('div');q.textContent='Take '+p.name+' off this list? '+pr+(p.commits&&J.repo?'Their access on GitHub stays as it is: change that with Manage access.':'You can undo this in Saved versions.');bt.innerHTML='';
  const s2=document.createElement('span');s2.style.flex='1';bt.append(s2);B('Cancel','',()=>pplPop());B('Take off','pr',()=>post('/people/remove',{name:p.name})).focus();f.append(q,er,bt)});
 const sp=document.createElement('span');sp.style.flex='1';bt.append(sp);B('Cancel','',()=>pplPop());B(p?'Save':'Add','pr');f.append(er,bt);
 f.onsubmit=e=>{e.preventDefault();const d=Object.fromEntries(new FormData(f));if(p)d.was=p.name;post('/people/save',d)};
 setTimeout(()=>{(focus==='email'||nm.readOnly?em:nm).focus();f.scrollIntoView({block:'nearest'})},0);return f}
function pplOpen(){closePops();pplPop();const r=($('#ppl').classList.contains('on')?$('#ppl'):$('#moreb')).getBoundingClientRect(),P=$('#ppop');
 P.style.left='auto';P.style.right=Math.max(8,innerWidth-r.right-60)+'px';P.classList.add('on');$('#ppl').setAttribute('aria-expanded','true')}
// the names under the project's title: the same panel, beside the sidebar
async function pplAll(){const was=PPLALL&&$('#ppop').classList.contains('on');closePops();if(was)return;PPLALL=true;await people();if(!PPLALL)return;pplPop();const P=$('#ppop');P.style.right='auto';P.style.left='8px';P.classList.add('on')}
veWin($('#ppop'),'people',{axis:'x',host:$('#top'),sides:()=>$('#ppop').style.left==='8px'?'e':'w'});   // its other edge stays under the button
$('#ppop').addEventListener('click',e=>e.stopPropagation());   // a click that redraws the panel must not close it
$('#ppl').onclick=e=>{e.stopPropagation();const P=$('#ppop');const was=P.classList.contains('on');if(was)closePops();else pplOpen()};
function closePops(){if(PPLALL){PPLALL=false;setTimeout(()=>people(),0)}$('#more')&&$('#more').classList.remove('on');$('#ppl')&&$('#ppl').setAttribute('aria-expanded','false');$$('.pop').forEach(p=>p.classList.remove('on'));['#viewb','#moreb'].forEach(s=>{const b=$(s);b&&b.setAttribute('aria-expanded','false')})}
addEventListener('blur',()=>setTimeout(()=>{if(document.activeElement&&document.activeElement.tagName==='IFRAME')closePops()},0));
// the stage menu (the pill beside the chapter title) and the stages editor
let STAGES=null;async function stages(f){if(!STAGES||f){try{STAGES=(await (await fetch(withV('/stages'))).json()).stages||[]}catch(e){STAGES=[]}}return STAGES}
async function stageMenu(btn){const pop=$('#stpop');if(pop.classList.contains('on')){closePops();return}closePops();const c=chap(CUR);if(!c)return;
 const list=await stages();pop.innerHTML='';
 list.forEach(st=>{const a=document.createElement('a');a.setAttribute('role','menuitem');a.className=st.id===(c.status||'stub')?'on':'';a.innerHTML='<i></i><span></span>';a.querySelector('i').style.background=st.dot;a.querySelector('span').textContent=st.label;
  a.onclick=async e=>{e.stopPropagation();closePops();if(st.id===(c.status||'stub'))return;await setStage(c,st.id,st.label)};pop.append(a)});
 pop.append(document.createElement('hr'));const ed=document.createElement('a');ed.className='ed';ed.textContent='Edit stages…';ed.onclick=e=>{e.stopPropagation();closePops();stageEditor()};pop.append(ed);
 const r=btn.getBoundingClientRect(),t=$('#top').getBoundingClientRect();pop.style.left=Math.max(8,r.left-t.left)+'px';pop.style.right='auto';pop.style.top=(r.bottom-t.top+6)+'px';pop.classList.add('on')}
async function setStage(c,id,label){try{const w=pageWin();if(w&&w.__flush)await w.__flush()}catch(e){}
 const d=await (await fetch(withV('/chapter/details?chapter='+encodeURIComponent(c.id)))).json();if(!d.ok){toast(d.error||'Could not read the chapter');return}
 const b=new URLSearchParams({token:TOKEN,chapter:c.id,data:JSON.stringify({sig:d.sig,fields:{status:id}})});
 const j=await (await fetch(withV('/chapter/details-save'),{method:'POST',body:b})).json();
 if(!j.ok){toast(j.error||'Not saved');return}toast('Stage: '+label+' (Undo in Saved versions)');await refresh(true);try{const w=pageWin();if(w&&w.__reloadMeta)w.__reloadMeta()}catch(e){}}
async function stageEditor(){try{const w=pageWin();if(w&&w.__flush)await w.__flush()}catch(e){}
 StageEd.open({v:V,token:TOKEN,onSaved:(j,moves)=>{toast('Stages saved (Undo in Saved versions)');stagesChanged();if(CUR&&j.moved.includes(CUR.replace(/^f:/,''))){try{pageWin().location.reload()}catch(e){}}}})}
// the stages were edited (here or in a details window): the menu, the pill and the lists are read again
function stagesChanged(){STAGES=null;refresh(true)}

{const f=$('#sheet iframe');f.addEventListener('load',()=>{try{const w=f.contentWindow,l=w.location;if(l.pathname==='/workspace'){location.href=l.pathname+l.search;return}
 w.addEventListener('keydown',k=>{if(k.key==='Escape'&&!k.defaultPrevented&&!w.document.querySelector('.ask-ov'))unsheet()})}catch(x){}})}
$('#sheet').addEventListener('mousedown',e=>{if(e.target.id==='sheet')unsheet()});
// the outline: a heading is found by its id, or (in Edit, where headings have none) by its words; it comes to rest
// just below the page's own bar. The section being read is marked in the outline (orange) while Text stays blue.
// a heading's words compared as plain text: curly or straight quotes, a dash or its hyphens, … or ..., emphasis marks
function plainHead(t){return (t||'').replace(/[\u2018\u2019]/g,"'").replace(/[\u201c\u201d]/g,'"').replace(/\u2014/g,'---').replace(/\u2013/g,'--').replace(/\u2026/g,'...').replace(/\\\\([^\\w\\s])/g,'$1').replace(/[*_`]/g,'').replace(/\\s+/g,' ').trim().toLowerCase()}
// a heading's words as the text shows them: dashes, ellipses and curly quotes drawn, emphasis marks dropped
function showHead(t){return (t||'').replace(/---/g,'\u2014').replace(/--/g,'\u2013').replace(/\.\.\./g,'\u2026').replace(/\\\\([^\\w\\s])/g,'$1').replace(/[*_`]/g,'')
 .replace(/(^|[\s(\[\u2014\u2013])"/g,'$1\u201c').replace(/"/g,'\u201d').replace(/(^|[\s(\[\u2014\u2013])'/g,'$1\u2018').replace(/'/g,'\u2019')}
function headIn(d,o){const n=plainHead;
 // the Markdown view: its heading lines (# Words {#id}), read as the outline reads them
 if(d.body&&d.body.classList.contains('mdmode')){
  // either wording of a heading with a suggestion in it: the outline may show the old one
  const base=t=>t.replace(/[\u200b▸▾]/g,'').replace(/^\s*(\{(--|\+\+|~~))?\s*#{1,6}\s+/,'$1').replace(/\s*\{[^{}~+-][^{}]*\}\s*$/,'');
  const vNew=t=>n(base(t).replace(/\{~~(.*?)~>(.*?)~~\}/g,'$2').replace(/\{\+\+(.*?)\+\+\}/g,'$1').replace(/\{--(.*?)--\}/g,'').replace(/[*_`]/g,''));
  const vOld=t=>n(base(t).replace(/\{~~(.*?)~>(.*?)~~\}/g,'$1').replace(/\{\+\+(.*?)\+\+\}/g,'').replace(/\{--(.*?)--\}/g,'$1').replace(/[*_`]/g,''));
  const L=[...d.querySelectorAll('.mde-hl .ln')].filter(h=>/^[\s\u200b▸▾]*(\{(--|\+\+|~~))?\s*#{1,6}\s/.test(h.textContent)),want=n(o.title).replace(/[*_`]/g,''),id=o.id&&('{#'+o.id);
  const same=h=>{const a=vNew(h.textContent),b=vOld(h.textContent);return a===want||b===want};
  return L.find(h=>id&&h.textContent.includes(id))||L.find(same)||L.find(h=>want.length>12&&(vNew(h.textContent).startsWith(want.slice(0,24))||vOld(h.textContent).startsWith(want.slice(0,24))))||null}
 const hs=[...d.querySelectorAll('h1,h2,h3,h4,h5,h6')];
 return d.getElementById(o.id)||hs.find(h=>n(h.textContent)===n(o.title))||hs.find(h=>n(o.title).length>12&&n(h.textContent).startsWith(n(o.title).slice(0,24)))||null}
function headTo(el){const d=el.ownerDocument,w=d.defaultView,b=d.querySelector('#rebar,#bar,#cmpbar');const off=(b?Math.max(0,b.getBoundingClientRect().bottom):0)+18;
 w.scrollTo({top:Math.max(0,el.getBoundingClientRect().top+w.scrollY-off),behavior:'smooth'})}
function outlineMark(){const rows=$$('#nav .it.sub');if(!rows.length)return;let cur=null;
 try{if(['review','write','changes'].includes(MODE)){const d=view.contentDocument,b=d.querySelector('#rebar,#bar,#cmpbar'),lim=(b?Math.max(0,b.getBoundingClientRect().bottom):0)+60;
  rows.forEach(a=>{const h=a._o&&headIn(d,a._o);if(h&&h.getBoundingClientRect().top<lim)cur=a})}}catch(e){}
 rows.forEach(a=>a.classList.toggle('cur',a===cur))}
function loaded(f){if(f===view&&FBUSY){FBUSY=0;busy(0)}if(f===PEND){PEND=null;clearTimeout(go.t);$('#prog').classList.remove('on');const old=view;
  f.classList.remove('back');f.id='view';f.name='view';old.removeAttribute('id');old.name='';const kb=document.activeElement===document.body||document.activeElement===old;view=f;old.remove();
  if(kb)try{f.contentWindow.focus()}catch(e){}}   // the arrow keys and space scroll the new page at once
 if(f!==view)return;try{sendFold(!!f.contentWindow.__sending)}catch(e){}
 try{let t=0;view.contentWindow.addEventListener('scroll',()=>{clearTimeout(t);t=setTimeout(outlineMark,80)},{passive:true});setTimeout(outlineMark,400)}catch(e){}
 try{const l=view.contentWindow.location;if(l.pathname==='/workspace'){location.href=l.pathname+l.search;return}}catch(e){}
 let p='',t='';try{p=view.contentWindow.location.pathname+view.contentWindow.location.search;t=(view.contentDocument.title||'').replace(/\\s+[—·]\\s+(?:Read|Edit|Changes|Markdown|Compare)$/,'')}catch(e){}
 try{const clean=p.replace(/([?&])v=[^&]*&?/,'$1').replace(/[?&]$/,'');history.replaceState(null,'','#'+clean)}catch(e){}
 [CUR,MODE]=modeOf(p);if(CUR&&!CUR.startsWith('f:')&&!chap(CUR))CUR=null;title(t);header();Sections.watch();mark(p);menuSync();
 try{view.contentWindow.addEventListener('keydown',kd);view.contentWindow.addEventListener('beforeunload',()=>setTimeout(refresh,1500))}catch(e){}
 // Back and Forward: the app's own list of pages (the frames are new each time, so the browser's history would not do)
 if(p){if(HNAV)HNAV=false;else if(HIST[HI]!==p){HIST=HIST.slice(0,HI+1);HIST.push(p);HI=HIST.length-1}}
 $('#bk').disabled=HI<=0;$('#fw').disabled=HI>=HIST.length-1}
view.addEventListener('load',()=>loaded(view));
function title(t){const c=chap(CUR);const el=$('#ttl');el.innerHTML='';const n=D?D.title:'';
 if(c&&!D.paper){el.textContent=(c.number?c.number+' · ':'')+c.title;const p=document.createElement('button');p.type='button';p.className='pill';p.title='Change the stage';p.textContent=c.stage;p.style.background=c.bg;p.style.color=c.fg;p.onclick=e=>{e.stopPropagation();stageMenu(p)};el.append(p)}else if(c){el.textContent=n}else{el.textContent=n+' ';const s=document.createElement('span');s.textContent=t?'— '+t:'';el.append(s)}
 document.title=(c?c.title:(t||n))+' · %APP%'}
$('#bk').onclick=()=>{if(HI>0){HI--;HNAV=true;go(HIST[HI])}};$('#fw').onclick=()=>{if(HI<HIST.length-1){HI++;HNAV=true;go(HIST[HI])}};
function mark(p){const its=$$('#nav .it,#more .it'),hit=g=>!!g&&(p===g||p.startsWith(g+'?')||p.startsWith(g+'/'));
 // a paper's Saved versions and Layout are its own rows: they light up, not Text (the paper is CUR there too)
 // so does To do and comments, whose other tabs are /issues, also when they list one chapter (CUR is that chapter then)
 const own=p.startsWith('/issues')||D&&D.paper&&its.some(a=>!a.dataset.ch&&a.dataset.go!=='/read/paper'&&hit(a.dataset.go||''));
 its.forEach(a=>{const g=a.dataset.go||'';let on=false;
  if(a.dataset.ch)on=a.dataset.ch===CUR&&!own;else if(g.startsWith('/facing/'))on=CUR==='f:'+decodeURIComponent(g.slice(8).split('?')[0]);else if(g==='/overview')on=!CUR&&(p.startsWith('/overview')||p===''||p==='/');else on=(!CUR||own)&&(hit(g)||g==='/todo'&&p.startsWith('/issues'));
  a.classList.toggle('on',on)});Sections.sync()}
function row(label,go_,extra,num){const a=document.createElement('a');a.className='it';a.dataset.go=go_;a.innerHTML='<span class=n></span><span class=t></span>';a.querySelector('.n').textContent=num||'';a.querySelector('.t').textContent=label;if(extra)a.append(extra);a.onclick=e=>{e.preventDefault();go(go_)};return a}
function draw(){setTimeout(()=>people(),0);
 if(!D||!D.ok)return;
 const vt=$('#vt');vt.innerHTML='';const t=document.createElement('div');t.className='t';t.textContent=D.title;const s=document.createElement('small');
 s.textContent=D.paper?'Paper project':D.facing?'Translated volume project':'Edited volume project';vt.append(t,s);
 // the switcher only in a browser: the desktop app opens other projects in their own windows (File ▸ Open Recent)
 const vs=D.volumes||[];if((vs.length>1||V)&&!window.__desktop){const sel=document.createElement('select');sel.id='vsw';sel.title='Switch volume';sel.onclick=e=>e.stopPropagation();
  vs.forEach(n=>{const o=document.createElement('option');o.textContent=n;o.value=n;if(n===D.current)o.selected=true;sel.append(o)});
  [['@open','Open another folder…'],['@new','New paper or volume…']].forEach(([k,l])=>{const o=document.createElement('option');o.value=k;o.textContent=l;sel.append(o)});
  sel.onchange=()=>{if(sel.value==='@new'){sel.value=D.current;go('/new')}else if(sel.value==='@open'){sel.value=D.current;go('/volumes')}else location.href='/workspace?v='+encodeURIComponent(sel.value)};vt.append(sel)}
 vt.onclick=()=>D.paper?openChapter(D.chapters[0]&&D.chapters[0].id||'paper','text'):go('/overview');
 const nav=$('#nav');Sections.keep();nav.innerHTML='';
 // the same skeleton for a paper, a volume and a facing translation: a status line; Contents (or the paper's Outline) with
 // Edit; then the project's own pages: Overview or Text, To do and comments, References, Saved versions, Layout
 const pb=document.createElement('div');pb.id='pbox';const nm=a=>a.map(x=>x.split(/\\s+/).pop()).join(', '),ncm=D.chapters.concat(D.facing||[]).reduce((a,c)=>a+(c.comments||0),0);
 if(D.paper){const c=D.chapters[0];pb.textContent=c?c.authors.join(', '):''}
 else if(D.facing){const n=D.facing.filter(x=>x.kind==='facing').length,miss=D.facing.reduce((a,f)=>a+(f.missing||0),0);pb.textContent=[D.editors&&D.editors.length?nm(D.editors):'',n+' part'+(n===1?'':'s'),miss?miss+' paragraph'+(miss>1?'s':'')+' to fill':''].filter(Boolean).join(' · ')}
 else pb.textContent=[D.editors&&D.editors.length?nm(D.editors):'',D.chapters.length+' chapter'+(D.chapters.length===1?'':'s')].filter(Boolean).join(' · ');
 {const who=D.paper?(D.chapters[0]?D.chapters[0].authors.join(', '):''):D.editors&&D.editors.length?nm(D.editors):'',rest=pb.textContent.slice(who.length);   // the names open the people panel
  const b=document.createElement('button');b.type='button';b.id='pbn';b.textContent=who||'Add people…';b.title=D.paper?'The authors: add, change or email them':'Who works on it: add, change or email them';b.onclick=e=>{e.stopPropagation();pplAll()};
  pb.textContent='';pb.append(b,who||!rest?rest:' · '+rest);
  // the open comments: a click shows them (a paper: in its text; several texts: the list of them all, by chapter or part)
  if(ncm){const k=document.createElement('button');k.type='button';k.id='pcm';k.textContent=ncm+' open comment'+(ncm>1?'s':'');k.title=D.paper?'Show them in the text':'List them, by '+(D.facing?'part and chapter':'chapter');
   k.onclick=e=>{e.stopPropagation();if(D.paper)showComments(D.chapters[0].id);else go('/issues?kind=comment')};pb.append(' · ',k)}}
 nav.append(pb);
 // a volume's length (a paper shows its own in Text): every chapter's words, and a click for the breakdown. In a translation the
 // parts' translation counts with the chapters, in the book's order; the original is listed below, outside the total
 const parts=(D.facing||[]).filter(x=>x.words);
 if(!D.paper&&(D.chapters.length||parts.length)){const f=n=>n.toLocaleString('en-US'),one=c=>({t:(c.number?c.number+' ':'')+(c.title||c.id),a:c.wtext||0,n:c.wnotes||0,w:c.words||0}),inn=(D.facing||[]).map(x=>x.id),
   L=(D.facing||[]).map(x=>{if(x.words){const [a,n]=x.words.right;return {t:x.title,a,n,w:a+n}}const c=x.kind==='chapter'&&D.chapters.find(c=>c.id===x.id);return c?one(c):null}).filter(Boolean).concat(D.chapters.filter(c=>!inn.includes(c.id)).map(one)),W=k=>L.reduce((a,x)=>a+x[k],0);
  const w=document.createElement('button');w.type='button';w.id='vwc';w.textContent=f(W('w'))+' words';w.title=(parts.length?'Words in the '+D.sides.right+' translation and the chapters, without the '+D.sides.left:'Words in the whole volume')+': click for the breakdown';
  const m=document.createElement('div');m.id='vwcm';m.className='pop';m.setAttribute('role','dialog');
  m.innerHTML='<div class=r><b>Text and notes</b><span>'+f(W('w'))+'</span></div><div class=r><b>Text</b><span>'+f(W('a'))+'</span></div><div class=r><b>Notes</b><span>'+f(W('n'))+'</span></div><div class=r><b>Bibliography</b><span class=wb>…</span></div><div class=r><b>With the bibliography</b><span class=wa>…</span></div>'+
   '<div class=by></div><div class=ch></div>';
  m.querySelector('.by').textContent=parts.length?'The '+D.sides.right+' translation and the chapters. The '+D.sides.left+' is not counted.':'Citations in brackets are not counted.';
  const line=(box,t,n,tip,b)=>{const r=document.createElement('div');r.className='r c';r.title=tip;r.append(document.createElement(b?'b':'span'),document.createElement('span'));r.firstChild.textContent=t;r.lastChild.textContent=f(n);box.append(r)};
  L.forEach(x=>line(m.querySelector('.ch'),x.t,x.w,x.t+': '+f(x.a)+' in the text, '+f(x.n)+' in notes'));
  if(parts.length){const g=document.createElement('div');g.className='ch og';m.append(g);const G=i=>parts.reduce((a,x)=>a+x.words.left[i],0),tip=(a,n)=>f(a)+' in the text'+(n?'; '+f(n)+' more in its notes':'');
   line(g,D.sides.left+' (not in the total)',G(0),tip(G(0),G(1)),1);if(parts.length>1)parts.forEach(x=>line(g,x.title,x.words.left[0],x.title+': '+tip(...x.words.left)))}
  // the bibliography is set by the citation style, so it is asked for only when this is opened (refcount.py remembers it)
  const bib=async()=>{let j=null;try{j=await (await fetch(withV('/words/bibliography'))).json()}catch(e){}if(!j||!j.ok){m.querySelector('.wb').textContent=m.querySelector('.wa').textContent='–';m.querySelector('.wb').title=(j&&j.error)||'';return}
   const n=(j.total||0)+D.chapters.reduce((a,c)=>a+((j.chapters||{})[c.id]||0)+(c.wbib||0),0);m.querySelector('.wb').textContent=f(n);m.querySelector('.wa').textContent=f(W('w')+n)};
  w.onclick=e=>{e.stopPropagation();const on=!m.classList.contains('on');closePops();m.classList.toggle('on',on);if(on)bib()};m.onclick=e=>e.stopPropagation();pb.append(document.createElement('br'),w,m)}
 const proj=(label,first)=>{const h=document.createElement('h4');h.textContent=label;nav.append(h);nav.append(...first,row('To do and comments','/todo',D.todo?cnt(D.todo,false,true):null));   // one row, two pages (todo.py, issues.py); the count is the to-dos
  if((D.new||[]).length)nav.append(row('New from others',D.new.length===1?'/changes/'+encodeURIComponent(D.new[0])+'?since=seen':'/overview',cnt(D.new.length,false,true)));
  if(D.conflicts)nav.append(row('Changes to settle','/conflicts',cnt(D.conflicts,true)))};
 if(D.paper){const c=D.chapters[0];
  const h=document.createElement('h4');h.textContent='Outline';nav.append(h);
  (D.outline||[]).forEach(o=>{const a=row(showHead(o.title),'/read/paper#'+o.id);a.title=showHead(o.title);a.classList.add('sub');a.style.setProperty('--lv',o.level-1);a.onclick=e=>{e.preventDefault();const id=(c&&c.id)||'paper';
   try{if(CUR===id&&(MODE==='review'||MODE==='write'||MODE==='changes')){const el=headIn(view.contentDocument,o);if(el){headTo(el);return}}}catch(x){}go('/read/'+encodeURIComponent(id)+'#'+o.id)};a.dataset.oid=o.id;a._o=o;nav.append(a)});
  proj('Paper',[row('Text','/read/paper',null)]);nav.append(row('References','/bib'),row('Saved versions','/history'),row('Layout','/layout/paper'));
  const tx=nav.querySelector('[data-go="/read/paper"]');if(tx&&c){tx.dataset.ch=c.id;tx.onclick=e=>{e.preventDefault();openChapter(c.id,'text')}}
 }else{
  if(D.facing){const h=document.createElement('h4');h.className='hed';h.innerHTML='<span>Contents</span><a class=ed title="The book in order: chapters, facing parts, bibliography, index">Edit</a>';h.querySelector('a').onclick=e=>{e.preventDefault();go('/facing-contents')};nav.append(h);
   D.facing.forEach(f=>{if(f.kind==='chapter'){const c=chap(f.id);if(!c)return;const a=document.createElement('a');a.className='it';a.dataset.ch=c.id;a.innerHTML='<span class=n></span><span class=t></span>';a.querySelector('.t').textContent=c.title;
     if((D.new||[]).includes(c.id))a.classList.add('isnew');a.onclick=e=>{e.preventDefault();openChapter(c.id,'text')};nav.append(a)}
    else if(f.kind==='facing'){const x=f.missing?cnt(f.missing,true):null;if(x)x.title=f.missing+' paragraph'+(f.missing===1?'':'s')+' with only one side';nav.append(row(f.title,'/facing/'+encodeURIComponent(f.id),x,'⇆'))}
    else{const a=row(f.title,'/facing-generated?what='+encodeURIComponent(f.id),null,'');a.style.color='var(--mut)';a.title='Made when the book is exported: click to see it as it stands';nav.append(a)}});
   proj('Translation',[row('Overview','/overview')]);nav.append(row('References','/bib'),row('Saved versions','/history'),row('Layout','/facing-layout'));
  }else{
  let part=null;const h=document.createElement('h4');h.className='hed';h.innerHTML='<span>Chapters</span><a class=ed title="Edit the contents: parts, order, titles">Edit</a>';h.firstChild.textContent='Contents';h.querySelector('a').onclick=e=>{e.preventDefault();go('/toc')};nav.append(h);
  D.chapters.forEach(c=>{if(c.part&&c.part!==part){part=c.part;const p=document.createElement('h4');p.textContent=part;p.style.textTransform='none';p.style.letterSpacing='0';nav.append(p)}
   const a=document.createElement('a');a.className='it';a.dataset.ch=c.id;a.title=c.title+' — '+c.stage;
   // plain rows: stage and open counts live on the Overview; only a chapter someone else changed stands out (in bold)
   a.innerHTML='<span class=n></span><span class=t></span>';a.querySelector('.n').textContent=c.number;a.querySelector('.t').textContent=c.title;
   if((D.new||[]).includes(c.id)){a.classList.add('isnew');a.title+=' — changed by others since you last looked'}
   a.onclick=e=>{e.preventDefault();openChapter(c.id,CUR&&MODE&&!['review','write','details'].includes(MODE)?MODE:'text')};a.onmouseenter=()=>warm(c.id);nav.append(a)});
  proj('Volume',[row('Overview','/overview')]);nav.append(row('References','/bib'),row('Saved versions','/history'),row('Layout','/layout'))}}
 const mo=$('#more');mo.innerHTML='';TOOLS.filter(x=>!(x[3]==='vol'&&(D.paper||D.facing))&&!(x[3]==='facing'&&!D.facing)&&!(x[3]==='web'&&window.__desktop)).concat(web()?[['Shared copy on '+web().name,web().url,'↗']]:[]).forEach(([l,u,i])=>{const a=row(l,u,null,i);a.setAttribute('role','menuitem');a.addEventListener('click',()=>mo.classList.remove('on'));mo.append(a)});
 const sy=D.sync,led=$('#led');
 if(!sy.git){$('#sytx').textContent='Version history is off';$('#syb').textContent='Turn on…';$('#syb').onclick=()=>go('/settings#sharing');led.className='led'}
 else{$('#syb').textContent='Sync';$('#syb').onclick=sync;const parts=[];if(sy.dirty)parts.push(sy.dirty+' not yet shared');if(sy.behind)parts.push(sy.behind+' new from others');if(sy.ahead&&!sy.dirty)parts.push(sy.ahead+' to share');
  $('#sytx').textContent=parts.length?parts.join(' · '):'All saved and shared';led.className='led'+(sy.dirty?' d':(sy.behind||sy.ahead)?' b':'')}
 const j=D.jobs&&D.jobs[0],jb=$('#jobs');
 if(j){jb.style.display='flex';jb.className=j.status==='running'?'':(j.rc===0?'done':'fail');jb.innerHTML='<i></i><span></span>';jb.title=jb.querySelector('span').textContent=(j.status==='running'?'Working: ':(j.rc===0?'Finished: ':'Failed: '))+j.title;jb.onclick=()=>go('/job/'+j.id);
  if(j.status!=='running'&&!jobSeen[j.id]){jobSeen[j.id]=1;toast((j.rc===0?'Finished: ':'Did not finish: ')+j.title)}}else jb.style.display='none';
 let p='';try{p=view.contentWindow.location.pathname+view.contentWindow.location.search}catch(e){}[CUR,MODE]=modeOf(p);if(CUR&&!CUR.startsWith('f:')&&!chap(CUR))CUR=null;header();mark(p);menuSync();
 let tt='';try{tt=(view.contentDocument.title||'').replace(/\\s+[—·]\\s+(?:Read|Edit|Changes|Markdown|Compare)$/,'')}catch(e){}title(tt)}
$('#morebtn').onclick=e=>{e.preventDefault();$('#more').classList.toggle('on')};document.addEventListener('click',e=>{if(!e.target.closest('#tools'))$('#more').classList.remove('on')});
function cnt(n,w,a){const s=document.createElement('span');s.className='cnt'+(w?' warn':'')+(a?' ac':'');s.textContent=n;return s}
const WARM={};function warm(id){const m=CUR&&MODE?MODE:'review';if(!['review','changes'].includes(m))return;const u=modeUrl(id,m);if(m==='changes'&&!u.startsWith('/changes/'))return;
 const since=m==='changes'?(u.split('since=')[1]||''):'';const k=id+'|'+since;if(WARM[k]&&Date.now()-WARM[k]<60000)return;WARM[k]=Date.now();
 fetch(withV('/warm?chapter='+encodeURIComponent(id)+(since?'&since='+since:''))).catch(()=>{})}
function toast(m,act,f){const t=$('#toast');t.textContent=m;if(act){const b=document.createElement('button');b.type='button';b.textContent=act;b.onclick=()=>{t.style.display='none';f()};t.append(b)}t.style.display='block';clearTimeout(toast.t);toast.t=setTimeout(()=>t.style.display='none',act?8000:4000)}
async function refresh(f){try{const r=await fetch(withV('/shell/data'+(f?'?fresh=1':'')));D=await r.json();draw()}catch(e){}}
// Sync (sync.py): bring in the others' changes first, then a sheet with a few plain rows (sync.py `lines`; Show files lists every file); only ticked files go
async function sync(){if(sync.busy)return;sync.busy=true;try{const w=view.contentWindow;if(w&&w.__flush)await w.__flush()}catch(e){}
 $('#sytx').textContent='Bringing in changes…';let j;
 try{j=await (await fetch(withV('/sync/in'),{method:'POST',body:new URLSearchParams({token:TOKEN})})).json()}catch(e){j={ok:false,error:'The app did not answer'}}
 sync.busy=false;refresh(true);
 if(!j.ok&&j.conflict){toast(j.error||'Changes to settle');go('/conflicts');return}
 const st=await (await fetch(withV('/sync/state'))).json();$('#sytx').textContent='';syncSheet(j,st)}
function syncSheet(inn,st,full){const G=$('#syb2'),B=document.createElement('div');B.className='in';G.replaceChildren(B);const add=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;B.append(e);return e};
 const files=(st&&st.files)||[],rows=(st&&st.lines)||[],up=(st&&st.unpushed)||[],left=rows.filter(r=>r.out).reduce((n,r)=>n+r.files.length,0);
 if(!full&&inn.ok&&!(inn.came||[]).length&&files.length===left&&!up.length){const m=inn.remote===false?'Nothing to save: no changes':'Up to date: nothing new, nothing to share';
  if(left)toast(m+'. '+left+(left===1?' file is':' files are')+' left out','Show',()=>syncSheet(inn,st,true));else toast(m);return}
 add('h2',null,'Sync');if(web()){const a=document.createElement('button');a.type='button';a.className='lk wb';a.textContent='See it on '+web().name+' ↗';a.title=web().url;a.onclick=()=>go(web().url);B.append(a)}
 if(!inn.ok){const p=add('p','err',(inn.error||'Could not bring in changes')+'.');if(inn.login){const a=document.createElement('a');a.href='#';a.textContent=' Save a GitHub login in Project settings';a.onclick=e=>{e.preventDefault();close();go('/settings#github')};p.append(a)}}
 else if((inn.came||[]).length){add('h3',null,'Brought in from others');const ul=add('ul');inn.came.forEach(c=>{const li=document.createElement('li');const a=document.createElement('a');a.href='#';a.textContent=c.chapter;a.onclick=e=>{e.preventDefault();close();go('/changes/'+encodeURIComponent(c.chapter)+'?since=seen')};li.append(a,' '+c.who+(c.words?' ('+c.words+')':''));ul.append(li)})}
 else if(inn.remote!==false)add('p',null,'Nothing new from others.');
 const share=st&&st.remote;
 if(files.length){add('h3',null,share?'Share your changes':'Save your changes as a version');
  const some=rows.some(r=>!r.out&&r.files.some(i=>files[i].kind==='text'&&!files[i].tick));
  if(st.first)add('p',null,(share?'This is the first time the project is shared from here, so the list is longer than usual.':'This is the first version of the project, so the list is longer than usual.')+' It is sorted for you below. After this you will only see what you changed.');
  else if(!share)add('p',null,'This project has no shared copy, so this saves a version on this computer.');
  if(some)add('p',null,'Chapters start unticked: tick the ones that are ready.');
  const W=add('div'),show=document.createElement('button');let out=false;
  rows.forEach(r=>{if(r.out&&!out){out=true;const h=document.createElement('h3');h.textContent='Left out unless you tick them';W.append(h)}
   const l=document.createElement('label');l.className='r';const c=document.createElement('input');c.type='checkbox';const t=document.createElement('span');t.className='t';t.textContent=r.label;
   if(r.hint){const i=document.createElement('i');i.textContent=r.hint;t.append(i)}
   const sm=document.createElement('small');sm.textContent=r.out?'':r.state;l.append(c,t,sm);const fl=document.createElement('div');fl.className='fl';W.append(l,fl);
   const subs=r.files.map(k=>{const f=files[k],a=document.createElement('label'),x=document.createElement('input');x.type='checkbox';x.checked=f.tick;x.dataset.i=k;const code=document.createElement('code');code.textContent=f.path;
    const s=document.createElement('small');s.textContent=f.old?'was '+f.old:f.state;a.append(x,code,s);fl.append(a);x.onchange=()=>{sum();count()};return x});
   const sum=()=>{const n=subs.filter(x=>x.checked).length;c.checked=n===subs.length;c.indeterminate=n>0&&n<subs.length};sum();
   c.onchange=()=>{subs.forEach(x=>x.checked=c.checked);sum();count()}});
  show.type='button';show.className='lk';show.textContent='Show files';show.onclick=()=>{show.textContent=W.classList.toggle('all')?'Hide files':'Show files'};B.append(show)}
 if(up.length&&share){add('h3',null,'Also shared: saved earlier, not yet shared');const ul=add('ul');up.forEach(u=>{const li=document.createElement('li');li.textContent=u.msg;ul.append(li)})}
 let msg=null;if(files.length){msg=add('input','msg');msg.placeholder='What you did (optional): e.g. '+(D&&D.paper?'Revised section 2':'Edited chapter 6');msg.setAttribute('aria-label','Message')}
 const err=add('p','err','');const f=add('div','f');const sp=document.createElement('span');sp.className='sp';const cn=document.createElement('button');cn.type='button';cn.className='s';cn.textContent=(files.length||up.length)?'Not now':'Close';
 const ok=document.createElement('button');ok.type='button';ok.className='p';f.append(sp,cn);if(files.length||up.length)f.append(ok);G.append(f);   // the buttons stay at the foot of a taller window
 function picked(){return [...B.querySelectorAll('.fl input')].filter(c=>c.checked).map(c=>files[+c.dataset.i].path)}
 function count(){const n=picked().length;ok.textContent=share?(!n&&up.length?'Share the saved versions':'Share'):'Save as a version';ok.disabled=!n&&!(share&&up.length)}
 count();
 function close(){$('#sysh').classList.remove('on');refresh(true)}
 cn.onclick=close;$('#sysh').onclick=e=>{if(e.target.id==='sysh')close()};$('#sysh').onkeydown=e=>{if(e.key==='Escape')close()};
 ok.onclick=async()=>{ok.disabled=true;ok.textContent=share?'Sharing…':'Saving…';err.textContent='';
  const j=await (await fetch(withV('/sync/share'),{method:'POST',body:new URLSearchParams({token:TOKEN,paths:JSON.stringify(picked()),message:msg?msg.value:''})})).json();
  if(!j.ok){err.textContent=(j.error||'Not shared')+(j.committed?' (your version is saved; Sync again to share it)':'')+'.';count();return}
  close();toast(j.pushed?'Shared'+(j.committed?': '+j.committed:''):(j.committed?'Saved as a version: '+j.committed:'Nothing to share'),j.pushed&&web()?'See it on '+web().name:null,()=>go(web().url))};
 $('#sysh').classList.add('on');veWin(G,'sync');setTimeout(()=>ok.isConnected&&!ok.disabled?ok.focus():cn.focus(),0)}
// ---- Go to (⌘K)
const CMDS=()=>{const c=[];if(D&&!D.paper)c.push(['Overview','/overview',''],['Contents: parts, order and titles','/toc','']);if(CUR)c.push(['Insert a cross-reference','!insert:xref',''],['Insert a table','!insert:table',''],['Insert a footnote','!insert:note','⌥⌘F'],['Insert a citation','!insert:cite','⌥⌘C'],['Mark as Ancient Greek','!insert:grc','⌥⌘G'],['Suggest changes on or off','!insert:suggest','']);c.push(['To do and comments','/todo','⌘T'],['Comments','/issues?kind=comment',''],['New paper or volume…','/new','']);TOOLS.filter(x=>x[3]!=='facing'&&x[1]!=='/layout?volume=1'||(x[3]==='facing'?D&&D.facing:D&&!D.paper&&!D.facing)).forEach(x=>c.push([x[0],x[1],'']));c.push(['New bibliography entry','/bib?new=1',''],['Saved versions','/history','⌥⌘Z'],['Markdown guide','/help/markdown','']);
 if(D)D.chapters.forEach(x=>{const n=(x.number?x.number+'. ':'')+x.title;c.push([n,'@'+x.id+':text','chapter'],['Edit: '+n,'@'+x.id+':write','write'],['Changes: '+n,'@'+x.id+':changes','changes'],['Layout: '+n,'@'+x.id+':layout','layout'],['Comments: '+n,'/issues?kind=comment&chapter='+x.id,'items'])});
 if(web())c.unshift(['Shared copy on '+web().name,web().url,'browser']);if(D&&D.sync.git)c.unshift(['Sync now','@sync','']);return c};
let sel=0,list=[];
function palette(open){const p=$('#pal');p.style.display=open?'flex':'none';if(open){$('#pi').value='';fill('');$('#pi').focus()}}
function fill(q){const words=q.toLowerCase().split(/\\s+/).filter(Boolean);list=CMDS().filter(c=>words.every(w=>c[0].toLowerCase().includes(w))).slice(0,40);sel=0;paint()}
function paint(){const pl=$('#pl');pl.innerHTML='';list.forEach((c,i)=>{const d=document.createElement('div');d.className='p'+(i===sel?' on':'');d.textContent=c[0];if(c[2]){const s=document.createElement('small');s.textContent=c[2];d.append(s)}d.onmousedown=e=>{e.preventDefault();run(c)};pl.append(d)});const on=pl.querySelector('.on');on&&on.scrollIntoView({block:'nearest'})}
function run(c){palette(false);if(c[1]==='@sync')sync();else if(c[1].startsWith('!'))window.__menu(...c[1].slice(1).split(':'));else if(c[1][0]==='@'){const [id,m]=c[1].slice(1).split(':');openChapter(id,m)}else go(c[1])}
$('#srch').onclick=()=>palette(true);
$('#pi').oninput=e=>fill(e.target.value);
$('#pi').onkeydown=e=>{if(e.key==='ArrowDown'){sel=Math.min(list.length-1,sel+1);paint();e.preventDefault()}else if(e.key==='ArrowUp'){sel=Math.max(0,sel-1);paint();e.preventDefault()}else if(e.key==='Enter'){list[sel]&&run(list[sel])}else if(e.key==='Escape')palette(false)};
$('#pal').onmousedown=e=>{if(e.target.id==='pal')palette(false)};
function kd(e){const k=e.key.toLowerCase();
 if((e.metaKey||e.ctrlKey)&&k==='k'){e.preventDefault();palette(true)}
 else if(e.metaKey&&!e.shiftKey&&!e.altKey&&k==='t'){e.preventDefault();go('/todo')}
 else if(e.metaKey&&!e.shiftKey&&!e.altKey&&CUR&&['1','2','3'].includes(k)){e.preventDefault();openChapter(CUR,['text','changes','layout'][+k-1])}
 else if(e.metaKey&&!e.shiftKey&&!e.altKey&&e.code==='Backslash'){e.preventDefault();side()}
 else if(e.metaKey&&e.shiftKey&&e.code==='KeyF'){e.preventDefault();focus()}
 else if((e.metaKey||e.ctrlKey)&&!e.shiftKey&&!e.altKey&&k==='l'&&!e.defaultPrevented){let ok=false;try{ok=view.contentWindow.__goLine()}catch(z){}if(ok)e.preventDefault()}
 else if(e.metaKey&&!e.shiftKey&&!e.altKey&&k==='f'&&!window.__desktop){e.preventDefault();findBar()}
 else if(e.metaKey&&!e.altKey&&e.code==='KeyG'&&!window.__desktop){e.preventDefault();findAgain(e.shiftKey)}
 else if(e.metaKey&&!e.shiftKey&&!e.altKey&&e.code==='KeyS'&&!window.__desktop){e.preventDefault();saveVersion()}
 else if(e.key==='Escape'&&$$('.pop.on').length){closePops()}
 else if(e.key==='Escape'&&$('#app').classList.contains('focus')){focus(false)}
 else if(e.metaKey&&e.key==='['){e.preventDefault();$('#bk').click()}else if(e.metaKey&&e.key===']'){e.preventDefault();$('#fw').click()}else if(e.key==='Escape'&&$('#pal').style.display==='flex')palette(false);else if(e.key==='Escape'&&$('#sheet').style.display==='flex')unsheet()}
addEventListener('keydown',kd);
// the desktop app calls this before it quits or closes the window, and waits for it: false keeps the window open
window.__flush=async()=>{let ok=true;try{const w=view.contentWindow;if(w&&w.__flush)ok=await w.__flush()}catch(e){}if(ok===false)toast('Your last words are not saved yet, so the window stays open. Quit or close it again to leave without them.');return ok};
// the native menus of the desktop app (Tauri) call this: window.__menu('mode','write'), ('go','/todo'), ('palette'), ('back'), ('forward'), ('sync')
window.__menu=function(cmd,arg){if(cmd==='mode'){if(!CUR)return;if(arg==='toggle'){if(MODE==='write'){try{view.contentWindow.__toggleLock();return}catch(e){}}openChapter(CUR,MODE==='write'?'review':'write')}else openChapter(CUR,arg)}else if(cmd==='go'){go(arg)}
 else if(cmd==='palette'){palette(true)}else if(cmd==='back'){$('#bk').click()}else if(cmd==='forward'){$('#fw').click()}
 else if(cmd==='sync'){const b=$('#syb');b&&b.click()}else if(cmd==='sidebar'){side()}else if(cmd==='panel'){panel()}else if(cmd==='focus'){focus()}else if(menu2(cmd,arg)){}
 else if(cmd==='view'){const [k,v]=String(arg).split('=');if(k==='res')vset('res',vget().res==='1'?'0':'1');else if(k==='xall'){try{view.contentWindow.postMessage({xall:v||1},location.origin)}catch(e){}}else vset(k,v)}};
// ---- the menu bar's other commands (Insert, Chapter, Volume, Sync, Find)
function pageWin(){try{return view.contentWindow}catch(e){return null}}
function mini(label,ph,btns,onkey){const m=$('#mini'),i=$('#mi');$('#mlab').textContent=label;i.placeholder=ph||'';$('#mmsg').textContent='';
 const bb=$('#mbtns');bb.innerHTML='';btns.forEach(([t,f,pri])=>{const b=document.createElement('button');b.type='button';b.textContent=t;if(pri)b.className='pri';b.onclick=()=>f(i.value);bb.append(b)});
 i.onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();miniClose()}else onkey&&onkey(e,i.value)};m.classList.add('on');i.focus();i.select()}
function miniClose(){$('#mini').classList.remove('on');findClear();try{view.focus()}catch(e){}}
$('#mx').onclick=miniClose;
const FIND={q:'',i:-1,hits:[]};
function findHits(q){const w=pageWin();if(!w||!w.document.body)return[];const d=w.document,ql=q.toLowerCase().replace(/\\s+/g,' '),out=[];
 // the text as it reads: every visible text node in order (not the margin's cards), so a word split by a change mark is still found
 const seen=new Map(),vis=p=>{if(seen.has(p))return seen.get(p);const cs=w.getComputedStyle(p);const v=cs.visibility!=='hidden'&&cs.display!=='none'&&(!p.parentElement||p===d.body||vis(p.parentElement));seen.set(p,v);return v};
 const tw=d.createTreeWalker(d.body,NodeFilter.SHOW_TEXT,{acceptNode:n=>{const p=n.parentElement;return !p||p.closest('script,style,textarea,select,[hidden],.cc,#chips,#rebar,#rsp,#cbub')||!p.getClientRects().length||!vis(p)?2:1}});
 const nodes=[],starts=[];let all='',n;while((n=tw.nextNode())){starts.push(all.length);nodes.push(n);all+=n.data.toLowerCase().replace(/\\s/g,' ')}
 const at=i=>{let lo=0,hi=nodes.length-1;while(lo<hi){const m=(lo+hi+1)>>1;if(starts[m]<=i)lo=m;else hi=m-1}return [nodes[lo],i-starts[lo]]};
 let k=all.indexOf(ql);while(k>=0&&ql){const [a,ak]=at(k),[b,bk]=at(k+ql.length-1);out.push([a,ak,b,bk+1]);k=all.indexOf(ql,k+ql.length)}return out}
function findClear(){const w=pageWin();try{w&&w.CSS&&w.CSS.highlights&&w.CSS.highlights.delete('vefind')}catch(e){}FIND.q='';FIND.hits=[]}
function findIn(q,back){if(!q)return;const w=pageWin();if(!w)return;
 if(q!==FIND.q||!FIND.hits.length||!FIND.hits[0][0].isConnected){const same=q===FIND.last&&FIND.i>=0;FIND.q=q;FIND.hits=findHits(q);if(!same||FIND.i>=FIND.hits.length)FIND.i=back?0:-1}FIND.last=q;
 const h=FIND.hits;if(!h.length){$('#mmsg').textContent='Not found';findClear();return}
 FIND.i=(FIND.i+(back?-1:1)+h.length)%h.length;const [n,k,n2,k2]=h[FIND.i],d=w.document,r=d.createRange();r.setStart(n,k);r.setEnd(n2,k2);
 if(!d.getElementById('vefindcss')){const st=d.createElement('style');st.id='vefindcss';st.textContent='::highlight(vefind){background:#F4BF4F;color:inherit}';d.head.append(st)}
 try{if(w.CSS&&w.CSS.highlights&&w.Highlight)w.CSS.highlights.set('vefind',new w.Highlight(r));else{const s=w.getSelection();s.removeAllRanges();s.addRange(r)}}catch(e){}
 // into view below the page's own bar, near the middle
 const bar=d.querySelector('#rebar,#bar,.bar');const top=(bar?bar.getBoundingClientRect().bottom:0)+30;
 // each scrolling box around it in turn (a side panel's list, then the page), measured again after each step
 const rect=()=>{const rs=[...r.getClientRects()].filter(x=>x.width||x.height);return rs[0]||r.getBoundingClientRect()};
 let sc=n.parentElement;
 for(let k=0;k<6;k++){const b=rect(),lo=top,hi=w.innerHeight-40;
  while(sc&&sc!==d.body&&sc!==d.documentElement&&!(sc.scrollHeight>sc.clientHeight+4&&/auto|scroll/.test(w.getComputedStyle(sc).overflowY)))sc=sc.parentElement;
  if(sc&&sc!==d.body&&sc!==d.documentElement){const cr=sc.getBoundingClientRect();if(b.top<Math.max(cr.top,0)+8||b.bottom>Math.min(cr.bottom,w.innerHeight)-8){sc.scrollTop+=b.top-cr.top-cr.height/2}sc=sc.parentElement;continue}
  if(b.top>=lo&&b.bottom<=hi)break;
  w.scrollTo(w.scrollX,w.scrollY+b.top-(lo+hi)/2);if(Math.abs(rect().top-b.top)<1)break}
 $('#mmsg').textContent=(FIND.i+1)+' of '+h.length}
function findBar(){mini('Find','Text on this page',[['‹',q=>findIn(q,true)],['›',q=>findIn(q,false)]],(e,q)=>{if(e.key==='Enter'){e.preventDefault();findIn(q,e.shiftKey)}})}
// ⌘G and ⇧⌘G: the next or previous place of the last thing looked for (the Find bar opens again with it)
function findAgain(back){const q=$('#mi').value||FIND.last;if(!q){findBar();return}if(!$('#mini').classList.contains('on')||$('#mlab').textContent!=='Find'){findBar();$('#mi').value=q}findIn(q,back)}
function saveVersion(){if(!D||!D.sync||!D.sync.git){toast('This project has no version history yet');return}
 const run=async q=>{try{const w=pageWin();if(w&&w.__flush)await w.__flush()}catch(e){}
  $('#mmsg').textContent='Saving…';const b=new URLSearchParams({token:TOKEN,label:q});
  const j=await (await fetch(withV('/versions/save'),{method:'POST',body:b})).json();
  if(!j.ok){$('#mmsg').textContent=j.error||'Not saved';return}miniClose();toast(j.nothing?'Nothing has changed since the last saved version':'Saved a version: '+j.label);refresh(true)};
 mini('Save a version','Name it, e.g. Before round 2',[['Save',run,true]],(e,q)=>{if(e.key==='Enter'){e.preventDefault();run(q)}})}
function menu2(cmd,arg){const c=CUR?encodeURIComponent(CUR):'';
 if(cmd==='find'){findBar();return true}
 if(cmd==='findnext'||cmd==='findprev'){findAgain(cmd==='findprev');return true}
 if(cmd==='insert'){const w=pageWin();if(!(w&&w.__insert&&w.__insert(arg))){if(CUR){openChapter(CUR,'write');toast(arg==='markdown'?'Opened Edit':'Opened Edit; choose it again to insert')}else toast('Open a chapter first')}return true}
 if(cmd==='chapter'){if(!CUR){toast('Open a chapter first');return true}
  if(arg==='send')$('#send').click();else if(arg==='details')go('/chapter/'+c);else if(arg==='stage'){const p=$('#ttl .pill'),w=pageWin();if(p)stageMenu(p);else if(CUR.startsWith('f:')){const d=w&&w.document.getElementById('m-details');if(d)d.click();else toast('Open the part’s Text first')}else go('/chapter/'+c)}else if(arg==='compare')go('/versions/'+c);else if(arg==='import')go('/import');return true}
 if(cmd==='saveversion'){saveVersion();return true}
 if(cmd==='newfromothers'){const n=(D&&D.new)||[];go(n.length===1?'/changes/'+encodeURIComponent(n[0])+'?since=seen':'/overview');return true}
 if(cmd==='layout'){if(CUR)openChapter(CUR,'layout');else go('/layout');return true}
 return false}
// ---- drop a returned Word file anywhere on the window: it goes to Import, with the chapter shown (or guessed from its name)
function dropShow(on){const o=$('#dropov');if(on){const c=chap(CUR);$('#dropto').textContent=c?'It will be compared with '+(c.number?c.number+' · ':'')+c.title+' (you can change that next)':'The app guesses the chapter from its name; you can change it next.'}if(on)dropShow.beat=Date.now();o.style.display=on?'flex':'none'}
const hasFiles=e=>e.dataTransfer&&[...e.dataTransfer.types].includes('Files');
addEventListener('dragenter',e=>{if(hasFiles(e)){e.preventDefault();dropShow(true)}});
$('#dropov').addEventListener('dragover',e=>{e.preventDefault();e.dataTransfer.dropEffect='copy';dropShow.beat=Date.now()});
$('#dropov').addEventListener('dragleave',e=>{if(!e.relatedTarget||e.target.id==='dropov')dropShow(false)});
// the zone never stays up after a drag: while something is held over it the browser sends dragover many times a
// second, so when those stop (dragged away, out of the window, let go elsewhere, Esc) it goes; a click closes it too
setInterval(()=>{if($('#dropov').style.display==='flex'&&Date.now()-(dropShow.beat||0)>350)dropShow(false)},200);
['dragend','drop','mousedown','mousemove','blur','keydown'].forEach(t=>addEventListener(t,e=>{if(t==='drop'&&e.target.closest&&e.target.closest('#dropov'))return;if($('#dropov').style.display==='flex'&&!(t==='mousemove'&&Date.now()-(dropShow.beat||0)<350))dropShow(false)},true));
$('#dropov').addEventListener('drop',e=>{e.preventDefault();dropShow(false);dropped([...e.dataTransfer.files])});
async function dropped(fs){const f=fs.find(x=>/\\.(docx|odt|doc|rtf|md|markdown|txt|tex|latex)$/i.test(x.name));if(!f){toast(fs.length?'That kind of file cannot be brought in: Word, LibreOffice, RTF, Markdown or LaTeX can':'Nothing to bring in');return}
 toast('Reading '+f.name+' …');const r=await fetch(withV('/import/upload?name='+encodeURIComponent(f.name)),{method:'POST',headers:{'X-Token':TOKEN,'Content-Type':'application/octet-stream'},body:f});
 let j={};try{j=await r.json()}catch(x){}if(!j.ok){toast(j.error||'The file could not be read');return}
 const ch=CUR||(D&&D.paper&&D.chapters[0]?D.chapters[0].id:'');go('/import/prepare?src='+encodeURIComponent(j.src)+(ch?'&chapter='+encodeURIComponent(ch):''))}
// ---- a page in the frame asks for a folder: the desktop app shows its own folder dialog and answers here
let PICKFROM=null;window.__picked=(id,p)=>{if(PICKFROM){PICKFROM.postMessage({picked:id,path:p},location.origin);PICKFROM=null}};
addEventListener('message',e=>{if(e.origin!==location.origin||!e.data)return;
 if(e.data.dropfile)dropShow(true);
 if(e.data.refresh)refresh(true);
 if('sendpanel' in e.data&&e.source===view.contentWindow)sendFold(e.data.sendpanel);
 if(e.data.saveversion&&e.source===view.contentWindow)saveVersion();
 if(e.data.pick&&window.__desktop){PICKFROM=e.source;location.href='/desktop/pick?id='+encodeURIComponent(e.data.pick)+'&prompt='+encodeURIComponent(e.data.prompt||'')+(e.data.kind==='file'?'&kind=file&ext='+encodeURIComponent(e.data.ext||''):'')}});
addEventListener('message',e=>{if(e.source===view.contentWindow&&e.data&&typeof e.data.todo==='number'&&D&&D.todo!==e.data.todo){D.todo=e.data.todo;draw()}});
// ---- start: the page in the address, else the Overview (a paper opens on its text)
(async()=>{await refresh();const h=decodeURIComponent(location.hash.slice(1));
 if(h&&h.startsWith('/')&&h!=='/')go(h);else if(D&&D.paper&&D.chapters[0])openChapter(D.chapters[0].id,'text');else go('/overview')})();
setInterval(refresh,20000);
</script>"""


def page(S, v: dict) -> bytes:
    vname = "" if S.ROOT_OVERRIDE else v["name"]
    return (PAGE.replace("%CSS%", CSS).replace("%APP%", WD.APP).replace("%TOKEN%", S.TOKEN).replace("%V%", json.dumps(vname))).encode("utf-8")
