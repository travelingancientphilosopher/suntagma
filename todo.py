"""todo.py --- the To do tab of "To do and comments" (its other tabs: issues.py): what needs the editor, what waits on others, and the editors' own checklist.

    /todo            the page (also Cmd-T in the workspace)
    /todo/data       the items as JSON
    POST /todo/act   op=add|toggle|remove|clear|hide|unhide

Comments to answer, highlights and unmatched citations are computed here too (the Overview's "Needs you" shows them), but they
have tabs of their own, so this list and its count leave them out (ELSEWHERE): each thing is listed and counted in one place.

Two kinds of items:

  automatic   computed fresh from the project every time, and gone once the work is done: a returned Word file not yet
              imported, an import waiting to be applied, a chapter at "editor review needed", a comment thread where
              someone else wrote last, TODO marks and highlights in the text, citations the linker could not match,
              changes to settle after a sync; and, waiting on others, chapters out for author review, questions to an
              author, chapters with no file yet. Ticking one hides it on this computer until it changes
              (build/todo-hidden.json, not synced).
  your own    a Markdown checklist, TODO.md, at the top of the project folder, so it syncs with everyone:
                  - [ ] Ask CUP whether short titles go in the running heads @12 #anna (added 2026-11-28)
              `@` links a chapter (its id, its number, or a word of its id), `#` assigns a person: a tag made
              of the whole name (#AnnaSmith, people.tag), or the first or last name when only one person has it.

"Mine" means: items for the editor (the automatic ones), and checklist items assigned to nobody or to you. You are
the Git user name (`git config user.name`), its first name, the person the People panel
marks as you, or the tag #me (written as your name when a to-do is added, since the file is shared). What is assigned to someone else is listed under Waiting on others.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from datetime import date, datetime
from pathlib import Path

import paths as P
from texchars import dashes

FILE = "TODO.md"
HEADER = "# To do\n\nThe volume's own to-do list. `@` links a chapter, `#` assigns a person. The app keeps it; edit it freely.\n\n"
ITEM = re.compile(r"^(?P<ind>[ \t]*)[-*+][ \t]+\[(?P<x>[ xX])\][ \t]+(?P<text>.*?)\s*$")
ADDED = re.compile(r"\s*\(added (\d{4}-\d{2}-\d{2})\)\s*$")
TAG = re.compile(r"(?<![\w&/])#([^\W\d_][\w.-]*\w)")
AT = re.compile(r"(?<![\w.])@([\w][\w.-]*[\w]|\w)")
COMMENT = re.compile(r"<!--.*?-->", re.S)
_CACHE: dict[str, tuple[float, dict]] = {}
_WHO: dict[str, tuple[float, tuple, list]] = {}
ELSEWHERE = ("comment", "highlight", "citation")          # kinds with a tab of their own (issues.py)


def sig(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12]


# ------------------------------------------------------------------------------------------------ the project ---

def report(S, root: Path, fresh: bool = False) -> dict:
    """The status report (chapters, stages, counts), cached for a few seconds: the sidebar and this page both use it."""
    key = str(root)
    now = time.time()
    st = _stamp(root)
    hit = _CACHE.get(key)
    if not fresh and hit and now - hit[0] < 300 and (len(hit) < 3 or hit[2] == st):
        return hit[1]
    r = S.run_script(root, ["scripts/checks/status_report.py", "--json"])
    try:
        rep = json.loads(r.stdout) if r.returncode == 0 else {}
    except ValueError:
        rep = {}
    rep.setdefault("chapters", [])
    import issues as IS
    for c in rep["chapters"]:                            # the script counts resolved threads too; "open comments" leaves them out
        if c.get("review_comments"):
            c["review_comments"] = IS.open_threads(P.chapter_file(root, c["id"]))
    _CACHE[key] = (now, rep, st)
    return rep


def _stamp(root: Path) -> tuple:
    """When anything the status report reads last changed: chapters, chapter list, bibliography, settings, Git, sent copies."""
    out = []
    for d in ("chapters", "sent", "bib", ".git", "."):
        p = root / d
        try:
            out.append(p.stat().st_mtime_ns)
            if d in ("chapters", "bib", "."):
                out += sorted(x.stat().st_mtime_ns for x in p.iterdir() if x.suffix in (".md", ".bib", ".yaml", ".yml", ".json"))
        except OSError:
            out.append(0)
    for f in (".git/HEAD", ".git/index"):
        try:
            out.append((root / f).stat().st_mtime_ns)
        except OSError:
            out.append(0)
    return tuple(out)


def me(root: Path) -> list[str]:
    """The names that mean "you": the Git user name, without spaces, and its first word."""
    try:
        n = subprocess.run(["git", "config", "user.name"], cwd=root, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        n = ""
    out = ["me"]
    if n:
        out += [n.lower(), n.lower().replace(" ", ""), n.split()[0].lower()]
        import people as PE
        out += [t for t in [PE.tag(n).lower()] if t and t not in out]
    return out


def my_tag(S, root: Path) -> str:
    """Your own name as a tag: as the project lists you, else the Git user name; "" when neither is known."""
    import people as PE
    p = next((p for p in roster(root, report(S, root)) if p["me"]), None)
    return p["tag"] if p else PE.tag(next(iter(me(root)[1:2]), ""))


def name_me(S, root: Path, text: str) -> str:
    """`#me` with your name in its place: TODO.md is shared, and "me" would be whoever reads it."""
    if not any(t.lower() == "me" for t in TAG.findall(text)):
        return text
    mine = my_tag(S, root)
    return TAG.sub(lambda m: "#" + mine if m.group(1).lower() == "me" else m.group(0), text) if mine else text


def roster(root: Path, rep: dict) -> list[dict]:
    """Everyone on the project (people.everyone), kept for a minute: the sidebar's count asks for it too."""
    import people as PE
    import who as WHO
    key, now, st = f"{root}\n{WHO.user()}", time.time(), _stamp(root)
    hit = _WHO.get(key)
    if hit and now - hit[0] < 60 and hit[1] == st:
        return hit[2]
    try:
        out = PE.everyone(root, [str(a).split(",")[0].strip() for c in rep.get("chapters") or [] if c.get("status") == "missing" for a in c.get("authors") or []])
    except Exception:                                      # noqa: BLE001
        out = []
    _WHO[key] = (now, st, out)
    return out


