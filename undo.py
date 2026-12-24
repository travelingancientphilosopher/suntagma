"""undo.py --- every change the app makes to a chapter file can be taken back.

All writes to chapter files go through write(): the file as it was is copied to build/undo/ first, and the change is
noted in build/undo/journal.jsonl. Saved versions (history.py) and the "Undo" link in the messages the app shows restore
the earlier text. Undoing is itself recorded, so it can be undone again. If the file was changed by something else since
(another edit, a sync), the page says so and asks before going back.

The text a change left is the backup of the file's next change, or the file itself. When something else changes the file in
between (Sync, another program), neither is right: so the last text written to each file is kept too (last/), and goes to
kept/<md5> when the next change finds a different file. text_after() looks in all three places.

Only the last 300 changes are kept. build/ is not part of the Git repository.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path

KEEP = 300


def _put(path: Path, data: bytes) -> None:
    """Write a file whole or not at all (a full disk or a crash half way leaves the old text)."""
    path = path.resolve()                                  # a link stays a link
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


_LOCK = threading.Lock()


def _md5(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


def _dir(root: Path) -> Path:
    d = Path(root) / "build" / "undo"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load(root: Path) -> list[dict]:
    j = _dir(root) / "journal.jsonl"
    out = []
    if j.exists():
        for ln in j.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def _save(root: Path, entries: list[dict]) -> None:
    d = _dir(root)
    keep, drop = entries[-KEEP:], entries[:-KEEP]
    for e in drop:
        try:
            (d / e["backup"]).unlink(missing_ok=True)
        except (OSError, KeyError):
            pass
    if drop and (d / "kept").exists():
        want = {e.get("after") for e in keep}
        for f in (d / "kept").iterdir():
            if f.name not in want:
                f.unlink(missing_ok=True)
    (d / "journal.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in keep), encoding="utf-8")


def _last(root: Path, rel: str) -> Path:
    return _dir(root) / "last" / _md5(rel.encode("utf-8"))


def _keep_last(root: Path, rel: str, old: bytes, data: bytes, ents: list[dict]) -> None:
    """Remember `data` as the last text written to the file; the one before it is kept when the file no longer had it."""
    f = _last(root, rel)
    prev = next((e for e in reversed(ents) if e["file"] == rel), None)
    try:
        if prev and prev["after"] != _md5(old) and f.exists():
            b = f.read_bytes()
            if _md5(b) == prev["after"]:
                k = _dir(root) / "kept"
                k.mkdir(exist_ok=True)
                (k / prev["after"]).write_bytes(b)
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(data)
    except OSError:                                        # the change itself matters more than this copy
        pass


def text_before(root: Path, ent: dict) -> bytes | None:
    f = _dir(root) / ent["backup"]
    return f.read_bytes() if f.exists() else None


def text_after(root: Path, ent: dict, ents: list[dict] | None = None) -> tuple[bytes | None, bool]:
    """(the text as that change left it, True); when it was not kept, the next text known, False."""
    root = Path(root)
    ents = _load(root) if ents is None else ents
    want = ent["after"]
    path = root / ent["file"]
    cur = path.read_bytes() if path.exists() else b""
    if _md5(cur) == want:
        return cur, True
    same = [e for e in ents if e["file"] == ent["file"]]
    for f in [_dir(root) / "kept" / want, _last(root, ent["file"])] + [_dir(root) / e["backup"] for e in same if e["before"] == want]:
        if f.exists():
            b = f.read_bytes()
            if _md5(b) == want:
                return b, True
    k = next((i for i, e in enumerate(same) if e["id"] == ent["id"]), len(same))
    for e in same[k + 1:]:
        b = text_before(root, e)
        if b is not None:
            return b, False
    return (cur, False) if path.exists() else (None, False)


def write(root: Path, path: Path, data: bytes, action: str, chapter: str = "", coalesce: float = 0) -> str:
    """Write `data` to `path`, keeping what was there. Returns the id of the change ("" when nothing changed).
    With `coalesce` (seconds), a write that follows the last change of the same file with the same action within that
    time joins it (one Undo for a run of typing) instead of starting a new entry."""
    root, path = Path(root), Path(path)
    with _LOCK:
        old = path.read_bytes() if path.exists() else b""
        if old == data:
            return ""
        now = time.time()
        if coalesce:
            ents = _load(root)
            last = ents[-1] if ents else None
            rel0 = str(path.resolve().relative_to(root.resolve()))
            if (last and last["file"] == rel0 and last["action"] == action and not last.get("undone")
                    and last["after"] == _md5(old) and now - last.get("ts_last", last["ts"]) < coalesce):
                _put(path, data)
                _keep_last(root, rel0, old, data, ents)
                last["after"], last["ts_last"] = _md5(data), now
                _save(root, ents)
                return last["id"]
        stem = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
        uid, k = stem, 1
        while (_dir(root) / f"{uid}-{path.name}").exists() or any(e["id"] == uid for e in _load(root)):
            k += 1
            uid = f"{stem}-{k}"
        _put_noted(root, path, uid, old, data, action, chapter, now)
        return uid


def _put_noted(root: Path, path: Path, uid: str, old: bytes, data: bytes, action: str, chapter: str, now: float, done: bool = False) -> None:
    rel = path.resolve().relative_to(root.resolve()).as_posix()
    name = f"{uid}-{path.name}"
    (_dir(root) / name).write_bytes(old)
    new = not done and not path.exists()
    if not done:
        _put(path, data)
    ents = _load(root)
    _keep_last(root, rel, old, data, ents)
    ent = {"id": uid, "ts": now, "file": rel, "chapter": chapter or path.stem, "action": action,
           "backup": name, "before": _md5(old), "after": _md5(data), "undone": False}
    if new:
        ent["new"] = True                                  # there was no file: undoing takes it away again
    _save(root, ents + [ent])


def note(root: Path, path: Path, old: bytes, action: str, chapter: str = "") -> str:
    """Record a change that something else has just written to the file (a script of the engine). `old` = the file before it."""
    root, path = Path(root), Path(path)
    with _LOCK:
        data = path.read_bytes() if path.exists() else b""
        if data == old:
            return ""
        now = time.time()
        uid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1e6) % 1000000:06d}"
        _put_noted(root, path, uid, old, data, action, chapter, now, done=True)
        return uid


def recent(root: Path, n: int = 40) -> list[dict]:
    return list(reversed(_load(Path(root))))[:n]


def undo(root: Path, uid: str, force: bool = False) -> tuple[bool, str]:
    """-> (done, message). Without force, refuses when the file is not as that change left it."""
    root = Path(root)
    ents = _load(root)
    ent = next((e for e in ents if e["id"] == uid), None)
    if not ent:
        return False, "that change is no longer in the history"
    path = root / ent["file"]
    cur = path.read_bytes() if path.exists() else b""
    if ent.get("undone"):
        return False, "that change was already undone"
    if _md5(cur) != ent["after"] and not force:
        return False, "changed"
    bk = _dir(root) / ent["backup"]
    if not bk.exists():
        return False, "the saved copy is gone"
    new_id = write(root, path, bk.read_bytes(), f"undo: {ent['action']}", ent.get("chapter", ""))
    if ent.get("new") and path.exists():
        path.unlink()
    with _LOCK:
        ents = _load(root)
        for e in ents:
            if e["id"] == uid:
                e["undone"] = True
        _save(root, ents)
    return True, new_id or "nothing to do (the file was already like that)"


def last_for(root: Path, chapter: str) -> dict | None:
    for e in reversed(_load(Path(root))):
        if e.get("chapter") == chapter and not e.get("undone"):
            return e
    return None
