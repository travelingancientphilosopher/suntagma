"""send.py --- the Send panel of the Layout screen: make the files for someone, draft the email, record that they went out.

    GET  /send/<id>            goes to the chapter's Layout screen with the Send panel open (HTML, CSS and JS below)
    GET  /send/data            who it can go to, the versions to compare with, the email, the last time it was sent
    POST /send/build           starts the builds, the ones Layout would make with the same options (layout.plan); with
                               tracked=1 the Word file is made twice, as it was at `since` and as it is now, for the page to compare
    POST /send/tracked         the page's comparison of those two comes in, and is saved (tracked.py)
    POST /send/changes         Changes mode's "Word with tracked changes": the same, without comments, for the version compared with
    POST /send/pair            the two files under readable names, for Word's own Review > Compare
    POST /send/draft           a new message in Mail with the files attached (never sent: the person sends it)
    POST /send/reveal          shows a built file in the Finder
    POST /send/done            records the round (build/send-log.json) and moves the stage on (author → With author);
                               with undo=<ts> takes that record back, and the stage with it. The files themselves are kept
                               in exports/sent/ ("Last sent" opens them)

Building a file for the author already keeps a snapshot of the chapter in sent/<id>/ (the version the returned file is
compared with, and the "sent" point in Versions), so a round needs nothing more than the builds and this log.
"""
from __future__ import annotations

import json
import re
import subprocess
import os
import sys
import time
from pathlib import Path

import paths as P
from texchars import dashes

LOG = "build/send-log.json"
TO = {"author": "The author", "editors": "Co-editors", "press": "The press", "coauthors": "Co-authors", "colleague": "A colleague"}


