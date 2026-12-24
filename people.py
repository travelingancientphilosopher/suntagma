"""people.py --- who works on a chapter (or the volume), for the pop-up beside the Sync button.

No live presence: everything comes from the files and the Git history.

  - the chapter's authors (front matter `author:`, with email and affiliation when given)
  - the volume's editors (`volume: editors:` in chapters/_toc.yaml)
  - the people listed in project.yaml (`people:`, see below)
  - everyone else who has changed the chapter (its Git history)

For each: a role (You, Volume editor, Co-editor, Chapter author, Contributor), an email (front matter, else the Git
history), how they work (syncs through Git, or gets Word files from you: no commits of their own) and what they did
since you last looked at the chapter (seen.py).

The panel can also add, change and remove people (save, remove). Whatever has a home already stays there: authors in the
chapter's front matter, editors in _toc.yaml. The rest goes into project.yaml, which is never printed:

    people:
      - name: Lucas Vermeer
        email: jan@example.org     # for someone who is not an author (an author's address is in the front matter)
        works: word                # git | word: how they work with the project, when it is not what the history suggests
        side: right                # facing translations: left | right | both
        hidden: true               # in the Git history, but taken off the list

It is only a list: access to a GitHub repository is given with Invite and taken away on GitHub.

Routes (server.py):  GET /people?chapter=   POST /people/save  /people/remove  /people/invite
"""
from __future__ import annotations

import re
import subprocess
import time
import unicodedata
from pathlib import Path

import paths as P
import wording as WD

COLORS = ["#7B5BA6", "#D9773F", "#2E8B57", "#B8475A", "#3D7EA6", "#8A6D1F", "#5A6ACF", "#A65B8C"]


def _git(root: Path, args: list[str]) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout if r.returncode == 0 else ""


def _key(name: str) -> str:
    return re.sub(r"[\W\d_]", "", name.casefold())


def initials(name: str) -> str:
    bits = [b for b in re.split(r"[\s\-]+", re.sub(r"[^\w\s\-]", "", name)) if b]
    return ((bits[0][0] + (bits[-1][0] if len(bits) > 1 else "")) if bits else "?").upper()


def color(name: str) -> str:
    return COLORS[sum(map(ord, name)) % len(COLORS)]


def _editors(root: Path) -> list[str]:
    try:
        import volmeta as VM
        return [e for e in VM.read_volume(root)["volume"]["editors"] if e.strip()]
    except Exception:
        return []


def _authors(root: Path, cid: str) -> list[dict]:
    try:
        import volmeta as VM
        j = VM.read_chapter(root, cid)
        return [a for a in j.get("authors") or [] if (a.get("name") or "").strip()] if j.get("ok") else []
    except Exception:
        return []


def _block(lines: list[str]) -> dict | None:
    """The people: key of project.yaml, or None; `ok` when its entries can be read and changed line by line."""
    import volmeta as VM
    import yamledit as Y
    e = next((x for x in Y.entries(lines) if x["key"] == "people"), None)
    if e:
        if e["raw"].lstrip().startswith("#"):            # people:   # a comment
            e["kind"] = "empty"
        e["rows"] = VM._authors(lines, e)[0] if e["kind"] == "empty" else None
        e["ok"] = e["rows"] is not None
    return e


def _listed(root: Path) -> list[dict]:
    """The `people:` of project.yaml."""
    try:
        lines = (Path(root) / "project.yaml").read_text(encoding="utf-8").split("\n")
    except OSError:
        return []
    e = _block(lines)
    return [p for p in (e and e["rows"]) or [] if (p.get("name") or "").strip()]


def names(root: Path) -> list[str]:
    """A translation's people for the sidebar: those with a side, then the volume's editors."""
    out = {_key(p["name"]): p["name"] for p in _listed(root) if p.get("side")}
    for e in _editors(root):
        out.setdefault(_key(e), e)
    return list(out.values())


def tag(name: str) -> str:
    """The name as a `#` tag of the to-do list: "Test Author 2" is #TestAuthor2 (todo.TAG reads it back)."""
    words = [re.sub(r"[^\w.\-]", "", w) for w in unicodedata.normalize("NFC", name).split()]
    t = re.sub(r"^[\W\d_]+|\W+$", "", "".join(w[:1].upper() + w[1:] for w in words))
    return t if len(t) > 1 else ""


