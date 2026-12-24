#!/usr/bin/env python3
"""
The version of a chapter that was SENT out as a .docx.

`make import` compares a returned docx with the chapter markdown. Without knowing what was sent, every
difference looks like the co-editor's edit -- including your own edits made in the markdown after sending. With
the sent version, each difference can be classified (see untracked_edits.py / untracked_bib.py):

    docx != sent, markdown == sent   ->  the co-editor's edit            (reported / applied)
    docx == sent, markdown != sent   ->  your edit made after sending     (ignored, counted)
    both differ from sent            ->  conflict: reported, with a note; the markdown is never overwritten

Where the sent version comes from:

  1. snapshots written by the docx build targets (`make chapter-docx-*` call `snapshot`):
         sent/<chapter>/<YYYYmmdd-HHMMSS>-<md sha>-<bib sha>.md        the chapter markdown
         sent/_bib/<bib sha>.bib                                       bib/volume.bib at that time
  2. otherwise git history of chapters/<chapter>.md (committed versions only), with bib/volume.bib of the same
     commit;
  3. the current markdown itself (no divergence assumed).

`locate` scores every candidate by how many of the returned docx's paragraphs it reproduces VERBATIM and takes the
best one (ties: snapshots, newest first, then the current markdown, then older commits). Paragraphs the co-editor
edited are the minority, so the version that was sent wins clearly.

    python3 scripts/roundtrip/sent_version.py snapshot --id <chapter>
    python3 scripts/roundtrip/sent_version.py list --id <chapter>
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import hashlib
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import extract_comments as ec

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import SENT, BIB, chapter_path, chapter_rel  # noqa: E402
MIN_VERBATIM = 5            # a candidate must reproduce at least this many docx paragraphs ...
MIN_SHARE = 0.3             # ... and this share of them
GIT_REVS = 60


@dataclass
class SentVersion:
    md_text: str
    label: str
    bib_path: Path | None = None            # volume.bib as it was then (None: use the current one)
    score: int = 0
    total: int = 0
    blocks: list = field(default_factory=list)


def _sha(b: bytes, n: int) -> str:
    return hashlib.sha1(b).hexdigest()[:n]


def snapshot(chapter_id: str, root: Path = ROOT) -> str:
    md, bib = chapter_path(chapter_id), BIB
    if not md.exists():
        return f"sent-version snapshot: {chapter_rel(chapter_id)} not found"
    mb = md.read_bytes()
    bb = bib.read_bytes() if bib.exists() else b""
    mh, bh = _sha(mb, 8), _sha(bb, 8)
    d = root / "sent" / chapter_id
    d.mkdir(parents=True, exist_ok=True)
    if any(f.name.endswith(f"-{mh}-{bh}.md") for f in d.glob("*.md")):
        return f"sent-version snapshot: unchanged since the last build ({mh}-{bh})"
    (root / "sent" / "_bib").mkdir(parents=True, exist_ok=True)
    if bb:
        bp = root / "sent" / "_bib" / f"{bh}.bib"
        if not bp.exists():
            bp.write_bytes(bb)
    name = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{mh}-{bh}.md"
    (d / name).write_bytes(mb)
    return f"sent-version snapshot saved: sent/{chapter_id}/{name}"


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    except OSError:
        return None
    return out.stdout if out.returncode == 0 else None


def _candidates(stem: str, current_md: str, root: Path):
    """-> [(label, md_text, bib_resolver)] in tie-break order."""
    out = []
    d = root / "sent" / stem
    for f in sorted(d.glob("*.md"), reverse=True) if d.exists() else []:
        parts = f.stem.split("-")
        bib = root / "sent" / "_bib" / f"{parts[-1]}.bib" if len(parts) >= 4 else None
        when = f"{parts[0][:4]}-{parts[0][4:6]}-{parts[0][6:8]} {parts[1][:2]}:{parts[1][2:4]}" if len(parts) >= 4 else f.stem
        out.append((f"snapshot of {when}", f.read_text(encoding="utf-8"),
                    (lambda b=bib: b if b is not None and b.exists() else None)))
    out.append(("the current markdown (no snapshot or earlier revision matches better)", current_md, lambda: None))
    revs = (_git(root, "log", f"-n{GIT_REVS}", "--format=%H|%cs|%s", "--", chapter_rel(stem)) or "").splitlines()
    for line in revs:
        rev, date, subj = (line.split("|", 2) + ["", ""])[:3]
        txt = _git(root, "show", f"{rev}:{chapter_rel(stem)}")
        if txt is None:
            continue

        def bibr(rev=rev):
            bt = _git(root, "show", f"{rev}:{BIB.relative_to(ROOT).as_posix()}")
            if bt is None:
                return None
            p = root / "sent" / "_bib" / f"git-{rev[:10]}.bib"
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists():
                p.write_text(bt, encoding="utf-8")
            return p
        out.append((f"git {rev[:8]} ({date}: {subj[:50]})", txt, bibr))
    return out


def _norms(md_text: str) -> set[str]:
    return {b.norm()[0].strip() for b in ec.parse_blocks(md_text) if b.kind in ("para", "def")}


def from_text(md_text: str, label: str, bib_path: Path | None = None) -> SentVersion:
    return SentVersion(md_text=md_text, label=label, bib_path=bib_path, blocks=ec.parse_blocks(md_text))


def locate(stem: str, docx_norms: list[str], current_md: str, root: Path = ROOT) -> SentVersion | None:
    """The candidate version that reproduces the most docx paragraphs verbatim, or None."""
    docx_norms = [n.strip() for n in docx_norms if len(n.split()) >= 6]
    if not docx_norms:
        return None
    best = None
    for label, text, bibr in _candidates(stem, current_md, root):
        ns = _norms(text)
        score = sum(1 for n in docx_norms if n in ns)
        if best is None or score > best[0]:
            best = (score, label, text, bibr)
    enough = min(MIN_VERBATIM, max(2, len(docx_norms) // 2))      # a short text has fewer paragraphs to go by
    if best is None or best[0] < enough or best[0] < MIN_SHARE * len(docx_norms):
        return None
    score, label, text, bibr = best
    sv = from_text(text, label, bibr())
    sv.score, sv.total = score, len(docx_norms)
    return sv


def resolve_since(stem: str, when: str, root: Path = ROOT) -> tuple[str, str]:
    """-> (label, markdown text): the chapter as it was at `when`, without touching the baseline.

    `when` is a date or time ("2026-12-02", "2026-12-02 22:30", "yesterday", "6 hours ago": a date alone means the
    END of that day), "sent" (the newest build snapshot that differs from the current text), or a git ref. For a time,
    the newest of the build snapshots (sent/<chapter>/, which also hold uncommitted text) and the git commits at or
    before it is used."""
    import re
    from datetime import timedelta
    cur = chapter_path(stem).read_text(encoding="utf-8")
    snaps = []
    d = root / "sent" / stem
    for f in sorted(d.glob("*.md")) if d.exists() else []:
        m = re.match(r"(\d{8})-(\d{6})-", f.name)
        if m:
            snaps.append((datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"), f))
    w = when.strip()
    if w.lower() == "sent":
        for t, f in reversed(snaps):
            txt = f.read_text(encoding="utf-8")
            if txt != cur:
                return f"snapshot of {t:%Y-%m-%d %H:%M}", txt
        raise SystemExit(f"no earlier snapshot of {stem} differs from the current text (sent/{stem}/)")
    now = datetime.now()
    at = None
    low = w.lower()
    mm = re.fullmatch(r"(\d+)\s*(minute|hour|day|week)s?\s+ago", low)
    if low == "yesterday":
        at = (now - timedelta(days=1)).replace(hour=23, minute=59, second=59)
    elif low == "today":
        at = now
    elif mm:
        at = now - timedelta(**{mm.group(2) + "s": int(mm.group(1))})
    else:
        try:
            at = datetime.fromisoformat(w.replace("/", "-"))
            if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", w.replace("/", "-")):
                at = at.replace(hour=23, minute=59, second=59)
        except ValueError:
            at = None
    if at is None:                       # a git ref
        txt = _git(root, "show", f"{w}:{chapter_rel(stem)}")
        if txt is None:
            raise SystemExit(f"couldn't read {chapter_rel(stem)} at {w!r}: not a date/time and not a git ref "
                             f"(see `git log -- {chapter_rel(stem)}`)")
        return f"git {w}", txt
    best = None                          # (time, label, text)
    for t, f in snaps:
        if t <= at and (best is None or t > best[0]):
            best = (t, f"snapshot of {t:%Y-%m-%d %H:%M}", f.read_text(encoding="utf-8"))
    line = (_git(root, "log", "-1", f"--before={at:%Y-%m-%d %H:%M:%S}", "--format=%H|%ct|%cs|%s", "--",
                 chapter_rel(stem)) or "").strip()
    if line:
        rev, ct, cs, subj = (line.split("|", 3) + ["", "", "", ""])[:4]
        ctime = datetime.fromtimestamp(int(ct))
        txt = _git(root, "show", f"{rev}:{chapter_rel(stem)}")
        if txt is not None and (best is None or ctime > best[0]):
            best = (ctime, f"git {rev[:8]} ({cs}: {subj[:50]})", txt)
    if best is None:
        raise SystemExit(f"no snapshot or commit of {stem} at or before {at:%Y-%m-%d %H:%M} "
                         f"(snapshots: sent/{stem}/, commits: `git log -- {chapter_rel(stem)}`)")
    return best[1] + f" -- the latest state at or before {at:%Y-%m-%d %H:%M}", best[2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("snapshot", "list"))
    ap.add_argument("--id", required=True)
    a = ap.parse_args()
    if a.cmd == "snapshot":
        print(snapshot(a.id))
    else:
        d = SENT / a.id
        for f in sorted(d.glob("*.md")) if d.exists() else []:
            print(f.name)


if __name__ == "__main__":
    sys.exit(main())