def load_log(root: Path) -> list[dict]:
    try:
        return json.loads((Path(root) / LOG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def rounds(root: Path, cid: str, to: str = "author") -> list[dict]:
    return [e for e in load_log(root) if e.get("chapter") == cid and e.get("to") == to]


def next_round(root: Path, cid: str, to: str = "author") -> int:
    r = rounds(root, cid, to)
    if r:
        return max(int(e.get("round") or 0) for e in r) + 1
    if to == "author":          # before this log: every Word build for the author kept a snapshot, so they only say "sent before"
        d = Path(root) / "sent" / cid
        return 2 if d.exists() and any(d.glob("*.md")) else 1
    return 1


def last(root: Path, cid: str) -> dict | None:
    r = [e for e in load_log(root) if e.get("chapter") == cid]
    return r[-1] if r else None


def audience(root: Path, to: str, comments: bool) -> str:
    """Whose comments are in a Word file for these people: a key of layout.WORD."""
    # a paper has no comments marked for someone else: a colleague gets all of them, or none
    return {"author": "author" if comments else "press", "editors": "editors", "press": "press", "coauthors": "editors",
            "colleague": ("editors" if P.is_paper(root) else "author") if comments else "press"}[to]


def builds(S, root: Path, cid: str, to: str, fmt: str, also: bool, comments: bool, form: dict | None = None, since: str = "") -> list[tuple]:
    """[(cmd, output, title, compare)] for the chosen people and format, with Layout's options (form). `also`: a PDF beside
    a Word file, a clean Word file beside anything else. With `since` (a version, see tracked.choices) the Word command makes
    two files to compare, and its output is the compared one, which the page then sends in."""
    import layout as LY
    form = dict(form or {})
    out = [LY.plan(S, root, cid, fmt, audience(root, to, comments), form, since if fmt == "docx" and to != "press" else "")]
    if also:
        out.append(LY.plan(S, root, cid, "pdf" if fmt == "docx" else "docx", "press", form, ""))
    return out


def _recipients(root: Path, cid: str) -> dict:
    import people as PE
    ppl = PE.people(root, cid)["people"]
    pick = lambda *kinds: [{"name": p["name"], "email": p["email"]} for p in ppl if set(kinds) & set(p["kinds"]) and not p["me"]]  # noqa: E731
    return {"author": pick("author"),
            "editors": pick("editor", "side"),             # side: works on one side of a facing translation
            "coauthors": pick("author") if shared(root, cid) else [],
            "press": [], "colleague": []}


def shared(root: Path, cid: str) -> bool:
    """More than one author. Counted, not "someone else than me": the only author may be the user under another spelling."""
    import people as PE
    return len(PE._authors(root, cid)) > 1


def offer(root: Path, cid: str, who: dict | None = None) -> list[str]:
    """Who the panel offers, the first one chosen when it opens: people the project names, then those it never names."""
    who = who or _recipients(root, cid)
    return [k for k in ("coauthors",) if who[k]] + ["colleague", "press"] if P.is_paper(root) else [k for k in ("author", "editors") if who[k]] + ["press"]


def marks(root: Path, cid: str, tracked: bool = False) -> dict:
    """What a Word file of the text as it stands can carry: comments in all and those for the author, each with how many
    are resolved, and open suggestions (Word shows them as tracked changes); and the ==highlights== of the Highlights tab. With `tracked` the suggestions are settled first."""
    import critic as C
    import issues as IS
    import reader as RD
    import reviewunits as RU
    text = P.chapter_file(root, cid).read_text(encoding="utf-8")
    sug = len(C.suggestions(text))
    if tracked and sug:
        text, sug = C.decide_all(C.split_paragraphs(text), True), 0
    rv = RD.parse_comments(text)[1]
    bare = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    loose = len(C.NOTE.findall(bare))                      # {>>...<<}: in every Word file but a clean one
    spans = re.findall(r"\{[^{}]*\.(editorial|to-author)\b", bare)
    mine = [c for c in rv if c["author_facing"]]
    return {"all": len(rv) + loose + len(spans), "author": len(mine) + loose + spans.count("to-author"),
            "resolved": {"all": sum(c["resolved"] for c in rv), "author": sum(c["resolved"] for c in mine)}, "suggestions": sug,
            "highlights": sum(len(IS.hl_hits(b.body)) for b in RU.parse_blocks(text) if IS._is_text(b.body))}


def _and(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _title(root: Path, cid: str) -> str:
    try:
        import volmeta as VM
        j = VM.read_chapter(root, cid)
        return (j.get("fields") or {}).get("title") or j.get("title") or cid
    except Exception:                                      # noqa: BLE001
        return cid


def _volume(root: Path) -> str:
    try:
        import volmeta as VM
        return VM.read_volume(root)["volume"].get("title") or ""
    except Exception:                                      # noqa: BLE001
        return ""


KIND = {".docx": "the Word file", ".pdf": "a PDF", ".odt": "the .odt file", ".epub": "an EPUB", ".html": "a web page", ".tex": "the LaTeX source",
        ".xml": "the JATS file", ".md": "the Markdown file"}


def email(root: Path, cid: str, to: str, rnd: int, files: list[str], comments: bool = True, tracked: bool = False) -> dict:
    title, vol = dashes(_title(root, cid)), dashes("" if P.is_paper(root) else _volume(root))
    who = _recipients(root, cid).get(to) or []
    first = _and([w["name"].split(" ")[0] for w in who])
    subj = (f"{vol}: " if vol else "") + (f"your chapter, round {rnd}" if to == "author" else f"“{title}”" + (f", round {rnd}" if to in ("editors", "coauthors") else ""))
    word = any(f.endswith(".docx") for f in files)
    kinds = " and ".join(sorted({KIND.get(Path(f).suffix.lower(), "a file") for f in files}, key=lambda k: "Word" not in k)) or "the files"
    aud = audience(root, to, comments)
    has = word and aud != "press" and marks(root, cid, tracked)["author" if aud == "author" else "all"] > 0      # really in the file
    marked = " What I changed since the last version is marked with tracked changes." if tracked and word else ""
    if to == "author":
        body = (f"Dear {first or '…'},\n\nPlease find attached {kinds} of your chapter, “{title}”{', with my comments' if has else ''}.{marked}\n\n"
                + ("It is easiest for me if you work in the Word file with Track Changes on"
                   + (" and answer the comments in place" if has else "") + ", then send it back to me.\n\n" if word else "") + "With best wishes,\n")
    elif to == "editors":
        body = f"Dear {first or 'all'},\n\nAttached you will find {kinds} of “{title}” as it stands{', with all our comments' if has else ''}.{marked}\n\nBest,\n"
    elif to == "coauthors":
        body = f"Dear {first or 'all'},\n\nAttached you will find {kinds} of our paper, “{title}”, as it stands{', with the comments so far' if has else ''}.{marked}\n\nBest,\n"
    elif to == "colleague":
        body = f"Dear …,\n\nAttached you will find {kinds} of {'our' if shared(root, cid) else 'my'} paper, “{title}”{', with the comments so far' if has else ''}.{marked} I would be grateful for any comments you have.\n\nWith best wishes,\n"
    else:
        body = f"Dear …,\n\nPlease find attached {kinds} of “{title}”.\n\nWith best wishes,\n"
    return {"to": [w for w in who if w["email"]], "missing": [w["name"] for w in who if not w["email"]], "subject": subj, "body": body}


# ---- the attachments' names -----------------------------------------------------------------------------------------

NAME = "{title}, round {round}"               # `send-name:` in project.yaml changes it (Project settings, Advanced)
NAME_WORDS = ("title", "round", "author", "date", "project")


def name_format(root: Path) -> str:
    return str(P.config(root).get("send-name") or "").strip() or NAME


def file_stem(root: Path, cid: str, to: str, rnd: int, fmt: str = "") -> str:
    """The name a file is sent under, without its ending: "Damascius, round 1". No round for a press or a colleague."""
    fmt = fmt or name_format(root)
    if to in ("press", "colleague"):
        fmt = re.sub(r"[\s,;_-]*\(?(?:round\s*)?\{round\}\)?", "", fmt, flags=re.I) or "{title}"
    title = re.sub(r"\s*//\s*", ": ", re.sub(r"[*_`]", "", _title(root, cid))).strip()
    if len(title) > 60:
        title = title.split(":")[0].strip()
    if len(title) > 60:
        title = title[:60].rsplit(" ", 1)[0].rstrip(" ,;-")
    who = [p["name"].split(" ")[-1] for p in _recipients(root, cid).get("author") or []] if "{author}" in fmt else []
    vals = {"title": title, "round": str(rnd), "author": " and ".join(who), "date": time.strftime("%Y-%m-%d"), "project": str(P.config(root).get("short-name") or "")}
    return clean_name(re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), ""), fmt)) or cid


def clean_name(out: str) -> str:
    out = re.sub(r'[/\\:*?"<>|\x00-\x1f]+', " ", out)          # what a Mac, Windows or a mail program would refuse
    return re.sub(r"\s+", " ", re.sub(r"\s+,", ",", out)).strip(" .,-")[:120]


def name(S, v: dict, form: dict) -> dict:
    """The built files under the names they are sent with, in build/send/<chapter>/."""
    import shutil
    import exports as X
    cid, to = _g(form, "chapter"), _g(form, "to")
    root = _chapter(S, v, cid)
    if root is None or to not in TO:
        return {"ok": False, "error": "no such chapter"}
    out, stem = [], clean_name(_g(form, "stem")) or file_stem(root, cid, to, int(_g(form, "round") or 0) or next_round(root, cid, to))
    d = root / "build" / "send" / cid
    d.mkdir(parents=True, exist_ok=True)
    for f in json.loads(_g(form, "files") or "[]"):
        p = X.safe_build_path(root, f)
        if not p:
            continue
        q = d / (stem + p.suffix)
        try:
            shutil.copy2(p, q)
            out.append(q.relative_to(root).as_posix())
        except OSError:
            out.append(f)
    return {"ok": True, "files": out}


