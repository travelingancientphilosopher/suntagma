"""webpages.py --- the web version's own pages: sign in, accept an invitation, your projects, accounts (admins).

Plain HTML in the app's colors; the forms post to webmode.py. Standard library only.
"""
from __future__ import annotations

import html
import json
import time

import wording as WD

CSS = """
:root{--ac:#1F5C73;--fg:#1B1F23;--mut:#5B636B;--line:#E4DFD5;--bg:#FCFBF8;--card:#fff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,'Inter',system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:40px 24px 64px}main.narrow{max-width:400px;padding-top:12vh}
h1{font:600 26px/1.2 'Source Serif 4',Georgia,serif;margin:0 0 6px}h2{font:600 17px/1.3 -apple-system,system-ui,sans-serif;margin:30px 0 10px}
.sub{color:var(--mut);margin:0 0 22px}a{color:var(--ac)}
label{display:block;font-size:13px;font-weight:600;color:var(--mut);margin:14px 0 4px}
input[type=text],input[type=password],input[type=email],input[type=url]{font:inherit;width:100%;padding:8px 10px;border:1px solid #CFC8B8;border-radius:8px;background:#fff}
button,.btn{font:inherit;font-weight:600;padding:8px 15px;border-radius:8px;border:0;background:var(--ac);color:#fff;cursor:pointer;text-decoration:none;display:inline-block}
button.alt,.btn.alt{background:#fff;color:var(--ac);border:1px solid var(--ac)}button.danger{background:#fff;color:#A33B0E;border:1px solid #A33B0E}
button:hover,.btn:hover{filter:brightness(.93)}button.small,.btn.small{font-size:13px;padding:4px 10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:0 0 14px}
.err{background:#FBE6DA;color:#7A3410;padding:9px 12px;border-radius:8px;margin:12px 0}
.ok{background:#DDEEDD;color:#1B4F26;padding:9px 12px;border-radius:8px;margin:12px 0}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.grow{flex:1}
.by{color:var(--mut);font-size:13px}.mono{font-family:ui-monospace,Menlo,monospace;font-size:13px;word-break:break-all}
.chip{font-size:12.5px;font-weight:600;padding:2px 9px;border-radius:999px;white-space:nowrap}
.saved{background:#DDEEDD;color:#1B4F26}.unsaved{background:#FBF0D3;color:#6B4E08}
table{width:100%;border-collapse:collapse}td,th{padding:9px 8px;border-bottom:1px solid #EFEBE2;text-align:left;vertical-align:middle}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--mut)}tr:last-child td{border-bottom:0}
details summary{cursor:pointer;color:var(--ac);font-size:14px;margin-top:10px}
.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:26px;font-size:14px}.top form{display:inline}
.top a,.top button.link{margin-left:14px}button.link{background:none;border:0;color:var(--ac);padding:0;font-weight:400;font-size:14px}
.drop{border:2px dashed #CFC8B8;border-radius:12px;padding:22px;text-align:center;color:var(--mut)}.drop.on{border-color:var(--ac);background:#EAF2F5}
"""


def e(s) -> str:
    return html.escape(str(s if s is not None else ""))


def doc(title: str, body: str, narrow: bool = False) -> bytes:
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{e(title)} · {WD.APP}</title><style>{CSS}</style><main{' class=narrow' if narrow else ''}>{body}</main>{ASK_JS}").encode("utf-8")


def remove_btn(name: str) -> str:
    ask = f"Remove {name}? Their copies on the server are deleted too; their own storage is not touched."
    return f"<button class='small danger' name=act value=remove data-ask=\"{e(ask)}\">Remove</button>"


