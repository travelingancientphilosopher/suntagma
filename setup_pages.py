"""setup_pages.py --- the app's settings window and a project's settings page.

App settings, one window with two tabs, for every project on this computer: General (/app-settings: you, citation styles,
reference libraries) and Setup and updates (/setup: what this computer still needs, helpers, updates of the app).
On a first launch, before any project exists, /setup also gets a volume from its Git remote (answers prefilled from .defaults).
Project settings (/settings), in the project's own window: its details, look, folder, shared copy, GitHub login, citation style, libraries.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import exports as X

HERE = Path(__file__).resolve().parent

CSS = """
.chk{display:grid;grid-template-columns:34px 1fr;gap:2px 8px;background:#fff;border:1px solid #E4DFD5;border-radius:10px;padding:10px 14px;max-width:820px}
.chk .m{font-weight:700}.chk .ok{color:#1B6B30;background:none;padding:0}.chk .no{color:#A33B0E}.chk .q{color:#6B4E08}
.chk .hint{grid-column:2;color:#5B636B;font-size:13px;white-space:pre-wrap;margin-bottom:6px}
form.card{background:#fff;border:1px solid #E4DFD5;border-radius:10px;padding:14px 16px;max-width:820px}
form.card .f{display:grid;grid-template-columns:200px 1fr;gap:8px 14px;align-items:center;margin-bottom:10px}
form.card input[type=text],form.card input[type=password]{min-width:0;width:100%}
.stl td{font-size:14px}
"""


def page(S, v, title, body, here):
    return S.page(title, f"<style>{CSS}</style>" + S.nav(v, here) + body)


def app_page(S, v, title: str, here: str, body: str, tabs: bool = True) -> bytes:
    """A page of the app settings window. It has its own row of tabs, not the project's navigation."""
    q = ("?v=" + S.e(v["name"])) if v else ""
    row = "".join(f"<a href='{u}{q}'{' class=on aria-current=page' if k == here else ''}>{t}</a>"
                  for k, t, u in (("general", "General", "/app-settings"), ("setup", "Setup and updates", "/setup")))
    css = ("nav.stabs{display:flex;gap:4px;border-bottom:1px solid #E4DFD5;margin:0 0 18px}nav.stabs a{padding:7px 12px;color:#5E656C;text-decoration:none;"
           "border-bottom:2px solid transparent;margin-bottom:-1px;font-size:14px}nav.stabs a.on{color:#1F5C73;font-weight:600;border-color:#1F5C73}")
    return S.page(title, f"<style>{CSS}{css}</style>" + (f"<nav class=stabs aria-label='App settings'>{row}</nav>" if tabs else "") + body)


def _defaults() -> dict:
    import volume as V
    return V.load_defaults()


def _doctor(S, v) -> str:
    args = [sys.executable, str(HERE / "volume.py")] + (["-C", v["path"]] if v else []) + ["doctor"]
    r = subprocess.run(args, capture_output=True, text=True, timeout=120, env=S.tool_env(Path(v["path"]) if v else None))
    rows = []
    for ln in r.stdout.splitlines():
        m = re.match(r"^\s{1,3}(ok|!!|\?\?)\s+(.*)$", ln)
        if m:
            rows.append([m.group(1), m.group(2), ""])
        elif ln.startswith("        ") and rows:
            rows[-1][2] += (" " if rows[-1][2] else "") + ln.strip()
    if not rows:
        return f"<p class=err>{S.e((r.stderr or r.stdout).strip() or 'the check gave no answer')}</p>"
    # project.yaml is the project's, not the app's; the programs in the Helpers list below (with their Install buttons) are not said twice
    rows = [x for x in rows if not x[1].startswith("project.yaml") and not re.match(r"(Git|pandoc|XeLaTeX) ", x[1])]
    bad = sum(x[0] == "!!" for x in rows)
    cls = {"ok": ("ok", "✓"), "!!": ("no", "✗"), "??": ("q", "?")}
    html = "".join(f"<span class='m {cls[k][0]}'>{cls[k][1]}</span><span>{S.e(what)}</span>" +
                   (f"<span></span><span class=hint>{S.e(h)}</span>" if h and k != "ok" else "") for k, what, h in rows)
    verdict = ("<p class=ok>Everything the app needs is installed.</p>" if not bad else
               f"<p class=warn>{bad} thing(s) to fix before every export will work. The hints show the command to run in Terminal; then reload this page.</p>")
    return f"<div class=chk>{html}</div>{verdict}"


def setup_page(S, v) -> bytes:
    D = _defaults()
    q = ("?v=" + S.e(v["name"])) if v else ""
    import toolcheck as TC
    import updater as UP
    root = Path(v["path"]) if v else None
    out = [f"<h1>{'Setup and updates' if v else 'Setup'}</h1>", "<h2>This computer</h2>", _doctor(S, v), TC.html(S, root, S.TOKEN, q), "<div id=updates>" + UP.html(S, S.TOKEN, q) + "</div>"]
    if not v and not D.get("repo_url"):
        out.append("<h2>Projects</h2><p><a href='/volumes'>Start a project, or open one you have</a></p>")
    elif not v:                                              # the app came with a .defaults file: one volume's editors
        out.append(f"<h2>Get the volume</h2><p class=by>{'Prefilled from ' + S.e(D['_file']) + '.'} "
                   "Your name and e-mail are only used to label your commits. Already have the folder on this computer? <a href='/volumes'>Open it instead</a>.</p>"
                   f"<form class=card method=post action='/setup/init'><input type=hidden name=token value='{S.TOKEN}'>"
                   f"<div class=f><label>Repository address</label><input type=text name=url value='{S.e(D.get('repo_url', ''))}' required></div>"
                   f"<div class=f><label>Branch</label><input type=text name=branch value='{S.e(D.get('branch', 'main'))}'></div>"
                   f"<div class=f><label>Short name</label><input type=text name=name value='{S.e(D.get('name', ''))}'></div>"
                   f"<div class=f><label>Folder on this computer</label><input type=text name=folder id=folder value='{S.e(D.get('folder', '~/Documents/Volumes/volume'))}'>"
                   "<button type=button class=alt id=pick style='display:none'>Choose…</button></div>"
                   "<div class=f><label>Your name</label><input type=text name=git_name required></div>"
                   "<div class=f><label>Your e-mail</label><input type=text name=git_email required></div>"
                   "<button>Get the volume</button></form>")
        out.append(github_html(S, None, D.get("repo_url", "")))
    out.append("<script>(function(){const b=document.getElementById('pick');if(!b)return;document.addEventListener('DOMContentLoaded',async()=>{if(await pickFolderAvailable())b.style.display=''});"
               "b.onclick=async()=>{const p=await pickFolder('Choose the folder for the volume'," + json.dumps(S.TOKEN) + ");"
               "if(p)document.getElementById('folder').value=p}})()</script>")
    return app_page(S, v, "Setup and updates", "setup", "".join(out)) if v else page(S, None, "Setup", "".join(out), "setup")


def github_html(S, v, url: str) -> str:
    """The GitHub login for one repository: in Project settings, and on the first-launch Setup page."""
    q = ("?v=" + S.e(v["name"])) if v else ""
    return ("<h2 id=github>GitHub access</h2>"
            "<p class=by style='max-width:760px'>A private repository over https needs a <b>personal access token</b> once. On GitHub: Settings → Developer settings → "
            "<a href='https://github.com/settings/personal-access-tokens/new' target=_blank>Fine-grained tokens</a> → choose this repository only, permission "
            "<i>Contents: read and write</i>. Paste it below: it goes into the macOS Keychain (through Git's own credential helper) and is not kept by this app. "
            "With an ssh address and an SSH key you can skip this.</p>"
            f"<form class=card method=post action='/setup/token{q}'><input type=hidden name=token value='{S.TOKEN}'>"
            f"<div class=f><label>Repository address</label><input type=text name=url value='{S.e(url)}'></div>"
            "<div class=f><label>GitHub username</label><input type=text name=user autocomplete=off></div>"
            "<div class=f><label>Token</label><input type=password name=secret autocomplete=off></div>"
            "<button>Save and test</button></form>")


def run_init(S, form) -> tuple[int, bytes]:
    g = lambda k: (form.get(k) or [""])[0].strip()  # noqa: E731
    url = g("url")
    if not re.match(r"^(https://|ssh://|git@)", url):
        return 400, page(S, None, "Setup", "<h1>That address does not look right</h1><p>It should start with https:// or git@.</p>", "setup")
    cmd = [sys.executable, str(HERE / "volume.py"), "init", "--yes", url]
    for flag, key in (("--branch", "branch"), ("--name", "name"), ("--dir", "folder"), ("--git-name", "git_name"), ("--git-email", "git_email")):
        if g(key):
            cmd += [flag, g(key)]
    jid = X.start_job("Get the volume", cmd, HERE, S.tool_env(None), back=("/", "Open the dashboard"), project=None)
    return 303, f"/job/{jid}".encode()


def save_token(S, v, form) -> bytes:
    import volume as V
    g = lambda k: (form.get(k) or [""])[0].strip()  # noqa: E731
    back, title, here = ((f"/settings?v={S.e(v['name'])}#github", "Project settings", "settings") if v else ("/setup", "Setup", "setup"))
    if not g("url") or not g("user") or not g("secret"):
        return page(S, v, title, f"<h1>Not saved</h1><p class=warn>The address, username and token are all needed.</p><p><a href='{back}'>← back</a></p>", here)
    ok, msg = V.save_credential(g("url"), g("user"), g("secret"))
    body = (f"<h1>{'Saved' if ok else 'Not saved'}</h1><p class={'ok' if ok else 'warn'}>{S.e(msg)}</p>"
            f"<p><a href='{back}'>← back to {title}</a></p>")
    return page(S, v, title, body, here)


# --------------------------------------------------------------------------------------------- settings ---

def prefs_html(S) -> str:
    import who as WHO
    h = PREFS_HTML.replace("%TOKEN%", S.TOKEN)
    if WHO.user():
        h = h.replace("and the name on its version history. Projects you already have are not changed.",
                      f"and the name on your comments, suggestions and saved versions. Until you fill it in, they carry your account name, <b>{S.e(WHO.user())}</b>. "
                      "These settings are yours alone; the others who sign in have their own.")
    return h


# For every project on this computer (prefs.py): who you are, filled in when a paper or volume is made, and where new ones go
PREFS_HTML = """<h2>You, in every project</h2><p class=by style='max-width:760px'>Filled in when you make a new paper or volume, or set up a folder:
the paper's first author, a volume's first editor, and the name on its version history. Projects you already have are not changed.</p>
<style>#prefs{max-width:760px;display:grid;grid-template-columns:1fr 1fr;gap:8px}#prefs input{width:100%;box-sizing:border-box;padding:7px 9px;border:1px solid #D6CFC0;border-radius:7px;font:14px system-ui}
#prefs .w{grid-column:1/3;display:flex;gap:8px}#prefs .w input{flex:1}#prefs label{display:flex;flex-direction:column;gap:3px;font-size:12.5px;color:#5E656C}</style>
<div id=prefs><label>Name<input data-k=name autocomplete=name></label><label>Affiliation<input data-k=affiliation autocomplete=organization></label>
<label>Email<input data-k=email type=email autocomplete=email></label><label>ORCID<input data-k=orcid placeholder="0000-0000-0000-0000"></label>
<label class=w style='flex-direction:column'>New papers and volumes go in<span class=w style='grid-column:auto'><input data-k=parent><button type=button class=alt id=prefpick>Choose…</button></span></label>
<div class=w><button type=button id=prefsave>Save</button><span id=prefmsg class=by style='align-self:center'></span></div></div>
<script>(async()=>{const T="%TOKEN%",B=document.getElementById('prefs'),M=document.getElementById('prefmsg');
const j=await (await fetch('/prefs')).json();B.querySelectorAll('[data-k]').forEach(i=>{i.value=j.prefs[i.dataset.k]||'';if(!j.saved[i.dataset.k]&&j.prefs[i.dataset.k])i.title='From your Git settings'});
document.getElementById('prefpick').onclick=async()=>{const p=window.pickFolder?await pickFolder('Where should new papers and volumes go?',T):'';if(p)B.querySelector('[data-k=parent]').value=p};
document.getElementById('prefsave').onclick=async()=>{const b=new URLSearchParams({token:T});B.querySelectorAll('[data-k]').forEach(i=>b.set(i.dataset.k,i.value));
 const r=await (await fetch('/prefs/save',{method:'POST',body:b})).json();M.textContent=r.ok?'Saved.':(r.error||'Not saved');M.style.color=r.ok?'':'#A33';
 if(r.ok)B.querySelectorAll('[data-k]').forEach(i=>i.value=r.prefs[i.dataset.k]||'')}})()</script>"""


def _look_html(S, root: Path) -> str:
    import looks as LKS
    import paths as P
    lk = LKS.current(root)
    now = LKS.BY_ID[lk]["title"] if lk in LKS.BY_ID else "your own template files"
    who = "paper" if P.is_paper(root) else "volume"
    return ("<h2>Look: the PDF and Word layout</h2>"
            f"<p class=by style='max-width:760px'>The {who} now uses <b>{S.e(now)}</b>. Ready-made looks (a preprint, a journal article, a book page, "
            "a wide-margin draft, pages like those of several presses) are shown as previews of your own text; a press’s or journal’s own "
            "template files can be added too.</p><p><a class=btnlink href='/looks'>Choose a look…</a></p>")


def _advanced_html(S, v, root: Path) -> str:
    """Project settings, Advanced: what the files of the Send panel (send.py) are called."""
    import paths as P
    import send as SD
    cid = P.PAPER_ID if P.is_paper(root) else next((p.stem for p in P.chapter_files(root) if not p.name.startswith("_")), "")
    ex = SD.file_stem(root, cid, SD.offer(root, cid)[0], 1) if cid else ""
    return ("<details style='margin-top:26px'><summary style='cursor:pointer;font-weight:600'>Advanced</summary>"
            "<h3>Names of the files you send</h3><p class=by style='max-width:760px'>What the attachments are called when you use Send to… in Layout. "
            "These words are filled in: {title}, {round}, {author}, {date}, {project}. Leave it empty for the usual name.</p>"
            f"<p><input type=text id=sname style='width:340px;max-width:100%' aria-label='Name of the files you send' placeholder='{S.e(SD.NAME)}' "
            f"value='{S.e(P.config(root).get('send-name') or '')}'> <button type=button class=alt id=snameb>Save</button> <span class=by id=snamem role=status>{S.e('For example: ' + ex + '.docx') if ex else ''}</span></p>"
            f"<script>document.getElementById('snameb').onclick=async()=>{{const m=document.getElementById('snamem');let j;try{{j=await (await fetch('/settings/send-name?v='+encodeURIComponent({json.dumps(v['name'])}),"
            f"{{method:'POST',body:new URLSearchParams({{token:{json.dumps(S.TOKEN)},format:document.getElementById('sname').value}})}})).json()}}catch(e){{j={{error:'Not saved'}}}}"
            "m.textContent=j.ok?'Saved.'+(j.example?' For example: '+j.example+'.docx':''):j.error}</script></details>")


def save_send_name(S, v, form: dict) -> dict:
    import facing as FC
    import paths as P
    import send as SD
    root = Path(v["path"])
    fmt = " ".join((form.get("format") or [""])[0].split())
    bad = [w for w in re.findall(r"\{([^}]*)\}", fmt) if w not in SD.NAME_WORDS]
    if bad:
        return {"ok": False, "error": f"“{{{bad[0]}}}” is not one of the words that are filled in"}
    if re.search(r'[#/\\:"\']', fmt):
        return {"ok": False, "error": "A file name cannot have / \\ : # or quotation marks in it"}
    if fmt and not re.search(r"\{(title|author|project)\}", fmt):
        return {"ok": False, "error": "Use {title}, {author} or {project}, so the files can be told apart"}
    if fmt or "send-name" in P.config(root):
        FC.set_yaml_key(root, "send-name", json.dumps(fmt, ensure_ascii=False))
    cid = P.PAPER_ID if P.is_paper(root) else next((p.stem for p in P.chapter_files(root) if not p.name.startswith("_")), "")
    return {"ok": True, "example": SD.file_stem(root, cid, SD.offer(root, cid)[0], 1, fmt or SD.NAME) if cid else ""}


def settings_page(S, v, notice: str = "") -> bytes:
    root = Path(v["path"])
    st = X._styles(S, root)
    cur = st["current"]
    q = "?v=" + S.e(v["name"])
    rows = []
    for c in st["styles"]:
        usable = c["class"] == "in-text" and not c["dependent"]
        why = "" if usable else f"<span class=by>{'dependent style' if c['dependent'] else c['class'] + ' class — not supported by the pipeline'}</span>"
        act = ("<b>in use</b>" if c["file"] == cur else
               (f"<form method=post action='/settings/csl{q}' style='margin:0'><input type=hidden name=token value='{S.TOKEN}'>"
                f"<input type=hidden name=file value='{S.e(c['file'])}'><button class=alt>Use this</button></form>" if usable else why))
        where = "comes with the app" if c.get("shelf") else c["file"]
        rows.append(f"<tr><td><b>{S.e(c['title'])}</b><div class=by>{S.e(where)} · {S.e(c['class'])}</div></td><td>{act}</td></tr>")
    import paths as P
    cfgjs = f"<script src='/static/bibedit.js'></script><script src='/static/details.js'></script><script>Details.config({{v:{json.dumps(v['name'])},token:{json.dumps(S.TOKEN)}}});"
    if P.is_paper(root):
        this = ("<h2>This project: the paper</h2><p class=by style='max-width:760px'>Title, authors, abstract, keywords and status are the paper's own details, "
                "at the top of <span class=mono>paper.md</span>.</p><p><button type=button class=alt onclick=\"Details.chapter('paper')\">Edit the paper's details…</button></p>"
                + cfgjs + "</script>"
                "<h3 style='margin-top:22px'>Grow it into a volume</h3><p class=by style='max-width:760px'>When the paper becomes the first chapter of a collection: "
                "<span class=mono>paper.md</span> moves to <span class=mono>chapters/</span>, its bibliography becomes the volume's "
                "(<span class=mono>bib/volume.bib</span>), and a chapter list is made, to which you then add chapters on the Overview. "
                "The history of each file comes along. Nothing is shared until you sync.</p>"
                f"<form method=post action='/volumes/to-volume' target=_top onsubmit=\"return ask2(this,'Turn this paper into a volume, with the paper as its first chapter?')\">"
                f"<input type=hidden name=token value='{S.TOKEN}'><input type=hidden name=folder value='{S.e(str(root))}'><button class=alt>Turn into a volume…</button></form>")
    else:
        this = ("<h2>This project: the volume</h2><p class=by style='max-width:760px'>Title, subtitle, editors and publisher, and the names in project.yaml. Only the lines you change are rewritten; comments and layout stay as they are.</p>"
                "<div id=volmeta style='max-width:760px'></div>" + cfgjs + "Details.volume(document.getElementById('volmeta'))</script>")
    body = (f"<h1>{'Paper' if P.is_paper(root) else 'Project'} settings</h1>{notice}<p class=by>For this project only. Your name, reference libraries and the "
            "citation styles every project can use are in the <a href='#' onclick=\"(parent.sheet||function(u){location.href=u})('/app-settings');return false\">app settings</a>"
            ".</p>" + f"<p class=by>Folder: <span class=mono>{S.e(str(root))}</span>{' · branch ' + S.e(v['branch']) if v.get('branch') else ''}</p>"
            + this + _look_html(S, root) + __import__('remotes').settings_html(S, root) + github_html(S, v, v.get("remote") or "") +
            "<h2>Citation style</h2>"
            "<p class=by style='max-width:760px'>The style every export, the entry preview and the hover cards use. It is saved in <span class=mono>project.yaml</span> and the "
            "pandoc defaults in <span class=mono>style/defaults/</span>, which are tracked in Git, so everyone who syncs builds the same output. "
            "One export can use another style: in Layout, under Text.</p>"
            f"<table class=stl><tbody>{''.join(rows)}</tbody></table>"
            "<h3 style='margin-top:22px'>Add a style to this project</h3>"
            f"<form method=post action='/settings/csl-fetch{q}' class=row><input type=hidden name=token value='{S.TOKEN}'>"
            "<input type=text name=ident placeholder='style id, e.g. apa or chicago-author-date' required>"
            "<button class=alt>Download</button></form>"
            "<p class=by>Styles come from the <a href='https://www.zotero.org/styles' target=_blank>Zotero style repository</a>; the id is the last part of a style's address. "
            "After changing the style, build one chapter and check the footnotes and bibliography before relying on it: the app's filters were tuned on the Harvard style.</p>"
            + __import__('libraries').settings_html(S, root, "project") + _advanced_html(S, v, root))
    return page(S, v, "Settings", body, "settings")


def app_settings_page(S, v, notice: str = "") -> bytes:
    """The app's own settings, for every project on this computer: who you are, reference libraries, the citation styles
    every project can pick from. A window of its own in the Mac app (⌘,), a dialog over the page in the browser."""
    root = Path(v["path"]) if v else None
    q = ("?v=" + S.e(v["name"])) if v else ""
    r = S.run_script(root or Path.home(), ["scripts/common/csl.py", "shelf"])
    try:
        styles = json.loads(r.stdout)
    except ValueError:
        styles = []
    rows = "".join(f"<tr><td><b>{S.e(c['title'])}</b><div class=by>{'added by you' if c.get('own') else 'comes with the app'} · {S.e(c['class'])}</div></td></tr>"
                   for c in styles)
    body = (f"<h1>App settings</h1>{notice}<p class=by style='max-width:760px'>For every project on this computer. "
            "What belongs to one project (its citation style, details, look, libraries and sharing) is in that project’s settings.</p>"
            + prefs_html(S)
            + "<h2>Citation styles for every project</h2><p class=by style='max-width:760px'>Author-date styles used in the humanities come with the app; "
            "any project can switch to one in its own settings, which copies the style into the project so it builds the same for everyone who syncs it.</p>"
            f"<table class=stl><tbody>{rows}</tbody></table>"
            "<h3 style='margin-top:22px'>Add a style for every project</h3>"
            f"<form method=post action='/app-settings/csl-fetch{q}' class=row><input type=hidden name=token value='{S.TOKEN}'>"
            "<input type=text name=ident placeholder='style id, e.g. apa or chicago-author-date' required>"
            "<button class=alt>Download</button></form>"
            "<p class=by>Styles come from the <a href='https://www.zotero.org/styles' target=_blank>Zotero style repository</a>; the id is the last part of a style's address. "
            "Note styles (citations as footnotes) are not supported yet: the footnotes are written by hand and the citations sit inside them.</p>"
            + __import__('libraries').settings_html(S, root, "all")
            + "<h2>About</h2>" + __import__('wording').license_html())
    return app_page(S, v, "App settings", "general", body)


def fetch_shelf_csl(S, v, form) -> bytes:
    r = S.run_script(Path(v["path"]) if v else Path.home(), ["scripts/common/csl.py", "fetch", (form.get("ident") or [""])[0], "--shelf"], timeout=60)
    try:
        j = json.loads(r.stdout)
    except ValueError:
        j = {"ok": False, "error": (r.stderr or r.stdout).strip()[-300:]}
    note = (f"<p class=ok>Added <b>{S.e(j.get('title'))}</b> for every project.</p>" if j.get("ok") else f"<p class=warn>{S.e(j.get('error'))}</p>")
    return app_settings_page(S, v, note)


def apply_csl(S, v, form) -> bytes:
    r = S.run_script(Path(v["path"]), ["scripts/common/csl.py", "apply", (form.get("file") or [""])[0]])
    try:
        j = json.loads(r.stdout)
    except ValueError:
        j = {"ok": False, "error": (r.stderr or r.stdout).strip()[-300:]}
    note = (f"<p class=ok>Now using <b>{S.e(j.get('title'))}</b> (updated {S.e(', '.join(j.get('updated', [])) or 'project.yaml')}). "
            "It is a change to tracked files: sync when you are happy with it.</p>") if j.get("ok") else f"<p class=warn>{S.e(j.get('error'))}</p>"
    return settings_page(S, v, note)


def fetch_csl(S, v, form) -> bytes:
    r = S.run_script(Path(v["path"]), ["scripts/common/csl.py", "fetch", (form.get("ident") or [""])[0]], timeout=60)
    try:
        j = json.loads(r.stdout)
    except ValueError:
        j = {"ok": False, "error": (r.stderr or r.stdout).strip()[-300:]}
    note = (f"<p class=ok>Added <b>{S.e(j.get('title'))}</b> ({S.e(j.get('class'))} class).</p>" if j.get("ok") else f"<p class=warn>{S.e(j.get('error'))}</p>")
    return settings_page(S, v, note)