def _whose(t: str, names: list[str], every) -> tuple[str, str]:
    """(key, name) of the person a tag means: "me" for you; the tag itself when it fits nobody, or more than one."""
    if t in names:
        return "me", "you"
    ps = every()
    hit = [p for p in ps if p["tag"].lower() == t]
    if not hit:
        import people as PE
        hit = [p for p in ps if t in (PE.tag(p["name"].split()[0]).lower(), PE.tag(p["name"].split()[-1]).lower())]
    if len(hit) != 1:
        return t, t[0].upper() + t[1:]
    return ("me", "you") if hit[0]["me"] else (hit[0]["tag"].lower(), hit[0]["name"])


def _is_me(name: str, names: list[str]) -> bool:
    n = (name or "").strip().lower()
    return bool(n) and (n in names or n.replace(" ", "") in names or n.split()[0] in names[1:])


def _plain(s: str) -> str:
    s = re.sub(r"\[\^[^\]]*\]|\[@[^\]]*\]|\{[^}]*\}|[*_`]|==", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _short(s: str, n: int = 90) -> str:
    s = _plain(s)
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _title(c: dict) -> str:
    t = re.sub(r"\s*//\s*", " ", re.sub(r"[*_]", "", c.get("short_title") or c.get("title") or c.get("id") or ""))
    return (f"{c['number']} · " if c.get("number") else "") + t


def _authors(c: dict) -> str:
    a = [re.sub(r"^.*\b(\w[\w'’-]+)$", r"\1", str(x).split(",")[0].strip()) for x in (c.get("authors") or [])]
    a = [x for x in a if x]
    return " and ".join(a[:2]) + (" et al." if len(a) > 2 else "")


def _since(iso: str) -> str:
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return ""
    n = (date.today() - d).days
    return f"Sent {d.day} {d.strftime('%b')} · " + ("today" if n <= 0 else f"{n} day{'s' if n != 1 else ''} ago")


def _day(ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    return f"{d.day} {d.strftime('%b')}"


# ------------------------------------------------------------------------------------------------ TODO.md ---

def todo_file(root: Path) -> Path:
    return Path(root) / FILE


def parse(text: str) -> list[dict]:
    out = []
    for i, ln in enumerate(text.split("\n")):
        m = ITEM.match(ln)
        if not m:
            continue
        t = m["text"]
        a = ADDED.search(t)
        body = ADDED.sub("", t) if a else t
        out.append({"line": i, "sig": sig(ln), "done": m["x"] != " ", "text": body, "added": a.group(1) if a else "",
                    "people": [x.lower() for x in TAG.findall(body)], "at": AT.findall(body)})
    return out


def read_items(root: Path) -> list[dict]:
    p = todo_file(root)
    try:
        return parse(p.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError):
        return []


def _write(p: Path, text: str) -> None:
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    tmp.replace(p)


def _lines(p: Path) -> list[str]:
    return p.read_bytes().decode("utf-8").split("\n") if p.exists() else []


def add(root: Path, text: str, today: str | None = None) -> dict:
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return {"ok": False, "error": "Nothing to add."}
    p = todo_file(root)
    raw = p.read_bytes().decode("utf-8") if p.exists() else HEADER
    lines = raw.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    last = max((i for i, ln in enumerate(lines) if ITEM.match(ln)), default=None)
    new = f"- [ ] {text} (added {today or date.today().isoformat()})"
    if last is None:
        lines.append(new)
    else:
        lines.insert(last + 1, new)
    _write(p, "\n".join(lines) + "\n")
    return {"ok": True}


def _find(lines: list[str], line: int, s: str) -> int | None:
    """The line still holding the item the page showed: at its number, else the one line with the same text."""
    if 0 <= line < len(lines) and sig(lines[line]) == s:
        return line
    hits = [i for i, ln in enumerate(lines) if sig(ln) == s]
    return hits[0] if len(hits) == 1 else None


def toggle(root: Path, line: int, s: str) -> dict:
    p = todo_file(root)
    lines = _lines(p)
    i = _find(lines, line, s)
    if i is None:
        return {"ok": False, "error": "TODO.md has changed since the page was shown. Reload and try again."}
    m = ITEM.match(lines[i])
    x = " " if m["x"] != " " else "x"
    lines[i] = re.sub(r"\[[ xX]\]", f"[{x}]", lines[i], count=1)
    _write(p, "\n".join(lines))
    return {"ok": True}


def remove(root: Path, line: int, s: str) -> dict:
    p = todo_file(root)
    lines = _lines(p)
    i = _find(lines, line, s)
    if i is None:
        return {"ok": False, "error": "TODO.md has changed since the page was shown. Reload and try again."}
    del lines[i]
    _write(p, "\n".join(lines))
    return {"ok": True}


def clear_done(root: Path) -> dict:
    p = todo_file(root)
    lines = _lines(p)
    keep = [ln for ln in lines if not ((m := ITEM.match(ln)) and m["x"] != " ")]
    if len(keep) != len(lines):
        _write(p, "\n".join(keep))
    return {"ok": True, "removed": len(lines) - len(keep)}


# ------------------------------------------------------------------------------------------------ hidden automatic items ---

def _hidden_file(root: Path) -> Path:
    return Path(root) / "build" / "todo-hidden.json"


def hidden(root: Path) -> dict:
    try:
        return json.loads(_hidden_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def set_hidden(root: Path, key: str, s: str, on: bool) -> dict:
    h = hidden(root)
    if on:
        h[key] = s
    else:
        h.pop(key, None)
    f = _hidden_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(h, indent=1), encoding="utf-8")
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ automatic items ---

def _chapter_scan(root: Path, cid: str, names: list[str]) -> dict:
    """Comment threads (who wrote last), TODO marks and highlights of one chapter file."""
    import reader as RD
    import excerpts as X
    import issues as IS
    out = {"answer": [], "asked_author": 0, "todos": [], "highlights": 0}
    try:
        raw = P.chapter_file(root, cid).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return out
    T = X.Text(root, raw)
    _, comments = RD.parse_comments(raw)
    for c in comments:
        if c["resolved"]:
            continue
        open_ = [e for e in c["entries"] if not e.get("resolved")] or c["entries"]
        last = open_[-1]
        if re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+", last["who"].strip()):     # a tool's note (link-citations): counted elsewhere
            continue
        if _is_me(last["who"], names):
            if c["author_facing"]:
                out["asked_author"] += 1
            continue
        first = " ".join(c["entries"][0]["lines"])
        said = " ".join(last["lines"])
        out["answer"].append({"who": last["who"], "when": last["when"], "text": X.comment_words(said or first, T), "idx": c["idx"],
                              "priority": IS.comment_priority(c), "sig": c["sig"]})
    B = T.B
    for n in range(IS.front_matter_end(B), len(B)):
        body = B[n].body
        if not IS._is_text(body):
            continue
        inside = [m.span() for m in COMMENT.finditer(body)]
        para = COMMENT.sub("", body)
        for k, m in enumerate(IS.TODO.finditer(body)):       # n, k and block: how issues.act finds the mark again
            if any(a <= m.start() < b for a, b in inside):
                continue
            bit, where = ("", "") if m.group(0) == "[?]" else T.words(body, *m.span(), n)
            bit = re.sub(r"^(?:TODO|TBD|FIXME|XXX)\b(?:[^\w(\[“‘\"']|_)*", "", bit)
            if not re.search(r"\w", bit):                       # nothing after the mark: the words before it
                bit, where = T.words(body, *m.span(), n, 80, 0)
            out["todos"].append({"text": bit, "where": where, "people": [x.lower() for x in TAG.findall(para)],
                                 "priority": IS.is_priority(para), "sig": sig(para), "n": n, "k": k, "block": IS.md5(body)})
        out["highlights"] += len(IS.hl_hits(para))
    return out


def _resolve_at(tok: str, chs: list[dict]) -> dict | None:
    t = tok.lower()
    for c in chs:
        if c["id"].lower() == t or str(c.get("number") or "").lower() == t:
            return c
    if t.isdigit():
        hits = [c for c in chs if re.match(r"\d+", c["id"]) and int(re.match(r"\d+", c["id"]).group(0)) == int(t)]
        if len(hits) == 1:
            return hits[0]
    hits = [c for c in chs if t in re.split(r"[-_]", c["id"].lower())]
    return hits[0] if len(hits) == 1 else None


def items(S, v: dict, fresh: bool = False, everyone: bool = False) -> dict:
    """`everyone`: with the people `#` offers (the To do page asks for them)."""
    root = Path(v["path"])
    vq = "" if S.ROOT_OVERRIDE else "v=" + v["name"]
    amp = lambda u: u + (("&" if "?" in u else "?") + vq if vq else "")   # noqa: E731
    rep = report(S, root, fresh)
    names = me(root)
    allch = rep.get("chapters") or []
    chs = [c for c in allch if c.get("status") != "missing"]
    out: list[dict] = []
    labels: dict[str, str] = {}                          # a person's key (the tag, in small letters): the name to show

    def whose(tags: list[str]) -> list[str]:
        ks = []
        for t in tags:
            k, name = _whose(t, names, lambda: roster(root, rep))
            labels[k] = name
            if k not in ks:
                ks.append(k)
        return ks

    def it(key, group, text, cid="", src="", action="", href="", who="me", kind="", priority=False, s=""):
        c = next((x for x in allch if x["id"] == cid), None)
        out.append({"key": key, "group": group, "text": dashes(text), "cid": cid, "ch": dashes(_title(c)) if c else "", "src": src,
                    "action": action, "href": amp(href) if href else "", "who": who, "kind": kind, "priority": priority,
                    "sig": s or sig(text + src), "manual": False, "done": False})

    # returned Word files and imports half done
    try:
        import imports as IM
        log = IM.load_log(root)
        applied = {(e.get("file"), e.get("size")) for e in log if e.get("state") in ("applied", "discarded")}
        ready = {(e.get("file"), e.get("size")) for e in log if e.get("state") == "ready"}
        seen_ch = set()
        for e in sorted(log, key=lambda e: -e.get("ts", 0)):
            if e.get("state") == "ready" and e.get("chapter") not in seen_ch:      # an older import of the same chapter is stale
                seen_ch.add(e.get("chapter"))
                fname = re.sub(r"^\d{8}-\d{6}-", "", e.get("file", ""))
                it("import:" + e["id"], "you", f"Finish going through the returned file {fname}", e.get("chapter", ""),
                   f"Imported {_day(e.get('ts', 0))} · nothing changes until you apply it", "Review changes", f"/import/review/{e['id']}", kind="import")
        rd = IM.returns_dir(root)
        if rd:
            ids = [c["id"] for c in chs]
            for p in sorted((p for p in rd.glob("*.docx") if not p.name.startswith(("~$", "."))), key=lambda p: -p.stat().st_mtime):
                st = p.stat()
                if (p.name, st.st_size) in applied or (p.name, st.st_size) in ready or time.time() - st.st_mtime > 120 * 86400:
                    continue
                g = IM.guess_chapter(root, p.name, ids)
                it("ret:" + p.name, "you", f"Go through the returned Word file {p.name}", g[0] if len(g) == 1 else "",
                   f"Arrived {_day(st.st_mtime)} · clears when it is imported", "Import…", f"/import/prepare?src=ret/{p.name}", kind="import",
                   s=sig(f"{p.name}:{st.st_size}"))
    except Exception:                                      # noqa: BLE001
        pass

    try:
        import conflicts as CF
        for cid, n in CF.counts(root).items():
            it("conflict:" + cid, "you", f"{n} change{'s' if n != 1 else ''} to settle after a sync", cid,
               "Two people changed the same passage", "Settle", "/conflicts", kind="conflict", priority=True, s=str(n))
    except Exception:                                      # noqa: BLE001
        pass

    import overview as OV
    for c in chs:
        cid = c["id"]
        sg = OV.stage_of(c.get("status"), root)
        if sg["waits"] == "me":
            it("stage:" + cid, "you", f"{sg['label']}: {_title(c).split(' · ', 1)[-1]}", cid, "This stage waits on you", "Open", f"/chapter/{cid}", kind="stage")
        if c.get("frontmatter_problem"):
            it("yaml:" + cid, "you", "The chapter’s details at the top of the file cannot be read", cid, "Found by the checks", "Fix", f"/chapter/{cid}", kind="check", priority=True)
        sc = _chapter_scan(root, cid, names)
        for a in sc["answer"]:
            it(f"cm:{cid}:{a['sig']}", "you", f"Answer {a['who']}: “{a['text']}”", cid,
               "Comment" + (f", {a['when'][:10]}" if a["when"] else ""), "Show comment", f"/read/{cid}?c={a['idx']}", kind="comment", priority=a["priority"], s=a["sig"])
        for k, t in enumerate(sc["todos"]):
            ks = whose(t["people"])
            who = "me" if not ks or "me" in ks else ks[0]
            it(f"todo:{cid}:{t['sig']}:{k}", "you" if who == "me" else "wait", f"TODO in the text: “{t['text']}”", cid,
               (t["where"] or "TODO mark in the text") + (f" · assigned to {labels[who]}" if who != "me" else ""), "Go to", f"/read/{cid}?b={t['n']}",
               who=who, kind="todo", priority=t["priority"], s=t["sig"])
            out[-1]["mark"] = {"chapter": cid, "n": t["n"], "k": t["k"], "sig": t["block"]}      # to take it out of the text
        if sc["highlights"]:
            n = sc["highlights"]
            it("hl:" + cid, "you", f"{n} highlighted passage{'s' if n != 1 else ''} to settle", cid, "==Marked== in the text", "Go to",
               f"/issues?chapter={cid}&kind=highlight", kind="highlight", s=str(n))
        if c.get("unlinked_citations"):
            n = c["unlinked_citations"]
            it("cite:" + cid, "you", f"{n} citation{'s' if n != 1 else ''} the linker could not match", cid, "Found by the checks", "Fix",
               f"/issues?chapter={cid}&kind=check", kind="citation", s=str(n))
        # waiting on others
        if sg["waits"] == "other":
            byau = c.get("status") == "author-review" and not P.is_paper(root)
            it("wait:" + cid, "wait", (f"{_authors(c) or 'The author'}: author review of " if byau else f"{sg['label']}: ") + _title(c).split(" · ", 1)[-1], cid,
               _since(c["last_sent"]) if c.get("last_sent") else f"Stage: {sg['label']}", "Write a reminder" if byau else "Open",
               f"/asks?chapter={cid}" if byau else f"/chapter/{cid}", who="all", kind="author")
        elif sc["asked_author"]:
            n = sc["asked_author"]
            it("ask:" + cid, "wait", f"{n} question{'s' if n != 1 else ''} to the author, not yet answered", cid,
               "Comments for the author where you wrote last", "Write to the author", f"/asks?chapter={cid}", who="all", kind="author", s=str(n))
    for c in allch:
        if c.get("status") == "missing":
            au = _authors(c)
            it("missing:" + c["id"], "wait", (f"{au}: " if au else "") + (c.get("title") or c["id"]), c["id"], "No file yet", who="all", kind="missing")

    # commentary lemmata that no longer fit the text (a facing translation): the section is gone, or its words are
    if P.is_facing(root):
        try:                                             # a translated part's stage is in its translation file
            import facing as FC
            for x in FC.part_stages(root):
                w = x["stage"]["waits"]
                if w != "nobody":
                    it("stage:" + x["id"], "you" if w == "me" else "wait", f"{x['stage']['label']}: {x['title']}", "", "This stage waits on you" if w == "me" else f"Stage: {x['stage']['label']}",
                       "Open", f"/facing/{x['id']}", who="me" if w == "me" else "all", kind="stage" if w == "me" else "author")
        except Exception:                                  # noqa: BLE001
            pass
        try:
            import commentary as CM
            for x in CM.problems(root):
                at = (x["label"] + " " + x["words"]).strip()
                it(f"lemma:{x['chapter']}:{x['id']}:{x['words'][:40]}", "you", f"Commentary on {x['id']}: {x['why'].lower() if x['problem'] == 'gone' else 'its words are no longer in ' + x['id']}",
                   x["chapter"], f"“{_short(x['words'], 60)}”", "Open the note", f"/write/{x['chapter']}?at=" + __import__('urllib.parse').parse.quote(at),
                   kind="check", s=sig(x["words"] + x["why"]))
        except Exception:
            pass

    # the checklist
    for m in read_items(root):
        ch = next((x for x in (_resolve_at(a, allch) for a in m["at"]) if x), None)
        ks = whose(m["people"])
        mine = not ks or "me" in ks
        src = "Added" + (f" {m['added']}" if m["added"] else "") + (" · for " + ", ".join(labels[k] for k in ks) if ks else "")
        out.append({"key": f"md:{m['line']}", "group": "you" if mine else "wait", "text": dashes(AT.sub(lambda x: "" if ch and _resolve_at(x.group(1), allch) else x.group(0), m["text"]).strip()),
                    "cid": ch["id"] if ch else "", "ch": dashes(_title(ch)) if ch else "", "src": src, "action": "", "href": "",
                    "who": "me" if mine else ks[0], "people": ks, "kind": "manual", "priority": False,
                    "sig": m["sig"], "line": m["line"], "manual": True, "done": m["done"]})

    hid = hidden(root)
    for x in out:
        if not x["manual"] and hid.get(x["key"]) == x["sig"]:
            x["done"] = True
    people = sorted({p for x in out for p in (x.get("people") or ([x["who"]] if x["who"] not in ("me", "all") else [])) if p != "me"})
    pri = {"conflict": 0, "import": 1, "comment": 2, "stage": 3, "check": 3, "manual": 4, "todo": 5, "citation": 6, "highlight": 7}
    out.sort(key=lambda x: (x["done"], not x["priority"], pri.get(x["kind"], 9)))
    open_mine = sum(1 for x in out if x["group"] == "you" and x["who"] == "me" and not x["done"] and x["kind"] not in ELSEWHERE)
    return {"ok": True, "items": out, "people": people, "labels": labels,
            "everyone": [{"name": p["name"], "tag": p["tag"]} for p in roster(root, rep) if not p["me"]] if everyone else [], "count": open_mine, "file": FILE,
            "chapters": [{"id": c["id"], "number": c.get("number") or "", "title": dashes(_title(c))} for c in chs],
            "paper": P.is_paper(root)}


def count(S, v: dict) -> int:
    try:
        return items(S, v)["count"]
    except Exception:                                      # noqa: BLE001
        return 0


# ------------------------------------------------------------------------------------------------ actions ---

def act(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]   # noqa: E731
    root = Path(v["path"])
    op = g("op")
    try:
        line = int(g("line") or -1)
    except ValueError:
        line = -1
    if op == "add":
        return add(root, name_me(S, root, g("text")))
    if op == "toggle":
        return toggle(root, line, g("sig"))
    if op == "remove":
        return remove(root, line, g("sig"))
    if op == "clear":
        return clear_done(root)
    if op in ("hide", "unhide"):
        return set_hidden(root, g("key"), g("sig"), op == "hide")
    return {"ok": False, "error": "unknown action"}


# ------------------------------------------------------------------------------------------------ the page ---

CSS = """
.tdw{max-width:780px}
.addb{position:relative;display:flex;align-items:center;gap:10px;background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px 12px;margin:0 0 24px}
.addb input{flex:1;border:0;outline:none;font:inherit;background:transparent;min-height:28px;min-width:0}
.addb button{padding:5px 12px}
.sug{position:absolute;left:30px;top:44px;z-index:20;background:#fff;border:1px solid #CFC8B8;border-radius:9px;box-shadow:0 6px 24px rgba(0,0,0,.15);padding:4px;min-width:260px;max-height:290px;overflow:auto;display:none}
.sug div{padding:5px 9px;border-radius:6px;cursor:pointer}.sug div.on,.sug div:hover{background:#DCE9EE}
.grp h2{margin:0 0 6px;font:600 13px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C}.grp h2 span{font-weight:400}
.grp{margin-bottom:26px}.box{background:#fff;border:1px solid var(--line);border-radius:10px}
.tdw .row{display:flex;align-items:flex-start;gap:12px;padding:11px 14px;border-top:1px solid #EEEAE1;margin:0}.tdw .row:first-child{border-top:0}
.ck{flex:none;width:20px;height:20px;margin-top:1px;border-radius:6px;padding:0;display:flex;align-items:center;justify-content:center;border:1.5px solid #B9B2A3;background:#fff}
.tdw .ck:hover{border-color:#1F5C73;background:#fff}.tdw .ck.on{background:#1F5C73;border-color:#1F5C73}.tdw .ck.on:hover{background:#174A5E}
.tx{flex:1;min-width:0}.tx .t1{font-weight:600}.row.wait .t1{font-weight:400;color:#3B434B}.row.done .t1{font-weight:400;color:#5E656C;text-decoration:line-through}
.meta{display:flex;flex-wrap:wrap;gap:6px 10px;margin-top:3px;font-size:12.5px;color:#5E656C}
.chp{background:#F1EEE7;border-radius:5px;padding:0 6px;color:#3B434B;text-decoration:none}.chp:hover{background:#E6E1D5}
.pri{background:#B3321E;color:#fff;border-radius:4px;padding:0 6px;font-size:11px;letter-spacing:.04em}
.go{flex:none;font-weight:600;text-decoration:none;padding:4px 2px;white-space:nowrap}
.tdw .del{flex:none;border:0;background:none;color:#8A9096;padding:2px 6px;font-weight:400;visibility:hidden}.row:hover .del{visibility:visible}.tdw .del:hover{color:#A33B0E;background:none}
.empty{padding:14px;color:#5E656C}
.tdw .rmk{flex:none;border:0;background:none;color:#5E656C;padding:4px 2px;font-weight:400}.tdw .rmk:hover{color:#A33B0E;background:none;text-decoration:underline}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#1F2328;color:#fff;padding:8px 16px;border-radius:8px;font:14px system-ui;display:none;z-index:50;max-width:80vw}#toast button{margin-left:12px;background:#fff;color:#1F2328;border:0;border-radius:6px;padding:2px 10px;font:600 13px system-ui}
.foot{display:flex;gap:14px;align-items:center;color:#5E656C;font-size:13px;margin-top:-14px}
.tdw .foot button{background:none;border:0;color:#1F5C73;padding:0;font-weight:600}.tdw .foot button:hover{background:none;text-decoration:underline}
"""

JS = r"""
const $=s=>document.querySelector(s);let D=null,WHO='me',SHOW_DONE=false;
const VQ=V?('?v='+encodeURIComponent(V)):'';
async function load(f){const r=await fetch('/todo/data'+VQ+(f?(VQ?'&':'?')+'fresh=1':''));D=await r.json();D.items=D.items.filter(x=>!ELSE.includes(x.kind));$('#tabtodo span').textContent=D.count||'';draw();try{parent.postMessage({todo:D.count},'*')}catch(e){}}
async function act(o){const b=new URLSearchParams(Object.assign({token:TOKEN},o));const r=await fetch('/todo/act'+VQ,{method:'POST',body:b});const j=await r.json();if(!j.ok)alert(j.error||'That did not work.');await load()}
// a TODO in the text that is done: the mark goes (or the whole paragraph, when it is only a TODO), with Undo
const call=async(u,o)=>(await fetch(u+VQ,{method:'POST',body:new URLSearchParams(Object.assign({token:TOKEN},o))})).json();
function say(m,undo){const t=$('#toast');t.textContent=m;if(undo){const b=el('button',null,'Undo');b.type='button';b.onclick=async()=>{const j=await call('/undo/act',{id:undo});say(j.ok?'Undone':j.error||'Could not undo');load(1)};t.append(b)}
 t.style.display='block';clearTimeout(say.h);say.h=setTimeout(()=>t.style.display='none',undo?12000:4000)}
async function unmark(m){const j=await call('/issues/act',Object.assign({action:'todo_done'},m));say(j.ok?'Taken out of the text':j.error||'That did not work',j.ok&&j.undo);load(1)}
function el(t,c,txt){const e=document.createElement(t);if(c)e.className=c;if(txt!=null)e.textContent=txt;return e}
const pname=p=>D.labels[p]||p[0].toUpperCase()+p.slice(1);
function shown(x){if(WHO==='all')return true;if(x.who==='all')return true;if(WHO==='me')return x.who==='me';return x.who===WHO||(x.people||[]).includes(WHO)}
function draw(){
 const w=$('#who');w.innerHTML='';[['me','Mine'],...D.people.map(p=>[p,pname(p)]),['all','Everyone']].forEach(([k,l])=>{const o=el('option',null,l);o.value=k;w.append(o)});w.value=WHO;w.hidden=!D.people.length;w.onchange=()=>{WHO=w.value;draw()};
 const L=$('#lists');L.innerHTML='';
 const one=WHO!=='me'&&WHO!=='all',vis=D.items.filter(x=>SHOW_DONE||!x.done||x.manual);      // one: somebody else's list, all in one group
 const you=vis.filter(x=>(one?x.who!=='all':x.group==='you')&&shown(x)),wait=vis.filter(x=>x.group==='wait');
 const grp=(title,list,cls)=>{const s=el('section','grp');const h=el('h2',null,title+' ');h.append(el('span',null,'· '+list.filter(x=>!x.done).length));s.append(h);const b=el('div','box');
  if(!list.length)b.append(el('div','empty',cls==='wait'?'Nothing out with others.':'Nothing here. Well done.'));
  list.forEach(x=>b.append(row(x,cls)));s.append(b);L.append(s)};
 grp(WHO==='all'?'Needs an editor':WHO==='me'?'Needs you':'For '+pname(WHO),you,'');
 if(!one)grp('Waiting on others',wait,'wait');
 const nh=D.items.filter(x=>!x.manual&&x.done).length,nd=D.items.filter(x=>x.manual&&x.done).length;
 const f=$('#foot');f.innerHTML='';
 if(nd){const b=el('button',null,'Clear '+nd+' done from '+D.file);b.type='button';b.onclick=()=>act({op:'clear'});f.append(b)}
 if(nh){const b=el('button',null,SHOW_DONE?'Hide ticked items':'Show '+nh+' ticked item'+(nh>1?'s':''));b.type='button';b.onclick=()=>{SHOW_DONE=!SHOW_DONE;draw()};f.append(b)}
}
function row(x,cls){
 const r=el('div','row '+(cls||'')+(x.done?' done':''));
 const ck=el('button','ck'+(x.done?' on':''));ck.type='button';ck.setAttribute('aria-label',x.done?'Mark as not done':(x.manual?'Mark as done':'Done for now (hides it until it changes)'));
 ck.innerHTML=x.done?'<svg width=12 height=12 viewBox="0 0 12 12" fill=none stroke=#fff stroke-width=2 aria-hidden=true><path d="M2.5 6.2l2.3 2.3 4.7-5"/></svg>':'';
 ck.onclick=()=>x.manual?act({op:'toggle',line:x.line,sig:x.sig}):act({op:x.done?'unhide':'hide',key:x.key,sig:x.sig});
 if(x.who==='all')ck.style.visibility='hidden';
 const tx=el('div','tx');tx.append(el('div','t1',x.text));const m=el('div','meta');
 if(x.priority&&!x.done)m.append(el('span','pri','PRIORITY'));
 if(x.ch){const a=el('a','chp',x.ch);a.href='/chapter/'+encodeURIComponent(x.cid)+VQ;m.append(a)}
 if(x.src)m.append(el('span',null,x.src));tx.append(m);r.append(ck,tx);
 if(x.mark&&!x.done){const b=el('button','rmk','Take it out');b.type='button';b.title='Remove this TODO from the text';b.onclick=()=>unmark(x.mark);r.append(b)}
 if(x.action&&!x.done){const a=el('a','go',x.action);a.href=x.href;r.append(a)}
 if(x.manual){const d=el('button','del','✕');d.type='button';d.title='Remove from '+D.file;d.setAttribute('aria-label','Remove');d.onclick=()=>act({op:'remove',line:x.line,sig:x.sig});r.append(d)}
 return r}
// ---- adding, with @chapter and #person suggestions
const inp=$('#add'),sug=$('#sug');let S=[],si=0;
const fold=s=>s.normalize('NFD').replace(/\p{M}/gu,'').toLowerCase();
function word(){const v=inp.value.slice(0,inp.selectionStart);const m=v.match(/([@#])([\p{L}\p{M}\p{N}_.-]*)$/u);return m}
function suggest(){const m=word();if(!m){sug.style.display='none';return}const q=m[2].toLowerCase();
 S=m[1]==='@'?D.chapters.filter(c=>(c.id+' '+c.title).toLowerCase().includes(q)).slice(0,8).map(c=>[c.title,'@'+(c.number||c.id)]):
  [['me (you)','me'],...D.everyone.map(p=>[p.name,p.tag]),...D.people.filter(k=>!D.everyone.some(p=>p.tag.toLowerCase()===k)).map(k=>[pname(k),k])]
   .filter(([n,t])=>[t,...n.split(/[\s-]+/)].some(x=>fold(x).startsWith(fold(q)))).map(([n,t])=>[n,'#'+t]);
 if(!S.length){sug.style.display='none';return}si=0;paint()}
function paint(){sug.innerHTML='';S.forEach((s,i)=>{const d=el('div',i===si?'on':'',s[0]);d.onmousedown=e=>{e.preventDefault();pick(i)};sug.append(d)});sug.style.display='block';sug.children[si].scrollIntoView({block:'nearest'})}
function pick(i){const m=word();const p=inp.selectionStart-m[0].length;inp.value=inp.value.slice(0,p)+S[i][1]+' '+inp.value.slice(inp.selectionStart);sug.style.display='none';inp.focus()}
sug.onmousedown=e=>e.preventDefault();inp.oninput=suggest;inp.onblur=()=>setTimeout(()=>sug.style.display='none',150);
inp.onkeydown=e=>{if(sug.style.display==='block'){if(e.key==='ArrowDown'){si=Math.min(S.length-1,si+1);paint();e.preventDefault();return}if(e.key==='ArrowUp'){si=Math.max(0,si-1);paint();e.preventDefault();return}
  if(e.key==='Tab'||e.key==='Enter'){pick(si);e.preventDefault();return}if(e.key==='Escape'){sug.style.display='none';return}}
 if(e.key==='Enter'&&inp.value.trim()){act({op:'add',text:inp.value});inp.value=''}};
$('#addgo').onclick=()=>{if(inp.value.trim()){act({op:'add',text:inp.value});inp.value=''}};
load();
"""


def page(S, v: dict) -> bytes:
    vname = "" if S.ROOT_OVERRIDE else v["name"]
    paper = P.is_paper(Path(v["path"]))
    import issues as IS
    bar = IS.tabs(S, v, "todo", count(S, v), IS.tab_counts(S, Path(v["path"])))
    body = (S.nav(v, "todo") + f"<style>{IS.BAR_CSS}{CSS}</style><h1 class=ihead>{IS.TITLE}</h1><div class=ibar>{bar}<span style='flex:1'></span>"
            "<select id=who title='Whose items' hidden></select></div><div class=tdw>"
            "<p class=sub>Most items appear by themselves and clear themselves when the work is done. Your own items are kept in "
            f"<span class=mono>{FILE}</span> in the {'paper' if paper else 'volume'} folder, so they sync with everyone.</p>"
            "<div class=addb><span aria-hidden=true style='color:#5E656C;font-size:18px'>+</span><label for=add style='position:absolute;left:-9999px'>New to-do</label>"
            "<input id=add type=text autocomplete=off placeholder='Add a to-do… (type @ to link a chapter, # for a person)'>"
            "<button type=button id=addgo class=alt>Add</button><div class=sug id=sug></div></div>"
            "<div id=lists><p class=by>Looking through the chapters…</p></div><div class=foot id=foot></div></div><div id=toast></div>"
            f"<script>const ELSE={json.dumps(ELSEWHERE)},V={json.dumps(vname)},TOKEN={json.dumps(S.TOKEN)};{JS}</script>")
    return S.page(IS.TITLE, body)