# A form or button with data-ask asks first, in a small dialog of the page's own (the browser's own confirm dialog is not used in the app)
ASK_JS = """<dialog id=ask style="border:1px solid #DCD6CA;border-radius:12px;padding:20px 22px;max-width:420px;font:15px/1.5 -apple-system,system-ui,sans-serif">
<p id=askt style="margin:0 0 16px"></p><div style="display:flex;gap:8px;justify-content:flex-end"><button class=alt type=button id=askn>Cancel</button><button type=button id=asky>OK</button></div></dialog>
<script>if(top!==self){document.documentElement.classList.add('inapp');      /* over the app (its settings window): no page links; opening goes to the app itself */
 addEventListener('DOMContentLoaded',()=>document.querySelectorAll('a[href^="/workspace"],a[href^="/new"]').forEach(a=>a.target='_top'))}</script>
<style>.inapp .top{display:none}.inapp main{padding-top:8px}</style>
<script>document.addEventListener('submit',ev=>{const f=ev.target,b=ev.submitter,q=(b&&b.dataset.ask)||f.dataset.ask;if(!q||f.__ok)return;ev.preventDefault();
const d=document.getElementById('ask');document.getElementById('askt').textContent=q;d.showModal();
document.getElementById('askn').onclick=()=>d.close();document.getElementById('asky').onclick=()=>{d.close();f.__ok=1;f.requestSubmit(b||undefined)}},true)</script>"""


def when(t: float) -> str:
    if not t:
        return "never"
    return time.strftime("%d %b %Y", time.localtime(t)).lstrip("0")


def top(user: str, full: str, admin: bool, here: str) -> str:
    links = [("/workspace", "Open the app"), ("/webmode/projects", "Your projects"), ("/app-settings", "Settings")]
    if admin:
        links.append(("/webmode/accounts", "Accounts"))
    nav = "".join(f"<a href='{h}'>{e(t)}</a>" for h, t in links if h != here)
    return (f"<div class=top><span class=by>Signed in as <b>{e(full or user)}</b></span><span>{nav}"
            f"<form method=post action=/logout><button class=link>Sign out</button></form></span></div>")


# --------------------------------------------------------------------------------------------------------- sign in
def login(next_: str = "/workspace", error: str = "", name: str = "", bye: bool = False) -> bytes:
    if bye:
        return doc("Signed out", """<h1>You're signed out of %s</h1><p class=sub>You can close this tab. What you typed is in your copy on the server; Sync or Download .zip keeps it in your own storage.</p>
<p><a class=btn href=/login>Sign in again</a></p><script>try{window.close()}catch(e){}</script>""" % WD.APP, narrow=True)
    return doc("Sign in", f"""<h1>Sign in to {WD.APP}</h1><p class=sub>Your books and papers, in the browser.</p>
{f"<div class=err>{e(error)}</div>" if error else ""}
<form method=post action=/login><input type=hidden name=next value="{e(next_)}">
<label for=n>User name</label><input type=text id=n name=name value="{e(name)}" autocomplete=username autofocus required>
<label for=p>Password</label><input type=password id=p name=password autocomplete=current-password required>
<p><button>Sign in</button></p></form>
<p class=by>Forgotten your password, or no account yet? Ask whoever runs this site for a link.</p>""", narrow=True)


def first_account(error: str = "", name: str = "", full: str = "") -> bytes:
    return doc("First account", f"""<h1>Make the first account</h1><p class=sub>It will be the admin: it can invite others
and manage accounts. Only someone on this computer sees this page.</p>{f"<div class=err>{e(error)}</div>" if error else ""}
<form method=post action=/first-account>
<label for=f>Your name</label><input type=text id=f name=full value="{e(full)}" autocomplete=name>
<label for=n>User name</label><input type=text id=n name=name value="{e(name)}" autocomplete=username required pattern='[A-Za-z0-9][A-Za-z0-9_.@\\-]*'>
<label for=p>Password <span class=by>(at least 10 characters)</span></label><input type=password id=p name=password autocomplete=new-password minlength=10 required>
<label for=a>The same again</label><input type=password id=a name=again autocomplete=new-password minlength=10 required>
<p><button>Make the account</button></p></form>""", narrow=True)


def closed() -> bytes:
    return doc("Closed", """<h1>You can close this tab</h1><p class=sub>The app keeps running here; open it again whenever you like.</p>
<p><a class=btn href=/workspace>Back to the app</a></p><script>try{window.close()}catch(e){}</script>""", narrow=True)


