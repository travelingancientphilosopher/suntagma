"""sync.py --- the Sync button: bring in the others' changes first, then share only what the person ticks.

    GET  /sync/state     what you could share: `files` (each with a suggested tick) and `lines`, the few plain-language rows
                         the window shows ("Your paper", "Setup files (45)"), plus versions saved but not yet shared
    POST /sync/in        fetch and rebase onto the shared copy (your unsaved edits are set aside and put back); never pushes
    POST /sync/share     commit only the ticked files with the given message, then push to the project's own remote
                         (a project with no remote keeps the commit as a saved version)

What starts ticked: a paper's text, a translation's parts, the bibliography, setup and style files, pictures. A volume's
chapters start unticked, since they may be half-done (all ticked the first time, when the shared copy has none of the
project). New Word and PDF files, source material, old copies and very large files start unticked but are always named.

A file deleted here whose text is now under another name is one change (`old` on the new file's row): the two are shared
together or not at all, so the shared copy never loses a text without getting its replacement. A text or bibliography
deleted with no replacement found starts unticked.

Never offered: build/, bib/drafts/, merged or review copies of a chapter (*_merged.md, *_review*.md), and snapshots in
sent/ that Git does not track yet. Never a force push, never another remote. A conflict stops the bring-in and points to
Changes to settle.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from pathlib import Path

import paths as P
import wording as WD

NEVER = re.compile(r"^(build/|bib/drafts/|\.DS_Store$|.*/\.DS_Store$)|_merged\.md$|_review(ed)?\.md$|(^|/)~\$")
SETUP = re.compile(r"^(style|scripts|\.github)/|^(project|stages|contents)\.yaml$|(^|/)(_toc\.yaml|\.gitignore|\.gitattributes|\.gitkeep)$"
                   r"|^(Makefile|README\.md|\.defaults)$|(^|/)\.baselines/")
SOURCES = re.compile(r"(^|/)(_?(sources?|references?|reference material|research|literature|private|notes))/|(^|/)\.env|\.(pem|p12)$", re.I)
OLD = re.compile(r"(^|/)(_?to_delete|_?old|_?archived?|_?backups?)/|\.(bak|orig|tmp)$|~$|\.before-", re.I)
DOCS = re.compile(r"\.(docx?|dotx|odt|rtf|pages|pdf|epub|pptx?|key|html?|tex|zip|tgz|gz)$", re.I)
LARGE = 50_000_000                                       # GitHub warns above this and refuses files over 100 MB
OUT = {"out-docs": "Word, PDF and similar files", "out-src": "Source material", "out-old": "Old copies", "out-large": "Very large files"}
ORDER = ["text", "bib", "setup", "other", "gone", "gonetext", *OUT]


def _git(root: Path, args: list[str]):
    import volume as V
    return V.git(args, root)


def _status(root: Path) -> list[tuple[str, str]]:
    """[(code, path)] for every changed or new file, one line per file (-uall lists files inside new folders)."""
    out = []
    r = _git(root, ["status", "--porcelain", "-uall", "-z"])
    parts = r.stdout.split("\0") if r.returncode == 0 else []
    i = 0
    while i < len(parts):
        ln = parts[i]
        i += 1
        if len(ln) < 4:
            continue
        code, path = ln[:2], ln[3:]
        if code[0] in "RC":                              # a staged rename: the old name follows
            if code[0] == "R" and i < len(parts):
                out.append(("D ", parts[i]))
            i += 1
            code = "A" + code[1]
        if code == "AD":                                 # staged, then deleted: nothing to share
            continue
        out.append((code, path))
    return out


def _text_id(root: Path, path: str) -> str:
    """The chapter or translated part a text file belongs to ('' for any other file)."""
    cid = P.cid_of(root, path)
    if cid:
        return cid
    if P.is_facing(root):
        c = P.config(root)
        m = re.fullmatch(r"text/(?:.*/)?([^/]+)\.(?:%s|%s)\.md" % (re.escape(c.get("left") or "grc"), re.escape(c.get("right") or "en")), path)
        if m:
            return m.group(1)
    return ""


def _is_text(root: Path, path: str) -> bool:
    """Text someone wrote, for a file that is gone: in a paper it may have had any name."""
    if _text_id(root, path):
        return True
    return P.is_paper(root) and path.endswith(".md") and not SETUP.search(path) and path != "TODO.md" and not SOURCES.search(path)


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _fingerprint(path: str, text: str) -> set:
    if path.endswith(".bib"):
        return set(re.findall(r"(?m)^\s*@\w+\s*\{\s*([^,\s]+)\s*,", text))
    w = re.findall(r"\w+", text.lower())
    return {tuple(w[i:i + 4]) for i in range(len(w) - 3)}


def _alike(a: set, b: set) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _renames(root: Path, gone: list[str], new: list[str]) -> dict[str, tuple[str, bool]]:
    """{new path: (old path, same content)}: deleted files that live on under another name."""
    if not gone or not new:
        return {}
    out: dict[str, tuple[str, bool]] = {}
    left = list(gone)
    old_hash = {}
    for rec in _git(root, ["ls-tree", "-r", "-z", "HEAD"]).stdout.split("\0"):
        meta, _tab, path = rec.partition("\t")
        if path in left:
            old_hash[path] = meta.split()[2]
    here = [n for n in new if (root / n).is_file() and not (root / n).is_symlink()]
    hashes: dict[str, str] = {}
    for i in range(0, len(here), 200):
        r = _git(root, ["hash-object", "--", *here[i:i + 200]])
        if r.returncode == 0:
            hashes.update(zip(here[i:i + 200], r.stdout.split()))
    empty = ("e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",)
    for d in list(left):
        same = [n for n in here if n not in out and hashes.get(n) and hashes[n] == old_hash.get(d) and hashes[n] not in empty]
        if same:                                         # the same name in another folder first, then the project's own text
            same.sort(key=lambda n: (Path(n).name != Path(d).name, not _text_id(root, n), n))
            out[same[0]] = (d, True)
            left.remove(d)

    def words(d):
        try:
            r = _git(root, ["show", f"HEAD:{d}"])
        except UnicodeDecodeError:                       # an old file in another encoding
            return set()
        return _fingerprint(d, r.stdout if r.returncode == 0 else "")
    for want in (lambda f: _is_text(root, f), lambda f: f.endswith(".bib")):
        ds = [d for d in left if want(d)]
        ns = [n for n in here if n not in out and (n.endswith(".bib") or _text_id(root, n)) and want(n)]
        if not ds or not ns:
            continue
        fd, fn = {d: words(d) for d in ds}, {n: _fingerprint(n, _read(root / n)) for n in ns}
        for score, d, n in sorted(((_alike(fd[d], fn[n]), d, n) for d in ds for n in ns), reverse=True):
            if score >= 0.4 and d in left and n not in out:
                out[n] = (d, False)
                left.remove(d)
        # rewritten past recognition: a project has one bibliography, and a paper one text, so the new one replaces the old
        for n in ns:
            rest = [d for d in ds if d in left]
            if n not in out and len(rest) == 1 and (n == P.bib_rel(root) or P.is_paper(root)):
                out[n] = (rest[0], False)
                left.remove(rest[0])
    return out


def _has(root: Path, rev: str, path: str) -> bool:
    return _git(root, ["cat-file", "-e", f"{rev}:{path}"]).returncode == 0


def first_time(root: Path) -> bool:
    """Nothing of the project as the app knows it is in the shared copy yet (or, with none, in any saved version)."""
    return (root / "project.yaml").exists() and not _has(root, _upstream(root) or "HEAD", "project.yaml")


def _used(root: Path) -> str:
    """The project's texts in one string, to see whether a picture or PDF is used in them."""
    from urllib.parse import unquote
    fs = list(P.chapter_files(root)) + (sorted((root / "text").rglob("*.md")) if P.is_facing(root) else [])
    return unicodedata.normalize("NFC", unquote("\n".join(_read(f) for f in fs)))


