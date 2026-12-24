"""seen.py --- "since I last looked": what other people changed in each chapter since you last marked it as seen.

For every chapter the app remembers, on this computer only (build/looked.json, not shared), the saved version
(Git commit) of the volume at the moment you last looked. After a sync, the chapters whose text differs from that
version, because of saved versions by *other* people, are listed with who, when, and a count of what changed:
paragraphs changed, added or removed, comment threads new, replies added. "See what changed" opens the usual Changes
view against that older text; "Mark as seen" moves the marker to now.

The first time the app runs, everything counts as seen (there is nothing earlier to compare with).
"""
from __future__ import annotations

import difflib
import json
import re
import time
from pathlib import Path

import paths as P
import who as WHO

import reviewunits as RU


def _git(root: Path, args: list[str]):
    import volume as V
    return V.git(args, Path(root))


def is_git(root: Path) -> bool:
    return (Path(root) / ".git").exists()


def head(root: Path) -> str:
    r = _git(root, ["rev-parse", "--verify", "-q", "HEAD"])
    return r.stdout.strip() if r.returncode == 0 else ""


def _file(root: Path) -> Path:
    return Path(root) / "build" / (f"looked-{WHO.user()}.json" if WHO.user() else "looked.json")      # on the web, each person's own


def load(root: Path) -> dict:
    try:
        return json.loads(_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(root: Path, d: dict) -> None:
    f = _file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, indent=1), encoding="utf-8")


def _chapters(root: Path) -> list[str]:
    return sorted(p.stem for p in P.chapter_files(Path(root)))


def init(root: Path) -> None:
    """First run: everything counts as seen."""
    root = Path(root)
    if not is_git(root) or _file(root).exists():
        return
    h = head(root)
    if h:
        _save(root, {cid: {"rev": h, "ts": time.time()} for cid in _chapters(root)})


def mark(root: Path, cids: list[str] | None = None) -> None:
    root = Path(root)
    d = load(root)
    h = head(root)
    if not h:
        return
    for cid in (cids or _chapters(root)):
        d[cid] = {"rev": h, "ts": time.time()}
    _save(root, d)


def rev_of(root: Path, cid: str) -> str:
    return (load(root).get(cid) or {}).get("rev", "")


def text_at(root: Path, cid: str) -> tuple[str, str] | None:
    """(the chapter as it was when last marked as seen, a label), or None."""
    root = Path(root)
    ent = load(root).get(cid)
    if not ent:
        return None
    r = _git(root, ["show", f"{ent['rev']}:{P.chapter_rel(root, cid)}"])
    if r.returncode:
        return None
    return r.stdout, "since you last looked (" + time.strftime("%d %b %Y", time.localtime(ent["ts"])) + ")"


_ME: dict[str, tuple[float, set]] = {}


def me(root: Path) -> set[str]:
    key = f"{root}\n{WHO.user()}"
    hit = _ME.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    out = set()
    for k in ("user.email", "user.name"):
        r = _git(root, ["config", k])
        if r.stdout.strip():
            out.add(r.stdout.strip().lower())
    _ME[key] = (time.time(), out)
    return out


def _count(old: str, new: str) -> dict:
    A, B = RU.parse_blocks(old), RU.parse_blocks(new)
    a = [b.body.strip() for b in A]
    b = [x.body.strip() for x in B]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    c = {"changed": 0, "added": 0, "removed": 0, "threads": 0, "replies": 0}
    old_heads = {x.split("\n", 1)[0] for x, blk in zip(a, A) if RU._cls(blk.body) == "comment"}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        for k in range(j1, j2):
            if b[k] and RU._cls(B[k].body) == "comment":
                c["replies" if b[k].split("\n", 1)[0] in old_heads else "threads"] += 1
        text_new = [k for k in range(j1, j2) if b[k] and RU._cls(B[k].body) != "comment"]
        text_old = [k for k in range(i1, i2) if a[k] and RU._cls(A[k].body) != "comment"]
        n = min(len(text_new), len(text_old))
        c["changed"] += n
        c["added"] += len(text_new) - n
        c["removed"] += len(text_old) - n
    return c