def invite(code: str, info: dict | None, error: str = "", name: str = "", suggest: str = "") -> bytes:
    if not info:
        return doc("Link expired", "<h1>This link no longer works</h1><p class=sub>It has expired or was already used. "
                   "Ask whoever sent it for a new one.</p><p><a href=/login>Sign in</a></p>", narrow=True)
    reset = info.get("kind") == "reset"
    who = info.get("full") or info.get("user") or ""
    head = (f"<h1>A new password</h1><p class=sub>For the account <b>{e(info.get('user'))}</b>.</p>" if reset else
            f"<h1>Welcome to {WD.APP}{(', ' + e(who)) if who else ''}</h1><p class=sub>Choose a user name and a password, and you're in.</p>"
            "<p class=by>Your projects stay in your own storage (Codeberg, GitHub, or a .zip you keep); the server only holds "
            "working copies, and deletes them after some days without use.</p>")
    namef = "" if reset else (f"<label for=n>User name</label><input type=text id=n name=name value=\"{e(name or suggest)}\" "
                              f"autocomplete=username required pattern='[A-Za-z0-9][A-Za-z0-9_.@\\-]*'>")
    return doc("Set your password", f"""{head}{f"<div class=err>{e(error)}</div>" if error else ""}
<form method=post action="/invite/{e(code)}">{namef}
<label for=p>Password <span class=by>(at least 10 characters)</span></label><input type=password id=p name=password autocomplete=new-password minlength=10 required>
<label for=a>The same again</label><input type=password id=a name=again autocomplete=new-password minlength=10 required>
<p><button>{'Set the password' if reset else 'Make my account'}</button></p></form>""", narrow=True)


# ------------------------------------------------------------------------------------------------------- projects
def tools_button(r: dict, token: str) -> str:
    """"Include build tools", for a project that has none of its own yet (r["tools"]: own, app, or "" when it cannot)."""
    if r.get("tools") != "app":
        return ""
    ask = (f"Copy the app's build tools into {r['name']}? You can then build it with make on a computer without the app. "
           "From then on the project uses this copy, and no longer gets the app's fixes to the tools.")
    return f"""
<form method=post action=/webmode/projects/tools data-ask="{e(ask)}">
<input type=hidden name=token value="{e(token)}"><input type=hidden name=name value="{e(r['name'])}"><button class='small alt' title="So that make can build it on a computer without the app">Include build tools</button></form>"""


def notice(token: str, keep: float, keep_max: float) -> str:
    """Shown once, on a person's first visit: the server is not where their projects are kept."""
    return f"""<div class=card style='border-color:#E3C77A;background:#FFFBEE'><b>Before you start: the server is not your storage</b>
<ul style='margin:8px 0 12px;padding-left:20px'>
<li>The server keeps a <b>temporary working copy</b> of each project while you use it.</li>
<li>Keep your work in <b>your own storage</b>: connect the project to Codeberg or GitHub and press <b>Sync</b>, or <b>Download .zip</b> and keep the file on your computer, in Dropbox or wherever you like.</li>
<li>A copy that is saved in your storage is <b>deleted after {keep:g} days</b> without use. A copy with unsaved work is kept longer, but <b>deleted after {keep_max:g} days</b> without use all the same.</li>
<li>The dot by Sync is yellow while something is not saved in your storage yet.</li></ul>
<form method=post action=/webmode/noticed><input type=hidden name=token value="{e(token)}"><button>Got it</button></form></div>"""