def changes(root: Path) -> list[dict]:
    root = Path(root)
    st = [(c, p) for c, p in _status(root) if not NEVER.search(p) and not (c == "??" and p.startswith("sent/"))]
    back = {p for c, p in st if c == "??"} & {p for c, p in st if "D" in c}           # taken out of Git, but still in the folder
    st = [(" M" if p in back else c, p) for c, p in st if not (p in back and c == "??")]
    gone = [p for c, p in st if "D" in c]
    new = [p for c, p in st if "D" not in c and (c == "??" or "A" in c)]
    was = _renames(root, gone, new)
    paired = {d for d, _same in was.values()}
    first, paper, facing = first_time(root), P.is_paper(root), P.is_facing(root)
    used = None
    out = []
    for code, path in st:
        if path in paired:
            continue
        tid, state = _text_id(root, path), "deleted" if path in gone else "new" if path in new else "changed"
        old, same = was.get(path, ("", False))
        tick = True
        if state == "deleted":
            kind = "gone"
            if path.endswith(".bib") or _is_text(root, path):
                # a paper's old text may go once the paper itself is in the shared copy
                kind, tick = ("gone", True) if paper and not path.endswith(".bib") and not tid and _has(root, _upstream(root) or "HEAD", P.chapter_rel(root, P.PAPER_ID)) \
                    else ("gonetext", False)
        elif tid:
            kind, tick = "text", paper or facing or same or (first and state == "new")
        elif SETUP.search(path):
            kind = "setup"
        elif path == P.bib_rel(root) or path.startswith("bib/"):
            kind = "bib"
        else:
            kind = "other"
            if state == "new" and not old:
                try:
                    big = (root / path).stat().st_size > LARGE
                except OSError:
                    big = False
                out_as = "out-large" if big else "out-old" if OLD.search(path) else "out-src" if SOURCES.search(path) else "out-docs" if DOCS.search(path) else ""
                if out_as in ("out-src", "out-docs", "out-old") and not path.endswith(".md"):
                    used = _used(root) if used is None else used
                    if unicodedata.normalize("NFC", Path(path).name) in used:
                        out_as = ""
                if out_as:
                    kind, tick = out_as, False
            if kind == "other" and path.endswith(".bib"):
                kind = "bib"
        out.append({"path": path, "old": old, "kind": kind, "state": "renamed" if old else state, "chapter": tid, "tick": tick})
    out.sort(key=lambda x: (ORDER.index(x["kind"]), x["path"]))
    return out