def _people(root: Path, rev: str, cid: str) -> list[dict]:
    mine = me(root)
    r = _git(root, ["log", "--format=%an\x1f%ae\x1f%at", f"{rev}..HEAD", "--", P.chapter_rel(root, cid)])
    out: dict[str, dict] = {}
    for ln in r.stdout.splitlines():
        parts = ln.split("\x1f")
        if len(parts) < 3:
            continue
        name, mail, ts = parts[0], parts[1], int(parts[2] or 0)
        if mail.lower() in mine or name.lower() in mine:
            continue
        p = out.setdefault(name, {"name": name, "n": 0, "last": 0})
        p["n"] += 1
        p["last"] = max(p["last"], ts)
    return sorted(out.values(), key=lambda p: -p["last"])


def ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    for n, w in ((86400 * 30, "month"), (86400 * 7, "week"), (86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= n:
            k = int(s // n)
            return f"{k} {w}{'s' if k != 1 else ''} ago"
    return "just now"


def summary(root: Path, cid: str) -> dict | None:
    """What others changed in this chapter since it was marked as seen; None when nothing."""
    root = Path(root)
    if not is_git(root):
        return None
    rev = rev_of(root, cid)
    if not rev:
        return None
    people = _people(root, rev, cid)
    if not people:
        return None
    old = _git(root, ["show", f"{rev}:{P.chapter_rel(root, cid)}"])
    new = _git(root, ["show", f"HEAD:{P.chapter_rel(root, cid)}"])
    if old.returncode or new.returncode or old.stdout == new.stdout:
        return None
    return {"cid": cid, "people": people, "count": _count(old.stdout, new.stdout), "last": max(p["last"] for p in people)}


def all_new(root: Path) -> dict[str, dict]:
    root = Path(root)
    init(root)
    out = {}
    for cid in _chapters(root):
        s = summary(root, cid)
        if s:
            out[cid] = s
    return out


def words(c: dict) -> str:
    bits = []
    n = c["changed"] + c["added"] + c["removed"]
    if c["changed"]:
        bits.append(f"{c['changed']} paragraph{'s' if c['changed'] != 1 else ''} changed")
    if c["added"]:
        bits.append(f"{c['added']} added")
    if c["removed"]:
        bits.append(f"{c['removed']} removed")
    if c["threads"]:
        bits.append(f"{c['threads']} new comment thread{'s' if c['threads'] != 1 else ''}")
    if c["replies"]:
        bits.append(f"{c['replies']} repl{'ies' if c['replies'] != 1 else 'y'}")
    return ", ".join(bits) or ("small edits" if n == 0 else "")


def names(people: list[dict]) -> str:
    n = [p["name"] for p in people]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1]


def came_in(root: Path, before: str, after: str) -> list[dict]:
    """After a sync: chapters whose file differs between two commits, with who touched them."""
    root = Path(root)
    if not before or not after or before == after:
        return []
    r = _git(root, ["diff", "--name-only", before, after, "--", P.chapters_rel(root)])
    out = []
    mine = me(root)
    for f in r.stdout.splitlines():
        cid = P.cid_of(root, f)
        if not cid:
            continue
        log = _git(root, ["log", "--format=%an\x1f%ae", f"{before}..{after}", "--", f])
        who = []
        for ln in log.stdout.splitlines():
            nm, _, mail = ln.partition("\x1f")
            if mail.lower() not in mine and nm.lower() not in mine and nm not in who:
                who.append(nm)
        o, n = _git(root, ["show", f"{before}:{f}"]), _git(root, ["show", f"{after}:{f}"])
        c = _count(o.stdout, n.stdout) if o.returncode == 0 and n.returncode == 0 else None
        out.append({"cid": cid, "who": who, "count": c})
    return out
