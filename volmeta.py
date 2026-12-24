"""volmeta.py --- edit the volume's own details: project.yaml, the `volume:` block of chapters/_toc.yaml, and a chapter's
front matter (standard fields plus any custom ones).

All edits are line-level (see yamledit.py): other keys, comments and layout are left exactly as written, and every write goes
through the undo journal, so "History and undo" can take it back.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import paths as P

import yamledit as Y

STATUSES = ["stub", "ingested", "in-progress", "editor-review-needed", "author-review", "editor-final", "done"]
STANDARD = ["title", "subtitle", "short-title", "status", "abstract", "keywords", "provisional-note", "bibliography", "link-citations", "nocite", "csl", "lang", "numbered-headings"]
MULTI = {"nocite", "abstract", "provisional-note"}
KEYRE = re.compile(r"^[A-Za-z][\w\-]*$")
AUTHOR_KEYS = ["name", "affiliation", "email", "orcid"]


def _undo(root: Path, path: Path, data: str, action: str, cid: str = "") -> str:
    import undo as UN
    uid = UN.write(root, path, data.encode("utf-8"), action, cid)
    try:
        import reader as RD
        RD._CACHE.clear()
    except Exception:
        pass
    return uid


def _yaml_ok(text: str) -> str:
    try:
        import yaml
    except ImportError:
        return ""
    try:
        yaml.safe_load(text)
    except Exception as e:  # noqa: BLE001
        return "that would not be valid YAML: " + str(e).splitlines()[0][:160]
    return ""


# ------------------------------------------------------------------------------------------ chapter front matter ---

FM = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)


def _authors(lines: list[str], e: dict) -> tuple[list[dict] | None, str]:
    """Authors as [{name, affiliation, ...}], or (None, why not)."""
    if e["kind"] == "scalar":
        return [{"name": e["value"]}], ""
    if e["kind"] != "empty":
        return None, "written in a form this form cannot show"
    out: list[dict] = []
    for ln in lines[e["start"] + 1:e["end"]]:
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        m = re.match(r"^\s*-\s+(.*)$", ln)
        if m:
            out.append({})
            ln = m.group(1)
            if not re.match(r"^[\w\-]+\s*:", ln):
                return None, "written in a form this form cannot show"
        km = re.match(r"^\s*([\w\-]+)\s*:[ \t]*(.*)$", ln)
        if not km or not out:
            return None, "written in a form this form cannot show"
        kind, val, _ = Y.parse_value(km.group(2))
        if kind not in ("scalar", "empty"):
            return None, "has nested values"
        out[-1][km.group(1)] = val
    return out, ""


def read_chapter(root: Path, cid: str) -> dict:
    p = P.chapter_file(Path(root), cid)
    if not p.exists():
        return {"ok": False, "error": "no such chapter"}
    raw = p.read_text(encoding="utf-8")
    m = FM.match(raw)
    fm = m.group(1) if m else ""
    lines = fm.split("\n") if fm else []
    es = Y.entries(lines)
    fields = {k: "" for k in STANDARD}
    custom, complex_, authors, why = [], [], [], ""
    for e in es:
        k = e["key"]
        if k in ("author", "authors"):
            authors, why = _authors(lines, e)
            if authors is None:
                complex_.append(k)
                authors = []
        elif k == "keywords":
            fields[k] = _keywords(lines, e)
        elif k in STANDARD:
            fields[k] = Y.value_of(lines, e) if e["kind"] in ("scalar", "block", "empty") else e["value"]
        elif e["kind"] in ("scalar", "empty"):
            custom.append({"k": k, "v": e["value"]})
        else:
            complex_.append(k)
    import overview as OV
    stages = OV.stages_of(root)
    if fields["status"] and not any(s["id"] == fields["status"] for s in stages):      # a stage the project does not list (an older one) still shows
        stages = stages + [OV.stage_of(fields["status"], root)]
    return {"ok": True, "fields": fields, "authors": authors, "custom": custom, "complex": complex_, "authors_note": why,
            "statuses": [s["id"] for s in stages], "stages": stages, "raw": fm, "has_fm": bool(m), "sig": _sig(fm), "multi": sorted(MULTI)}


def _keywords(lines: list[str], e: dict) -> str:
    """keywords: [a, b] / a block list / a plain line, shown in the form as "a; b"."""
    if e["kind"] == "flow":                         # [a, "b, c"]: commas inside quotes stay
        inner = re.sub(r"\s+#[^\]\"']*$", "", e["raw"].strip()).strip()[1:-1]
        words = re.findall(r'\s*("(?:[^"\\]|\\.)*"|\'(?:[^\']|\'\')*\'|[^,]+)\s*(?:,|$)', inner)
        out = []
        for w in words:
            w = w.strip()
            if w[:1] == '"':
                w = json.loads(w)
            elif w[:1] == "'":
                w = w[1:-1].replace("''", "'")
            if w:
                out.append(w)
        return "; ".join(out)
    if e["kind"] == "empty":
        out = []
        for ln in lines[e["start"] + 1:e["end"]]:
            m = re.match(r"^\s*-\s+(.*?)\s*$", ln)
            if m:
                out.append(Y.parse_value(m.group(1))[1])
        return "; ".join(out)
    return Y.value_of(lines, e)


def keyword_list(text: str) -> list[str]:
    """ "a; b" (or one per line) -> ["a", "b"]. Commas are kept: a keyword may hold one ("Plato, reception of")."""
    return [x.strip() for x in re.split(r"[;\n]", str(text)) if x.strip()]


def _keyword_line(words: list[str]) -> str:
    q = lambda w: json.dumps(w, ensure_ascii=False) if re.search(r"[,\[\]{}:#\"']", w) or w != w.strip() else Y.fmt(w)
    return "keywords: [" + ", ".join(q(w) for w in words) + "]"


def _sig(s: str) -> str:
    import hashlib
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _author_lines(authors: list[dict]) -> list[str]:
    out = ["author:"]
    for a in authors:
        keys = [k for k in AUTHOR_KEYS if a.get(k)] + [k for k in a if k not in AUTHOR_KEYS and a.get(k)]
        if "name" not in keys:
            continue
        keys.remove("name")
        out.append("  - name: " + Y.fmt(a["name"]))
        out += [f"    {k}: {Y.fmt(a[k])}" for k in keys]
    return out


def save_chapter(root: Path, cid: str, data: dict) -> dict:
    root = Path(root)
    p = P.chapter_file(root, cid)
    if not p.exists():
        return {"ok": False, "error": "no such chapter"}
    raw = p.read_text(encoding="utf-8")
    m = FM.match(raw)
    old_fm = m.group(1) if m else ""
    if data.get("sig") != _sig(old_fm):
        return {"ok": False, "error": "the front matter changed since this window was opened; close it and open it again"}
    if data.get("raw") is not None:                                    # the raw tab: replace the text between the --- lines
        new_fm = str(data["raw"]).replace("\r\n", "\n").strip("\n")
    else:
        lines = old_fm.split("\n") if old_fm else []
        cur = read_chapter(root, cid)
        for k, new in (data.get("fields") or {}).items():
            if k not in STANDARD:
                continue
            new = str(new).replace("\r\n", "\n").strip()
            if new == str(cur["fields"].get(k, "")).strip():
                continue
            if k == "keywords" and new:
                if keyword_list(new) == keyword_list(cur["fields"].get(k, "")):
                    continue
                e = next((x for x in Y.entries(lines) if x["key"] == k), None)
                kl = [_keyword_line(keyword_list(new))]
                lines = (lines[:e["start"]] + kl + lines[e["end"]:]) if e else (lines + kl)
                continue
            lines = Y.remove_key(lines, k) if new == "" else Y.set_value(lines, k, new)
        if data.get("authors") is not None and data["authors"] != cur["authors"] and not {"author", "authors"} & set(cur["complex"]):
            es = Y.entries(lines)
            e = next((x for x in es if x["key"] in ("author", "authors")), None)
            new_block = _author_lines([a for a in data["authors"] if (a.get("name") or "").strip()])
            if len(new_block) == 1:
                new_block = []
            elif e:
                new_block[0] = e["key"] + ":"
            lines = (lines[:e["start"]] + new_block + lines[e["end"]:]) if e else (lines + new_block)
        have = {c["k"]: c["v"] for c in cur["custom"]}
        want = {} if data.get("custom") is not None else dict(have)   # not sent (a new stage only): they stay
        for c in data.get("custom") or []:
            k = (c.get("k") or "").strip()
            if not k:
                continue
            if not KEYRE.match(k) or k in STANDARD or k in ("author", "authors"):
                return {"ok": False, "error": f"“{k}” cannot be used as a custom attribute name (letters, digits, - and _ only; not one of the standard names)"}
            want[k] = str(c.get("v") or "")
        for k in have:
            if k not in want:
                lines = Y.remove_key(lines, k)
        for k, v in want.items():
            if have.get(k) != v:
                lines = Y.set_value(lines, k, v)
        new_fm = "\n".join(lines).strip("\n")
    bad = _yaml_ok(new_fm)
    if bad:
        return {"ok": False, "error": bad}
    if new_fm == old_fm:
        return {"ok": True, "unchanged": True}
    rest = raw[m.end():] if m else raw
    out = "---\n" + new_fm + "\n---\n" + ("\n" if rest and not rest.startswith("\n") and False else "") + rest
    uid = _undo(root, p, out, "edited the chapter’s front matter", cid)
    return {"ok": True, "undo": uid}


# ------------------------------------------------------------------------------------------ volume settings ---

def _toc(root: Path) -> tuple[Path, list[str]]:
    p = P.toc_file(Path(root))
    return p, (p.read_text(encoding="utf-8").split("\n") if p.exists() else [])


def _volume_block(lines: list[str]) -> tuple[int, int] | None:
    e = next((x for x in Y.entries(lines) if x["key"] == "volume"), None)
    return (e["start"] + 1, e["end"]) if e else None


def _flow_list(raw: str) -> list[str]:
    try:
        v = json.loads(re.sub(r"\s+#.*$", "", raw.strip()))
        return [str(x) for x in v] if isinstance(v, list) else []
    except ValueError:
        inner = re.sub(r"\s+#.*$", "", raw.strip()).strip("[]")
        return [x.strip().strip("'\"") for x in inner.split(",") if x.strip()]


def read_volume(root: Path) -> dict:
    root = Path(root)
    pj = root / "project.yaml"
    plines = pj.read_text(encoding="utf-8").split("\n") if pj.exists() else []
    project = [{"k": e["key"], "v": e["value"], "comment": e["comment"]} for e in Y.entries(plines) if e["kind"] in ("scalar", "empty")]
    tp, tl = _toc(root)
    vb = _volume_block(tl)
    vol = {"title": "", "subtitle": "", "publisher": "", "editors": []}
    other = []
    if vb:
        for e in Y.entries(tl, 2, vb[0], vb[1]):
            if e["key"] in ("title", "subtitle", "publisher"):
                vol[e["key"]] = e["value"]
            elif e["key"] == "editors":
                vol["editors"] = (_flow_list(e["raw"]) if e["kind"] == "flow" else           # [a, b], or one per line (new projects)
                                  [Y.parse_value(m.group(1))[1] for ln in tl[e["start"] + 1:e["end"]] if (m := re.match(r"^\s*-\s+(.+)$", ln))])
            else:
                other.append({"k": e["key"], "v": e["raw"].split("  #")[0].strip()})
    return {"ok": True, "project": project, "volume": vol, "other": other, "has_toc": bool(vb), "sig": _sig("\n".join(plines) + "\x00" + "\n".join(tl))}


def save_volume(root: Path, data: dict) -> dict:
    root = Path(root)
    cur = read_volume(root)
    if data.get("sig") != cur["sig"]:
        return {"ok": False, "error": "the settings changed since this page was drawn; reload it first"}
    undo = []
    # project.yaml
    pj = root / "project.yaml"
    if pj.exists() and data.get("project"):
        lines = pj.read_text(encoding="utf-8").split("\n")
        was = {c["k"]: c["v"] for c in cur["project"]}
        for k, v in data["project"].items():
            if k in was and was[k] != v:
                if not str(v).strip():
                    return {"ok": False, "error": f"“{k}” in project.yaml cannot be empty"}
                lines = Y.set_value(lines, k, str(v).strip())
        new = "\n".join(lines)
        bad = _yaml_ok(new)
        if bad:
            return {"ok": False, "error": "project.yaml: " + bad}
        if new != pj.read_text(encoding="utf-8"):
            undo.append(_undo(root, pj, new, "edited project.yaml"))
    # _toc.yaml volume block
    tp, tl = _toc(root)
    vb = _volume_block(tl)
    if vb and data.get("volume"):
        lines = tl
        for k in ("title", "subtitle", "publisher"):
            if k in data["volume"] and data["volume"][k] != cur["volume"][k]:
                vb = _volume_block(lines)
                lines = Y.set_value(lines, k, str(data["volume"][k]).strip(), 2, vb[0], vb[1])
        if "editors" in data["volume"] and [x.strip() for x in data["volume"]["editors"] if x.strip()] != cur["volume"]["editors"]:
            vb = _volume_block(lines)
            es = Y.entries(lines, 2, vb[0], vb[1])
            e = next((x for x in es if x["key"] == "editors"), None)
            val = "[" + ", ".join(json.dumps(x.strip(), ensure_ascii=False) for x in data["volume"]["editors"] if x.strip()) + "]"
            if e:
                com = re.search(r"\]\s*(#.*)$", e["raw"])
                lines = lines[:e["start"]] + ["  editors: " + val + (f"  {com.group(1)}" if com else "")] + lines[e["end"]:]
            else:
                lines = lines[:vb[1]] + ["  editors: " + val] + lines[vb[1]:]
        new = "\n".join(lines)
        bad = _yaml_ok(new)
        if bad:
            return {"ok": False, "error": "chapters/_toc.yaml: " + bad}
        if new != tp.read_text(encoding="utf-8"):
            undo.append(_undo(root, tp, new, "edited the volume title and editors"))
    return {"ok": True, "changed": len(undo), "undo": undo}