def _right_first(root: Path, paths: list[str]) -> list[str]:
    end = f".{P.config(root).get('right') or 'en'}.md"
    return sorted(paths, key=lambda p: (not p.endswith(end), p))


def _title(root: Path, tid: str, paths: list[str]) -> str:
    for p in _right_first(root, paths):
        s = _read(root / p)[:4000]
        m = re.search(r"(?m)^title:[ \t]*(.+?)[ \t]*$", s.split("\n---", 1)[0]) if s.startswith("---") else None
        t = m.group(1).strip("\"'").strip() if m else ""
        if t and t not in ("|", ">", "|-", ">-"):
            return re.sub(r"[*_]{1,2}(\S.*?)[*_]{1,2}", r"\1", t)
    return tid


def _names(files: list[dict]) -> str:
    n = [Path(f["path"]).name + (f" (was {Path(f['old']).name})" if f["old"] and Path(f["old"]).name != Path(f["path"]).name else "") for f in files]
    return ", ".join(n[:3]) + (f" and {len(n) - 3} more" if len(n) > 3 else "")


def lines(root: Path, files: list[dict], first: bool = False) -> list[dict]:
    """The rows of the window: {label, state, hint, out, files: [index into files]}."""
    root = Path(root)
    out = []

    def row(label, idx, hint="", left_out=False):
        states = Counter(files[i]["state"] for i in idx)
        out.append({"label": label, "files": idx, "hint": hint, "out": left_out, "state": next(iter(states)) if len(states) == 1 else "changed"})

    by = {k: [i for i, f in enumerate(files) if f["kind"] == k] for k in ORDER}
    pick = lambda idx: [files[i] for i in idx]  # noqa: E731
    was = lambda idx: "; ".join("was " + files[i]["old"] for i in idx if files[i]["old"])  # noqa: E731
    texts: dict[str, list[int]] = {}
    for i in by["text"]:
        texts.setdefault(files[i]["chapter"], []).append(i)
    if P.is_paper(root):
        for idx in texts.values():
            row("Your paper", idx, was(idx))
    elif first and len(texts) > 6 and all(files[i]["state"] == "new" for i in by["text"]):
        row(f"{'Texts' if P.is_facing(root) else 'Chapters'} ({len(texts)})", by["text"], "")
    else:
        for tid, idx in texts.items():
            row(_title(root, tid, [files[i]["path"] for i in idx]), idx, was(idx))
    if by["bib"]:
        row("Bibliography", by["bib"], was(by["bib"]))
    if by["setup"]:
        n = len(by["setup"])
        row(f"Setup files the app needs ({n})", by["setup"], _names(pick(by["setup"])) if n <= 3 else "Layout, citation style and project settings")
    if by["other"]:
        row(f"Other files ({len(by['other'])})", by["other"], _names(pick(by["other"])))
    if by["gone"]:
        row(f"Removed files ({len(by['gone'])})", by["gone"], _names(pick(by["gone"])))
    for i in by["gonetext"]:
        row(files[i]["path"], [i], "No longer in your folder. Tick it only to remove it from the shared copy too.")
    for k, label in OUT.items():
        if by[k]:
            row(f"{label} ({len(by[k])})", by[k], _names(pick(by[k])), True)
    return out


