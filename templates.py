"""templates.py --- the PDF template and the Word reference file an export uses, for the whole volume or one chapter.

Two settings, each kept where the rest of its level's settings are:

  pdf-template     a LaTeX file. A whole template (it has \\documentclass) replaces pandoc's; anything else is added to the
                   preamble, after the house style's style/preamble.tex.
  docx-reference   a Word file (.docx) whose styles, page set-up, headers and footers the Word exports take over.

The volume's values are in project.yaml, a chapter's own in its front matter; a chapter's wins. Nothing set: the house
style (style/defaults/*.yaml) as it is.

The builds keep using the project's make targets: when a template is set, the app writes copies of the house style's
defaults files with the template in them (build/_tpl/<chapter or _volume>/) and runs make with DEFAULTS_DIR pointing
there. The Makefile's own DEFAULTS_DIR line is overridden by a value given on the command line, so no Makefile change is
needed, and a command-line build without the app is unchanged.

A file chosen from outside the project is copied into style/templates/ first, so co-editors who sync get it too.

Routes (server.py):  GET /templates?chapter=   POST /templates/set   POST /templates/clear
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import paths as P
import yamledit as Y

KEYS = {
    "pdf-template": ("PDF template", (".latex", ".tex", ".ltx")),
    "docx-reference": ("Word template", (".docx", ".dotx")),
}
FM = re.compile(r"\A---\n(.*?)\n(?:---|\.\.\.)\n", re.S)


def _fm_lines(root: Path, cid: str) -> tuple[str, list[str], re.Match | None]:
    raw = P.chapter_file(root, cid).read_text(encoding="utf-8")
    m = FM.match(raw)
    return raw, (m.group(1).split("\n") if m else []), m


def _chapter_value(root: Path, cid: str, key: str) -> str:
    try:
        _raw, lines, _m = _fm_lines(root, cid)
    except OSError:
        return ""
    e = next((x for x in Y.entries(lines) if x["key"] == key), None)
    return e["value"] if e and e["kind"] == "scalar" else ""


def _volume_value(root: Path, key: str) -> str:
    v = P.config(root).get(key) or ""
    return v if isinstance(v, str) else ""


def is_full_template(root: Path, rel: str) -> bool:
    try:
        return "\\documentclass" in (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def state(root: Path, cid: str = "") -> dict:
    """{key: {volume, chapter, used, from, exists, kind}} for the Layout page."""
    out = {}
    for k, (label, exts) in KEYS.items():
        vol = _volume_value(root, k)
        ch = _chapter_value(root, cid, k) if cid else ""
        used = ch or vol
        out[k] = {"label": label, "exts": [x.lstrip(".") for x in exts], "volume": vol, "chapter": ch, "used": used,
                  "from": "chapter" if ch else "volume" if vol else "house", "exists": bool(used) and (root / used).is_file(),
                  "kind": ("template" if is_full_template(root, used) else "preamble") if k == "pdf-template" and used else ""}
    return out


def _inside(root: Path, p: Path) -> str | None:
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def adopt(root: Path, path: str, key: str) -> tuple[str, str]:
    """(path relative to the project, note). A file outside the project is copied into style/templates/."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = root / p
    if not p.is_file():
        raise ValueError("that file is not there")
    if p.suffix.lower() not in KEYS[key][1]:
        raise ValueError(f"{KEYS[key][0]}: choose a {' or '.join(KEYS[key][1])} file")
    rel = _inside(root, p)
    if rel:
        return rel, ""
    d = root / "style" / "templates"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / p.name
    n = 2
    while dest.exists() and dest.read_bytes() != p.read_bytes():
        dest = d / f"{p.stem}-{n}{p.suffix}"
        n += 1
    shutil.copy2(p, dest)
    rel = dest.relative_to(root).as_posix()
    return rel, f"Copied into the project as {rel}, so it travels with it."


def _write(root: Path, path: Path, text: str, action: str, cid: str = "") -> None:
    import undo as UN
    UN.write(root, path, text.encode("utf-8"), action, cid)
    try:
        import reader as RD
        RD._CACHE.clear()
    except Exception:
        pass


