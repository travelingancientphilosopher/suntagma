#!/usr/bin/env python3
"""webmode.py --- the same app, served to a browser over the network (a droplet, a Docker container) instead of to
the Mac it runs on.

    python3 webmode.py adduser admin --admin  # asks for a password; writes $VE_ACCOUNTS_FILE (default ~/accounts.json)
    python3 webmode.py invite --name 'Ann Smith' # prints a one-time link for a new account
    python3 webmode.py serve                     # listens on $VE_BIND:$VE_PORT (default 0.0.0.0:8765)
    python3 webmode.py check                     # pandoc, XeLaTeX, fonts, Git: what the builds will find

It runs server.py's own request handler unchanged and adds, around it, what a server on the internet needs and the
Mac app does not:

  - accounts (webaccounts.py): a sign-in page and a session cookie, admins who invite people with a one-time link
    (/webmode/accounts), new-password links, and a lock after repeated failures. Put it behind HTTPS (deploy/ does);
    it refuses to listen beyond this machine without accounts (VE_ALLOW_NO_LOGIN=1 overrides);
  - each person's own space (webspace.py): their own list of projects, Git tokens and settings, and folder paths kept
    inside it. Projects are temporary copies of what the person keeps in their own storage: copied in from a Git
    address or a .zip (/webmode/projects), saved back by Sync or "Download .zip", deleted when unused for a while;
  - the host check widened to the names in VE_HOSTS (server.py accepts only 127.0.0.1 and localhost);
  - web stand-ins for what only works on the Mac itself: the Open dialog for a file becomes a browser upload into the
    project's uploads/ folder; "Show in Finder" and "Open" download the built file instead; links open in a new tab;
    Quit, the app's self-update and tool installs are switched off (the server image has its tools already);
  - a name for each account on comments, suggestions and saved versions (who.py);
  - an access log on standard error (VE_ACCESS_LOG=0 turns it off).

Everything else (pages, Git sync with Codeberg/GitHub, uploads of returned Word files, downloads of builds) is the
app's own. Standard library only.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import tempfile
import time
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import appfolder as AF  # noqa: E402
import who as WHO  # noqa: E402

ITERATIONS = 240_000
MAX_UPLOAD = 300 * 1024 * 1024
OFF = {"/update/apply": "The web version is updated by rebuilding its Docker image on the server.",
       "/update/check": "The web version is updated by rebuilding its Docker image on the server.",
       "/setup/install": "The server image comes with its tools; nothing is installed from the page."}
RAW = {"/import/upload", "/facing/upload", "/send/tracked", "/new/upload", "/webmode/upload", "/webmode/projects/zip"}   # a file as the body
DOWNLOAD_INSTEAD = ("/reveal", "/send/reveal", "/layout/open")


def hosts() -> set[str]:
    return {"127.0.0.1", "localhost"} | {h.strip().lower() for h in os.environ.get("VE_HOSTS", "").split(",") if h.strip()}


# ---------------------------------------------------------------------------------------------------------- accounts
from webaccounts import Accounts, check_password, hash_password  # noqa: E402,F401  (kept here for older callers)
import webaccounts as WA
import wording as WD  # noqa: E402
import webpages as WP  # noqa: E402
import webspace as WS  # noqa: E402

COOKIE = "ve_session"
PUBLIC = ("/webmode/health", "/webmode/web.js", "/login", "/favicon.ico")


# ------------------------------------------------------------------------------------------------------ the browser side
WEB_JS = r"""
(function(){
if (window.__veWeb) return; window.__veWeb = 1;
const of = window.fetch.bind(window);
const U = x => { try { return new URL(typeof x === 'string' ? x : x.url, location.href) } catch (e) { return null } };
const J = o => new Response(JSON.stringify(o), { headers: { 'Content-Type': 'application/json' } });
const vOf = u => (u && u.searchParams.get('v')) || new URLSearchParams(location.search).get('v') || '';
function download(href) { const a = document.createElement('a'); a.href = href; a.download = ''; a.style.display = 'none'; document.body.append(a); a.click(); a.remove() }
function bodyParams(init) { const b = init && init.body; if (!b) return new URLSearchParams(); if (b instanceof URLSearchParams) return b; if (typeof b === 'string') return new URLSearchParams(b); if (b instanceof FormData) return new URLSearchParams([...b]); return new URLSearchParams() }
// the Mac's Open dialog -> a browser upload into the project's uploads/ folder; answers with the file's path there
function pickByUpload(u, init) {
  const p = bodyParams(init), exts = (p.get('ext') || '').split(',').filter(Boolean), tok = p.get('token') || '';
  return new Promise(res => {
    const inp = document.createElement('input'); inp.type = 'file'; inp.style.display = 'none';
    if (exts.length) inp.accept = exts.map(x => '.' + x).join(',');
    let done = false; const fin = v => { if (!done) { done = true; inp.remove(); res(J({ path: v })) } };
    inp.addEventListener('cancel', () => fin(''));
    inp.addEventListener('change', async () => {
      const f = inp.files && inp.files[0]; if (!f) return fin('');
      try {
        const r = await of('/webmode/upload?v=' + encodeURIComponent(vOf(u)) + '&name=' + encodeURIComponent(f.name), { method: 'POST', headers: { 'X-Token': tok }, body: f });
        const j = await r.json(); if (!j.ok) alert(j.error || 'The upload failed'); fin(j.path || '');
      } catch (e) { alert('The upload failed'); fin('') }
    });
    document.body.append(inp); inp.click();
  });
}
window.fetch = async function (input, init) {
  const u = U(input), post = init && String(init.method || '').toUpperCase() === 'POST';
  if (u && u.origin === location.origin) {
    if (u.pathname === '/open-url') { const t = u.searchParams.get('u') || ''; if (/^https?:\/\//.test(t)) window.open(t, '_blank', 'noopener'); return J({ ok: true }) }
    if (u.pathname === '/pick-file' && post) return pickByUpload(u, init);
  }
  const r = await of(input, init);
  if (r.status === 401 && u && u.origin === location.origin) {     // signed out meanwhile: to the sign-in page, then back
    try { const T = window.top; T.location.href = '/login?next=' + encodeURIComponent(T.location.pathname + T.location.search + T.location.hash) } catch (e) { }
  }
  if (u && u.origin === location.origin && /^\/(reveal|send\/reveal|layout\/open)$/.test(u.pathname)) {
    try {
      const j = await r.clone().json();
      if (j && j.download) {      // "Open": a PDF or HTML file in a new tab; "Show in Finder", and Word files: a download
        if (u.pathname === '/layout/open' && /\.(pdf|html)(&|$)/i.test(decodeURIComponent(j.download.split('?p=')[1] || ''))) window.open(j.download, '_blank', 'noopener');
        else download(j.download);
      }
    } catch (e) { }
  }
  return r;
};
// words that describe the Mac
const WORDS = [[/^Show in Finder$/, 'Download'], [/^Reveal in Finder$/, 'Download'], [/^Quit$/, 'Sign out']];
function relabel(root) {
  (root.querySelectorAll ? root.querySelectorAll('a,button') : []).forEach(el => {
    if (el.children.length) return; const t = el.textContent.trim();
    for (const [re, w] of WORDS) if (re.test(t)) { el.textContent = w; break }
  });
}
const go = () => { relabel(document); new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => n.nodeType === 1 && (relabel(n), n.matches && n.matches('a,button') && relabel(n.parentNode || n))))).observe(document.documentElement, { childList: true, subtree: true }) };
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go); else go();
// a page of the app opened on its own (not in the app's window): the old top bar is the desktop's; with a project, open it in the app's window
if (window.top === window && !/^\/(login|invite|webmode|workspace|job)\b/.test(location.pathname)) {
  const st = document.createElement('style'); st.textContent = '.topnav{display:none!important}'; document.documentElement.append(st);
  const v = new URLSearchParams(location.search).get('v');
  if (v && location.pathname !== '/') location.replace('/workspace?v=' + encodeURIComponent(v) + '#' + location.pathname + location.search);
}
// the person and the project's copy, in the app's own bar: the dot by Sync says whether the work is in the person's own
// storage (a Git server, or a .zip downloaded since the last change); the initials open the account menu
if (window.top === window && !/^\/(login|invite|webmode|first-account)\b/.test(location.pathname)) {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const day = t => new Date(t * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
  let ST = null;
  const css = document.createElement('style');
  css.textContent = '#vem{position:fixed;z-index:2147483000;min-width:220px;background:#fff;border:1px solid #DCD6CA;border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.16);padding:6px;font:13.5px/1.35 -apple-system,system-ui,sans-serif}'
    + '#vem a,#vem button{display:block;width:100%;text-align:left;padding:6px 10px;border:0;background:none;color:#1B1F23;text-decoration:none;border-radius:6px;font:inherit;cursor:pointer}'
    + '#vem a:hover,#vem button:hover{background:#F1EEE7}#vem .nm{padding:6px 10px 8px;color:#5B636B;font-size:12.5px;border-bottom:1px solid #EFEBE2;margin-bottom:4px}#vem .nm b{color:#1B1F23;display:block;font-size:13.5px}'
    + '#vem hr{border:0;border-top:1px solid #EFEBE2;margin:4px 2px}#veacct{position:fixed;top:10px;right:14px;z-index:2147483000;font:13px -apple-system,system-ui,sans-serif;color:#1F5C73;background:none;border:0;cursor:pointer}';
  document.documentElement.append(css);
  function menu(at) {
    let m = document.getElementById('vem');
    if (m) { m.__close ? m.__close() : m.remove(); return }      // its button again: closes it
    m = document.createElement('div'); m.id = 'vem'; m.setAttribute('role', 'menu');
    const r = at.getBoundingClientRect(), p = ST && ST.project;
    m.style.top = (r.bottom + 6) + 'px'; m.style.right = Math.max(8, innerWidth - r.right) + 'px';
    m.innerHTML = `<div class=nm><b>${esc(ST.full || ST.user)}</b>${esc(ST.user)}</div>`
      + '<button type=button data-a=projects>Your projects</button><button type=button data-a=settings>Settings</button>'
      + (p ? `<a href="/webmode/zip?v=${encodeURIComponent(p.name)}">Download .zip of this project</a>` : '')
      + (ST.admin ? '<button type=button data-a=accounts>Accounts</button>' : '')
      + '<hr><button type=button data-a=out>Sign out</button>';
    m.addEventListener('click', ev => {
      const b = ev.target.closest('button'); if (!b) return; m.remove();
      const U = { settings: '/app-settings', projects: '/webmode/projects', accounts: '/webmode/accounts' }[b.dataset.a];
      if (U) { if (typeof window.sheet === 'function') window.sheet(U); else location.href = U }   // over the app, in its settings window
      if (b.dataset.a === 'out') { const f = document.createElement('form'); f.method = 'post'; f.action = '/logout'; document.body.append(f);
        Promise.race([Promise.resolve(window.__flush && window.__flush()).catch(() => 0), new Promise(r => setTimeout(r, 4000))]).then(ok => { if (ok === false && !window.__leave) { window.__leave = 1; f.remove() } else f.submit() }) }   // the last words typed are saved while still signed in
    });
    document.body.append(m);
    const close = () => { m.remove(); removeEventListener('click', out, true); removeEventListener('keydown', onKey, true); removeEventListener('blur', close) };
    m.__close = close;
    const out = ev => { if (!m.contains(ev.target) && !at.contains(ev.target)) close() }, onKey = ev => { if (ev.key === 'Escape') close() };
    setTimeout(() => { addEventListener('click', out, true); addEventListener('keydown', onKey, true); addEventListener('blur', close) }, 0);   // blur: a click in the page's frame
  }
  function status() {
    const led = document.getElementById('led'), tx = document.getElementById('sytx'), p = ST && ST.project;
    if (!led || !tx || !p) return;
    const tip = (p.saved ? 'Everything is in ' + (p.remote || 'the .zip you downloaded') + '. ' : (p.why || 'Not saved to your storage yet') + '. ')
      + 'This copy is deleted from the server on ' + day(p.deleted_after) + ' if it is not used before then.';
    const set = (el, k, v) => { if (el[k] !== v) el[k] = v };      // only real changes: the observer below sees ours too
    set(led, 'title', tip); set(tx, 'title', tip);
    if (p.remote) {                                     // a Git server: the app's own Sync status says it, except for files no version holds yet
      if (!p.saved && led.className === 'led') { set(tx, 'textContent', 'New files not shared'); set(led, 'className', 'led d') }
      return;
    }
    set(tx, 'textContent', p.saved ? 'Saved in your .zip' : 'Not saved yet');
    set(led, 'className', 'led' + (p.saved ? '' : ' d'));
    // Sync stays Sync (a saved version, and sharing once connected); unsaved work also gets a small download button beside it
    const sy = document.getElementById('sy'); let dl = document.getElementById('vedl');
    if (sy && !p.saved && !dl) {
      dl = document.createElement('button'); dl.id = 'vedl'; dl.type = 'button'; dl.title = 'Download .zip: the project, to keep in your own storage';
      dl.innerHTML = '<svg viewBox="0 0 20 20" width=16 height=16 aria-hidden=true><path d="M10 3v9m-4-4 4 4 4-4M4 15.5h12" fill=none stroke=currentColor stroke-width=1.6 stroke-linecap=round stroke-linejoin=round /></svg>';
      dl.style.cssText = 'border:0;background:none;color:#8A5A00;cursor:pointer;padding:3px;display:flex;align-items:center';
      dl.onclick = () => { location.href = '/webmode/zip?v=' + encodeURIComponent(p.name); setTimeout(load, 4000) };
      sy.insertBefore(dl, document.getElementById('syb'));
    } else if (dl && p.saved) dl.remove();
  }
  async function load() {
    try { ST = await (await of('/webmode/state?v=' + encodeURIComponent(vOf(null)))).json() } catch (e) { return }
    if (!ST || !ST.user) return;
    const top = document.getElementById('top');
    if (top && !document.getElementById('veme')) {            // the app's bar: a small button of its own, just before Sync (the bar's far end can be cut off)
      const b = document.createElement('button'); b.id = 'veme'; b.type = 'button'; b.title = (ST.full || ST.user) + ': your projects, settings, signing out';
      b.setAttribute('aria-haspopup', 'menu');
      b.innerHTML = '<svg viewBox="0 0 20 20" width=18 height=18 aria-hidden=true><circle cx=10 cy=7 r=3.4 fill=none stroke=currentColor stroke-width=1.5 /><path d="M3.8 17c.9-3.1 3.3-4.7 6.2-4.7s5.3 1.6 6.2 4.7" fill=none stroke=currentColor stroke-width=1.5 stroke-linecap=round /></svg>';
      b.style.cssText = 'border:0;background:none;color:#5B636B;cursor:pointer;padding:4px 3px;border-radius:6px;display:flex;align-items:center;flex:none';
      b.onclick = ev => { ev.stopPropagation(); menu(b) }; const sy = document.getElementById('sy'); sy && sy.parentNode === top ? top.insertBefore(b, sy) : top.append(b);
    } else if (!top && !document.getElementById('veacct')) {
      const b = document.createElement('button'); b.id = 'veacct'; b.type = 'button'; b.textContent = (ST.full || ST.user) + ' ▾';
      b.onclick = ev => { ev.stopPropagation(); menu(b) }; document.body && document.body.append(b);
    }
    status();
  }
  const start = () => {
    load(); setInterval(load, 60000); addEventListener('focus', load);
    const sy = document.getElementById('sy');                // the app redraws its Sync status: put ours back
    let again = 0;
    if (sy) new MutationObserver(() => { status(); clearTimeout(again); again = setTimeout(load, 1500) }).observe(sy, { childList: true, subtree: true, characterData: true, attributes: true });
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
}
})();
"""
TAG = b'<script src="/webmode/web.js"></script>'


def inject(body: bytes) -> bytes:
    """The web stand-ins, loaded first thing in every page (before the page's own scripts can use fetch)."""
    if TAG in body:
        return body
    m = re.search(rb"<meta charset=[\"']?utf-8[\"']?\s*/?>", body[:2000], re.I) or re.search(rb"<!doctype html>", body[:200], re.I)
    if m:
        return body[:m.end()] + TAG + body[m.end():]
    return TAG + body


def safe_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip(" .") or "upload"
    return name[:120]


def save_upload(folder: Path, name: str, stream, n: int) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_name(name)
    dest = folder / name
    stem, suf, i = dest.stem, dest.suffix, 2
    while dest.exists():
        dest = folder / f"{stem}-{i}{suf}"
        i += 1
    left = n
    with open(dest, "wb") as fh:
        while left > 0:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                break
            fh.write(chunk)
            left -= len(chunk)
    if left:
        dest.unlink(missing_ok=True)
        raise ValueError("the upload was cut short")
    return dest




# --------------------------------------------------------------------------------------------------------- the handler
def make_handler(S, acc: Accounts | None, log: bool = True, trust_proxy: bool = False):
    """server.Handler, with the sign-in, the wider host check, each person's own space and the web stand-ins around it.
    `acc` None: no sign-in (a test on this computer only)."""
    basic_ok: dict[str, tuple[str, str]] = {}            # sha256 of a Basic header already checked -> user, password hash (PBKDF2 is slow)

    class WebHandler(S.Handler):
        server_version = "VolumeApp-web/0.2"
        user = ""

        # ---------------------------------------------------------------------------------------------- plumbing
        def _ok_host(self) -> bool:
            return (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower() in hosts()

        def _addr(self) -> str:
            if trust_proxy:
                xf = (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()   # the last is the proxy's own; the visitor can write the others
                if xf:
                    return xf
            return self.client_address[0]

        def log_message(self, fmt, *a):
            if log:
                sys.stderr.write(f"{self._addr()} {self.user or '-'} [{time.strftime('%Y-%m-%d %H:%M:%S')}] {fmt % a}\n")

        def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
            if code == 200 and ctype.startswith("text/html") and body:
                body = WD.fix(inject(body), "web")
                body = body.replace(b"<label class=w style='flex-direction:column'>New papers and volumes go in",
                                    b"<label class=w style='display:none'>New papers and volumes go in")   # always your own space
                if acc is not None and self.user and not acc.is_admin(self.user):
                    body = re.sub(rb"<a href='/setup[^']*'[^>]*>Setup and updates</a>", b"", body)
            return super()._send(code, body, ctype, extra)

        def _drain(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            while n > 0:
                got = self.rfile.read(min(n, 1 << 16))
                if not got:
                    break
                n -= len(got)

        def _form(self) -> dict:
            """The posted form, read once; the request body is put back for the app's own handler."""
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b""
            self.rfile = io.BytesIO(raw)
            try:
                return parse_qs(raw.decode("utf-8"), keep_blank_values=True)
            except UnicodeDecodeError:
                return {}

        def _cookie(self) -> str:
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie") or "")
            except Exception:  # noqa: BLE001
                return ""
            return c[COOKIE].value if COOKIE in c else ""

        def _set_cookie(self, sid: str, max_age: int) -> dict:
            secure = self.headers.get("X-Forwarded-Proto") == "https" or os.environ.get("VE_SECURE_COOKIE") == "1"
            return {"Set-Cookie": f"{COOKIE}={sid}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{'; Secure' if secure else ''}"}

        def _go(self, where: str, extra: dict | None = None) -> None:
            self.send_response(303)
            self.send_header("Location", where)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _basic(self) -> str | None:
            h = self.headers.get("Authorization") or ""
            if not h.startswith("Basic "):
                return None
            key = hashlib.sha256(h.encode("utf-8", "replace")).hexdigest()
            name, was = basic_ok.get(key, ("", ""))
            if name and acc.users().get(name, {}).get("hash") == was:       # a new password ends the old one here too
                return name
            if acc.locked(self._addr()):
                return None
            try:
                name, _, pw = base64.b64decode(h[6:].strip()).decode("utf-8").partition(":")
            except (ValueError, UnicodeDecodeError):
                return None
            if acc.check(name, pw, self._addr()):
                basic_ok[key] = (name, acc.users()[name]["hash"])
                return name
            return None

        def _gate(self) -> bool:
            """True when the request may go on; otherwise the answer has been sent."""
            WHO.set_user(None)
            self.user = ""
            path = urlparse(self.path).path
            if acc is None or path in PUBLIC or path.startswith("/invite/"):
                return True
            if not acc.has_any():                             # first start on this computer: make the first account
                if path == "/first-account" and self.client_address[0] in ("127.0.0.1", "::1"):
                    return True
                self._drain()
                if self.command == "GET" and "text/html" in (self.headers.get("Accept") or "") and self.client_address[0] in ("127.0.0.1", "::1"):
                    self._go("/first-account")
                else:
                    self._send(503, b"No accounts yet: make the first with  python3 webmode.py adduser NAME --admin", "text/plain; charset=utf-8")
                return False
            name = acc.session_user(self._cookie()) or self._basic()   # someone signed in is not shut out by another's wrong passwords
            if not name and acc.locked(self._addr()) and self.headers.get("Authorization"):
                self._drain()
                self._send(429, b"Too many failed sign-ins; try again in a few minutes.", "text/plain; charset=utf-8")
                return False
            if not name:
                self._drain()
                if self.command == "GET" and "text/html" in (self.headers.get("Accept") or ""):
                    self._go("/login?next=" + quote(self.path, safe=""))
                else:
                    extra = {"WWW-Authenticate": f'Basic realm="{WD.APP}", charset="UTF-8"'} if self.headers.get("Authorization") else {}
                    self._json({"ok": False, "error": "Signed out: sign in again.", "signed_out": True}, 401) if not extra else \
                        self._send(401, b"Sign in to use the app.", "text/plain; charset=utf-8", extra)
                return False
            self.user = name
            WHO.set_user(name)                                # comments, suggestions and saved versions carry this person's name
            return True

        def _people(self) -> bool:
            """Each person's own space: refuse folder paths outside it; note which copy is in use."""
            u = urlparse(self.path)
            if S.ROOT_OVERRIDE and self.command == "POST" and u.path.startswith("/volumes/"):   # this one project only
                self._drain()
                self._json({"ok": False, "error": "This server shows one project."}, 403)
                return False
            if acc is None or not self.user or S.ROOT_OVERRIDE:
                return True
            q = parse_qs(u.query)
            vals = [x for vs in q.values() for x in vs]
            if self.command == "POST" and u.path not in RAW:    # the app reads any body as a form, whatever type it says
                vals += [x for vs in self._form().values() for x in vs]
            import prefs as PF
            import who as WHO
            if not WHO.own(PF.FILE).exists():                 # first visit: App settings start from the account's name and email
                a = acc.users().get(self.user, {})
                try:
                    PF.save({"name": a.get("full", ""), "email": a.get("email", "")})
                except Exception:  # noqa: BLE001
                    pass
            if u.path in ("/setup", "/setup/") and not acc.is_admin(self.user):
                self._drain()
                self._send(403, S.page("Setup", "<h1>Setup and updates</h1><p>The server's programs and updates are looked after by "
                                                "whoever runs this site.</p><p><a href='/app-settings'>Back to App settings</a></p>"))
                return False
            bad = WS.outside(vals, self.user)
            if bad:
                self._drain()
                self._json({"ok": False, "error": "On the web, projects live in your own space; that folder is outside it."}, 403)
                return False
            want = (q.get("v") or [""])[0]
            if want or u.path == "/workspace":
                import volume as V
                cfg = V.load_cfg()
                hit = next((x for x in cfg.get("volumes", []) if x["name"] == (want or cfg.get("default"))), None)
                if hit:
                    WS.touch(self.user, hit["path"])
            return True

        def _me(self) -> tuple[str, bool]:
            u = acc.users().get(self.user, {}) if acc else {}
            import prefs as PF
            full = ""
            try:
                full = PF.load().get("name", "") if self.user else ""
            except Exception:  # noqa: BLE001
                full = ""
            return full or u.get("full", "") or self.user, bool(u.get("admin"))

        # --------------------------------------------------------------------------------------------------- GET
        def do_GET(self) -> None:
            if not self._gate():
                return
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/webmode/health":
                return self._send(200, b"ok", "text/plain")
            if u.path == "/favicon.ico":                      # none; without this it went to the setup page
                return self._send(204, b"", "image/x-icon")
            if u.path == "/webmode/web.js":
                return self._send(200, WEB_JS.encode("utf-8"), "text/javascript; charset=utf-8")
            if u.path == "/first-account" and acc is not None and not acc.has_any():
                return self._send(200, WP.first_account())
            if u.path == "/login":
                nxt = _safe_next((q.get("next") or ["/workspace"])[0])
                if acc is None or acc.session_user(self._cookie()):
                    return self._go(nxt)
                return self._send(200, WP.login(nxt, bye=(q.get("bye") or [""])[0] == "1"))
            m = re.match(r"^/invite/([\w-]{10,80})$", u.path)
            if m and acc is not None:
                info = acc.invite_info(m.group(1))
                return self._send(200, WP.invite(m.group(1), info, suggest=WA.suggest_name(info.get("full", ""), info.get("email", "")) if info else ""))
            if not self._people():
                return
            if u.path == "/webmode/whoami":
                full, admin = self._me()
                return self._json({"user": self.user, "full": full, "admin": admin})
            if u.path == "/open-url":                         # the page opens it itself (web.js); never the server's browser
                return self._json({"ok": True})
            if acc is not None and not S.ROOT_OVERRIDE:
                if u.path in ("/volumes", "/webmode/projects"):
                    return self._projects(q)
                if u.path in ("/", "/workspace", "/setup") and not self._rows():   # nothing here yet: bring a project in
                    return self._go("/webmode/projects")
                if u.path == "/":                                                  # the app's own window, as on the desktop
                    return self._go("/workspace" + (("?" + u.query) if u.query else ""))
                if u.path in ("/app-settings", "/prefs") and not self._rows():   # your settings before your first project
                    import prefs as PF
                    import setup_pages as SP
                    return self._send(200, SP.app_settings_page(S, None)) if u.path == "/app-settings" else self._json(PF.route_get(S, None, q))
                if u.path == "/new":                                               # New project, with or without one open
                    return self._send(200, self._new_page())
                if u.path == "/webmode/accounts":
                    return self._accounts_page()
                if u.path == "/webmode/state":
                    return self._state(q)
                if u.path == "/webmode/zip":
                    return self._zip(q)
            return super().do_GET()

        # -------------------------------------------------------------------------------------------------- POST
        def do_POST(self) -> None:
            if not self._gate():
                return
            if not self._ok_host():
                self._drain()
                return self._send(403, b"forbidden")
            u = urlparse(self.path)
            if acc is not None:
                if u.path == "/first-account" and not acc.has_any():
                    f = self._form()
                    g = lambda k: (f.get(k) or [""])[0]       # noqa: E731
                    err = WA.password_problem(g("password"), g("again")) or WA.name_problem(g("name").strip())
                    if err:
                        return self._send(200, WP.first_account(err, g("name"), g("full")))
                    acc.add(g("name").strip(), g("password"), g("full").strip(), "", admin=True)
                    return self._go("/webmode/projects", self._set_cookie(acc.new_session(g("name").strip()), WA.SESSION_DAYS * 86400))
                if u.path == "/login":
                    return self._login()
                if u.path == "/logout":
                    self._drain()
                    acc.end_session(self._cookie())
                    return self._go("/login?bye=1", self._set_cookie("", 0))
                m = re.match(r"^/invite/([\w-]{10,80})$", u.path)
                if m:
                    return self._accept(m.group(1))
            if u.path == "/quit":                            # the app's Quit button: on the web, signing out
                self._drain()
                if acc is None:
                    return self._send(200, WP.closed())
                acc.end_session(self._cookie())
                return self._go("/login?bye=1", self._set_cookie("", 0))
            if not self._people():
                return
            if u.path in OFF:
                self._drain()
                return self._json({"ok": False, "error": OFF[u.path]}, 200 if u.path == "/update/check" else 400)
            if u.path in ("/pick-file", "/pick-folder"):      # osascript: the Mac only. web.js uploads instead
                self._drain()
                return self._json({"path": ""})
            if u.path == "/webmode/upload":
                return self._upload_any(u)
            if u.path in DOWNLOAD_INSTEAD:
                return self._download_instead(u)
            if acc is not None and not S.ROOT_OVERRIDE:
                if u.path == "/webmode/projects/zip":
                    return self._open_zip(u)
                if u.path == "/webmode/noticed" and self.user:                     # the first visit's notice is read
                    self._drain()
                    WS.home(self.user).mkdir(parents=True, exist_ok=True)
                    (WS.home(self.user) / ".noticed").write_text(str(int(time.time())))
                    return self._go("/webmode/projects")
                if u.path in ("/webmode/projects/clone", "/webmode/projects/remove", "/webmode/projects/tools"):
                    return self._project_act(u.path)
                if u.path == "/prefs/save" and self.user and not S.ROOT_OVERRIDE and not self._rows():
                    import prefs as PF
                    return self._json(PF.route_save(S, None, self._form()))
                if u.path == "/new/create" and self.user and not S.ROOT_OVERRIDE:
                    return self._new_create()
                if u.path == "/webmode/accounts/act":
                    return self._account_act()
            return super().do_POST()

        # ----------------------------------------------------------------------------------------------- sign-in
        def _login(self) -> None:
            f = self._form()
            g = lambda k: (f.get(k) or [""])[0]               # noqa: E731
            nxt = _safe_next(g("next"))
            name = g("name").strip()
            if acc.locked(self._addr()):
                return self._send(429, WP.login(nxt, "Too many failed sign-ins; try again in a few minutes.", name))
            if not acc.check(name, g("password"), self._addr()):
                return self._send(200, WP.login(nxt, "That user name and password do not match.", name))
            if not (WS.home(name) / ".noticed").exists():  # the first time: how long the server keeps copies, before anything else
                nxt = "/webmode/projects"
            return self._go(nxt, self._set_cookie(acc.new_session(name), WA.SESSION_DAYS * 86400))

        def _accept(self, code: str) -> None:
            f = self._form()
            g = lambda k: (f.get(k) or [""])[0]               # noqa: E731
            try:
                name = acc.accept(code, g("password"), g("again"), g("name"))
            except ValueError as ex:
                return self._send(200, WP.invite(code, acc.invite_info(code), str(ex), g("name")))
            return self._go("/webmode/projects", self._set_cookie(acc.new_session(name), WA.SESSION_DAYS * 86400))

        # ---------------------------------------------------------------------------------------------- projects
        # ----------------------------------------------------------------------------------------------- new project
        def _new_page(self) -> bytes:
            """The app's New project page, with only what works on a server: no Dropbox/iCloud folder, no GitHub sign-in
            (the server's, not the person's); "Only on this Mac" is a copy here, kept by Download .zip."""
            import newproject as NP
            b = NP.page(S, S.pick(parse_qs(urlparse(self.path).query)) if self._rows() else None).decode("utf-8")
            b = re.sub(r"<button type=button class=card data-share=(github|folder)[^>]*>.*?</button>", "", b, flags=re.S)
            b = b.replace("<b>Only on this Mac</b><span>You can share it later.</span>",
                          "<b>Not shared yet</b><span>Keep it with Download .zip, or connect it to Codeberg or GitHub later.</span>")
            b = b.replace("Only on this Mac", "Not shared yet")
            b = b.replace("</head>", "<style>#wherebox,#parentbox{display:none!important}</style></head>", 1) if "</head>" in b else \
                "<style>#wherebox,#parentbox{display:none!important}</style>" + b     # the folder is the person's own space
            return b.encode("utf-8")

        def _new_create(self) -> None:
            """Make the project in the person's own space and list it in their own config (the job is another process)."""
            import exports as X
            import newproject as NP
            f = self._form()
            try:
                spec = json.loads((f.get("spec") or ["{}"])[0])
            except ValueError:
                return self._send(400, b"bad request")
            if spec.get("src") == "clone":
                try:
                    v = WS.clone(self.user, spec.get("clone_url", ""), (spec.get("remote_user") or "").strip(), (spec.get("remote_tok") or "").strip())
                except (ValueError, RuntimeError) as e:
                    return self._send(200, S.page("Could not copy it", f"<h1>Could not copy it</h1><p>{S.e(str(e))}</p><p><a href=/new>Back</a></p>"))
                return self._go(f"/workspace?v={quote(v['name'])}")
            spec["parent"] = str(WS.projects_dir(self.user))
            if spec.get("share") not in ("none", "other"):
                spec["share"] = "none"
            spec = {k: spec.get(k) for k in ("kind", "src", "title", "parent", "history", "git_name", "share", "repo", "invite", "session", "files",
                                            "remote_url", "remote_user", "remote_tok", "facing")}
            NP.STAGE.mkdir(parents=True, exist_ok=True)
            p = NP.STAGE / f"spec-{int(time.time() * 1000)}-{secrets.token_hex(4)}.json"
            p.touch(mode=0o600)
            p.write_text(json.dumps(spec), encoding="utf-8")
            env = dict(S.tool_env(None), VOLUME_APP_CONFIG=str(WS.home(self.user) / "config.json"), VE_WEB_USER=self.user)
            kind = spec.get("kind") or "volume"
            jid = X.start_job(f"Make the new {'translation' if kind == 'facing' else kind}", [sys.executable, str(NP.HERE / "newproject.py"), str(p)],
                              NP.HERE, env, back=("/new/open", "Open it"), project=None)
            return self._go(f"/job/{jid}")

        def _rows(self) -> list[dict]:
            import engine as E
            import volume as V
            out = []
            for v in V.load_cfg().get("volumes", []):
                if Path(v["path"]).exists():
                    out.append({"name": v["name"], "q": quote(v["name"]), "state": WS.describe(self.user, v["path"]),
                                "tools": "own" if E.own_tools(Path(v["path"])) else "app" if (Path(v["path"]) / "project.yaml").exists() else ""})
            return out

        def _projects(self, q, msg: str = "", error: str = "") -> None:
            full, admin = self._me()
            return self._send(200, WP.projects(self.user, full, admin, S.TOKEN, self._rows(), msg or (q.get("msg") or [""])[0],
                                               error, WS.keep_days(), WS.keep_max_days(),
                                               first=not (WS.home(self.user) / ".noticed").exists()))

        def _project_act(self, path: str) -> None:
            f = self._form()
            g = lambda k: (f.get(k) or [""])[0]               # noqa: E731
            if g("token") != S.TOKEN:
                return self._go("/webmode/projects")
            try:
                if path.endswith("/clone"):
                    v = WS.clone(self.user, g("url"), g("login").strip(), g("secret").strip())
                    return self._go(f"/workspace?v={quote(v['name'])}")
                if path.endswith("/tools"):                   # the .zip and Sync take them along like any other file
                    import volume as V
                    import volumes as VOLS
                    v = next((x for x in V.load_cfg().get("volumes", []) if x["name"] == g("name")), None)
                    if v is None:
                        return self._projects({}, error="There is no such project.")
                    VOLS.freeze(v["path"])
                    how = "Sync sends them to your shared copy, and Download .zip includes them." if WS.describe(self.user, v["path"])["remote"] else "Download .zip to get them."
                    return self._go("/webmode/projects?msg=" + quote(f"{g('name')} now has its own build tools. {how} The computer you use make on needs Pandoc, and Python 3 with the packages lxml and pyyaml."))
                if WS.remove(self.user, g("name")):
                    return self._go("/webmode/projects?msg=" + quote(f"{g('name')} is deleted from the server."))
                return self._projects({}, error="There is no such project.")
            except (ValueError, OSError) as ex:
                return self._projects({}, error=str(ex))
            except subprocess.TimeoutExpired:
                return self._projects({}, error="That took too long; try again.")

        def _open_zip(self, u) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("X-Token") != S.TOKEN:
                self._drain()
                return self._json({"ok": False, "error": "refused"}, 403)
            if n <= 0 or n > MAX_UPLOAD:
                self._drain()
                return self._json({"ok": False, "error": "The file is empty or larger than 300 MB."}, 413)
            with tempfile.TemporaryFile() as tmp:
                left = n
                while left > 0:
                    b = self.rfile.read(min(1 << 20, left))
                    if not b:
                        break
                    tmp.write(b)
                    left -= len(b)
                tmp.seek(0)
                try:
                    v = WS.open_zip(self.user, tmp, (parse_qs(u.query).get("name") or ["project.zip"])[0])
                except ValueError as ex:
                    return self._json({"ok": False, "error": str(ex)}, 400)
            return self._json({"ok": True, "go": f"/workspace?v={quote(v['name'])}"})

        def _zip(self, q) -> None:
            v = S.pick(q)
            if v is None:
                return self._send(404, b"no such project", "text/plain")
            root = Path(v["path"])
            begun = time.time()
            with tempfile.TemporaryFile() as tmp:
                WS.write_zip(self.user, root, tmp)
                size = tmp.tell()
                tmp.seek(0)
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(WS.zip_name(root))}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                shutil.copyfileobj(tmp, self.wfile, 1 << 20)
            WS.downloaded(self.user, root, begun)            # not when the download broke off

        def _state(self, q) -> None:
            full, admin = self._me()
            out = {"user": self.user, "full": full, "admin": admin, "project": None}
            v = S.pick(q)
            if v is not None:
                d = WS.describe(self.user, v["path"])
                if d["temporary"]:
                    d["name"] = v["name"]
                    out["project"] = d
            return self._json(out)

        # ---------------------------------------------------------------------------------------------- accounts
        def _accounts_page(self, **kw) -> None:
            full, admin = self._me()
            if not admin:
                return self._send(403, WP.doc("Admins only", "<h1>Admins only</h1><p><a href=/webmode/projects>Your projects</a></p>"))
            return self._send(200, WP.accounts(self.user, full, S.TOKEN, acc.users(), acc.pending(), **kw))

        def _account_act(self) -> None:
            f = self._form()
            g = lambda k: (f.get(k) or [""])[0]               # noqa: E731
            if g("token") != S.TOKEN or not acc.is_admin(self.user):
                return self._go("/webmode/accounts")
            act, name = g("act"), g("name")
            base = f"{'https' if self.headers.get('X-Forwarded-Proto') == 'https' else 'http'}://{self.headers.get('Host')}"
            try:
                if act == "invite":
                    code = acc.invite(g("full"), g("email"), g("admin") == "1", by=self.user)
                    return self._accounts_page(link=f"{base}/invite/{code}", link_for=g("email").strip(),
                                               msg=f"An invitation for {g('full').strip() or 'them'}.")
                if act == "reset":
                    code = acc.invite(by=self.user, user=name)
                    u = acc.users().get(name, {})
                    return self._accounts_page(link=f"{base}/invite/{code}", link_for=u.get("email", ""),
                                               msg=f"A link for {u.get('full') or name} to choose a new password.")
                if act in ("admin", "unadmin"):
                    err = acc.set_admin(name, act == "admin")
                    return self._accounts_page(error=err) if err else self._accounts_page(msg="Changed.")
                if act == "remove" and name != self.user:
                    if acc.remove(name):
                        shutil.rmtree(WS.home(name), ignore_errors=True)
                    return self._accounts_page(msg=f"{name} is removed.")
                if act == "revoke":
                    acc.revoke(g("id"))
                    return self._accounts_page(msg="The link no longer works.")
            except ValueError as ex:
                return self._accounts_page(error=str(ex))
            return self._accounts_page()

        # ---------------------------------------------------------------------------------- the Mac's stand-ins
        def _download_instead(self, u) -> None:
            form = self._form()
            if (form.get("token") or [""])[0] != S.TOKEN:
                return self._json({"ok": False, "error": "refused"}, 403)
            v = S.pick(parse_qs(u.query))
            if v is None:
                return self._json({"ok": False, "error": "no such project"}, 404)
            rel = (form.get("p") or [""])[0]
            import exports as X
            if not X.safe_build_path(Path(v["path"]), rel):
                return self._json({"ok": False, "error": "that file is not there (build it first)"})
            return self._json({"ok": True, "download": f"/file?p={quote(rel)}&v={quote(v['name'])}"})

        def _upload_any(self, u) -> None:
            """A file chosen in the browser where the Mac app would show its Open dialog (a template, a reference .docx):
            kept in the project's uploads/ folder, so it travels with the project like any other file."""
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("X-Token") != S.TOKEN:
                self._drain()
                return self._json({"ok": False, "error": "refused"}, 403)
            if n <= 0 or n > MAX_UPLOAD:
                self._drain()
                return self._json({"ok": False, "error": "the file is empty or larger than 300 MB"}, 413)
            q = parse_qs(u.query)
            v = S.pick(q) if (q.get("v") or [""])[0] else None
            folder = (Path(v["path"]) if v else Path.home()) / "uploads"
            try:
                p = save_upload(folder, (q.get("name") or ["upload"])[0], self.rfile, n)
            except (ValueError, OSError) as ex:
                return self._json({"ok": False, "error": str(ex)}, 400)
            return self._json({"ok": True, "path": str(p)})

    return WebHandler


def _safe_next(n: str) -> str:
    return n if n.startswith("/") and not n.startswith("//") and "\n" not in n and not n.startswith("/login") else "/workspace"


# ------------------------------------------------------------------------------------------------------------ commands
class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):      # a browser that went on to another page is no error
            super().handle_error(request, client_address)


def serve(bind: str, port: int, root: str | None = None) -> None:
    AF.move()
    os.environ["VE_WEB"] = "1"                         # wording.py and anything else that asks where it runs
    if not shutil.which("typst"):                      # a test run on the Mac: the Typst fetched for the Mac app
        for d in (HERE / "desktop" / "src-tauri" / "target" / "release" / "bin", Path(f"/Applications/{WD.APP}.app/Contents/Resources/bin")):
            if (d / "typst").is_file():
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
                break
    import server as S
    loopback = bind in ("127.0.0.1", "localhost", "::1")
    acc: Accounts | None = Accounts()
    if not acc.has_any():
        if os.environ.get("VE_ALLOW_NO_LOGIN") == "1":
            print("warning: no accounts in " + str(acc.path) + "; anyone who can reach the port can use the app", file=sys.stderr)
            acc = None
        elif loopback:
            print(f"No accounts yet: open http://localhost:{port}/ to make the first (an admin).", file=sys.stderr)
        else:
            sys.exit(f"No accounts yet. Make the first (an admin):  python3 {Path(__file__).name} adduser NAME\n"
                     f"(accounts file: {acc.path}; VE_ALLOW_NO_LOGIN=1 serves without a sign-in, for a test behind your own proxy)")
    S.ROOT_OVERRIDE = Path(root).expanduser().resolve() if root else None
    S.PORT = port
    try:
        import engine as E
        E.ensure_link()
    except Exception:  # noqa: BLE001
        pass
    WHO.install()
    if acc is not None:
        WS.install()
        WS.start_sweeper()
    Handler = make_handler(S, acc, log=os.environ.get("VE_ACCESS_LOG", "1") != "0",
                           trust_proxy=os.environ.get("VE_TRUST_PROXY") == "1")
    srv = Server((bind, port), Handler)
    S.SRV = srv
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f"{WD.APP} (web) on http://{bind}:{port}/  hosts: {', '.join(sorted(hosts()))}  "
          f"sign-in: {'on' if acc else 'OFF'}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        S.finish_writing()
        srv.server_close()


def adduser(name: str, password: str | None = None, full: str = "", email: str = "", admin: bool = False) -> None:
    pw = password if password is not None else os.environ.get("VE_PASSWORD")
    if pw is None:
        pw = getpass.getpass(f"Password for {name}: ")
        if pw != getpass.getpass("Again: "):
            sys.exit("The two did not match.")
    acc = Accounts()
    try:
        new = acc.add(name, pw, full, email, admin)
    except ValueError as ex:
        sys.exit(str(ex))
    if full or email:                                     # the same fields the person can change in App settings
        import prefs as PF
        WHO.set_user(name)
        r = PF.save({k: v for k, v in (("name", full), ("email", email)) if v})
        WHO.set_user(None)
        if not r["ok"]:
            print("The account is made, but: " + r["error"], file=sys.stderr)
    kind = " (admin)" if acc.is_admin(name) else ""
    print(f"{'Added' if new else 'Changed the password of'} {name}{kind} in {acc.path}")


def deluser(name: str) -> None:
    if not Accounts().remove(name):
        sys.exit(f"No account called {name}.")
    print(f"Removed {name}.")


def invite_cmd(full: str, email: str, admin: bool, host: str) -> None:
    code = Accounts().invite(full, email, admin, by="(command line)")
    print(f"{host.rstrip('/')}/invite/{code}   (works once, for {WA.INVITE_DAYS} days)")


def check() -> int:
    """What the builds will find on this machine."""
    bad = 0

    def line(ok: bool, what: str, detail: str = "") -> None:
        nonlocal bad
        bad += 0 if ok else 1
        print(f"  {'ok ' if ok else 'NO '} {what}{('  ' + detail) if detail else ''}")

    def ver(cmd: list[str]) -> str:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.splitlines()[0]
        except (OSError, IndexError, subprocess.TimeoutExpired):
            return ""

    pv = ver(["pandoc", "--version"])
    m = re.search(r"(\d+)\.(\d+)", pv)
    line(bool(m) and int(m.group(1)) >= 3, "pandoc 3 or later", pv)
    line(bool(shutil.which("xelatex")), "XeLaTeX (PDF builds)", ver(["xelatex", "--version"]))
    line(bool(shutil.which("typst")), "Typst (quick PDF builds)", ver(["typst", "--version"]))
    line(bool(shutil.which("git")), "Git", ver(["git", "--version"]))
    line(bool(shutil.which("make")), "make", ver(["make", "--version"]))
    for mod in ("yaml", "lxml", "bibtexparser", "fitz"):
        try:
            __import__(mod)
            line(True, f"Python module {mod}")
        except ImportError:
            line(False, f"Python module {mod}")
    fc = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True).stdout if shutil.which("fc-list") else ""
    for fam in ("Libertinus Serif", "Carlito", "GFS Porson", "Noto Naskh Arabic"):
        line(bool(fc) and fam in fc, f"font {fam}")
    line(bool(shutil.which("soffice") or shutil.which("libreoffice")), "LibreOffice (optional: .doc/.odt/.rtf with tracked changes)")
    acc = Accounts()
    n, admins = len(acc.users()), sum(1 for u in acc.users().values() if u.get("admin"))
    line(n > 0 and admins > 0, "web accounts", f"{n} ({admins} admin) in {acc.path}")
    return 1 if bad else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--bind", default=os.environ.get("VE_BIND", "0.0.0.0"))
    s.add_argument("--port", type=int, default=int(os.environ.get("VE_PORT", "8765")))
    s.add_argument("--root", default=os.environ.get("VE_ROOT") or None, help="serve only this project folder (no personal spaces)")
    a = sub.add_parser("adduser", help="make an account, or set a new password for one (the first account is an admin)")
    a.add_argument("name")
    a.add_argument("--name", dest="full", default="", metavar="'Full Name'", help="the name on this person's comments and saved versions")
    a.add_argument("--email", default="", help="the email address on their saved versions")
    a.add_argument("--admin", action="store_true", help="can manage accounts")
    d = sub.add_parser("deluser")
    d.add_argument("name")
    i = sub.add_parser("invite", help="print an invitation link")
    i.add_argument("--name", dest="full", default="")
    i.add_argument("--email", default="")
    i.add_argument("--admin", action="store_true")
    i.add_argument("--host", default="https://" + (os.environ.get("VE_DOMAIN") or "localhost:8765"))
    sub.add_parser("check")
    args = ap.parse_args()
    if args.cmd == "serve":
        serve(args.bind, args.port, args.root)
    elif args.cmd == "adduser":
        adduser(args.name, full=args.full, email=args.email, admin=args.admin)
    elif args.cmd == "deluser":
        deluser(args.name)
    elif args.cmd == "invite":
        invite_cmd(args.full, args.email, args.admin, args.host)
    else:
        sys.exit(check())


if __name__ == "__main__":
    main()