def _upstream(root: Path) -> str:
    r = _git(root, ["rev-parse", "--abbrev-ref", "@{upstream}"])
    return r.stdout.strip() if r.returncode == 0 else ""


def state(root: Path) -> dict:
    root = Path(root)
    if not (root / ".git").exists():
        return {"ok": True, "git": False}
    import volume as V
    ab = V.ahead_behind(root) or (0, 0)
    up = _upstream(root)
    unpushed = []
    if up and ab[0]:
        unpushed = [ln.split("\x1f", 1) for ln in _git(root, ["log", "--format=%h\x1f%s", "@{upstream}..HEAD"]).stdout.splitlines() if ln]
    files, first = changes(root), first_time(root)
    return {"ok": True, "git": True, "remote": up, "files": files, "lines": lines(root, files, first), "first": first,
            "unpushed": [{"rev": a, "msg": b} for a, b in unpushed], "behind": ab[1]}


def bring_in(root: Path) -> dict:
    """Fetch and rebase onto the shared copy, with your own edits set aside meanwhile. Never pushes."""
    root = Path(root)
    import seen as SN
    import volume as V
    if (root / ".git" / "rebase-merge").exists() or (root / ".git" / "rebase-apply").exists():
        return {"ok": False, "conflict": True, "error": "an earlier sync is half-done: settle the changes first"}
    up = _upstream(root)
    if not up:
        return {"ok": True, "remote": False, "came": []}
    V.ensure_merge_driver(root)
    before = SN.head(root)
    f = _git(root, ["fetch"])
    if f.returncode:
        err = f.stderr.strip()
        login = bool(re.search(r"could not read (Username|Password)|Authentication failed|terminal prompts disabled|Permission denied", err))
        return {"ok": False, "login": login, "error": ("GitHub did not accept the saved login" if login else "Could not reach the shared copy"), "log": err}
    p = _git(root, ["rebase", "--autostash", "@{upstream}"])          # already fetched: no second trip to the server
    if p.returncode:
        files = _git(root, ["diff", "--name-only", "--diff-filter=U"]).stdout.split()
        return {"ok": False, "conflict": bool(files), "files": files,
                "error": "Someone else changed the same passages as you" if files else "The sync stopped", "log": (p.stderr or p.stdout).strip()}
    after = SN.head(root)
    came = []
    if before != after:
        for x in SN.came_in(root, before, after):
            if x.get("who"):
                came.append({"chapter": x["cid"], "who": SN.names([{"name": w} for w in x["who"]]), "words": SN.words(x["count"]) if x.get("count") else ""})
    return {"ok": True, "remote": True, "came": came, "moved": before != after}