def everyone(root: Path, more: list[str] = ()) -> list[dict]:
    """Everyone on the project, for `#` in the to-do list: the panel's people and the authors of every chapter (and
    `more`: authors of chapters with no file yet). [{name, tag, me}]; the same address is the same person."""
    import seen as SN
    root = Path(root)
    mine = SN.me(root)
    out: dict[str, dict] = {}
    mails: dict[str, dict] = {}

    def add(name: str, mail: str = "", me: bool = False, author: bool = False) -> None:
        t, mail = tag(name), mail.strip().lower()
        if not t:
            return
        me = me or name.lower() in mine or mail in mine
        r = out.get(t.casefold()) or mails.get(mail)
        if r is None:
            r = out[t.casefold()] = {"name": name, "tag": t, "me": me, "author": author}
        elif author and not r["author"] and r["tag"].casefold() != t.casefold():     # as an author signs, not as Git has it
            out.pop(r["tag"].casefold(), None)
            r.update(name=name, tag=t, author=True)
            out[t.casefold()] = r
        r["me"] = r["me"] or me
        if mail:
            mails[mail] = r

    for p in people(root)["people"]:
        add(p["name"], p["email"], p["me"])
    for f in P.chapter_files(root):
        for a in _authors(root, f.stem):
            add(a["name"], a.get("email") or "", author=True)
    for n in more:
        add(n)
    return [{k: r[k] for k in ("name", "tag", "me")} for r in out.values()]


def _side_role(root: Path, side: str) -> str:
    c = P.config(root)
    left = "Edits the " + (c.get("left-name") or "original")
    return {"left": left, "right": "Translator"}.get(side, left + " · translator")


def _history(root: Path, rel: str = "") -> dict[str, dict]:
    """{name key: {name, email, n, last}} from the Git log (of one file when rel is given)."""
    out: dict[str, dict] = {}
    log = _git(root, ["log", "--format=%an\x1f%ae\x1f%at", *(["--", rel] if rel else ["-n", "3000"])])
    for ln in log.splitlines():
        parts = ln.split("\x1f")
        if len(parts) < 3 or parts[1] in WD.APP_EMAILS:   # the first commit of a new project, made by the app
            continue
        k = _key(parts[0])
        p = out.setdefault(k, {"name": parts[0], "email": parts[1], "n": 0, "last": 0})
        p["n"] += 1
        p["last"] = max(p["last"], int(parts[2] or 0))
    return out


def _when(ts: float) -> str:
    if not ts:
        return ""
    lt, now = time.localtime(ts), time.localtime()
    hm = time.strftime("%-I:%M %p", lt)
    if lt.tm_yday == now.tm_yday and lt.tm_year == now.tm_year:
        import seen as SN
        return SN.ago(ts) if time.time() - ts < 3600 * 6 else "today, " + hm
    if time.time() - ts < 86400 * 2 and (now.tm_yday - lt.tm_yday) % 366 == 1:
        return "yesterday, " + hm
    return time.strftime("%-d %b", lt) + ("" if lt.tm_year == now.tm_year else time.strftime(" %Y", lt)) + ", " + hm


def github_repo(root: Path) -> str:
    """owner/name when the project's remote is on GitHub, else ""."""
    url = _git(root, ["remote", "get-url", "origin"]).strip()
    m = re.match(r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.\-]+/[\w.\-]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else ""


def last_synced(root: Path) -> float:
    """When this copy last fetched from the shared copy (the time of .git/FETCH_HEAD)."""
    for f in (root / ".git" / "FETCH_HEAD", root / ".git" / "ORIG_HEAD"):
        try:
            return f.stat().st_mtime
        except OSError:
            continue
    return 0.0


