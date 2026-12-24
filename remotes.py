"""remotes.py --- where the shared copy of a project lives, when it is not GitHub (github.py does GitHub's sign-in).

A "remote" is a copy of the project's history on a server. Everyone who works on the project keeps a full copy on
their own computer and, with Sync, sends their saved changes there and brings in the others'. Any Git server works:
Codeberg (a non-profit in Berlin running the open-source Forgejo), GitLab.com, a university's own GitLab, Forgejo or
Gitea. They have no common sign-in the app could use, so the person makes the empty repository on the site, pastes
its address here, and gives a user name and an access token (or password) once; Git keeps them in the Mac's keychain
(the `osxkeychain` credential helper; on other systems whatever helper is set up).

Routes (server.py):  GET /remote/state   POST /remote/connect   POST /remote/forget
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

SERVICES = {
    "codeberg": {"name": "Codeberg", "host": "codeberg.org", "signup": "https://codeberg.org/user/sign_up",
                 "new": "https://codeberg.org/repo/create", "token": "https://codeberg.org/user/settings/applications",
                 "about": "A non-profit association in Berlin; free, open source (Forgejo), servers in the EU.",
                 "token_how": "Settings → Applications → Generate new token, with read and write access to repositories."},
    "gitlab": {"name": "GitLab.com", "host": "gitlab.com", "signup": "https://gitlab.com/users/sign_up",
               "new": "https://gitlab.com/projects/new#blank_project", "token": "https://gitlab.com/-/user_settings/personal_access_tokens",
               "about": "A company-run service; the software itself is open source and many universities run their own.",
               "token_how": "Preferences → Access tokens → Add new token, with the read_repository and write_repository scopes."},
    "other": {"name": "Another server", "host": "", "signup": "", "new": "", "token": "",
              "about": "Your university’s GitLab, Forgejo or Gitea, or any Git server you can reach.",
              "token_how": "Usually under your account’s settings, as “access tokens” or “applications”."},
}
GOOD = re.compile(r"^(https://[^\s/]+/\S+|ssh://\S+|git@[^\s:]+:\S+|file:///\S+)$")


def _git(root: Path, args: list[str], inp: str | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    env = None
    if inp is None:
        import os
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")          # never wait for a password typed in a terminal
    return subprocess.run(["git", *args], cwd=root, input=inp, capture_output=True, text=True, timeout=timeout, env=env)


def service_of(url: str) -> str:
    host = (urlparse(url).hostname or (url.split("@", 1)[-1].split(":", 1)[0] if url.startswith("git@") else "")).lower()
    for k, s in SERVICES.items():
        if s["host"] and host == s["host"]:
            return k
    return "github" if host == "github.com" else ("other" if host else "")


def host_of(url: str) -> str:
    return (urlparse(url).hostname or (url.split("@", 1)[-1].split(":", 1)[0] if url.startswith("git@") else "")).lower()


def web_address(url: str) -> str:
    """The page of the repository in a browser, from its Git address."""
    if url.startswith("git@"):
        h, path = url[4:].split(":", 1)
        url = f"https://{h}/{path}"
    url = re.sub(r"^ssh://([^/:]+@)?([^/:]+)(?::\d+)?", r"https://\2", url)
    url = re.sub(r"^(https?://)[^/@]+@", r"\1", url)               # a login saved in the address never goes in a link
    return re.sub(r"\.git$", "", url.rstrip("/"))


def web_link(root: Path) -> dict:
    """{url, name} of the shared copy's page in a browser; empty when there is none (no shared copy, or a folder on a disk)."""
    r = _git(Path(root), ["remote", "get-url", "origin"])
    url = r.stdout.strip() if r.returncode == 0 else ""
    web = web_address(url) if url else ""
    if not re.match(r"https?://[^/]+/.", web):
        return {"url": "", "name": ""}
    s = service_of(url)
    return {"url": web, "name": "GitHub" if s == "github" else SERVICES.get(s, {}).get("name") if s != "other" else host_of(web)}


def normalize(url: str) -> str:
    url = url.strip()
    if url.startswith("https://") and not url.endswith(".git") and "/" in url[8:]:
        url = url.rstrip("/") + ".git"
    return url


def state(root: Path) -> dict:
    root = Path(root)
    if not (root / ".git").exists():
        return {"history": False, "url": "", "service": ""}
    r = _git(root, ["remote", "get-url", "origin"])
    url = r.stdout.strip() if r.returncode == 0 else ""
    return {"history": True, "url": url, "service": service_of(url) if url else "", "web": web_address(url) if url else "",
            "host": host_of(url) if url else ""}