def share(root: Path, paths: list[str], message: str) -> dict:
    """Commit exactly the ticked files (only ones changes() offers), then push to the upstream branch. A renamed file takes
    its old name along, so both halves are in the same version."""
    root = Path(root)
    first = first_time(root)
    offered = {c["path"]: c for c in changes(root)}
    pick = [p for p in dict.fromkeys(paths) if p in offered]
    committed = ""
    if P.is_paper(root) and any(offered[p]["kind"] == "gonetext" for p in pick):
        text = P.chapter_rel(root, P.PAPER_ID)
        if text not in pick and not _has(root, _upstream(root) or "HEAD", text):
            return {"ok": False, "error": "The shared copy would lose the old text without getting the new one: tick your paper as well"}
    if pick:
        msg = (message or "").strip()
        if not msg:
            ch = sorted({offered[p]["chapter"] for p in pick if offered[p]["chapter"]})
            msg = ("Edited " + ", ".join(ch[:4]) + (" ..." if len(ch) > 4 else "")) if ch and not first \
                else f"Set up the project in {WD.APP}" if first else f"Updated {len(pick)} file(s)"
        both = [x for p in pick for x in (p, offered[p]["old"]) if x]
        lit = "--literal-pathspecs"                              # a name such as "outline [new].md" is not a pattern
        known = set(_git(root, [lit, "ls-files", "-z", "--", *both]).stdout.split("\0"))
        a = _git(root, [lit, "add", "-A", "--", *[p for p in both if p in known or (root / p).exists()]])
        if a.returncode:
            return {"ok": False, "error": "Could not prepare the files", "log": a.stderr.strip()}
        c = _git(root, [lit, "commit", "-m", msg, "--", *both])       # only these, even if something else was staged
        if c.returncode:
            return {"ok": False, "error": "Could not save the version", "log": (c.stderr or c.stdout).strip()}
        committed = msg
    up = _upstream(root)
    if not up:
        return {"ok": True, "committed": committed, "pushed": 0, "remote": False}
    import volume as V
    ab = V.ahead_behind(root) or (0, 0)
    if not ab[0]:
        return {"ok": True, "committed": committed, "pushed": 0, "remote": True}
    r = _git(root, ["push"])
    if r.returncode:
        err = r.stderr.strip()
        behind = "rejected" in err or "fetch first" in err
        return {"ok": False, "committed": committed, "error": ("Someone shared changes a moment ago: sync again, then share" if behind
                                                                else "Could not share with the shared copy"), "log": err}
    return {"ok": True, "committed": committed, "pushed": ab[0], "remote": True}


# ---- routes ---------------------------------------------------------------------------------------------------------

def route_state(S, v: dict, q: dict) -> dict:
    return state(Path(v["path"]))


def route_in(S, v: dict, form: dict) -> dict:
    return bring_in(Path(v["path"]))


def route_share(S, v: dict, form: dict) -> dict:
    import json
    try:
        paths = json.loads((form.get("paths") or ["[]"])[0] or "[]")
    except ValueError:
        paths = []
    return share(Path(v["path"]), [str(p) for p in paths], (form.get("message") or [""])[0])