def people(root: Path, cid: str = "") -> dict:
    root = Path(root)
    import seen as SN
    mine = SN.me(root)
    is_git = (root / ".git").exists()
    every = _history(root) if is_git else {}
    rel = P.chapter_rel(root, cid) if cid else ""
    here = _history(root, rel) if is_git and cid else {}
    since: dict[str, int] = {}
    if cid and is_git:
        rev = SN.rev_of(root, cid)
        if rev:
            for ln in _git(root, ["log", "--format=%an", f"{rev}..HEAD", "--", rel]).splitlines():
                since[_key(ln)] = since.get(_key(ln), 0) + 1
    rows: dict[str, dict] = {}
    listed = {_key(p["name"]): p for p in _listed(root)}
    author = "Author" if P.is_paper(root) else "Chapter author"

    def add(name: str, role: str, kind: str, email: str = "", aff: str = "") -> None:
        k = _key(name)
        if not k:
            return
        r = rows.get(k)
        if r:
            if kind == "author" and r["kind"] == "editor":
                r["role"] += " · author"
            r["kinds"].append(kind)
            r["email"] = r["email"] or email
            r["aff"] = r["aff"] or aff
            return
        rows[k] = {"name": name, "role": role, "kind": kind, "kinds": [kind], "email": email, "aff": aff}

    if P.is_facing(root):                                # who works on which side says more than "volume editor"
        for p in listed.values():
            if p.get("side"):
                add(p["name"], _side_role(root, p["side"]), "side")
    for e in _editors(root):
        add(e, "Volume editor", "editor")
    for a in _authors(root, cid) if cid else []:
        add(a["name"], author, "author", a.get("email") or "", a.get("affiliation") or "")
    for k, p in listed.items():
        if k in rows:
            rows[k]["email"] = rows[k]["email"] or p.get("email") or ""
        elif p.get("hidden") != "true" and not (k in every and not p.get("role")):
            add(p["name"], "Collaborator", "other", p.get("email") or "")
    by_mail = {h["email"].lower(): k for k, h in every.items() if h["email"]}
    alias = {k: by_mail[r["email"].lower()] for k, r in rows.items() if k not in every and r["email"].lower() in by_mail}
    for k, h in (here if cid else every).items():
        if k not in rows and k not in alias.values() and (listed.get(k) or {}).get("hidden") != "true":
            add(h["name"], "Contributor", "history", (listed.get(k) or {}).get("email") or "")
    out = []
    for k, r in rows.items():
        g = alias.get(k, k)
        h, hh, p = every.get(g), here.get(g), listed.get(k) or {}
        me = bool(h and (h["email"].lower() in mine or h["name"].lower() in mine)) or r["name"].lower() in mine
        if me:
            r["role"] = "You" + (" · " + r["role"][0].lower() + r["role"][1:] if r["role"] != "Contributor" else "")
        email = r["email"] or (h["email"] if h and not h["email"].endswith("noreply.github.com") else "")
        works = p.get("works") if p.get("works") in ("git", "word") else ""
        if works == "word" or (not works and not h and "author" in r["kinds"]):
            how = "Gets Word files from you"
        elif works or h:
            how = "Works with the shared copy (Git)"
        else:
            how = "" if me else "No changes of their own yet"
        detail = (("Your last change: " if me else "Last synced ") + _when(h["last"])) if h else ""
        n = since.get(g, 0)
        if n and not me:
            detail += (" · " if detail else "") + f"{n} change{'s' if n != 1 else ''} to this chapter since you looked"
        elif hh and cid and not me:
            detail += (" · " if detail else "") + f"{hh['n']} change{'s' if hh['n'] != 1 else ''} to this chapter in all"
        out.append({"name": r["name"], "ini": initials(r["name"]), "color": "#1F5C73" if me else color(r["name"]), "role": r["role"],
                    "email": email, "aff": r["aff"], "how": how, "detail": detail, "me": me, "new": n if not me else 0,
                    "changed": bool(hh), "kinds": r["kinds"], "works": "word" if how.startswith("Gets Word") else "git",
                    "side": p.get("side") or "", "commits": bool(h)})
    order = {"You": 0, "Volume editor": 1, "Co-editor": 1, "Author": 2, "Chapter author": 2, "Collaborator": 3, "Contributor": 4}
    out.sort(key=lambda p: (0 if p["me"] else order.get(p["role"].split(" ·")[0], 1), p["name"]))
    # the other volume editors are co-editors, seen from here
    if any(p["me"] for p in out):
        for p in out:
            if not p["me"] and p["role"].startswith("Volume editor"):
                p["role"] = p["role"].replace("Volume editor", "Co-editor", 1)
    ls = last_synced(root) if is_git else 0
    repo = github_repo(root) if is_git else ""
    return {"ok": True, "people": out, "repo": repo, "git": is_git,
            "facing": [P.config(root).get("left-name") or "Original", P.config(root).get("right-name") or "Translation"] if P.is_facing(root) else None, "synced": ("You last synced " + _when(ls)) if ls else "",
            "manage": f"https://github.com/{repo}/settings/access" if repo else ""}


