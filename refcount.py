"""refcount.py --- how long the bibliographies of a volume or a translation are, as they print.

    counts(root, env)     {ok, total, chapters: {id: words}}: a volume prints a list in every chapter, so a work cited in
                          three chapters counts three times; `total` is the one list of a translation (0 when its
                          contents.yaml has none)

Every work cited anywhere is set once by citeproc in the project's style and its words are counted per entry, so a whole
volume takes one pandoc run; remembered until the .bib, the style or what is cited changes. The word rule is the sidebar's
(facing._WORD). Entries typed by hand are not here: status_report.py counts them (`words_bib`).
"""
from __future__ import annotations

import html
import re
import subprocess
from pathlib import Path

import paths as P

_CACHE: dict = {}                       # root -> (stamp, {key: words})


def _entry_words(root: Path, keys: list[str], env: dict | None) -> dict[str, int]:
    import facing as FC
    import reader as RD
    bib, csl = RD._yaml_value(root, "bibliography"), RD._yaml_value(root, "csl")
    if not keys or not bib or not (root / bib).exists():
        return {}
    files = [root / bib] + ([root / csl] if csl and (root / csl).exists() else [])
    stamp = (tuple(keys), tuple((str(f), f.stat().st_mtime_ns) for f in files))
    if _CACHE.get(str(root), (None,))[0] == stamp:
        return _CACHE[str(root)][1]
    args = ["pandoc", "-f", "markdown", "-t", "html", "--wrap=none", "--bibliography", bib]
    if len(files) > 1:
        args += ["--csl", csl]
    own = root / "style/filters/keywordbib.lua"         # citeproc, with the "cited as" labels some entries have
    args += ["--lua-filter", str(own)] if own.exists() else ["--citeproc"]
    stub = "---\nnocite: |\n  " + ", ".join("@{" + k + "}" for k in keys) + "\n---\n"
    r = subprocess.run(args, input=stub, cwd=root, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "pandoc failed")
    out = {}
    for piece in re.split(r'(?=<div id="ref-[^"]*" class="csl-entry")', r.stdout)[1:]:
        k = html.unescape(re.match(r'<div id="ref-([^"]*)"', piece).group(1))
        out[k] = len(FC._WORD.findall(html.unescape(FC._TAG.sub("", piece))))
    _CACHE[str(root)] = (stamp, out)
    return out


def counts(root: Path, env: dict | None = None) -> dict:
    import bibtools as BT
    import nocite as NC
    root = Path(root)
    try:
        if P.is_facing(root):
            import facing as FC
            import facing_pdf as FP
            if not any(e.kind == "generate" and e.target == "bibliography" for e in FC.FM.read_contents(root)):
                return {"ok": True, "total": 0, "chapters": {}}
            st = FC.FM.settings(root)
            w = _entry_words(root, sorted(FP.cited_keys(root, st, FC._book_files(root, st))), env)
            return {"ok": True, "total": sum(w.values()), "chapters": {}}
        by = BT.cited_by(root)
        every = [f.stem for f in P.chapter_files(root) if NC.keys_of(f.read_text(encoding="utf-8", errors="replace"))[1]]   # nocite: '@*'
        known = {e["key"] for e in BT.entries(root)}
        w = _entry_words(root, sorted(known if every else known & set(by)), env)
    except (OSError, RuntimeError, subprocess.SubprocessError) as ex:
        return {"ok": False, "error": str(ex)[:300]}
    each = {f.stem: sum(n for k, n in w.items() if f.stem in every or f.stem in by.get(k, ())) for f in P.chapter_files(root)}
    return {"ok": True, "total": 0, "chapters": each}
