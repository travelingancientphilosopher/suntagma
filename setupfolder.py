"""setupfolder.py --- set up a folder that was opened but is not a paper or volume yet.

The Overview of such a folder offers "Set up this folder" (/setup-folder): a list of what is in it, with what to do with
each file, then the basic files are added around them. Nothing is deleted or overwritten:

  - the text: a Markdown file is renamed to paper.md (a volume: chapters/<id>.md); a Word, LibreOffice or RTF file is
    taken in by the importer (ingest_docx), and a Pages document is first exported to Word by Pages itself
  - a .bib file becomes the paper's (or volume's) bibliography (renamed, when that file does not exist yet)
  - "Keep with the sources" moves a file into sources/; "Leave it" leaves it where it is
  - version history (Git) is turned on if asked; in a Dropbox or iCloud Drive folder it is kept outside the folder

    GET /setup-folder   POST /setup-folder/run
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

TEXT = (".md", ".markdown", ".docx", ".doc", ".odt", ".rtf", ".pages")
KINDS = {".pages": "Pages document", ".docx": "Word document", ".doc": "Word document (old)", ".odt": "LibreOffice document",
         ".rtf": "RTF document", ".md": "Markdown", ".markdown": "Markdown", ".pdf": "PDF", ".bib": "Bibliography (.bib)",
         ".txt": "Text", ".tex": "LaTeX"}
SKIP = {"build", ".git", ".DS_Store", "Icon\r", "style", "sources"}
ROLES = {"text": "The text", "chapter": "A chapter", "bib": "The bibliography", "source": "Keep with the sources", "leave": "Leave it where it is",
         "left": "The original (left page)", "right": "The translation (right page)"}


def is_set_up(root: Path) -> bool:
    return (Path(root) / "project.yaml").exists()


def _title_of(root: Path, files: list[dict]) -> str:
    for f in files:
        if f["role"] == "text" and f["ext"] in (".md", ".markdown"):
            try:
                t = (root / f["name"]).read_text(encoding="utf-8", errors="replace")[:4000]
            except OSError:
                break
            m = re.search(r"(?m)^title:\s*['\"]?(.+?)['\"]?\s*$", t) or re.search(r"(?m)^#\s+(.+)$", t)
            if m:
                return m.group(1).strip()
    name = re.sub(r"^\s*\[[^\]]*\]\s*", "", root.name).strip()          # "[CC Renaissance vol.] Late …" -> "Late …"
    return name or root.name


def survey(root: Path) -> dict:
    root = Path(root)
    files = []
    for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if p.name in SKIP or p.name.startswith(".") or p.name.startswith("~$"):
            continue
        ext = p.suffix.lower() if p.is_file() or p.suffix.lower() == ".pages" else ""
        try:
            st = p.stat()
        except OSError:
            continue
        files.append({"name": p.name, "ext": ext, "kind": KINDS.get(ext, "Folder" if p.is_dir() else (ext[1:].upper() + " file" if ext else "File")),
                      "ts": st.st_mtime, "when": time.strftime("%-d %b %Y", time.localtime(st.st_mtime)), "role": "leave",
                      "size": st.st_size if p.is_file() else 0})
    texts = sorted((f for f in files if f["ext"] in TEXT), key=lambda f: -f["ts"])
    if texts:
        texts[0]["role"] = "text"                 # the newest draft is most likely the text
    bibs = [f for f in files if f["ext"] == ".bib"]
    if bibs:
        bibs[0]["role"] = "bib"
    pages_app = Path("/Applications/Pages.app").exists()
    return {"ok": True, "files": files, "title": _title_of(root, files), "pages": pages_app, "git": (root / ".git").exists(),
            "cloud": _in_cloud(root)}


def _in_cloud(root: Path) -> bool:
    import newproject as NP
    r = str(Path(root).resolve())
    return any(r.startswith(str(Path(d).resolve())) for d in NP.cloud_dirs().values())


def pages_to_docx(src: Path, out: Path) -> tuple[bool, str]:
    """Pages exports its own document to Word (it asks once for permission to be controlled by this app)."""
    if sys.platform != "darwin" or not Path("/Applications/Pages.app").exists():
        return False, "a Pages document needs Pages (on a Mac) to be read; export it to Word from Pages and choose the .docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    q = lambda s: '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
    script = "\n".join([
        'tell application "Pages"',
        f"set d to open (POSIX file {q(src)})",
        f"export d to (POSIX file {q(out)}) as Microsoft Word",
        "close d saving no",
        "end tell"])
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return False, f"Pages did not answer ({ex})"
    if r.returncode or not out.exists():
        err = (r.stderr or "").strip()
        if "-1743" in err or "not allowed" in err.lower():
            return False, "macOS did not let the app control Pages: allow it in System Settings ▸ Privacy & Security ▸ Automation, then try again"
        return False, "Pages could not export it: " + (err[-200:] or "no reason given")
    return True, ""


def _free(p: Path) -> Path:
    if not p.exists():
        return p
    for i in range(2, 100):
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
    raise RuntimeError(f"too many files named like {p.name}")


def run(root: Path, spec: dict) -> dict:
    """Set the folder up as spec says: {kind, title, roles: {name: role}, history: bool}. -> {ok, log, error}."""
    import imports as IM
    import newproject as NP
    import volumes as VOLS
    root = Path(root)
    if spec.get("kind") == "facing":
        return run_facing(root, spec)
    kind = spec.get("kind") if spec.get("kind") in ("paper", "volume") else "paper"
    title = (spec.get("title") or "").strip() or _title_of(root, [])
    roles = {k: v for k, v in (spec.get("roles") or {}).items() if v in ROLES and (root / k).exists() and "/" not in k and k not in SKIP}
    texts = [n for n, r in roles.items() if r in ("text", "chapter")]
    if kind == "paper" and len([n for n, r in roles.items() if r == "text"]) > 1:
        return {"ok": False, "error": "a paper has one text: choose one file as the text"}
    if kind == "paper":
        texts = [n for n, r in roles.items() if r == "text"]
    if any(Path(n).suffix.lower() not in TEXT for n in texts):
        return {"ok": False, "error": "only Markdown, Word, LibreOffice, RTF or Pages files can be the text"}
    log: list[str] = []
    paper = kind == "paper"
    made = VOLS.scaffold(root, title, kind, text=not texts)
    log.append("Added " + ", ".join(made) if made else "The basic files were already there")
    # the bibliography
    for n, r in roles.items():
        if r != "bib":
            continue
        dst = root / ("paper-library.bib" if paper else "bib/volume.bib")
        if dst.exists() and dst.stat().st_size == 0 and n != dst.name:
            dst.unlink()
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            (root / n).rename(dst)
            log.append(f"{n} is now {dst.relative_to(root)}")
        else:
            log.append(f"{n} left as it is: {dst.relative_to(root)} already exists")
    # sources
    for n, r in roles.items():
        if r == "source":
            d = _free(root / "sources" / n)
            d.parent.mkdir(parents=True, exist_ok=True)
            (root / n).rename(d)
            log.append(f"Moved {n} into sources/")
    # the text: Markdown is renamed; everything else goes to Word first, then through the importer
    word: list[Path] = []
    tmp = root / "build" / "setup"
    order = sorted(texts, key=lambda n: (root / n).stat().st_mtime) if not paper else texts
    import engine as E
    for i, n in enumerate(order, 1):
        src = root / n
        ext = src.suffix.lower()
        if ext in (".md", ".markdown"):
            if paper:
                dst = root / "paper.md"
            else:
                cid = NP.chapter_id(i, n)
                dst = root / "chapters" / f"{cid}.md"
                toc = root / "chapters" / "_toc.yaml"
                t = re.sub(r"^contents:\s*\[\]\s*$", "contents:", toc.read_text(encoding="utf-8"), flags=re.M)
                toc.write_text(t.rstrip("\n") + f"\n  - {cid}\n", encoding="utf-8")
            if dst.exists():
                log.append(f"{n} left as it is: {dst.relative_to(root)} already exists")
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            log.append(f"{n} is now {dst.relative_to(root)}")
            continue
        if ext == ".pages":
            out = tmp / (src.stem + ".docx")
            ok, why = pages_to_docx(src, out)
            if not ok:
                log.append(f"{n}: {why}")
                continue
            log.append(f"{n} exported to Word by Pages")
            word.append(out)
        elif ext in (".doc", ".odt", ".rtf"):
            tmp.mkdir(parents=True, exist_ok=True)
            cp = tmp / src.name
            shutil.copy2(src, cp)
            out, how = IM.to_docx(root, cp)
            if not out:
                log.append(f"{n}: {how}")
                continue
            word.append(out)
        else:
            word.append(src)
    if word:
        old = NP.say
        NP.say = lambda m: log.append(m.strip())          # noqa: E731
        try:
            E.ensure_link()
            got = NP.take_in_word(root, kind, word)
        finally:
            NP.say = old
        if paper and not got:
            VOLS.scaffold(root, title, kind, text=True)          # an empty paper.md, so the paper opens
            log.append("Started an empty paper.md instead")
    elif paper and not (root / "paper.md").exists():
        VOLS.scaffold(root, title, kind, text=True)
    # the importer starts the front matter with placeholders: put in the title and the person (Settings ▸ You)
    if paper and (root / "paper.md").exists():
        import prefs as PF
        PF.fill_front_matter(root / "paper.md", title)
    # version history
    if spec.get("history") and not (root / ".git").exists():
        try:
            NP.turn_on_history(root, *_me(), separate=_in_cloud(root))
            log.append("Version history is on" + (" (kept outside the cloud folder)" if _in_cloud(root) else ""))
        except Exception as ex:                                       # noqa: BLE001
            log.append(f"Version history could not be turned on: {ex}")
    _mark_set_up(root)
    return {"ok": True, "log": log}


def _plain_of(root: Path, src: Path, log: list[str]) -> tuple[str, list[str]]:
    """A file's text as Markdown paragraphs (front matter and a leading title dropped) and its note definitions apart:
    the text goes into numbered paragraphs, the notes after them. Word, LibreOffice, RTF and Pages go through pandoc."""
    import imports as IM
    ext = src.suffix.lower()
    if ext in (".md", ".markdown"):
        t = src.read_text(encoding="utf-8", errors="replace")
    else:
        tmp = root / "build" / "setup"
        tmp.mkdir(parents=True, exist_ok=True)
        if ext == ".pages":
            out = tmp / (src.stem + ".docx")
            ok, why = pages_to_docx(src, out)
            if not ok:
                log.append(f"{src.name}: {why}")
                return "", []
            src = out
        elif ext in (".doc", ".odt", ".rtf"):
            cp = tmp / src.name
            shutil.copy2(src, cp)
            out, how = IM.to_docx(root, cp)
            if not out:
                log.append(f"{src.name}: {how}")
                return "", []
            src = Path(out)
        r = subprocess.run(["pandoc", str(src), "-t", "markdown-smart", "--wrap=none"], capture_output=True, text=True, timeout=300)
        if r.returncode:
            log.append(f"{src.name}: pandoc could not read it ({(r.stderr or '').strip()[-160:]})")
            return "", []
        t = r.stdout
    t = re.sub(r"\A---\n.*?\n(?:---|\.\.\.)\n", "", t.replace("\r\n", "\n"), flags=re.S)
    notes, body = [], []
    for blk in re.split(r"\n\s*\n", t):
        if re.match(r"\[\^[^\]\s]+\]:", blk.strip()):
            notes.append(blk.strip())
        elif notes and blk.startswith("    "):                       # a note's second paragraph
            notes[-1] += "\n\n" + blk
        else:
            body.append(blk)
    return "\n\n".join(body).strip(), notes


def run_facing(root: Path, spec: dict) -> dict:
    """A facing translation from the files here: the original (left page) and the translation (right page) become a
    pair in text/, numbered paragraph by paragraph (1, 2, 3 ...: the two sides line up by number, so check them in the
    Text view); other texts become one-language chapters, in contents.yaml."""
    import facing as FC
    import newproject as NP
    import volumes as VOLS
    root = Path(root)
    title = (spec.get("title") or "").strip() or _title_of(root, [])
    roles = {k: v for k, v in (spec.get("roles") or {}).items() if v in ROLES and (root / k).exists() and "/" not in k and k not in SKIP}
    for side in ("left", "right"):
        if len([n for n, r in roles.items() if r == side]) > 1:
            return {"ok": False, "error": "choose one file for each page (several parts can be added later, on the Contents page)"}
    if any(Path(n).suffix.lower() not in TEXT for n, r in roles.items() if r in ("left", "right", "chapter")):
        return {"ok": False, "error": "only Markdown, Word, LibreOffice, RTF or Pages files can be a text"}
    f = spec.get("facing") or {}
    log: list[str] = []
    side_txt: dict[str, tuple[str, list[str], str]] = {}
    heads: dict[str, str] = {}
    for side in ("left", "right"):
        n = next((n for n, r in roles.items() if r == side), None)
        if n:
            t, notes = _plain_of(root, root / n, log)
            m = re.match(r"#{1,2}\s+(.+?)\s*(?:\{[^}]*\})?\s*(?:\n\s*\n|$)", t)    # a title at the top names the part
            if m:
                heads[side] = m.group(1).strip()
                t = t[m.end():].lstrip()
            side_txt[side] = (t, notes, n)
    lname = next((n for n, r in roles.items() if r == "left"), "") or next((n for n, r in roles.items() if r == "right"), "")
    part = "01-" + (VOLS.slug(Path(lname).stem)[:30].strip("-") if lname else "text")
    opts = {"left": f.get("left") or "grc", "right": f.get("right") or "en", "people": f.get("people") or [{"name": _me()[0], "side": "both"}],
            "extras": [x for x in (f.get("extras") or ["bib", "idx"]) if x in ("bib", "idx")], "part": part,
            "part-title": heads.get("right") or heads.get("left") or (Path(lname).stem if lname else "Text"),
            "text": side_txt.get("left", ("", [], ""))[0], "text-right": side_txt.get("right", ("", [], ""))[0]}
    try:
        made = VOLS.scaffold_facing(root, title, opts)
    except ValueError as ex:
        return {"ok": False, "error": str(ex)}
    log.insert(0, "Added " + ", ".join(made) if made else "The basic files were already there")
    left, right = re.sub(r"[^a-z-]", "", opts["left"].lower()), re.sub(r"[^a-z-]", "", opts["right"].lower())
    for side, lang in (("left", left), ("right", right)):
        if side not in side_txt:
            continue
        t, notes, n = side_txt[side]
        fp = root / "text" / f"{VOLS.slug(part).lower()}.{lang}.md"
        if notes and fp.exists():
            fp.write_text(fp.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + "\n\n".join(notes) + "\n", encoding="utf-8")
        k = len(VOLS.split_plain(t))
        log.append(f"{n} is the {'original (left page)' if side == 'left' else 'translation (right page)'}: {k} paragraph{'s' if k != 1 else ''}"
                   f" in {fp.relative_to(root)} (the file itself stays)")
    if len(side_txt) == 2 and len(VOLS.split_plain(side_txt["left"][0])) != len(VOLS.split_plain(side_txt["right"][0])):
        log.append("The two sides have different numbers of paragraphs: line them up in the Text view (paragraphs pair by number)")
    # the bibliography
    for n, r in roles.items():
        if r == "bib":
            dst = root / "library.bib"
            if dst.exists() and dst.stat().st_size == 0 and n != dst.name:
                dst.unlink()
            if not dst.exists():
                (root / n).rename(dst)
                log.append(f"{n} is now library.bib")
            else:
                log.append(f"{n} left as it is: library.bib already exists")
    for n, r in roles.items():
        if r == "source":
            d = _free(root / "sources" / n)
            d.parent.mkdir(parents=True, exist_ok=True)
            (root / n).rename(d)
            log.append(f"Moved {n} into sources/")
    # one-language chapters: an introduction before the text, a commentary (or notes, apparatus, index) after it
    FM = FC.FM
    entries = FM.read_contents(root)
    before, after = [], []
    for i, n in enumerate(sorted((n for n, r in roles.items() if r == "chapter"), key=lambda n: (root / n).stat().st_mtime), 1):
        src = root / n
        cid = NP.chapter_id(i, n)
        dst = root / "chapters" / f"{cid}.md"
        if dst.exists():
            log.append(f"{n} left as it is: chapters/{cid}.md already exists")
            continue
        if src.suffix.lower() in (".md", ".markdown"):
            src.rename(dst)
            log.append(f"{n} is now chapters/{cid}.md")
        else:
            t, notes = _plain_of(root, src, log)
            if not t:
                continue
            dst.write_text(f"---\ntitle: {VOLS._q(src.stem)}\n---\n\n{t}\n" + ("\n" + "\n\n".join(notes) + "\n" if notes else ""), encoding="utf-8")
            log.append(f"{n} taken into chapters/{cid}.md (the file itself stays)")
        e = FM.Entry("chapter", f"chapters/{cid}.md")
        (after if re.search(r"comm|appar|notes|append|index", n, re.I) else before).append(e)
    if before or after:
        k = next((j for j, e in enumerate(entries) if e.kind == "facing"), len(entries))
        g = next((j for j, e in enumerate(entries) if e.kind == "generate"), len(entries))
        entries = entries[:k] + before + entries[k:g] + after + entries[g:]
        (root / "contents.yaml").write_text(FM.dump_contents(entries), encoding="utf-8")
    if spec.get("history") and not (root / ".git").exists():
        try:
            NP.turn_on_history(root, *_me(), separate=_in_cloud(root))
            log.append("Version history is on" + (" (kept outside the cloud folder)" if _in_cloud(root) else ""))
        except Exception as ex:                                       # noqa: BLE001
            log.append(f"Version history could not be turned on: {ex}")
    _mark_set_up(root)
    return {"ok": True, "log": log}


def _me() -> tuple[str, str]:
    import prefs as PF
    p = PF.get()
    return p["name"], p["email"]


def _mark_set_up(root: Path) -> None:
    import volume as V
    cfg = V.load_cfg()
    for v in cfg.get("volumes", []):
        if Path(v["path"]).resolve() == Path(root).resolve():
            v["is_volume"] = True
    V.save_cfg(cfg)


# ---- routes ---------------------------------------------------------------------------------------------------------

def route_run(S, v: dict, form: dict) -> dict:
    try:
        spec = json.loads((form.get("spec") or ["{}"])[0] or "{}")
    except ValueError:
        return {"ok": False, "error": "bad request"}
    root = Path(v["path"])
    if is_set_up(root) and not spec.get("again"):
        return {"ok": False, "error": "this folder is already set up"}
    try:
        j = run(root, spec)
        try:
            import shell as SH
            SH._CACHE.clear()                       # the window reads the folder afresh: it is a paper now
        except Exception:                           # noqa: BLE001
            pass
        return j
    except Exception as ex:                                           # noqa: BLE001
        return {"ok": False, "error": f"the set-up stopped: {ex}"}


CSS = """
main{max-width:860px}.lab{font:600 12px system-ui;letter-spacing:.05em;text-transform:uppercase;color:#5E656C;margin:22px 0 8px}
.ch{display:flex;gap:8px}.ch button{flex:1;text-align:left;border:1px solid #E3DED3;background:#fff;color:#23272B;border-radius:8px;padding:8px 12px;font-weight:400;white-space:normal}
.ch button b{display:block;font-weight:600}.ch button span{color:#5E656C;font-size:12.5px}.ch button.on{border-color:#1F5C73;background:#EEF5F8}
table.fs{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden}
table.fs td{padding:8px 10px;border-top:1px solid #EEEAE1;vertical-align:middle;font-size:13.5px}table.fs tr:first-child td{border-top:0}
table.fs .k{color:#5E656C;font-size:12.5px}table.fs select{font:13px system-ui;padding:3px 6px}
#title{width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid #D6CFC0;border-radius:8px;font:15px system-ui}
.opt{display:flex;gap:8px;align-items:flex-start;margin:6px 0}.opt small{display:block;color:#5E656C}
.fl2{display:flex;flex-direction:column;gap:3px;font:12.5px system-ui;color:#5E656C}.fl2 select{font:13.5px system-ui;padding:4px 6px}.opt2{font:13px system-ui;display:flex;gap:5px;align-items:center}
.go{margin-top:22px;display:flex;gap:10px;align-items:center}#out{margin-top:16px}#out li{margin:3px 0}.err{color:#A33}
"""

JS = r"""
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];const A=u=>u+(V?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(V):'');
let KIND='paper';
const ROLE={text:'The text',chapter:'A chapter',bib:'The bibliography',source:'Keep with the sources',leave:'Leave it where it is',left:'The original (left page)',right:'The translation (right page)'};
function opts(f){const t=['.md','.markdown','.docx','.doc','.odt','.rtf','.pages'].includes(f.ext);const r=[];
 if(t&&KIND==='facing')r.push('left','right','chapter');else if(t)r.push(KIND==='paper'?'text':'chapter');if(f.ext==='.bib')r.push('bib');r.push('source');r.push('leave');return r}
function draw(){$$('#kind button').forEach(b=>b.classList.toggle('on',b.dataset.k===KIND));const T=$('#rows');T.innerHTML='';
 $('#facbox').style.display=KIND==='facing'?'':'none';
 D.files.forEach(f=>{if(KIND==='volume'&&f.role==='text')f.role='chapter';if(KIND==='paper'&&f.role==='chapter')f.role='leave';if(KIND==='facing'&&f.role==='text')f.role='right';if(KIND!=='facing'&&(f.role==='left'||f.role==='right'))f.role=KIND==='paper'?'text':'chapter';
  const tr=document.createElement('tr');const n=document.createElement('td');n.textContent=f.name;const k=document.createElement('td');k.className='k';k.textContent=f.kind+' · '+f.when;
  const s=document.createElement('td');const sel=document.createElement('select');sel.setAttribute('aria-label','What to do with '+f.name);
  opts(f).forEach(o=>{const op=document.createElement('option');op.value=o;op.textContent=ROLE[o];sel.append(op)});if(!opts(f).includes(f.role))f.role='leave';sel.value=f.role;
  sel.onchange=()=>{if(['text','left','right'].includes(sel.value))D.files.forEach(g=>{if(g!==f&&g.role===sel.value)g.role='leave'});f.role=sel.value;draw()};s.append(sel);
  if(f.ext==='.pages'&&f.role!=='leave'&&f.role!=='source'){const w=document.createElement('div');w.className='k';w.textContent=D.pages?'Pages exports it to Word, then it is taken in (macOS may ask to let the app control Pages)':'Needs Pages to be read';s.append(w)}
  tr.append(n,k,s);T.append(tr)});
 const t=D.files.filter(f=>f.role==='text'||f.role==='chapter');
 const fl=D.files.find(f=>f.role==='left'),fr=D.files.find(f=>f.role==='right'),fc=D.files.filter(f=>f.role==='chapter').length;
 if(KIND==='facing'){$('#sum').textContent=(fl?'Left page: '+fl.name+'. ':'No original chosen: the left page starts empty. ')+(fr?'Right page: '+fr.name+'. ':'No translation chosen: the right page starts empty. ')+
  (fl||fr?'Each is split into numbered paragraphs (1, 2, 3…) that pair up across the pages; the files themselves stay. ':'')+(fc?fc+' chapter'+(fc==1?'':'s')+' beside the text.':'');return}
 $('#sum').textContent=KIND==='paper'?(t.length?'The text will be '+t[0].name+(/\.(md|markdown)$/i.test(t[0].name)?', renamed to paper.md.':', taken into paper.md (the file itself stays).'):'No text chosen: an empty paper.md is started.'):(t.length+' chapter'+(t.length==1?'':'s')+'.')}
$$('#kind button').forEach(b=>b.onclick=()=>{KIND=b.dataset.k;draw()});
$('#go').onclick=async()=>{const b=$('#go');b.disabled=true;b.textContent='Setting up…';$('#out').innerHTML='';
 const roles={};D.files.forEach(f=>roles[f.name]=f.role);
 const spec={kind:KIND,title:$('#title').value,roles,history:$('#hist').checked};
 if(KIND==='facing')spec.facing={left:$('#fl').value,right:$('#fr').value,extras:$$('#facbox input[data-x]:checked').map(x=>x.dataset.x)};
 let j;try{j=await (await fetch(A('/setup-folder/run'),{method:'POST',body:new URLSearchParams({token:T,spec:JSON.stringify(spec)})})).json()}catch(e){j={ok:false,error:'The app did not answer'}}
 b.disabled=false;b.textContent='Set it up';
 if(!j.ok){$('#out').innerHTML='<p class=err></p>';$('#out p').textContent=j.error||'Not set up';return}
 const ul=document.createElement('ul');(j.log||[]).forEach(x=>{const li=document.createElement('li');li.textContent=x;ul.append(li)});
 const p=document.createElement('p');p.innerHTML='<b>Done.</b> ';const a=document.createElement('a');a.href='#';a.textContent='Open the '+(KIND==='facing'?'translation':KIND);a.onclick=e=>{e.preventDefault();try{const L=parent.location;L.replace(L.pathname+L.search)}catch(x){location.href=A('/')}};p.append(a);
 $('#out').append(p,ul);$('#go').style.display='none'};
draw();
"""


def _facing_box(e) -> str:
    import facing as FC
    langs = lambda sel: "".join(f"<option value='{k}'{' selected' if k == sel else ''}>{e(n)}</option>" for k, n in FC.FM.LANGS.items())  # noqa: E731
    return ("<div id=facbox style='display:none;margin-top:12px'><div style='display:flex;gap:14px;flex-wrap:wrap;align-items:end'>"
            f"<label class=fl2>Left page<select id=fl>{langs('grc')}</select></label><label class=fl2>Right page<select id=fr>{langs('en')}</select></label>"
            "<label class=opt2><input type=checkbox data-x=bib checked> Bibliography</label><label class=opt2><input type=checkbox data-x=idx checked> Index locorum</label></div>"
            "<p class=by style='margin:8px 0 0'>Below, choose the file with the original and the file with the translation; an introduction or commentary can be a chapter. "
            "Who works on which side can be set afterwards in project.yaml.</p></div>")


def page(S, v: dict) -> bytes:
    root = Path(v["path"])
    d = survey(root)
    vname = "" if S.ROOT_OVERRIDE else v["name"]
    e = S.e
    hist = "" if d["git"] else (
        "<label class=opt><input type=checkbox id=hist checked><span>Turn on version history<small>"
        + ("Kept outside this cloud folder, so syncing does not disturb it." if d["cloud"] else "A hidden .git folder: every saved version can be compared or restored.")
        + "</small></span></label>")
    body = (f"<style>{CSS}</style><h1>Set up this folder</h1>"
            f"<p class=by>{e(str(root))}</p><p>This folder is not a paper or volume yet. Choose what each file is; the app adds its own few files "
            "(settings, layout, bibliography) around them. Nothing is deleted or overwritten.</p>"
            "<div class=lab>It is</div><div class=ch id=kind><button type=button data-k=paper><b>A paper</b><span>One text, paper.md</span></button>"
            "<button type=button data-k=volume><b>An edited volume</b><span>Several chapters</span></button>"
            "<button type=button data-k=facing><b>A facing translation</b><span>Original and translation on facing pages</span></button></div>"
            + _facing_box(e) +
            "<div class=lab>Title</div>" f"<input id=title value='{e(d['title'])}'>"
            "<div class=lab>What is here</div><table class=fs><tbody id=rows></tbody></table><p class=by id=sum style='margin-top:8px'></p>"
            + (hist or "<input type=checkbox id=hist hidden>")
            + "<div class=go><button type=button class=p id=go>Set it up</button></div><div id=out></div>"
            f"<script>const V={json.dumps(vname)},T={json.dumps(S.TOKEN)},D={json.dumps(d)};{JS}</script>")
    return S.page("Set up this folder", body)