def route(S, v: dict, q: dict) -> dict:
    root = Path(v["path"])
    cid = (q.get("chapter") or [""])[0]
    if cid and (not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists()):
        cid = ""
    return people(root, cid)


# ---- changing the list ----------------------------------------------------------------------------------------------

class _No(Exception):
    pass


def _write_listed(root: Path, new: list[dict]) -> None:
    """The `people:` block of project.yaml, and in a facing translation the names printed for each side when they are
    the list's own (left-editor / right-editor written differently by hand are left alone)."""
    import volmeta as VM
    import yamledit as Y
    f = root / "project.yaml"
    if not f.exists():
        raise _No("this project has no project.yaml yet, so there is nowhere to keep this")
    text = f.read_text(encoding="utf-8")
    lines = text.split("\n")
    e = _block(lines)
    if e and not e["ok"]:
        raise _No("the people: list in project.yaml is written in a form this panel cannot change; edit it there")
    old = _listed(root)
    block = []
    for p in new:
        keys = ["name"] + [k for k in p if k != "name" and p[k]]
        block += [("  - " if k == "name" else "    ") + f"{k}: {Y.fmt(p[k]) if k != 'hidden' else 'true'}" for k in keys]
    if e:
        lines = lines[:e["start"]] + ([lines[e["start"]]] + block if block else []) + lines[e["end"]:]
    elif block:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ["", "people:                        # who works on it (never printed); authors are in the text's front matter"] + block + [""]
    if P.is_facing(root):
        names = lambda ps, side: ", ".join(p["name"] for p in ps if p.get("side") in (side, "both"))   # noqa: E731
        for side in ("left", "right"):
            if (P.config(root).get(side + "-editor") or "") == names(old, side) != names(new, side):
                lines = Y.set_value(lines, side + "-editor", names(new, side))
    out = "\n".join(lines)
    bad = VM._yaml_ok(out)
    if bad:
        raise _No("project.yaml: " + bad)
    if out != text:
        VM._undo(root, f, out, "changed the people on the project")


def _write_authors(root: Path, cid: str, change) -> None:
    import volmeta as VM
    j = VM.read_chapter(root, cid)
    if not j.get("ok"):
        raise _No(j.get("error") or "no such chapter")
    if {"author", "authors"} & set(j["complex"]):
        raise _No("the authors are written in a form this panel cannot change; use Details, Edit as YAML")
    r = VM.save_chapter(root, cid, {"sig": j["sig"], "authors": change([dict(a) for a in j["authors"]]), "custom": j["custom"]})
    if not r["ok"]:
        raise _No(r["error"])


def _write_editors(root: Path, names: list[str]) -> None:
    import volmeta as VM
    j = VM.read_volume(root)
    if not j["has_toc"]:
        raise _No("this project has no list of editors (the volume: block of _toc.yaml)")
    r = VM.save_volume(root, {"sig": j["sig"], "volume": {"editors": names}})
    if not r["ok"]:
        raise _No(r["error"])


def _args(S, v: dict, form: dict) -> tuple[Path, str, dict]:
    root = Path(v["path"])
    g = {k: " ".join((x or [""])[0].split()) for k, x in form.items()}
    cid = g.get("chapter", "")
    if cid and (not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists()):
        cid = ""
    return root, cid, g