def projects(user: str, full: str, admin: bool, token: str, rows: list[dict], msg: str = "", error: str = "",
             keep: float = 7, keep_max: float = 30, first: bool = False) -> bytes:
    items = []
    for r in rows:
        d = r["state"]
        where = (f"<a href='{e(d['web'])}' target=_blank rel=noopener>{e(d['remote'])}</a>" if d.get("web") else e(d.get("remote"))) \
            if d.get("remote") else ("a .zip on your computer" if d.get("source") == "zip" else "")
        chip = ("<span class='chip saved'>Saved in your storage</span>" if d["saved"]
                else f"<span class='chip unsaved'>{e(d['why'])}</span>")
        gone = (f"Deleted from the server on {when(d['deleted_after'])} if not used before then."
                if d.get("temporary") else "Kept on the server (outside the temporary area).")
        items.append(f"""<div class=card><div class=row><div class=grow><b>{e(r['name'])}</b>
<div class=by>{('Kept in ' + where + ' · ') if where else ''}{gone}{' Has its own build tools.' if r.get('tools') == 'own' else ''}</div></div>{chip}</div>
<div class=row style='margin-top:12px'><a class='btn small' href="/workspace?v={e(r['q'])}">Open</a>
<a class='btn small alt' href="/webmode/zip?v={e(r['q'])}">Download .zip</a>{tools_button(r, token)}
<form method=post action=/webmode/projects/remove data-ask="{e(('This copy has work that is not in your storage yet. ' if not d['saved'] else '') + 'Delete it from the server?')}">
<input type=hidden name=token value="{e(token)}"><input type=hidden name=name value="{e(r['name'])}"><button class='small danger'>Delete from the server</button></form></div></div>""")
    listing = "".join(items) or "<p class=by>No projects on the server yet. Bring one in below.</p>"
    return doc("Your projects", f"""{top(user, full, admin, '/webmode/projects')}
<h1>Your projects</h1><p class=sub>The server keeps a working copy while you use it; your projects live in your own storage.
A copy that is saved there is deleted after {keep:g} days unused, any copy after {keep_max:g}.</p>
{f"<div class=ok>{e(msg)}</div>" if msg else ""}{f"<div class=err>{e(error)}</div>" if error else ""}{notice(token, keep, keep_max) if first else ""}
{listing}
<h2>Bring a project in</h2>
<div class=card><b>From Codeberg, GitHub or another Git server</b>
<p class=by>Sync then saves your work back there, with every version kept.</p>
<form method=post action=/webmode/projects/clone target=_top><input type=hidden name=token value="{e(token)}">
<label for=u>The project's address</label><input type=url id=u name=url placeholder="https://codeberg.org/you/your-book.git" required>
<details><summary>A private project: your user name and access token</summary>
<label for=l>User name there</label><input type=text id=l name=login autocomplete=off>
<label for=t>Access token <span class=by>(Codeberg: Settings → Applications; GitHub: Settings → Developer settings → Tokens). Kept for your account only.</span></label>
<input type=password id=t name=secret autocomplete=off></details>
<p><button>Copy it here</button></p></form></div>
<div class=card><b>From a .zip</b>
<p class=by>A project folder you keep on your computer, in Dropbox or anywhere. "Download .zip" gives it back with your changes.</p>
<div class=drop id=drop>Drop a .zip here, or <label style='display:inline;color:var(--ac);text-decoration:underline;cursor:pointer;font-size:15px;font-weight:400'>choose one<input type=file id=zf accept=.zip hidden></label></div>
<p class=by id=zmsg></p></div>
<div class=card><b>Start a new one</b><p class=by>A paper, an edited volume or a translation, made on the server. Download it as a .zip, or share it to Codeberg or GitHub from the app, to keep it.</p>
<a class='btn alt' href=/new>New project…</a></div>
<script>
const T={json.dumps(token)},D=document.getElementById('drop'),M=document.getElementById('zmsg');
async function up(f){{if(!f)return;if(!/\\.zip$/i.test(f.name)){{M.textContent='That is not a .zip file.';return}}
 M.textContent='Opening '+f.name+'…';
 try{{const r=await fetch('/webmode/projects/zip?name='+encodeURIComponent(f.name),{{method:'POST',headers:{{'X-Token':T}},body:f}});const j=await r.json();
  if(j.ok)top.location.href=j.go;else M.textContent=j.error||'It could not be opened.'}}catch(x){{M.textContent='The upload failed.'}}}}
document.getElementById('zf').onchange=ev=>up(ev.target.files[0]);
D.ondragover=ev=>{{ev.preventDefault();D.classList.add('on')}};D.ondragleave=()=>D.classList.remove('on');
D.ondrop=ev=>{{ev.preventDefault();D.classList.remove('on');up(ev.dataTransfer.files[0])}};
</script>""")