# ---- routes ---------------------------------------------------------------------------------------------------------

def _g(form: dict, k: str) -> str:
    return (form.get(k) or [""])[0]


def _chapter(S, v: dict, cid: str) -> Path | None:
    root = Path(v["path"])
    return root if S.ID_RE.match(cid or "") and P.chapter_file(root, cid).exists() else None


def build(S, v: dict, form: dict) -> dict:
    import exports as X
    cid, to, fmt = _g(form, "chapter"), _g(form, "to"), _g(form, "fmt")
    root = _chapter(S, v, cid)
    if root is None or to not in TO:
        return {"ok": False, "error": "no such chapter or choice"}
    want = _g(form, "tracked") == "1" and to != "press" and fmt == "docx"
    since = _g(form, "since") if want else ""
    if want and not since:
        return {"ok": False, "error": "there is no earlier version to compare with yet"}
    try:
        todo = builds(S, root, cid, to, fmt, _g(form, "also") == "1", _g(form, "comments") == "1", form, since)
    except (ValueError, LookupError) as ex:
        return {"ok": False, "error": str(ex)}
    jobs = []
    for c, o, t, cmp in todo:                              # the compared file itself comes from the page, once it has compared
        j = {"job": X.start_job(t, c, root, S.tool_env(root), output=None if cmp else o, back=(f"/layout/{cid}", "Layout")), "output": o, "title": t}
        jobs.append(dict(j, compare=cmp) if cmp else j)
    return {"ok": True, "jobs": jobs}


def changes(S, v: dict, form: dict) -> dict:
    """Changes mode: a Word file of the chapter now, with what changed since the version it is compared with as tracked
    changes. No comments in it, so it does not count as a file made for someone."""
    import exports as X
    import tracked as TK
    cid, since = _g(form, "chapter"), _g(form, "since")
    root = _chapter(S, v, cid)
    if root is None:
        return {"ok": False, "error": "no such chapter"}
    try:
        _text, _vid, when = TK.resolve(root, cid, since)
        cmd = TK.prepare(root, cid, since, "clean")
    except (ValueError, LookupError) as ex:
        return {"ok": False, "error": str(ex)}
    stem = file_stem(root, cid, "press", 1, "{title}") + (", changes since " + time.strftime("%-d %b %Y", time.localtime(when)) if when else ", changes")
    jid = X.start_job(f"Word file with tracked changes — {cid}", cmd, root, S.tool_env(root), back=(f"/changes/{cid}?since={since}", "Changes"))
    return {"ok": True, "job": jid, "compare": TK.compare(cid), "stem": stem}


MAX_TRACKED = 100 * 1024 * 1024


def tracked_in(S, v: dict, q: dict, stream, n: int) -> dict:
    """The compared Word file, from the page."""
    import tracked as TK
    cid = _g(q, "chapter")
    root = _chapter(S, v, cid)
    if root is None:
        return {"ok": False, "error": "no such chapter"}
    if not all((root / TK.files(cid)[k]).exists() for k in ("old", "now")):
        return {"ok": False, "error": "the two files to compare are not there (make them again)"}
    return TK.finish(root, cid, stream.read(n), clean_name(_g(q, "stem")))


def pair(S, v: dict, form: dict) -> dict:
    """The two Word files behind the tracked one, for Word's own Review > Compare."""
    import tracked as TK
    cid, to = _g(form, "chapter"), _g(form, "to")
    root = _chapter(S, v, cid)
    if root is None or to not in TO:
        return {"ok": False, "error": "no such chapter"}
    try:
        return {"ok": True, "files": TK.pair(root, cid, file_stem(root, cid, to, int(_g(form, "round") or 0) or next_round(root, cid, to)))}
    except OSError as ex:
        return {"ok": False, "error": f"the two files are not there ({ex.strerror or ex})"}