def _store(root: Path, url: str, user: str, token: str) -> None:
    """Git keeps the user name and token for this server (on a Mac, in the keychain)."""
    if not (user and token) or not url.startswith("https://"):
        return
    if not _git(root, ["config", "--get", "credential.helper"]).stdout.strip() and sys.platform == "darwin":
        _git(root, ["config", "credential.helper", "osxkeychain"])
    u = urlparse(url)
    _git(root, ["credential", "approve"], inp=f"protocol=https\nhost={u.hostname}\nusername={user}\npassword={token}\n\n")


def _why(err: str) -> str:
    e = err.lower()
    if "authentication failed" in e or "could not read username" in e or "403" in e or "401" in e or "invalid credentials" in e:
        return "the server did not accept the user name and token. Check them (a token needs read and write access to repositories)."
    if "not found" in e or "does not appear to be a git repository" in e or "404" in e:
        return "there is no repository at that address. Make it on the site first, then copy its address from there."
    if "could not resolve host" in e or "network is unreachable" in e or "timed out" in e:
        return "the server could not be reached. Check the address and the internet connection."
    if "rejected" in e or "fetch first" in e:
        return "the repository on the server already has something in it. Use an empty one, or copy that one instead (New → Copy one a co-editor shared)."
    return (err.strip().splitlines() or ["no reason given"])[-1]


