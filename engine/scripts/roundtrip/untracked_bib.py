#!/usr/bin/env python3
"""
Bibliography changes made in a returned .docx without Track Changes.

The chapter markdown has no typed bibliography: `refs_primary` / `refs_secondary` are filled by citeproc from
bib/volume.bib at build time. So the baseline is the chapter's RENDERED bibliography (the exact entry strings the
colleague was sent), produced here with the same pandoc defaults as the docx export; the returned docx's
"Bibliography"-style paragraphs are compared with it:

  unchanged -- same text (ignored)
  changed   -- close to a baseline entry (bib key known) but edited: reported with a word-level diff, never applied
               (volume.bib is shared by all chapters)
  new       -- no counterpart: parsed with the typed-bibliography parsers (parse_bibliography.parse_bib_entry);
               if volume.bib already has the work it is only reported ("already in volume.bib as @key"),
               otherwise it becomes a draft BibTeX entry (AUTO-GENERATED, in `annote`), tagged
               keywords = {primary} when it sits under Primary Sources
  removed   -- a baseline entry the docx no longer lists (reported; may just be an uncited work)

Used by untracked_edits.find_untracked(); needs a pandoc >= 3 with citeproc on PATH (the same one `make
chapter-docx-*` uses). If it can't render the baseline, the comparison is skipped with a warning.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import difflib
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import extract_comments as ec
import parse_bibliography as bibparse

from project import ROOT, BIB, CHAPTERS  # the volume's folder and bibliography (scripts/common/project.py)
CHANGED_BELOW = 0.97        # similarity under which a matched entry counts as edited
MATCH_ABOVE = 0.5           # similarity under which a docx entry has no counterpart at all


@dataclass
class BibResult:
    skipped: str = ""
    new: list = field(default_factory=list)         # {"text", "section", "known_key", "parsed"}
    changed: list = field(default_factory=list)     # {"key", "old", "new"}
    removed: list = field(default_factory=list)     # {"key", "text"}
    drafts: list = field(default_factory=list)      # BibTeX strings for entries volume.bib lacks


# ---------------------------------------------------------------------------
# baseline: the rendered bibliography of the chapter as it is now
# ---------------------------------------------------------------------------

def _stringify(x) -> str:
    if isinstance(x, list):
        return "".join(_stringify(i) for i in x)
    if not isinstance(x, dict):
        return ""
    t, c = x.get("t"), x.get("c")
    if t in ("Space", "SoftBreak", "LineBreak"):
        return " "
    if t == "Str":
        return c
    if t == "Note":
        return ""
    if t in ("Code", "Math"):
        return c[1] if isinstance(c, list) else ""
    if t in ("Quoted",):
        q = '"' if c[0].get("t") == "DoubleQuote" else "'"
        return q + _stringify(c[1]) + q
    if t in ("Link", "Image"):
        return _stringify(c[1])
    if t in ("Span",):
        return _stringify(c[1])
    if isinstance(c, list):
        return "".join(_stringify(i) for i in c)
    return ""


def render_baseline(md_text: str, stem: str, bib_path: Path | None = None) -> list[dict] | str:
    """-> [{"key", "section", "text"}] in bibliography order, or an error string."""
    tmpdir = ROOT / "build" / "_baseline"
    tmpdir.mkdir(parents=True, exist_ok=True)
    tmp = tmpdir / f"{stem}.md"
    if bib_path is not None:      # render with volume.bib as it was then: point the frontmatter at that copy
        md_text = re.sub(r"(?m)^bibliography:.*$", f"bibliography: {bib_path}", md_text, count=1)
    tmp.write_text(md_text, encoding="utf-8")
    try:
        out = subprocess.run(
            ["pandoc", str(tmp), "--defaults", "style/defaults/docx.yaml", "-M", "commentmode=author",
             f"--resource-path={CHAPTERS.relative_to(ROOT).as_posix()}:.",      # `bibliography: ../bib/volume.bib` (the introduction) resolves from chapters/
             "-t", "json", "-o", "-"],
            cwd=ROOT, capture_output=True, text=True,
        )
    except OSError as e:
        return f"pandoc not found ({e})"
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    if out.returncode != 0:
        return "pandoc failed: " + (out.stderr.strip().splitlines() or ["?"])[0][:200]
    doc = json.loads(out.stdout)
    entries: list[dict] = []

    def walk(blocks, section):
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("t") == "Div":
                (ident, classes, _kv), inner = b["c"]
                if ident.startswith("ref-") and "csl-entry" in classes:
                    entries.append({"key": ident[4:], "section": section, "text": _stringify(inner).strip()})
                    continue
                sec = section
                if ident.startswith("refs"):
                    sec = (ident[5:] or "secondary").lower()
                    if "rest" in classes and sec == "secondary":
                        sec = "secondary"
                walk(inner, sec)

    walk(doc["blocks"], "secondary")
    if not entries:
        return "the chapter renders no bibliography (nothing cited, or no bibliography divs)"
    return entries


# ---------------------------------------------------------------------------
# the returned docx
# ---------------------------------------------------------------------------

def docx_entries(model, accepted: bool = True) -> list[dict]:
    """The docx's reference list: paragraphs in the "Bibliography" style, PLUS every body paragraph after a
    Bibliography / References / Works cited heading (Word or a copy-paste often changes the style)."""
    out, section, in_bib = [], "secondary", False
    for p in model.paras:
        if p.story != "body":
            continue
        st = (p.style or "").lower()
        text = (p.new if accepted else p.old).replace(ec.FN_MARK, "").replace(ec.PG_MARK, "").strip()
        if st.startswith("heading"):
            low = text.lower()
            if "primary" in low:
                section = "primary"
            elif "secondary" in low or "bibliograph" in low or "references" in low or "works cited" in low:
                section = "secondary"
            if re.match(r"\W*(bibliograph\w*|references|works cited)\W*$", low):
                in_bib = True
            elif not ("primary" in low or "secondary" in low):
                in_bib = False
            continue
        if text and ("bibliography" in st or (in_bib and not p.in_table and not p.listed)):
            out.append({"section": section, "text": text})
    return out


# ---------------------------------------------------------------------------
# parser for OUR rendered entries (harvard-cite-them-right.csl output, as markdown with italics)
# ---------------------------------------------------------------------------

_Q_OPEN = '"“„‘'
_Q_CLOSE = '"”“’'
_PAGES = r"\d+(?:\s*[–—-]+\s*\d+)?"
_INIT = r"[A-ZÀ-Þ][a-zà-ÿ]?\.(?:-[A-ZÀ-Þ][a-zà-ÿ]?\.)?"      # "M." "Ph." "M.-L." (also glued: "J.E." = two)


def _rend_names(blob: str, given_first: bool) -> list[tuple[str, str]]:
    """'Ebert, M., J.E. Weßling, and F.M. Petrocchi' (first author inverted) or 'M. Bauer and M.-L. Lachmann'
    (editors: all given-first) -> [(surname, initials)]. A single word is a one-name (ancient) author."""
    blob = re.sub(r"\s+et al\.?$", "", blob.strip())
    blob = re.sub(r",?\s+(?:and|&)\s+", ", ", blob)
    toks = [t.strip() for t in blob.split(", ") if t.strip()]
    out = []
    i = 0
    if not given_first and len(toks) >= 2 and re.fullmatch(r"(?:" + _INIT + r"\s*)+", toks[1]):
        out.append((toks[0], toks[1]))
        i = 2
    rest = toks[i:]
    k = 0
    while k < len(rest):
        t = rest[k]
        m = re.match(r"^((?:" + _INIT + r"\s*)+)(.+)$", t)
        if m:
            out.append((m.group(2).strip(), m.group(1).strip()))
        elif k + 1 < len(rest) and re.fullmatch(r"(?:" + _INIT + r"\s*)+", rest[k + 1]):
            out.append((t, rest[k + 1]))      # a later author also written inverted: "Moreau, J.-P. and Vidal-Lacroix, P."
            k += 1
        else:
            out.append((t, ""))
        k += 1
    return out


def parse_rendered_entry(md: str, section: str = "secondary") -> dict | None:
    """One reference as the chapter's own CSL renders it, e.g.
       Garrison, L.P. (2005) “What is a Platonist?,” *Journal of the History of Philosophy* 43, pp. 253–276.
       Bastien, L. (2017) “Proclus’ Theology,” in: P. d’Hondt and M. Martens (eds.) *One and Many*. Oxford, pp. 207–222.
       Garrison, L.P. (2013) *Platonism Reconsidered*. Ithaca: Cornell University Press.
       Numenius (2026) *Numénius, Fragments ...*. Edited by F. Jourdan. Paris: Les Belles Lettres (Series, 3)."""
    text = re.sub(r"\s+", " ", md.strip())
    m = re.match(r"^(?P<a>.+?)\s*\((?P<y>(?:1[0-9]|20)\d\d[a-z]?|forthcoming|n\.d\.)\)\s*(?P<rest>.+)$", text)
    if not m:
        return None
    pairs = _rend_names(m.group("a"), False)
    if not pairs:
        return None
    ytxt, rest = m.group("y"), m.group("rest").strip()
    year = ytxt if not ytxt[:4].isdigit() else ytxt[:4]
    key = bibparse.make_citekey([(bibparse._ascii(s) or "anon", g) for s, g in pairs], ytxt.rstrip("."))
    fields: dict = {"year": year,
                    "author": " and ".join(f"{s}, {g}" if g else "{" + s + "}" for s, g in pairs)}
    if section == "primary" and all(not g for _, g in pairs):
        fields["keywords"] = "primary"
    entry = {"key": key, "surnames": [s for s, _ in pairs], "year": year, "year_raw": ytxt, "fields": fields}
    diag = []

    um = re.search(r"\s*Available at:\s*(\S+?)\.?\s*$", rest)
    if um:
        fields["url"] = um.group(1).strip("<>").rstrip(".").strip("<>")
        rest = rest[: um.start()].rstrip()
    rest = rest.rstrip()

    def tail_series(t: str) -> str:
        sm = re.search(r"\s+\(([A-ZÀ-Þ][^()]*?)(?:,\s*([\d.–\-]+))?\)\.?\s*$", t)
        if sm and not re.search(r"\d\($", t[: sm.start()]):
            fields["series"] = sm.group(1).strip()
            if sm.group(2):
                fields["number"] = sm.group(2).replace("–", "--")
            return t[: sm.start()].rstrip()
        return t

    def imprint(t: str):
        """'Place: Publisher[, pp. 1-9]' / 'Place, pp. 1-9' at the end -> (front, place, publisher, pages)."""
        t = t.strip().rstrip(".")
        pg = None
        pm = re.search(r",\s*(?:pp?\.\s*)?(" + _PAGES + r")$", t)
        if pm:
            pg = re.sub(r"\s*[–—-]+\s*", "--", pm.group(1))
            t = t[: pm.start()]
        m1 = re.search(r"(?:^|\.\s+)(?P<pl>[A-ZÀ-Þ][^.:*“”]*?):\s*(?P<pub>[^.*“”]+?)$", t)
        if m1:
            return t[: m1.start()].rstrip(), m1.group("pl").strip(), m1.group("pub").strip(), pg
        m2 = re.search(r"(?:^|\.\s+)(?P<pl>[A-ZÀ-Þ][\w\s/;-]{2,40})$", t)
        if m2:
            return t[: m2.start()].rstrip(), m2.group("pl").strip(), "", pg
        return t, "", "", pg

    qm = re.match(r"^[" + _Q_OPEN + r"](?P<t>.+?)[,.?!]?[" + _Q_CLOSE + r"]\s+(?P<tail>(?:in:?\s|\*).*)$", rest)
    if qm:
        title, tail = qm.group("t").strip(), qm.group("tail")
        # the lazy match may stop at an inner quotation; re-anchor on the quote that is followed by "in "/"*"
        am = re.match(r"^[" + _Q_OPEN + r"](?P<t>.+?)[,.?!][" + _Q_CLOSE + r"]\s+(?P<tail>(?:in:?\s|\*).*)$", rest)
        if am:
            title, tail = am.group("t").strip(), am.group("tail")
        fields["title"] = title
        im = re.match(r"^in:?\s+(?P<eds>.+?)\s*\(eds?\.?[,)]\s*(?P<c>.+)$", tail)
        if im:
            fields["entrytype"] = "incollection"
            eds = _rend_names(im.group("eds"), True)
            fields["editor"] = " and ".join(f"{s}, {g}" if g else s for s, g in eds)
            c = tail_series(im.group("c"))
            front, place, pub, pg = imprint(c)
            if place:
                fields["address"] = place
            if pub:
                fields["publisher"] = pub
            if pg:
                fields["pages"] = pg
            bt = re.sub(r"\s+", " ", front.replace("*", "")).strip().rstrip(".")
            fields["booktitle"] = bt
            if not place:
                diag.append("imprint not recognised")
        else:
            jm = re.match(r"^\*(?P<j>[^*]+)\*\s*,?\s*(?P<more>.*)$", tail) or \
                re.match(r"^(?P<j>[A-ZÀ-Þ][\w .&'’:-]*?)\s+(?P<more>\d[\d.]*(?:\(\w+\))?,.*)$", tail)
            if jm:
                fields["entrytype"] = "article"
                fields["journal"] = jm.group("j").strip().rstrip(",")
                more = jm.group("more").strip().rstrip(".")
                pm = re.search(r",?\s*(?:pp?\.\s*)?(" + _PAGES + r")\.?$", more)
                if pm:
                    fields["pages"] = re.sub(r"\s*[–—-]+\s*", "--", pm.group(1))
                    more = more[: pm.start()].strip().rstrip(",")
                vm = re.match(r"^(\d+(?:\.\d+)*)(?:\((\w+)\))?$", more)
                if vm:
                    fields["volume"] = vm.group(1)
                    if vm.group(2):
                        fields["number"] = vm.group(2)
                elif more:
                    diag.append("volume/issue not parsed: " + more)
            else:
                fields["entrytype"] = "misc"
                diag.append("could not parse: " + tail)
    else:
        rest = tail_series(rest)
        fields["entrytype"] = "book"
        more = rest.replace(" & ", " and ")
        front, place, pub, pg = imprint(more)
        if place:
            fields["address"] = place
        if pub:
            fields["publisher"] = pub
        if pg:
            fields["pages"] = pg
        rm = re.search(r"\.?\s+(?:Edited|Translated)\b", front)
        roles = ""
        if rm:
            roles, front = front[rm.start():].lstrip(". "), front[: rm.start()]
        fields["title"] = re.sub(r"\s+", " ", front.replace("*", "")).strip().rstrip(".").strip()
        if roles:
            bibparse._cn_front(roles.rstrip(".") + ".", fields)
        if not place and not pub:
            diag.append("imprint not recognised")
    if diag:
        fields["diag"] = (fields.get("diag", "") + " " + "; ".join(diag)).strip()
    return entry


# ---------------------------------------------------------------------------
# comparison
# ---------------------------------------------------------------------------

def _word_diff(old: str, new: str) -> str:
    a, b = old.split(), new.split()
    parts = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            parts.append(f'"{" ".join(a[i1:i2])}" -> "{" ".join(b[j1:j2])}"')
    return "; ".join(parts) or "(formatting only)"


def compare(model, md_text: str, stem: str, volume_bib: Path, accepted: bool = True, pblocks: list | None = None,
            sent=None) -> BibResult:
    res = BibResult()
    dx = docx_entries(model, accepted)
    if not dx:
        res.skipped = "no 'Bibliography'-style paragraphs found in the returned docx"
        return res
    cur = None
    base = None
    if sent is not None:        # compare with the reference list AS SENT; changes made here since are not the author's
        base = render_baseline(sent.md_text, stem, sent.bib_path)
        if isinstance(base, str):
            base = None
        else:
            cur = render_baseline(md_text, stem)
            cur = None if isinstance(cur, str) else cur
    if base is None:
        base = render_baseline(md_text, stem)
    if isinstance(base, str):
        res.skipped = base
        return res
    cur_by_key = {c["key"]: c["text"] for c in cur} if cur else {}

    nd = [ec.norm_plain(e["text"]) for e in dx]
    nb = [ec.norm_plain(e["text"]) for e in base]
    sh_d = [ec._shingles(n) for n in nd]
    sh_b = [ec._shingles(n) for n in nb]
    scored = []
    for i in range(len(dx)):
        for j in range(len(base)):
            if nd[i] == nb[j]:
                s = 1.0
            elif len(nd[i].split()) < 8 or len(nb[j].split()) < 8:
                s = difflib.SequenceMatcher(None, nd[i].lower(), nb[j].lower(), autojunk=False).ratio()
            else:
                s = ec._dice(sh_d[i], sh_b[j])
            if s >= MATCH_ABOVE:
                scored.append((s, i, j))
    scored.sort(reverse=True)
    used_d, used_b = set(), set()
    for s, i, j in scored:
        if i in used_d or j in used_b:
            continue
        used_d.add(i)
        used_b.add(j)
        if s < CHANGED_BELOW:
            if cur and ec.norm_plain(cur_by_key.get(base[j]["key"], "")) == nd[i]:
                continue        # the docx matches the CURRENT entry: that change is already in volume.bib
            res.changed.append({"key": base[j]["key"], "old": base[j]["text"], "new": dx[i]["text"]})

    for j, b in enumerate(base):
        if j not in used_b:
            if cur and b["key"] not in cur_by_key:
                continue        # no longer cited in the markdown since sending: not the author's doing
            res.removed.append({"key": b["key"], "text": b["text"]})

    master = None
    taken: set[str] = set()
    for i, e in enumerate(dx):
        if i in used_d:
            continue
        item = {"text": e["text"], "section": e["section"], "known_key": None, "parsed": None}
        md_src = e["text"]
        if pblocks:
            ne = ec.norm_plain(e["text"])
            best, best_s = None, 0.0
            for b in pblocks:
                if b.kind != "para":
                    continue
                sc = ec.similarity(ne, b.norm()[0].strip())
                if sc > best_s:
                    best, best_s = b, sc
            if best is not None and best_s >= 0.9:
                md_src = best.text
        parsed = parse_rendered_entry(md_src, e["section"])
        if parsed is None:
            parsed = bibparse.parse_bib_entry(e["text"])
        item["parsed"] = parsed
        if master is None:
            try:
                import link_citations as lc
                master = (lc, lc.load_bib_index(volume_bib))
                import bibtexparser
                taken = {x.key for x in bibtexparser.parse_file(str(volume_bib)).entries}
            except Exception:
                master = (None, [])
        lc, idx = master
        if parsed and lc is not None:
            cands = [c for c in lc.find_candidates(parsed["surnames"], parsed["year"], idx)
                     if lc.titles_compatible(c, parsed)]
            if cands:
                item["known_key"] = cands[0].key
        if parsed and not item["known_key"]:
            key, n = parsed["key"], 0
            while parsed["key"] in taken:
                n += 1
                parsed["key"] = key + "abcdefghijklmnopqrstuvwxyz"[min(n - 1, 25)]
            taken.add(parsed["key"])
            if e["section"] == "primary":
                parsed["fields"]["keywords"] = "primary"
            res.drafts.append(bibparse.entry_to_bibtex(parsed))
        res.new.append(item)
    return res


def note_text(r: BibResult) -> str:
    """One markdown comment for the Bibliography heading."""
    L = ["CHANGE untracked (bibliography): the reference list in the returned docx differs from the one rendered "
         "from the chapter's citations -- " + f"{len(r.new)} new, {len(r.changed)} changed, {len(r.removed)} not listed any more."]
    if r.new:
        L.append("NEW entries:")
        for it in r.new:
            tag = (f"already in volume.bib as @{it['known_key']}" if it["known_key"]
                   else ("draft entry written" if it["parsed"] else "could not be parsed -- add by hand"))
            L.append(f"  - [{it['section']}] {ec._no_close(it['text'][:260])}  ({tag})")
    if r.changed:
        L.append("CHANGED entries (volume.bib is NOT touched -- edit the entry there if you accept the change):")
        for c in r.changed:
            L.append(f"  - @{c['key']}: {ec._no_close(_word_diff(c['old'], c['new'])[:400])}")
    if r.removed:
        L.append("NOT LISTED in the docx any more (deleted, or just no longer cited there):")
        for c in r.removed:
            L.append(f"  - @{c['key']}: {ec._no_close(c['text'][:160])}")
    return "\n".join(L)