def draft(S, v: dict, form: dict) -> dict:
    """A new message in Apple Mail with the files attached. Mail shows it; nothing is sent."""
    import exports as X
    cid, to = _g(form, "chapter"), _g(form, "to")
    root = _chapter(S, v, cid)
    if root is None or to not in TO:
        return {"ok": False, "error": "no such chapter"}
    if sys.platform != "darwin" or os.environ.get("VE_WEB") == "1":
        return {"ok": False, "error": "a Mail draft needs the Mac app: use the email link and attach the files yourself"}
    files = [str(p) for p in (X.safe_build_path(root, f) for f in json.loads(_g(form, "files") or "[]")) if p]
    m = email(root, cid, to, int(_g(form, "round") or 0) or next_round(root, cid, to), files)
    for k in ("subject", "body"):                          # as changed on the page
        if k in form:
            m[k] = _g(form, k).replace("\r\n", "\n")
    q = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
    lines = ['tell application "Mail"',
             f"set m to make new outgoing message with properties {{visible:true, subject:{q(m['subject'])}, content:{q(m['body'])}}}",
             "tell m"]
    lines += [f"make new to recipient at end of to recipients with properties {{name:{q(w['name'])}, address:{q(w['email'])}}}" for w in m["to"]]
    lines += [f"make new attachment with properties {{file name:(POSIX file {q(f)} as alias)}} at after the last paragraph" for f in files]
    lines += ["end tell", "activate", "end tell"]
    try:
        r = subprocess.run(["osascript", "-e", "\n".join(lines)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return {"ok": False, "error": f"Mail did not answer ({ex})"}
    if r.returncode != 0:
        return {"ok": False, "error": "Mail could not make the draft: " + (r.stderr.strip()[-200:] or "no reason given")}
    return {"ok": True}


def reveal(S, v: dict, form: dict) -> dict:
    import exports as X
    p = X.safe_build_path(Path(v["path"]), _g(form, "p"))
    if not p:
        return {"ok": False, "error": "that file is not there (build it first)"}
    if sys.platform == "darwin":
        subprocess.run(["open", "-R", str(p)], capture_output=True)
        return {"ok": True}
    return {"ok": X.open_file(p.parent)}


def author_stage(root) -> dict | None:
    """The stage a chapter goes to when it is sent to its author: author-review, else the first one that waits on someone else."""
    import overview as OV
    sts = OV.stages_of(root)
    return next((s for s in sts if s["id"] == "author-review"), None) or next((s for s in sts if s["waits"] == "other"), None)


def done(S, v: dict, form: dict) -> dict:
    """Record the round, and move the chapter to the With-author stage when it went to the author."""
    cid, to = _g(form, "chapter"), _g(form, "to")
    root = _chapter(S, v, cid)
    if root is None or to not in TO:
        return {"ok": False, "error": "no such chapter"}
    if _g(form, "undo"):
        return undo(root, cid, _g(form, "undo"))
    # the round as counted before the files were made (making a file for the author adds a snapshot to sent/)
    rnd = int(_g(form, "round")) if _g(form, "round").isdigit() and not rounds(root, cid, to) else next_round(root, cid, to)
    log = load_log(root)
    entry = {"chapter": cid, "to": to, "as": _g(form, "as"), "round": rnd, "ts": time.time(),
             "files": json.loads(_g(form, "files") or "[]")}
    import exports as X
    entry["kept"] = [k for k in (X.to_exports(root, f, sub="sent") for f in entry["files"] if X.safe_build_path(root, f)) if k]
    log.append(entry)
    stage = ""
    if to == "author":
        import overview as OV
        import volmeta as VM
        want = author_stage(root)
        if want:
            j = VM.read_chapter(root, cid)
            was = (j.get("fields") or {}).get("status") or ""
            if j.get("ok") and was != want["id"]:
                r = VM.save_chapter(root, cid, {"sig": j["sig"], "fields": {"status": want["id"]}})
                stage = want["label"] if r.get("ok") else ""
                if r.get("ok"):
                    entry["was"], entry["now"] = was, want["id"]
    _save_log(root, log)
    names = [w["name"] for w in _recipients(root, cid).get(to) or []]
    return {"ok": True, "round": rnd, "stage": stage, "id": repr(entry["ts"]), "to": ", ".join(names) or TO[to].lower(),
            "numbered": to not in ("press", "colleague"), "when": time.strftime("%-d %b %Y, %H:%M")}


def _save_log(root: Path, log: list[dict]) -> None:
    f = root / LOG
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(log, indent=1), encoding="utf-8")


def undo(root: Path, cid: str, ts: str) -> dict:
    """Take one record back; the stage goes back too, unless someone has changed it since."""
    log = load_log(root)
    e = next((x for x in log if x.get("chapter") == cid and repr(x.get("ts")) == ts), None)
    if e is None:
        return {"ok": False, "error": "that record is no longer there"}
    _save_log(root, [x for x in log if x is not e])
    import exports as X
    for k in e.get("kept") or []:                          # the copies made when it was marked
        p = X.safe_build_path(root, k)
        if p and k.startswith("exports/sent/"):
            p.unlink(missing_ok=True)
    if "was" in e:
        import volmeta as VM
        j = VM.read_chapter(root, cid)
        if j.get("ok") and (j.get("fields") or {}).get("status") == e.get("now"):
            VM.save_chapter(root, cid, {"sig": j["sig"], "fields": {"status": e["was"]}})
    return {"ok": True, "round": e.get("round")}


def sent_files(root: Path, e: dict) -> list[dict]:
    """The files of one record that can still be opened: the copies kept then; before copies were kept (Dec 24 2026), the
    file under its sending name, as long as it was not made again since."""
    import exports as X
    lab = {".docx": "Word file", ".pdf": "PDF", ".odt": ".odt file", ".epub": "EPUB", ".html": "web page", ".tex": "LaTeX", ".xml": "JATS", ".md": "Markdown"}
    out = []
    for f in e.get("kept") or e.get("files") or []:
        p = X.safe_build_path(root, f)
        if p and (e.get("kept") or p.stat().st_mtime <= e["ts"] + 1):
            out.append({"path": f, "name": p.name, "kind": lab.get(p.suffix.lower(), p.suffix)})
    return out


def data(S, v: dict, q: dict) -> dict:
    import people as PE
    cid = (q.get("chapter") or [""])[0]
    root = _chapter(S, v, cid)
    if root is None:
        return {"ok": False, "error": "no such chapter"}
    to = (q.get("to") or ["author"])[0]
    to = to if to in TO else "author"
    files = json.loads((q.get("files") or ["[]"])[0] or "[]")
    mine = rounds(root, cid, to)
    lst = mine[-1] if mine else None
    rnd = int((q.get("round") or ["0"])[0] or 0) or next_round(root, cid, to)
    import tracked as TK
    who, trk = _recipients(root, cid), (q.get("tracked") or [""])[0] == "1"
    return {"ok": True, "offer": offer(root, cid, who), "marks": marks(root, cid, trk),
            "unnamed": not P.is_paper(root) and not PE._authors(root, cid), "since": TK.choices(root, cid, to, mine), "stage": (author_stage(root) or {}).get("label") or "", "recipients": who, "round": next_round(root, cid, to), "name": file_stem(root, cid, to, rnd),
            "email": email(root, cid, to, rnd, files, (q.get("comments") or [""])[0] == "1", trk),
            "last": ({"files": sent_files(root, lst), "round": lst.get("round"), "when": time.strftime("%-d %b %Y", time.localtime(lst["ts"]))} if lst else None)}


# ---- the panel, on the right of the Layout screen (layout.page) ------------------------------------------------------

CSS = """
#send{flex:0 0 336px;width:336px;min-width:0;box-sizing:border-box;display:none;flex-direction:column;min-height:0;background:#F8F6F1;border-left:1px solid #E3DED3;font-size:13.5px}
#lay.sending #send{display:flex}#lay.sending #set{flex-basis:312px;width:312px}#lay.sending #sendto{background:#DCE9EE;border-color:#1F5C73;color:#123E4F;font-weight:600}
#send .hd{flex:none;display:flex;align-items:center;padding:10px 10px 0 17px}#send h2{flex:1;margin:0;font:600 16px system-ui}#send .hd button{border:0;background:none;color:#5E656C;font-size:19px;line-height:1;padding:4px 9px}#send .hd button:hover{background:#EAE5D8}
#send .bd{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:4px 17px 16px;display:flex;flex-direction:column;gap:16px}#send .bd>*{flex:none}#send .sec{display:flex;flex-direction:column;gap:8px}
#send .lab{font:600 12px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C}#send .by{font-size:12.5px}#send .err{color:#A33B0E;font-size:12.5px}#send .err:empty{display:none}
#sto{display:flex;flex-wrap:wrap;gap:6px}#sto button{border:1px solid #D6CFC0;background:#fff;border-radius:99px;padding:5px 11px;font:12.5px system-ui;color:#23272B;min-height:0}#sto button.on{background:#1F5C73;border-color:#1F5C73;color:#fff;font-weight:600}
#send .chk{align-items:flex-start;line-height:1.35}#send .chk input{margin-top:2px}
#send select.tx,#send input.tx,#send textarea{box-sizing:border-box;width:100%;border:1px solid #D6CFC0;border-radius:7px;background:#fff;padding:6px 9px;font:13px system-ui;color:#23272B}#send textarea{min-height:170px;line-height:1.45;resize:vertical}
#ssince{margin-left:22px;width:calc(100% - 22px)!important}#sname{display:flex;align-items:center;gap:8px;font-size:13px;color:#4A5158}#sname span{flex:0 0 66px}
#send .lk{border:0;background:none;padding:0;min-height:0;color:#1F5C73;font:inherit;cursor:pointer}#send .lk:hover{background:none;text-decoration:underline}#send .f{overflow-wrap:anywhere;font-size:13px}#send .f .lk{margin-right:12px}
#send .ft{position:relative;flex:none;border-top:1px solid #E3DED3;background:#F3F0E8;padding:12px 17px;display:flex;flex-direction:column;gap:8px}#send .ft .r{display:flex;gap:8px}#send .ft .r button{min-height:36px}#send .ft .p{flex:1}
#sdone{display:flex;gap:10px;background:#F1F8F1;border:1px solid #C9DECB;border-radius:8px;padding:9px 12px;font-size:13px}#sdone span{flex:1}#sdone button{font-weight:600}
#smore{position:absolute;right:17px;bottom:calc(100% - 4px);width:290px;z-index:20;background:#fff;border:1px solid #D6CFC0;border-radius:11px;box-shadow:0 12px 36px rgba(0,0,0,.18);padding:6px;display:flex;flex-direction:column}
#smore button{border:0;background:none;color:#23272B;text-align:left;border-radius:7px;padding:7px 10px;font:13.5px system-ui;min-height:0}#smore button:hover{background:#F1EEE6}#send [hidden]{display:none!important}
#fnote{font-size:12.5px;background:#EEF5F8;border:1px solid #C3D9E1;border-radius:7px;padding:7px 10px;color:#123E4F}#fnote[hidden]{display:none}#fnote a{font-weight:600}
"""


def html(paper: bool, offered: list[str]) -> str:
    b = lambda k, t: f"<button type=button data-k={k}{'' if k in offered else ' hidden'}>{t}</button>"  # noqa: E731
    tos = (b("coauthors", "Co-authors") + b("colleague", "A colleague") + b("press", "A journal or press")) if paper else (
        b("author", "The author") + b("editors", "Co-editors") + b("press", "The press"))
    mac = sys.platform == "darwin" and os.environ.get("VE_WEB") != "1"     # Mail on this Mac; not the web version
    return ("<aside id=send aria-label=Send>"
            f"<div class=hd><h2>Send this {'paper' if paper else 'chapter'}</h2><button type=button id=sx aria-label=Close>×</button></div>"
            "<div class=bd><div class=by id=slast></div>"
            f"<div class=sec><div class=lab>To</div><div id=sto role=group aria-label=To>{tos}</div><div class=by id=swho></div></div>"
            "<div class=sec><div class=lab>What they get</div><div id=sgets></div><div class=by id=shl hidden></div>"
            "<label class=chk id=scml><input type=checkbox id=scm><span id=scmt>Include my comments</span></label>"
            "<label class=chk id=strl><input type=checkbox id=str><span>Show my changes as tracked changes</span></label>"
            "<select id=ssince class=tx aria-label='Changes since'></select><div class=by id=strno hidden>There is no earlier version that differs from the text now.</div>"
            "<label class=chk><input type=checkbox id=salso><span id=salsot></span></label></div>"
            "<div class=sec><div class=lab>Email</div><input class=tx id=ssubj aria-label=Subject><textarea id=sbody aria-label=Message></textarea><div class=err id=smiss></div>"
            "<label id=sname><span>File name</span><input class=tx id=sstem spellcheck=false></label></div>"
            "<div class=sec id=sfiles hidden><div class=lab>Files</div><div id=sflist></div></div></div>"
            "<div class=ft><div class=err id=serr role=alert></div><div id=sst role=status hidden></div>"
            f"<div class=r id=srow><button type=button class=p id=sgo>{'Draft in Mail' if mac else 'Make the files'}</button><button type=button class=alt id=sother aria-haspopup=menu aria-expanded=false>Other ▾</button></div>"
            f"<div class=by id=shint>{'You send the email yourself, from Mail.' if mac else 'You send the email yourself.'}</div>"
            "<div id=sdone role=status hidden><span></span><button type=button class=lk>Undo</button></div>"
            "<div id=smore role=menu hidden>" + ("<button type=button role=menuitem data-w=mail>Draft in Mail again</button>" if mac else "")
            + "<button type=button role=menuitem data-w=mailto>Open in another email app</button><button type=button role=menuitem data-w=copy>Copy the message</button>"
            + ("<button type=button role=menuitem data-w=files>Only make the files</button>" if mac else "")
            + "<button type=button role=menuitem data-w=pair>Save both versions for Word’s Compare</button></div></div></aside>")


# Uses the Layout script's own state and functions (FMT, ST, BUSY, TR, aud, spec, refresh, draw, trackedCompare).
# What layout.JS itself asks of the panel is in STATE, which comes before it.
STATE = r"""
const EXTS={pdf:'pdf',docx:'docx',odt:'odt',epub:'epub',html:'html',latex:'tex',jats:'xml',md:'md'};
const SEND={on:false,to:CFG.offer[0],cm:{author:true,colleague:false},also:false,rnd:0,made:null,making:false,via:'',done:null,mine:{},src:0,n:0,
 comments(){return this.to==='press'?false:this.to in this.cm?this.cm[this.to]:true},
 aud(){return this.to==='press'||!this.comments()?'press':this.to==='author'?'author':this.to==='colleague'&&!CFG.paper?'author':'editors'}};
"""
JS = r"""
const sq=(u,d)=>post(u,Object.assign({chapter:CFG.chapter,to:SEND.to,round:SEND.rnd},d));
const told=()=>{try{parent.postMessage({refresh:1},location.origin)}catch(e){}};
const fold=()=>{window.__sending=SEND.on;try{parent.postMessage({sendpanel:SEND.on},location.origin)}catch(e){}};
// who, what they had last, the versions to compare with, the email: asked again when a choice changes
async function sdata(){const n=++SEND.n,ex=[EXTS[FMT]].concat(SEND.also?[FMT==='docx'?'pdf':'docx']:[]);
 const j=await (await fetch(A('/send/data?'+new URLSearchParams({chapter:CFG.chapter,to:SEND.to,files:JSON.stringify(ex.map(x=>'x.'+x)),comments:SEND.comments()?'1':'',tracked:trk()?'1':'',round:SEND.rnd||''})))).json();
 if(n!==SEND.n||!j.ok)return;SD=j;
 if(!j.offer.includes(SEND.to)){SEND.to=j.offer[0];SEND.mine={};TR.mine=false;draw();return schanged()}   // they were taken off the list
 sinces();sdraw()}
// the text, or who is on the project, may have changed somewhere else: ask again (not while files are being made)
const sfresh=()=>{if(!SEND.making)sdata()};
window.peopleChanged=()=>{refresh();pgLoad();sfresh()};   // the People panel (shell.py)
if(!CFG.book)addEventListener('focus',sfresh);
// how many comments a Word file for these people has in it, in words
function scount(){const a=SEND.aud();if(a==='press')return SEND.to==='press'?'Clean text, no comments.':'No comments are in it.';if(!SD)return '';
 const k=a==='author'?'author':'all',n=SD.marks[k],r=SD.marks.resolved[k];if(!n)return k==='author'?'No comments are marked for the author, so it has none.':'There are no comments in the text.';
 return (n===1?(k==='author'?'One comment for the author':'The one comment'):(k==='author'?n+' comments for the author':n===2?'Both comments':'All '+n+' comments'))+(n===1?' is':' are')+' in it'+(SEND.to==='editors'?', the editors’ own too':'')+(r?n===1?' (resolved)':' ('+r+' resolved)':'')+'.'}
// the versions the changes can be shown since: the same list in Layout's "Changes" and in the panel
function sinces(){const vs=SD.since.versions;if(!TR.mine||!vs.some(v=>v.id===TR.since))TR.since=SD.since.since;if(!vs.length)TR.on=false;
 [['#ctr',true],['#ssince',false]].forEach(([q,none])=>{const s=$(q);s.innerHTML='';if(none){const o=document.createElement('option');o.value='';o.textContent=vs.length?'Not marked':'No earlier version';s.append(o)}
  let g=null,l=null;for(const v of vs){if(v.group!==l){g=document.createElement('optgroup');g.label=l=v.group;s.append(g)}const o=document.createElement('option');o.value=v.id;o.textContent=v.label;g.append(o)}
  s.value=none&&!TR.on?'':TR.since;s.disabled=!vs.length});groups()}
function sdraw(){const show=(q,on)=>{$(q).hidden=!on},w=FMT==='docx',S=SEND;$$('#sto button').forEach(b=>{b.classList.toggle('on',b.dataset.k===S.to);b.setAttribute('aria-pressed',b.dataset.k===S.to)});
 const what=FL[FMT],sg=w&&SD&&!trk()?SD.marks.suggestions:0,plain=!w?'It carries no comments.':scount()+(sg?' '+(sg===1?'One open suggestion shows as a tracked change.':sg+' open suggestions show as tracked changes.'):'');
 $('#sgets').textContent='The '+what+', with the look set on the left. '+(S.to==='press'&&!w?'':plain);
 if(SD)$$('#sto button').forEach(b=>b.hidden=!SD.offer.includes(b.dataset.k));{const n=SD&&(FMT!=='odt'||S.also)?SD.marks.highlights:0,h=$('#shl');h.hidden=!n;h.innerHTML=n?(n===1?'One highlight':n+' highlights')+' will show in the file. <a>'+(n===1?'See it':'See them')+'</a>':'';if(n)h.lastChild.href=A('/issues?kind=highlight&chapter='+encodeURIComponent(CFG.chapter))}   // .odt: pandoc writes the words plain
 show('#scml',w&&S.to in S.cm&&!(SD&&!SD.marks[S.to==='author'?'author':'all']));$('#scmt').textContent=S.to==='author'?'Include my comments':'Include the comments';$('#scm').checked=!!S.cm[S.to];const some=!!(SD&&SD.since.versions.length);show('#strl',w&&S.to!=='press'&&some);$('#str').checked=TR.on;show('#ssince',trk());show('#strno',w&&S.to!=='press'&&!!SD&&!some);
 $('#salso').checked=S.also;$('#salsot').textContent=w?'Attach a PDF as well':'Attach a clean Word file as well';
 if(SD){const r=SD.recipients[S.to]||[],num=S.to!=='press'&&S.to!=='colleague';
  $('#swho').textContent=r.length?r.map(x=>x.name+(x.email?' · '+x.email:' (no email yet)')).join(', '):S.to==='colleague'?'You add their address in the email.':'You add the address in the email.'+(SD.unnamed?' To send it to the author, name them in Details first.':'');
  const L=$('#slast'),l=SD.last;L.textContent=l?'Last sent: '+(l.round&&num?'round '+l.round+', ':'')+l.when:'Not sent to them from here yet';
  if(l&&l.files.length){L.append(' · ');l.files.forEach((f,i)=>{if(i)L.append(', ');const b=document.createElement('button');b.type='button';b.className='lk';b.textContent='Open the '+f.kind;b.title=f.name;b.onclick=()=>sopen(f.path);L.append(b)})}
  L.append(num&&!S.done?'. This is round '+(S.rnd||SD.round)+'.':'.');
  if(!S.mine.subj)$('#ssubj').value=SD.email.subject;if(!S.mine.body)$('#sbody').value=SD.email.body;if(!S.mine.stem)$('#sstem').value=SD.name;
  $('#smiss').textContent=SD.email.missing.length?'No email address for '+SD.email.missing.join(', ')+': add one in Details.':''}
 const m=S.made,many=m&&m.files.length>1;show('#sfiles',!!m);show('#sst',!!m&&!S.done);show('#srow',!S.done);show('#shint',!m&&!S.done);show('#sdone',!!S.done);
 $('#sgo').disabled=S.making;$('#sother').disabled=S.making;
 if(m){const F=$('#sflist');F.innerHTML='';m.files.forEach(f=>{const d=document.createElement('div');d.className='f';d.innerHTML='<div></div><button type=button class=lk>Open</button><button type=button class=lk>Show in Finder</button>';
   d.firstChild.textContent=f.split('/').pop();d.children[1].onclick=()=>sopen(f);d.children[2].onclick=()=>post('/send/reveal',{p:f});F.append(d)});
  if(m.note){const d=document.createElement('div');d.className='err';d.textContent=m.note;F.append(d)}
  const it=many?'them':'it';$('#sst').textContent=S.via==='mail'?'The draft is open in Mail, with '+(many?'the files':'the file')+' attached. Once you have sent it:':S.via==='mailto'?'Attach '+(many?'the files':'the file')+' above to the message in your email app. Once you have sent it:':(many?'The files are':'The file is')+' ready. Once you have sent '+it+':'}
 $('#sgo').textContent=S.making?'Making the files…':m?'Mark as sent'+(S.to==='press'||S.to==='colleague'?'':' (round '+S.rnd+')'):sgo0;
 $$('#smore button').forEach(b=>{const k=b.dataset.w;b.hidden=k==='pair'?!trk():k==='mail'?!m:k==='files'?!!m:false})}
const sgo0=$('#sgo').textContent,sopen=async p=>{const j=await post('/layout/open',{p});if(!j.ok)serr(j.error)},serr=t=>{$('#serr').textContent=t||''};
// a change to what the file looks like or holds: the files made are no longer the ones to send
function schanged(){if(CFG.book)return;if(SEND.on){SEND.made=null;SEND.done=null;SEND.rnd=0;serr('')}sdata()}
function sopenPanel(to){if(to)SEND.to=to;SEND.on=true;$('#lay').classList.add('sending');sword();TR.mine=false;fold();draw();schanged()}
window.sendOpen=()=>{if(!SEND.on)sopenPanel()};
function sclose(){SEND.on=false;SEND.made=SEND.done=null;SEND.rnd=0;$('#lay').classList.remove('sending');$('#smore').hidden=true;$('#fnote').hidden=true;fold();draw();sdata()}
// comments and tracked changes need Word: say so, with the way back
function sword(){const n=$('#fnote');n.hidden=true;if(FMT==='docx'||SEND.to==='press')return;const was=FMT;FMT='docx';n.hidden=false;n.innerHTML='Now a Word file, so that '+(SEND.comments()?'it can carry comments':'they can comment in it')+'. <a href="#"></a>';
 n.lastChild.textContent='Back to '+FL[was];n.lastChild.onclick=e=>{e.preventDefault();n.hidden=true;FMT=was;draw();pgDraw();schanged()};pgDraw()}
async function smake(){if(SEND.made)return true;if(SEND.making)return false;SEND.making=true;serr('');sdraw();const src=ST&&ST.src;
 try{if(!SD)await sdata();while(BUSY)await new Promise(r=>setTimeout(r,300));BUSY=true;SEND.rnd=SEND.rnd||SD.round;   // the round as counted before: making a file for the author adds to sent/
  const j=await sq('/send/build',Object.assign(spec(),{comments:SEND.comments()?'1':'',also:SEND.also?'1':''}));if(!j.ok)throw new Error(j.error||'could not start');
  const n=SEND.n,tid=trkId(),left=new Set(j.jobs),t0=Date.now(),notes=[];let failed='';
  while(left.size){await new Promise(r=>setTimeout(r,700));for(const x of [...left]){const s=await (await fetch(A('/api/job/'+x.job))).json();if(s.status==='running')continue;left.delete(x);
    if(s.status!=='done'){failed='<a href="'+A('/job/'+x.job)+'">See what happened</a>';continue}
    if(x.compare){$('#sgo').textContent='Marking the changes…';const r=await trackedCompare(x.compare,CFG.chapter,CFG.token,A);trkMade(tid);if(r.note)notes.push(r.note)}}
   if(left.size)$('#sgo').textContent='Making the files… '+Math.round((Date.now()-t0)/1000)+' s'}
  if(failed){const e=$('#serr');e.innerHTML='A file could not be made. '+failed;return false}
  if(n!==SEND.n){serr('Something was changed while the files were being made. Press the button again.');return false}
  const nm=await sq('/send/name',{files:JSON.stringify(j.jobs.map(x=>x.output)),stem:$('#sstem').value});if(!nm.ok||!nm.files.length)throw new Error(nm.error||'the files are not there');SEND.made={files:nm.files,note:notes.join(' ')};SEND.src=src;return true}
 catch(e){serr((trk()?'The file could not be made ('+(e&&e.message||e)+'). You can still save both versions and compare them in Word.':(e&&e.message)||'Could not make the files'));return false}
 finally{BUSY=false;SEND.making=false;sdraw();refresh()}}
async function svia(w){$('#smore').hidden=true;$('#sother').setAttribute('aria-expanded','false');
 if(w==='copy'){try{await navigator.clipboard.writeText($('#sbody').value);const b=$('#shint'),t=b.textContent;b.hidden=false;b.textContent='Message copied.';setTimeout(()=>{b.textContent=t;sdraw()},2500)}catch(e){$('#sbody').select()}return}
 if(w==='pair'){if(!SEND.made)await smake();const j=await sq('/send/pair',{});if(!j.ok){serr(j.error);return}const F=$('#sflist');$('#sfiles').hidden=false;
  const h=document.createElement('div');h.className='by';h.style.marginTop='8px';h.textContent='In Word: Review → Compare → Compare Documents. The earlier version is the original, this version the revised one.';F.append(h);
  j.files.forEach(f=>{const d=document.createElement('div');d.className='f';d.innerHTML='<div></div><button type=button class=lk>Open</button><button type=button class=lk>Show in Finder</button>';d.firstChild.textContent=f.split('/').pop();d.children[1].onclick=()=>sopen(f);d.children[2].onclick=()=>post('/send/reveal',{p:f});F.append(d)});F.scrollIntoView({block:'end'});return}
 if(!await smake())return;const files=JSON.stringify(SEND.made.files),subject=$('#ssubj').value,body=$('#sbody').value;SEND.via='files';
 if(w==='mail'){const j=await sq('/send/draft',{files,subject,body});if(j.ok)SEND.via='mail';else serr(j.error||'Could not make the draft')}
 if(w==='mailto'){SEND.via='mailto';location.href='mailto:'+SD.email.to.map(x=>encodeURIComponent(x.email)).join(',')+'?subject='+encodeURIComponent(subject)+'&body='+encodeURIComponent(body)}
 sdraw()}
async function smark(){const b=$('#sgo');b.disabled=true;let j;try{j=await sq('/send/done',{as:FMT,files:JSON.stringify(SEND.made.files)})}catch(e){j={}}b.disabled=false;
 if(!j.ok){serr(j.error||'Not recorded');return}const keep=SEND.rnd;SEND.done=j;SEND.rnd=0;$('#sdone span').textContent='✓ Marked as sent to '+j.to+', '+j.when+(j.numbered?', round '+j.round:'')+'.'+(j.stage?' Stage: '+j.stage+'.':'');
 $('#sdone button').onclick=async e=>{e.target.disabled=true;const r=await sq('/send/done',{undo:j.id}).catch(()=>({}));e.target.disabled=false;if(!r.ok){serr(r.error||'Could not undo that');return}SEND.done=null;SEND.rnd=keep;told();sdata()};
 told();sdata()}
if(!CFG.book){
 $('#sendto').onclick=()=>SEND.on?sclose():sopenPanel();$('#sx').onclick=sclose;
 $$('#sto button').forEach(b=>b.onclick=()=>{SEND.to=b.dataset.k;SEND.mine={};TR.mine=false;sword();draw();schanged()});
 $('#scm').onchange=e=>{SEND.cm[SEND.to]=e.target.checked;draw();schanged()};$('#str').onchange=e=>{TR.on=e.target.checked;draw();schanged()};
 $('#ssince').onchange=e=>{TR.since=e.target.value;TR.mine=true;draw();schanged()};$('#salso').onchange=e=>{SEND.also=e.target.checked;schanged()};
 [['#ssubj','subj'],['#sbody','body'],['#sstem','stem']].forEach(([q,k])=>$(q).addEventListener('input',()=>{SEND.mine[k]=true;if(k==='stem'&&SEND.made&&!SEND.done){SEND.made=null;sdraw()}}));
 $('#sgo').onclick=()=>SEND.made?smark():svia($('#smore [data-w=mail]')?'mail':'files');
 $('#sother').onclick=e=>{e.stopPropagation();const m=$('#smore');m.hidden=!m.hidden;$('#sother').setAttribute('aria-expanded',!m.hidden)};$$('#smore button').forEach(b=>b.onclick=()=>svia(b.dataset.w));
 document.addEventListener('click',e=>{if(!e.target.closest('#smore'))$('#smore').hidden=true});document.addEventListener('keydown',e=>{if(e.key==='Escape')$('#smore').hidden=true});
 $('#set').addEventListener('change',()=>schanged());
 const q=new URLSearchParams(location.search);if(q.get('send'))sopenPanel(CFG.offer.includes(q.get('to'))?q.get('to'):'');else sdata()}
"""
