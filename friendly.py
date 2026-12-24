"""friendly.py --- turn the tools' error messages into a sentence an editor can act on, keeping the original underneath."""
from __future__ import annotations

import html
import re

RULES = [
    (r"YAML (parse exception|metadata)|YAML parse", "The header block at the top of the chapter (between the two --- lines) could not be read. A colon, quote or indent in it is probably out of place."),
    (r"command not found|No such file or directory: 'pandoc'|pandoc.*not (installed|found)", "Pandoc, the program that draws the chapters, was not found on this computer. Run “python3 app/volume.py doctor” to see what is missing."),
    (r"no space left", "The disk is full, so nothing could be written."),
    (r"Permission denied|Operation not permitted", "The computer did not allow access to a file or folder. Check that the volume folder is not read-only."),
    (r"Could not find bibliography|bibliography.*(not found|does not exist)", "The bibliography file named in project.yaml was not found."),
    (r"fnref\.lua: found (\d+) named footnote reference\(s\) in the source but pandoc produced (\d+)", "A footnote mark in the text has no note (or the other way round). The Mistakes tab of To do and comments names it."),
    (r"Error running filter|lua", "One of the volume's drawing filters stopped with an error."),
    (r"timed out|took too long", "That took too long and was stopped. Try again; if it keeps happening, the chapter may be very large."),
    (r"<<<<<<<|>>>>>>>|conflict", "The chapter still has conflict marks in it. Settle them on the Changes-to-settle page first."),
]


def explain(msg: str) -> str:
    """HTML: a plain sentence (when one applies), and the original text in a fold-out."""
    raw = (msg or "").strip()
    plain = next((t for pat, t in RULES if re.search(pat, raw, re.I)), "")
    det = f"<details><summary>Technical details</summary><pre class=log style='white-space:pre-wrap'>{html.escape(raw[-800:])}</pre></details>" if raw else ""
    if plain:
        return f"<p class=err><b>{html.escape(plain)}</b></p>{det}"
    return f"<p class=err>{html.escape(raw[-300:]) or 'Something went wrong.'}</p>" + ("" if not raw or len(raw) <= 300 else det)