def connect(root: Path, url: str, user: str = "", token: str = "", push: bool = True) -> dict:
    """Points the project's shared copy at `url` (the `origin` remote), keeps the sign-in, checks it, and sends the
    first copy. The project needs its version history on."""
    root = Path(root)
    url = normalize(url)
    if not GOOD.match(url):
        return {"ok": False, "error": "that does not look like a repository address: it starts with https:// (or git@ for SSH)"}
    if not (root / ".git").exists():
        return {"ok": False, "error": "turn on version history first"}
    _store(root, url, user.strip(), token.strip())
    have = _git(root, ["remote", "get-url", "origin"]).returncode == 0
    _git(root, ["remote", "set-url" if have else "add", "origin", url])
    r = _git(root, ["ls-remote", "origin"], timeout=60)
    if r.returncode:
        return {"ok": False, "error": _why(r.stderr), "url": url}
    if not push:
        return {"ok": True, "url": url, "web": web_address(url)}
    if not _git(root, ["rev-parse", "--verify", "HEAD"]).stdout.strip():
        return {"ok": True, "url": url, "web": web_address(url), "note": "connected; nothing is saved yet to send"}
    br = _git(root, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() or "main"
    p = _git(root, ["push", "-u", "origin", br], timeout=180)
    if p.returncode:
        return {"ok": False, "error": "connected, but the first copy could not be sent: " + _why(p.stderr), "url": url}
    return {"ok": True, "url": url, "web": web_address(url)}


def forget(root: Path) -> dict:
    """Stops sharing from this computer (the copy on the server stays as it is)."""
    r = _git(Path(root), ["remote", "remove", "origin"])
    return {"ok": r.returncode == 0, "error": r.stderr.strip()}


# ------------------------------------------------------------------ explainer and form (Settings, New)
EXPLAIN = ("<p><b>What is a shared copy?</b> Your project lives on your computer, with its whole history. A shared copy "
           "(Git calls it a <i>remote</i>) is one more copy of that history on a website. With <b>Sync</b>, the app sends your saved "
           "changes there and brings in your co-authors’ or co-editors’; nobody’s work is overwritten, and every version can be got back.</p>"
           "<p><b>Which site?</b> Any that keeps Git repositories. <b>Codeberg</b> is a non-profit in Berlin with servers in the EU and "
           "open-source software; <b>GitHub</b> is the most widely used; many universities run their own <b>GitLab</b>. All are free for "
           "a private project. Your co-authors need an account on the same site, and you add them there.</p>"
           "<p><b>Do I need one?</b> No. Without it, everything works on this computer; you can add one at any time.</p>")


def form_html(S, root: Path | None, prefix: str = "rm") -> str:
    """The choice of site with its steps, and the address, user name and token fields."""
    e = S.e
    opts = "".join(f"<label class=rmopt><input type=radio name={prefix}svc value={k}{' checked' if k == 'codeberg' else ''}>"
                   f"<span><b>{e(s['name'])}</b><span>{e(s['about'])}</span></span></label>" for k, s in SERVICES.items())
    steps = {k: (f"<ol class=rmsteps><li>{'Make a free account: <a target=_blank href=' + repr(s['signup']) + '>sign up</a>.' if s['signup'] else 'Sign in to your server in the browser.'}</li>"
                 f"<li>Make a new, empty, <b>private</b> repository{': <a target=_blank href=' + repr(s['new']) + '>new repository</a>' if s['new'] else ' there'} "
                 "(leave “add a README” off), and copy its address (the one ending in <span class=mono>.git</span>).</li>"
                 f"<li>Make an access token{' (<a target=_blank href=' + repr(s['token']) + '>tokens page</a>)' if s['token'] else ''}: {e(s['token_how'])} "
                 "It works like a password the site gives only to this app.</li>"
                 "<li>Paste the address, your user name on the site and the token below.</li></ol>")
             for k, s in SERVICES.items()}
    return (f"<div class=rmform data-prefix={prefix}><div class=rmsvc>{opts}</div>"
            + "".join(f"<div class=rmhow data-svc={k}{'' if k == 'codeberg' else ' hidden'}>{v}</div>" for k, v in steps.items())
            + f"<label class=fld><span>Address of the repository</span><input type=text id={prefix}url placeholder='https://codeberg.org/your-name/project.git' autocomplete=off></label>"
            f"<label class=fld><span>Your user name on the site</span><input type=text id={prefix}user autocomplete=off></label>"
            f"<label class=fld><span>Access token (or password)</span><input type=password id={prefix}tok autocomplete=off></label>"
            "<p class=by>The token is kept in this computer’s keychain by Git, not in the project.</p></div>")


FORM_JS = r"""
document.addEventListener('click',e=>{const a=e.target.closest('.rmform a[target=_blank]');if(!a)return;e.preventDefault();fetch('/open-url?u='+encodeURIComponent(a.href))});
document.querySelectorAll('.rmform').forEach(f=>{const p=f.dataset.prefix;const set=()=>{const v=(f.querySelector('input[name='+p+'svc]:checked')||{}).value;
 f.querySelectorAll('.rmhow').forEach(h=>h.hidden=h.dataset.svc!==v);const u=f.querySelector('#'+p+'url');u.placeholder=v==='gitlab'?'https://gitlab.com/your-name/project.git':v==='other'?'https://git.your-university.edu/your-name/project.git':'https://codeberg.org/your-name/project.git'};
 f.querySelectorAll('input[name='+p+'svc]').forEach(r=>r.onchange=set);set()});
"""


def settings_html(S, root: Path) -> str:
    e = S.e
    st = state(root)
    if not st["history"]:
        now = ("<p style='max-width:760px'>Version history is off. Turned on, it saves versions of this project that you can go back to and compare, "
               "and the project can then be shared. It stays on this computer until you connect a shared copy.</p>"
               "<p><button type=button id=histgo>Turn on version history</button> <span id=histmsg class=by role=status></span></p>"
               "<script>document.getElementById('histgo').onclick=async function(){const b=this,m=document.getElementById('histmsg');b.disabled=true;m.textContent='Saving the first version…';"
               "let j;try{j=await (await fetch('/history/turn-on'+location.search,{method:'POST',body:new URLSearchParams({token:" + __import__('json').dumps(S.TOKEN) + "})})).json()}catch(x){j={error:'the app did not answer'}}"
               "if(j.ok){try{parent.refreshShell&&parent.refreshShell()}catch(x){}location.reload()}else{b.disabled=false;m.textContent='Not turned on: '+j.error}}</script>")
    elif st["url"]:
        name = SERVICES.get(st["service"], {}).get("name") or ("GitHub" if st["service"] == "github" else st["host"])
        now = (f"<p>The shared copy is on <b>{e(name)}</b>: <a target=_blank href='{e(st['web'])}'>{e(st['web'])}</a>. "
               "Sync sends and brings in changes there.</p>")
    else:
        now = "<p>Only on this computer: there is no shared copy yet.</p>"
    return ("<style>.rmform .rmopt{display:flex;gap:10px;align-items:flex-start;padding:6px 8px;border-radius:8px;cursor:pointer;max-width:680px}"
            ".rmform .rmopt span span{display:block;color:#5E656C;font-size:13px}.rmform .fld{display:flex;flex-direction:column;gap:4px;margin:0 0 10px;max-width:520px}"
            ".rmform .fld input{padding:7px 9px;border-radius:7px;border:1px solid #D6CFC0}.rmsteps{max-width:680px;color:#30363C;font-size:14px;font-weight:400}.rmsteps li{margin:3px 0}"
            ".rmexp,.sum2{max-width:760px}.rmexp summary,.sum2{cursor:pointer;color:#1F5C73;font-weight:600}.rmexp p{max-width:720px;font-size:14px}</style>"
            "<h2 id=sharing>Where the shared copy lives</h2>" + now +
            "<details class=rmexp><summary>What is a shared copy, and do I need one?</summary>" + EXPLAIN + "</details>"
            + ("<details style='margin-top:8px'" + ("" if st["url"] else " open") + "><summary class=sum2>"
               + ("Move it to another site, or connect a different one" if st["url"] else "Share it on Codeberg, GitLab or another site") + "</summary>"
               + form_html(S, root) +
               "<p><button type=button id=rmgo>Connect and send the first copy</button> <span id=rmmsg class=by></span></p>"
               "<p class=by>For GitHub, use the <a href='#github'>GitHub access</a> form below.</p></details>" if st["history"] else "")
            + "<script>" + FORM_JS + "(function(){const b=document.getElementById('rmgo');if(!b)return;b.onclick=async()=>{const m=document.getElementById('rmmsg');m.textContent='Connecting…';b.disabled=true;"
            "const d=new URLSearchParams({token:" + __import__('json').dumps(S.TOKEN) + ",url:document.getElementById('rmurl').value,user:document.getElementById('rmuser').value,tok:document.getElementById('rmtok').value});"
            "const j=await (await fetch('/remote/connect'+location.search,{method:'POST',body:d})).json();b.disabled=false;"
            "if(j.ok){m.textContent='Connected. The first copy is on the site: '+j.web;setTimeout(()=>location.reload(),1500)}else{m.textContent='Not connected: '+j.error}}})()</script>")


def turn_on_history(root: Path) -> dict:
    """The button in Project settings: version history for a project that has none, with everything in it as the first
    version. In a cloud folder the history itself is kept outside it. If it fails half-way, what it made is taken away."""
    import newproject as NP
    import paths as P
    import setupfolder as SF
    import volumes as VOLS
    root = Path(root)
    if (root / ".git").exists():
        return {"ok": True}
    name, email = SF._me()
    if not name:                                               # Git signs each version with it
        return {"ok": False, "error": "first fill in your name in App settings, General. Each saved version carries it."}
    apart = SF._in_cloud(root)
    kept = NP.HISTORY / (root.name + ".git")
    was_there = kept.exists()
    if not (root / ".gitignore").exists():                     # or the first version would hold the built files too
        text = {"paper": "/paper_reviewed.md"}.get(P.config(root).get("type"), "chapters/*_reviewed.md\ntext/*_reviewed.md")
        (root / ".gitignore").write_text(VOLS.GITIGNORE.format(reviewed=text), encoding="utf-8")
    try:
        NP.turn_on_history(root, name, email, separate=apart)
    except (RuntimeError, OSError) as ex:
        g = root / ".git"
        shutil.rmtree(g, ignore_errors=True) if g.is_dir() else g.unlink(missing_ok=True)
        if apart and not was_there:
            shutil.rmtree(kept, ignore_errors=True)
        return {"ok": False, "error": str(ex)}
    return {"ok": True}


def route_connect(S, v: dict, form: dict) -> dict:
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    try:
        return connect(Path(v["path"]), g("url"), g("user"), g("tok"))
    except (OSError, subprocess.TimeoutExpired) as ex:
        return {"ok": False, "error": str(ex)}


def store_global(url: str, user: str, token: str) -> bool:
    """Keeps a sign-in for a server before there is a project folder (copying a shared one), when Git has a
    credential helper set up (on a Mac it normally has: the keychain)."""
    import os
    u = urlparse(url)
    home = Path(os.path.expanduser("~"))
    if not subprocess.run(["git", "config", "--get", "credential.helper"], cwd=home, capture_output=True, text=True).stdout.strip():
        return False
    r = subprocess.run(["git", "credential", "approve"], cwd=home, input=f"protocol=https\nhost={u.hostname}\nusername={user}\npassword={token}\n\n",
                       capture_output=True, text=True)
    return r.returncode == 0