def save(S, v: dict, form: dict) -> dict:
    """Add someone (no `was`; `as`: author | editor | other | left | right | both) or change the person called `was`."""
    root, cid, g = _args(S, v, form)
    name, was, mail, works, as_ = (g.get(k, "") for k in ("name", "was", "email", "works", "as"))
    if not _key(name):
        return {"ok": False, "error": "Write a name"}
    if mail and not re.fullmatch(r"[^\s@<>,;:\"?&]+@[^\s@<>,;:\"?&]+\.[^\s@<>,;:\"?&]+", mail):
        return {"ok": False, "error": "That does not look like an email address"}
    now = {_key(p["name"]): p for p in people(root, cid)["people"]}
    k, k0 = _key(name), _key(was)
    p = now.get(k0) if was else None
    if was and not p:
        return {"ok": False, "error": "The list changed in the meantime; open it again"}
    if k in now and k != k0:
        return {"ok": False, "error": f"{now[k]['name']} is on the list already"}
    if p and p["commits"] and k != k0:
        return {"ok": False, "error": "This name goes with their saved versions, so it cannot be changed here"}
    kinds = p["kinds"] if p else ["side" if as_ in ("left", "right", "both") else as_ if as_ in ("author", "editor") else "other"]
    if not p and kinds == ["author"] and not cid:
        return {"ok": False, "error": "Open the chapter first to add an author to it"}
    try:
        listed = _listed(root)
        ent = next((x for x in listed if _key(x["name"]) in (k0 or k, k)), None)
        if ent is None:
            ent = {"name": name}
            listed.append(ent)
        ent["name"] = name
        ent.pop("hidden", None)
        if as_ in ("left", "right", "both") and P.is_facing(root):
            ent["side"] = as_
            if "side" not in kinds:
                kinds = kinds + ["side"]
        if kinds == ["other"]:
            ent["role"] = "collaborator"
        if kinds == ["author"]:
            ent.pop("email", None)                       # its home is the front matter
        elif not p or mail != p["email"] or ent.get("email"):
            ent["email"] = mail
        auto = "word" if "author" in kinds and not (p and p["commits"]) else "git"
        if works in ("git", "word") and not (p and p["me"]):
            had = ent.pop("works", "")                   # written down only when the history would not say the same
            if works != auto or ("author" not in kinds and (not p or had or works != p["works"])):
                ent["works"] = works
        keep = [x for x in listed if any(x.get(f) for f in x if f != "name") or x is not ent]
        _write_listed(root, keep)
        if "author" in kinds:
            def change(au):
                a = next((x for x in au if _key(x.get("name") or "") == k0), None) if p else None
                if a is None:
                    a = {}
                    au.append(a)
                a["name"] = name
                for f, val in (("email", mail), ("affiliation", g.get("aff", ""))):
                    if val:
                        a[f] = val
                    else:
                        a.pop(f, None)
                return au
            _write_authors(root, cid, change)
        if "editor" in kinds and (not p or name != p["name"]):
            ed = _editors(root)
            _write_editors(root, [name if p and _key(x) == k0 else x for x in ed] + ([] if p else [name]))
    except _No as x:
        return {"ok": False, "error": str(x)}
    return {"ok": True, "printed": "author" in kinds}


def remove(S, v: dict, form: dict) -> dict:
    """Take someone off the list: out of the authors or editors, out of project.yaml; hidden when the history has them."""
    root, cid, g = _args(S, v, form)
    k = _key(g.get("name", ""))
    p = next((x for x in people(root, cid)["people"] if _key(x["name"]) == k), None)
    if not p or p["me"]:
        return {"ok": False, "error": "The list changed in the meantime; open it again"}
    try:
        listed = [x for x in _listed(root) if _key(x["name"]) != k]
        if p["commits"]:
            listed.append({"name": p["name"], "hidden": "true"})
        if listed != _listed(root):
            _write_listed(root, listed)
        if "author" in p["kinds"]:
            _write_authors(root, cid, lambda au: [a for a in au if _key(a.get("name") or "") != k])
        if "editor" in p["kinds"]:
            _write_editors(root, [x for x in _editors(root) if _key(x) != k])
    except _No as x:
        return {"ok": False, "error": str(x)}
    return {"ok": True, "printed": "author" in p["kinds"]}


def invite(S, v: dict, form: dict) -> dict:
    """Invite someone by GitHub name to the project's GitHub repository (the signed-in account must own it)."""
    root = Path(v["path"])
    who = (form.get("who") or [""])[0].strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,38})", who or ""):
        return {"ok": False, "error": "GitHub invites go by GitHub name (letters, digits and hyphens), not by email"}
    repo = github_repo(root)
    if not repo:
        return {"ok": False, "error": "this project is not shared on GitHub"}
    import github as GH
    st = GH.stored()
    if not st:
        return {"ok": False, "error": "sign in to GitHub first (Setup)"}
    ok, msg = GH.invite(st[1], repo, who)
    return {"ok": ok, "msg": msg} if ok else {"ok": False, "error": msg}