def set_value(root: Path, key: str, value: str, cid: str = "") -> None:
    """Set (or with value "" remove) the volume's or one chapter's setting."""
    if key not in KEYS:
        raise ValueError("unknown setting")
    if cid:
        raw, lines, m = _fm_lines(root, cid)
        new = Y.set_value(lines, key, value) if value else Y.remove_key(lines, key)
        if m:
            text = "---\n" + "\n".join(new) + "\n---\n" + raw[m.end():]
        elif value:
            text = "---\n" + "\n".join(new) + "\n---\n\n" + raw
        else:
            return
        _write(root, P.chapter_file(root, cid), text, f"{KEYS[key][0]}: {value or 'house style'}", cid)
        return
    pj = root / "project.yaml"
    lines = pj.read_text(encoding="utf-8").split("\n") if pj.exists() else []
    new = Y.set_value(lines, key, value) if value else Y.remove_key(lines, key)
    _write(root, pj, "\n".join(new), f"{KEYS[key][0]} for the volume: {value or 'house style'}")


def _rewrite(src: str, kind: str, rel: str, full: bool) -> str:
    if kind == "docx-reference":
        if re.search(r"(?m)^reference-doc:", src):
            return re.sub(r"(?m)^reference-doc:.*$", lambda m: "reference-doc: " + rel, src)
        return "reference-doc: " + rel + "\n" + src
    if full:
        if re.search(r"(?m)^template:", src):
            return re.sub(r"(?m)^template:.*$", lambda m: "template: " + rel, src)
        return "template: " + rel + "\n" + src
    # a preamble: after the house style's own lines in header-includes
    m = re.search(r"(?m)^  header-includes:\n((?:    - .*\n)*)", src)
    line = "    - \\input{" + rel + "}\n"
    if m:
        return src[:m.end()] + line + src[m.end():]
    if re.search(r"(?m)^variables:\n", src):
        return re.sub(r"(?m)^variables:\n", lambda m: "variables:\n  header-includes:\n" + line, src, count=1)
    return src + "variables:\n  header-includes:\n" + line


def defaults_dir(root: Path, cid: str = "", csl: str = "") -> str:
    """A folder of the house style's defaults files with the templates (and citation style) in force for this build,
    relative to the project; "" when none is set (the house style as it is)."""
    try:
        P.sync_csl(root)
    except Exception:
        pass
    st = state(root, cid)
    used = {k: v["used"] for k, v in st.items() if v["used"] and v["exists"]}
    if not used:
        return ""
    src_dir = root / "style" / "defaults"
    if not src_dir.is_dir():
        return ""
    rel_dir = f"build/_tpl/{cid or '_volume'}"
    d = root / rel_dir
    d.mkdir(parents=True, exist_ok=True)
    for f in src_dir.glob("*.yaml"):
        s = f.read_text(encoding="utf-8")
        if csl:
            s = re.sub(r"(?m)^csl:.*$", "csl: " + csl, s)
        if "docx-reference" in used and f.name.startswith("docx"):
            s = _rewrite(s, "docx-reference", used["docx-reference"], False)
        if "pdf-template" in used and f.name.startswith("pdf"):
            s = _rewrite(s, "pdf-template", used["pdf-template"], is_full_template(root, used["pdf-template"]))
        (d / f.name).write_text(s, encoding="utf-8")
    return rel_dir


def page_setup():
    """The engine's page_setup module (paper, font and sizes from project.yaml `page:`), shared with the Makefile."""
    import importlib.util
    f = Path(__file__).resolve().parent / "engine" / "scripts" / "export" / "page_setup.py"
    spec = importlib.util.spec_from_file_location("page_setup", f)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def with_page(root: Path, defaults_rel: str) -> str:
    """For a build the app runs with pandoc itself (not make): the defaults folder with the project's page settings
    in (build/_page/<name>/), or defaults_rel as it is when there are none."""
    try:
        return page_setup().prepare(Path(root), defaults_rel, "build/_page/" + Path(defaults_rel).name) or defaults_rel
    except Exception:                                  # noqa: BLE001  a broken setting must not stop the export
        return defaults_rel


def route_state(S, v: dict, q: dict) -> dict:
    root = Path(v["path"])
    cid = (q.get("chapter") or [""])[0]
    if cid and (not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists()):
        return {"ok": False, "error": "no such chapter"}
    return {"ok": True, "templates": state(root, cid)}


def route_set(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    root = Path(v["path"])
    cid, key, path = g("chapter"), g("key"), g("path").strip()
    if key not in KEYS:
        return {"ok": False, "error": "unknown setting"}
    if cid and (not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists()):
        return {"ok": False, "error": "no such chapter"}
    note = ""
    try:
        if path:
            path, note = adopt(root, path, key)
        set_value(root, key, path, cid)
    except (ValueError, OSError) as ex:
        return {"ok": False, "error": str(ex)}
    return {"ok": True, "note": note, "templates": state(root, (form.get("view") or [cid])[0])}