# ------------------------------------------------------------------------------------------------------- accounts
def accounts(user: str, full: str, token: str, users: dict, pending: list[dict], link: str = "", link_for: str = "",
             msg: str = "", error: str = "") -> bytes:
    rows = []
    for name, u in sorted(users.items(), key=lambda x: x[0].lower()):
        me = name == user
        rows.append(f"""<tr><td><b>{e(u.get('full') or name)}</b><div class=by>{e(name)}{(' · ' + e(u['email'])) if u.get('email') else ''}</div></td>
<td class=by>{when(u.get('last', 0))}</td><td>{'Admin' if u.get('admin') else ''}</td><td style='text-align:right;white-space:nowrap'>
<form method=post action=/webmode/accounts/act style='display:inline'><input type=hidden name=token value="{e(token)}"><input type=hidden name=name value="{e(name)}">
<button class='small alt' name=act value=reset>New password link</button>
{'' if me else f"<button class='small alt' name=act value={'unadmin' if u.get('admin') else 'admin'}>{'Not admin' if u.get('admin') else 'Make admin'}</button>"}
{'' if me else remove_btn(name)}
</form></td></tr>""")
    inv = "".join(f"""<tr><td>{e(i.get('full') or i.get('user') or '—')}<div class=by>{e(i.get('email', ''))}</div></td>
<td class=by>{'New password' if i.get('kind') == 'reset' else 'Invitation' + (' (admin)' if i.get('admin') else '')}</td>
<td class=by>until {when(i.get('expires', 0))}</td><td style='text-align:right'><form method=post action=/webmode/accounts/act>
<input type=hidden name=token value="{e(token)}"><input type=hidden name=id value="{e(i['id'])}"><button class='small alt' name=act value=revoke>Cancel</button></form></td></tr>"""
                  for i in pending)
    shown = (f"""<div class=ok>{e(msg or 'Here is the link.')} Send it yourself, by email or a message; it works once, for 7 days.
<div class=row style='margin-top:8px'><span class='mono grow' id=lnk>{e(link)}</span>
<button class=small type=button onclick="navigator.clipboard.writeText(document.getElementById('lnk').textContent).then(()=>this.textContent='Copied')">Copy</button>
{f"<a class='btn small alt' href='mailto:{e(link_for)}?subject={e('Your account')}&body={e(link)}'>Email it</a>" if link_for else ''}</div></div>""" if link else
             (f"<div class=ok>{e(msg)}</div>" if msg else ""))
    return doc("Accounts", f"""{top(user, full, True, '/webmode/accounts')}
<h1>Accounts</h1><p class=sub>Who can sign in. Each person sees only the projects they bring in themselves.</p>
{shown}{f"<div class=err>{e(error)}</div>" if error else ""}
<div class=card><b>Invite someone</b>
<form method=post action=/webmode/accounts/act><input type=hidden name=token value="{e(token)}"><input type=hidden name=act value=invite>
<div class=row><div class=grow><label for=f>Name</label><input type=text id=f name=full required></div>
<div class=grow><label for=m>Email <span class=by>(optional)</span></label><input type=email id=m name=email></div></div>
<label style='font-weight:400;color:var(--fg)'><input type=checkbox name=admin value=1> Can manage accounts (admin)</label>
<p><button>Make an invitation link</button></p></form></div>
<h2>People</h2><div class=card><table><tr><th>Name</th><th>Last signed in</th><th></th><th></th></tr>{''.join(rows)}</table></div>
{f"<h2>Open links</h2><div class=card><table>{inv}</table></div>" if inv else ''}""")
