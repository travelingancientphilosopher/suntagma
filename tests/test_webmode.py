"""The web version (webmode.py): login, host check, the web stand-ins for the Mac's dialogs and Finder."""
import base64
import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from helpers import VolumeCase

import server as SV
import webmode as W


def quick_accounts(path, **users):
    """An accounts file with these users (name="password"); fast hashes, and the first is the admin."""
    import webaccounts as WA
    acc = WA.Accounts(path, legacy=path.with_name("none.txt"))
    with mock.patch.object(WA, "ITERATIONS", 1000):
        for n, pw in users.items():
            acc.add(n, pw)
    return acc


class Accounts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name) / "accounts.json"

    def test_hash_and_check(self):
        h = W.hash_password("correct horse battery", iterations=1000)
        self.assertTrue(W.check_password("correct horse battery", h))
        self.assertFalse(W.check_password("wrong", h))
        self.assertFalse(W.check_password("x", "garbage"))

    def test_first_account_is_admin_and_the_file_is_private(self):
        acc = quick_accounts(self.p, ann="a-long-password", bob="b-long-password")
        self.assertTrue(acc.is_admin("ann"))
        self.assertFalse(acc.is_admin("bob"))
        self.assertEqual(self.p.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("a-long-password", self.p.read_text())
        self.assertEqual(acc.set_admin("ann", False), "There has to be at least one admin.")

    def test_old_users_file_is_read_once(self):
        old = Path(self.tmp.name) / "users.txt"
        old.write_text("# old\nann:" + W.hash_password("a-long-password", iterations=1000) + "\n", encoding="utf-8")
        import webaccounts as WA
        acc = WA.Accounts(self.p, legacy=old)
        self.assertTrue(acc.check("ann", "a-long-password"))
        self.assertTrue(acc.is_admin("ann"))
        self.assertTrue(self.p.exists())

    def test_locks_after_failures(self):
        import webaccounts as WA
        acc = quick_accounts(self.p, ann="a-long-password")
        self.assertTrue(acc.check("ann", "a-long-password", "1.2.3.4"))
        for _ in range(WA.FAIL_LIMIT):
            self.assertFalse(acc.check("ann", "nope", "5.6.7.8"))
        self.assertTrue(acc.locked("5.6.7.8"))
        self.assertFalse(acc.locked("1.2.3.4"))

    def test_sessions(self):
        acc = quick_accounts(self.p, ann="a-long-password")
        sid = acc.new_session("ann")
        self.assertEqual(acc.session_user(sid), "ann")
        self.assertIsNone(acc.session_user("made-up"))
        self.assertNotIn(sid, self.p.read_text())
        acc.end_session(sid)
        self.assertIsNone(acc.session_user(sid))

    def test_invitations_and_new_passwords(self):
        acc = quick_accounts(self.p, ann="a-long-password")
        code = acc.invite("Bob Jones", "bob@example.org", by="ann")
        self.assertEqual(acc.invite_info(code)["full"], "Bob Jones")
        with self.assertRaises(ValueError):
            acc.accept(code, "short", "short", "bob")
        with self.assertRaises(ValueError):
            acc.accept(code, "b-long-password", "b-long-password", "ann")         # taken
        self.assertEqual(acc.accept(code, "b-long-password", "b-long-password", "bob"), "bob")
        self.assertIsNone(acc.invite_info(code))                                    # once only
        self.assertEqual(acc.users()["bob"]["email"], "bob@example.org")
        self.assertFalse(acc.is_admin("bob"))
        sid = acc.new_session("bob")
        reset = acc.invite(by="ann", user="bob")
        self.assertEqual(acc.accept(reset, "c-long-password", "c-long-password"), "bob")
        self.assertTrue(acc.check("bob", "c-long-password"))
        self.assertIsNone(acc.session_user(sid))                                    # signed out everywhere
        p = acc.pending()
        self.assertEqual(p, [])
        code = acc.invite("Cy")
        self.assertTrue(acc.revoke(acc.pending()[0]["id"]))
        self.assertIsNone(acc.invite_info(code))


class Pieces(unittest.TestCase):
    def test_inject_goes_first_and_once(self):
        b = W.inject(b"<!doctype html><meta charset=utf-8><title>x</title><script>fetch('/a')</script>")
        self.assertTrue(b.startswith(b"<!doctype html><meta charset=utf-8>" + W.TAG))
        self.assertEqual(W.inject(b), b)

    def test_safe_name(self):
        self.assertEqual(W.safe_name("../../etc/passwd"), "passwd")
        self.assertEqual(W.safe_name("C:\\Users\\a\\Template (v2).docx"), "Template (v2).docx")
        self.assertEqual(W.safe_name(".."), "upload")


class Live(VolumeCase):
    git = True

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.acc = quick_accounts(Path(self.tmp.name) / "accounts.json", ann="a-long-password", bob="a-long-password")
        SV.ROOT_OVERRIDE = self.root
        self.addCleanup(setattr, SV, "ROOT_OVERRIDE", None)
        env = mock.patch.dict(os.environ, {"VE_HOSTS": "volumes.example.org"})
        env.start()
        self.addCleanup(env.stop)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), W.make_handler(SV, self.acc, log=False))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.auth = "Basic " + base64.b64encode(b"ann:a-long-password").decode()

    def req(self, path, data=None, headers=None, auth=True, host=None):
        h = dict(headers or {})
        if auth:
            h["Authorization"] = self.auth
        if host:
            h["Host"] = host
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as ex:
            return ex.code, ex.read(), ex.headers

    def form(self, **kw):
        from urllib.parse import urlencode
        return urlencode(dict(token=SV.TOKEN, **kw)).encode()

    def test_login_required_except_health(self):
        self.assertEqual(self.req("/webmode/health", auth=False)[0], 200)
        code, body, _ = self.req("/api/ping", auth=False)
        self.assertEqual(code, 401)
        self.assertTrue(json.loads(body)["signed_out"])
        code, _, hd = self.req("/api/ping", headers={"Authorization": "Basic " + base64.b64encode(b"ann:wrong-password").decode()}, auth=False)
        self.assertEqual(code, 401)
        self.assertIn("Basic", hd["WWW-Authenticate"])
        self.assertEqual(json.loads(self.req("/api/ping")[1])["app"], "volume-editor")
        self.assertEqual(json.loads(self.req("/webmode/whoami")[1])["user"], "ann")

    def test_hosts(self):
        self.assertEqual(self.req("/api/ping", host="volumes.example.org")[0], 200)
        self.assertEqual(self.req("/api/ping", host="volumes.example.org:443")[0], 200)
        self.assertEqual(self.req("/api/ping", host="evil.example.com")[0], 403)
        self.assertEqual(self.req("/quit", self.form(), host="evil.example.com")[0], 403)

    def test_pages_carry_the_web_script(self):
        code, body, _ = self.req("/help")
        self.assertEqual(code, 200)
        self.assertIn(W.TAG, body)
        code, js, hd = self.req("/webmode/web.js")
        self.assertIn(b"pickByUpload", js)

    def test_mac_only_routes_are_stood_in_for(self):
        code, body, _ = self.req("/quit", self.form())
        self.assertIn(b"signed out", body)                                          # on the web, Quit signs out
        self.assertEqual(json.loads(self.req("/pick-file", self.form(ext="docx"))[1]), {"path": ""})
        self.assertEqual(json.loads(self.req("/pick-folder", self.form())[1]), {"path": ""})
        with mock.patch("webbrowser.open") as wb:
            self.assertEqual(json.loads(self.req("/open-url?u=https%3A%2F%2Fexample.org")[1]), {"ok": True})
            wb.assert_not_called()

    def test_show_in_finder_becomes_a_download(self):
        (self.root / "build").mkdir(exist_ok=True)
        (self.root / "build" / "ch.pdf").write_bytes(b"%PDF-1.4 test")
        import exports as X
        with mock.patch.object(X, "reveal") as rv, mock.patch.object(X, "open_file") as of:
            j = json.loads(self.req("/reveal", self.form(p="build/ch.pdf"))[1])
            self.assertTrue(json.loads(self.req("/layout/open", self.form(p="build/ch.pdf"))[1])["download"])
            rv.assert_not_called()
            of.assert_not_called()
        self.assertTrue(j["ok"])
        code, body, _ = self.req(j["download"])
        self.assertEqual((code, body), (200, b"%PDF-1.4 test"))
        self.assertFalse(json.loads(self.req("/reveal", self.form(p="../etc/passwd"))[1])["ok"])
        self.assertEqual(self.req("/reveal", "token=wrong&p=build/ch.pdf".encode())[0], 403)

    def test_upload_lands_in_the_project(self):
        v = SV.pick({})["name"]
        from urllib.parse import quote
        code, body, _ = self.req(f"/webmode/upload?v={quote(v)}&name=..%2Fref.docx", b"PK-data", {"X-Token": SV.TOKEN})
        self.assertEqual(code, 200)
        p = Path(json.loads(body)["path"])
        self.assertEqual(p, self.root / "uploads" / "ref.docx")
        self.assertEqual(p.read_bytes(), b"PK-data")
        code, body, _ = self.req(f"/webmode/upload?v={quote(v)}&name=ref.docx", b"PK-2", {"X-Token": SV.TOKEN})
        self.assertEqual(Path(json.loads(body)["path"]).name, "ref-2.docx")
        self.assertEqual(self.req("/webmode/upload?name=x", b"data", {"X-Token": "nope"})[0], 403)

    def test_comments_and_saved_versions_carry_the_person_signed_in(self):
        import subprocess

        import prefs as PF
        import who as WHO
        real = subprocess.Popen, threading.Thread.start
        self.addCleanup(lambda: (setattr(subprocess, "Popen", real[0]), setattr(threading.Thread, "start", real[1])))
        WHO.install()
        with mock.patch.object(PF, "FILE", Path(self.tmp.name) / "prefs.json"):
            ann, bob = self.auth, "Basic " + base64.b64encode(b"bob:a-long-password").decode()
            seen = {}
            for auth, full in ((ann, "Ann Smith"), (bob, "")):
                self.auth = auth
                if full:
                    self.assertTrue(json.loads(self.req("/prefs/save", self.form(name=full, email="ann@example.org"))[1])["ok"])
                self.ch().write_text(self.text() + "\nMore, by " + (full or "bob") + ".\n", encoding="utf-8")
                j = json.loads(self.req("/versions/save", self.form(label="x"))[1])
                self.assertTrue(j["ok"], j)
                seen[full or "bob"] = subprocess.run(["git", "log", "-1", "--format=%an <%ae>"], cwd=self.root, capture_output=True, text=True).stdout.strip()
                self.assertIn(f'"me": "{full or "bob"}"', self.req("/write/01-first")[1].decode())
            self.assertEqual(seen, {"Ann Smith": "Ann Smith <ann@example.org>", "bob": "bob <bob@localhost>"})
            self.assertEqual(json.loads(self.req("/prefs")[1])["prefs"]["name"], "")       # Ann's settings are not Bob's


class People(VolumeCase):
    """Sign-in with the page, each person's own projects, copies in and out, accounts."""
    git = True

    def setUp(self):
        super().setUp()
        import webspace as WS
        import who as WHO
        self.WS, self.WHO = WS, WHO
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"VE_PEOPLE_DIR": str(Path(self.tmp.name) / "people")})
        env.start()
        self.addCleanup(env.stop)
        self.acc = quick_accounts(Path(self.tmp.name) / "accounts.json", ann="a-long-password", bob="b-long-password")
        SV.ROOT_OVERRIDE = None
        WS.install()
        self.addCleanup(WS.uninstall)
        self.addCleanup(WHO.set_user, None)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), W.make_handler(SV, self.acc, log=False))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.jars = {}

    def req(self, who, path, data=None, headers=None):
        import http.cookiejar
        jar = self.jars.setdefault(who, http.cookiejar.CookieJar())

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=dict(headers or {}))
        try:
            with op.open(r, timeout=60) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as ex:
            return ex.code, ex.read(), ex.headers

    def sign_in(self, who, pw):
        from urllib.parse import urlencode
        return self.req(who, "/login", urlencode({"name": who, "password": pw, "next": "/webmode/projects"}).encode())

    def zip_of(self, root):
        import io
        import zipfile
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for f in root.rglob("*"):
                if f.is_file() and ".git" not in f.parts:
                    z.write(f, Path("My Book") / f.relative_to(root))
        return b.getvalue()

    def test_sign_in_page_and_cookie(self):
        code, _, hd = self.req("ann", "/workspace", headers={"Accept": "text/html"})
        self.assertEqual((code, hd["Location"]), (303, "/login?next=%2Fworkspace"))
        self.assertIn(b"do not match", self.sign_in("ann", "wrong-password")[1])
        code, _, hd = self.sign_in("ann", "a-long-password")
        self.assertEqual((code, hd["Location"]), (303, "/webmode/projects"))
        self.assertIn("HttpOnly", hd["Set-Cookie"])
        self.assertEqual(json.loads(self.req("ann", "/webmode/whoami")[1])["user"], "ann")
        self.assertEqual(self.req("ann", "/login?next=//evil.example", headers={"Accept": "text/html"})[2]["Location"], "/workspace")
        self.req("ann", "/quit", b"")
        self.assertEqual(self.req("ann", "/webmode/whoami")[0], 401)
        self.assertIn(b"signed out", self.req("ann", "/login?bye=1", headers={"Accept": "text/html"})[1])

    def test_each_person_has_their_own_projects(self):
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        code, body, _ = self.req("ann", "/webmode/projects/zip?name=My%20Book.zip", self.zip_of(self.root), {"X-Token": SV.TOKEN})
        j = json.loads(body)
        self.assertTrue(j["ok"], j)
        from urllib.parse import parse_qs, quote, urlparse
        name = parse_qs(urlparse(j["go"]).query)["v"][0]
        q = quote(name)
        home = self.WS.home("ann")
        copy = home / "Documents" / "Volumes" / "My Book"
        self.assertTrue((copy / "chapters").is_dir())
        st = json.loads(self.req("ann", f"/webmode/state?v={q}")[1])
        self.assertTrue(st["project"]["temporary"])
        self.assertTrue(st["project"]["saved"])                   # just as the .zip had it
        self.assertIn(f"<b>{name}</b>".encode(), self.req("ann", "/webmode/projects")[1])
        self.assertNotIn(f"<b>{name}</b>".encode(), self.req("bob", "/webmode/projects")[1])
        self.assertIsNone(json.loads(self.req("bob", f"/webmode/state?v={q}")[1])["project"])
        # a change makes it unsaved until downloaded again
        ch = next((copy / "chapters").glob("*.md"))
        time.sleep(1.1)
        ch.write_text(ch.read_text(encoding="utf-8") + "\nMore.\n", encoding="utf-8")
        self.assertFalse(json.loads(self.req("ann", f"/webmode/state?v={q}")[1])["project"]["saved"])
        (copy / "build").mkdir(exist_ok=True)
        (copy / "build" / "x.pdf").write_bytes(b"%PDF")
        code, data, hd = self.req("ann", f"/webmode/zip?v={q}")
        import io
        import zipfile
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        self.assertIn(f"My Book/chapters/{ch.name}", names)
        self.assertFalse(any("/build/" in n for n in names))
        self.assertTrue(json.loads(self.req("ann", f"/webmode/state?v={q}")[1])["project"]["saved"])
        # folders outside her own space are refused
        from urllib.parse import urlencode
        code, body, _ = self.req("ann", "/volumes/open", urlencode({"token": SV.TOKEN, "folder": str(self.root)}).encode())
        self.assertEqual(code, 403)
        # bob cannot fetch it by name
        self.assertEqual(self.req("bob", f"/webmode/zip?v={q}")[0], 404)

    def test_build_tools_go_into_the_project_and_its_zip(self):
        import io
        import zipfile
        from urllib.parse import quote, urlencode
        import engine as E
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        src = Path(self.tmp.name) / "plain"
        import volumes as VOLS
        VOLS.scaffold(src, "Plain", "paper")
        j = json.loads(self.req("ann", "/webmode/projects/zip?name=Plain.zip", self.zip_of(src), {"X-Token": SV.TOKEN})[1])
        self.assertTrue(j["ok"], j)
        copy = next(p for p in (self.WS.home("ann") / "Documents" / "Volumes").iterdir() if p.is_dir())
        self.WHO.set_user("ann")
        import volume as V
        name = V.load_cfg()["volumes"][0]["name"]
        self.WHO.set_user(None)
        self.assertIn(b"Include build tools", self.req("ann", "/webmode/projects")[1])
        form = urlencode({"token": SV.TOKEN, "name": name}).encode()
        self.req("ann", "/webmode/projects/tools", urlencode({"token": "wrong", "name": name}).encode())
        self.req("bob", "/webmode/projects/tools", form)          # not his project
        self.assertFalse(E.own_tools(copy))
        time.sleep(1.1)
        code, _, hd = self.req("ann", "/webmode/projects/tools", form)
        self.assertEqual(code, 303)
        self.assertIn("build%20tools", hd["Location"])
        self.assertTrue(E.own_tools(copy))
        page = self.req("ann", "/webmode/projects")[1]
        self.assertNotIn(b"Include build tools", page)
        self.assertIn(b"Has its own build tools", page)
        self.assertFalse(json.loads(self.req("ann", f"/webmode/state?v={quote(name)}")[1])["project"]["saved"])   # not in the .zip yet
        names = zipfile.ZipFile(io.BytesIO(self.req("ann", f"/webmode/zip?v={quote(name)}")[1])).namelist()
        self.assertTrue(any(n.endswith("/scripts/common/project.py") for n in names))
        self.assertIn(b"already has its own", self.req("ann", "/webmode/projects/tools", form)[1])

    def test_new_project_in_the_persons_own_space(self):
        from urllib.parse import urlencode
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        code, page, _ = self.req("ann", "/new")
        self.assertEqual(code, 200)
        self.assertNotIn(b"data-share=github", page)
        self.assertNotIn(b"data-share=folder", page)
        self.assertIn(b"Not shared yet", page)
        spec = {"kind": "paper", "src": "new", "title": "A Web Paper", "parent": "/elsewhere", "share": "github", "history": True, "git_name": "Ann"}
        code, _, hd = self.req("ann", "/new/create", urlencode({"token": SV.TOKEN, "spec": json.dumps(spec)}).encode())
        self.assertEqual(code, 303)
        self.assertTrue(hd["Location"].startswith("/job/"))
        for _ in range(150):
            st = json.loads(self.req("ann", "/api" + hd["Location"])[1])
            if st.get("status") in ("done", "failed"):
                break
            time.sleep(0.2)
        self.assertEqual(st.get("status"), "done", st.get("lines"))
        jid = hd["Location"].rsplit("/", 1)[1]
        code, _, h2 = self.req("ann", f"/new/open?job={jid}")
        self.assertEqual((code, h2["Location"]), (302, "/workspace?v=A-Web-Paper"))     # "Open it" opens the new paper
        self.assertIn(b"/new/open?job=", self.req("ann", hd["Location"])[1])
        made = list(self.WS.projects_dir("ann").iterdir())
        self.assertEqual(len(made), 1)
        self.assertTrue((made[0] / "paper.md").exists())
        self.assertIn(b"<b>A-Web-Paper</b>", self.req("ann", "/webmode/projects")[1])
        self.assertNotIn(b"A-Web-Paper", self.req("bob", "/webmode/projects")[1])

    def test_settings_are_the_persons_own_and_setup_is_for_admins(self):
        import json as _j
        u = self.acc._load()
        u["users"]["bob"].update(full="Bob Builder", email="bob@example.org")
        self.acc._save()
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        page = self.req("bob", "/app-settings")[1]
        self.assertNotIn(b">Setup and updates</a>", page)
        self.assertIn(b"style='display:none'>New papers and volumes go in", page)
        self.assertEqual(self.req("bob", "/setup", headers={"Accept": "text/html"})[0], 403)
        self.assertIn(b">Setup and updates</a>", self.req("ann", "/app-settings")[1])
        prefs = Path(self.tmp.name) / "people" / "bob" / "prefs.json"
        if not prefs.exists():
            prefs = next(Path(self.tmp.name).rglob("bob/prefs.json"))
        self.assertEqual(_j.loads(prefs.read_text())["name"], "Bob Builder")

    def test_first_visit_explains_temporary_copies(self):
        from urllib.parse import urlencode
        code, _, hd = self.req("bob", "/login", urlencode({"name": "bob", "password": "b-long-password", "next": "/workspace"}).encode())
        self.assertEqual(hd["Location"], "/webmode/projects")
        page = self.req("bob", "/webmode/projects")[1]
        self.assertIn(b"the server is not your storage", page)
        self.assertIn(b"deleted after 7 days", page)
        self.req("bob", "/webmode/noticed", urlencode({"token": SV.TOKEN}).encode())
        self.assertNotIn(b"the server is not your storage", self.req("bob", "/webmode/projects")[1])

    def test_tilde_is_the_persons_folder(self):
        self.WHO.set_user("ann")
        self.assertEqual(Path("~/Documents").expanduser(), self.WS.home("ann") / "Documents")
        self.assertEqual(Path.home(), self.WS.home("ann"))
        self.assertEqual(self.WS.outside(["/etc/passwd", "/workspace?v=x"], "ann"), "/etc/passwd")
        self.assertEqual(self.WS.outside(["~/Documents/Volumes/x", "/saved-versions", "plain words"], "ann"), "")
        self.WHO.set_user(None)
        self.assertNotEqual(Path.home(), self.WS.home("ann"))

    def test_no_way_of_naming_a_folder_opens_anothers_project(self):
        from urllib.parse import urlencode
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        self.req("ann", "/webmode/projects/zip?name=mine.zip", self.zip_of(self.root), {"X-Token": SV.TOKEN})
        self.req("bob", "/webmode/projects/zip?name=his.zip", self.zip_of(self.root), {"X-Token": SV.TOKEN})
        his = str(self.WS.home("bob") / "Documents" / "Volumes" / "My Book")
        for folder in (his, " " + his, "\t" + his + "\n", os.path.relpath(his), " " + os.path.relpath(his), "~/../bob/Documents/Volumes/My Book"):
            for kind in ("application/x-www-form-urlencoded", "text/plain"):
                code = self.req("ann", "/volumes/open", urlencode({"token": SV.TOKEN, "folder": folder}).encode(), {"Content-Type": kind})[0]
                self.assertEqual(code, 403, (folder, kind))
        self.WHO.set_user("ann")
        self.addCleanup(self.WHO.set_user, None)
        import volumes as VOLS
        with self.assertRaises(ValueError):                      # nor from inside the app
            VOLS.adopt(his)
        out = self.WS.outside
        self.assertTrue(out(["../../../../bob/Documents/Volumes/My Book/project"], "ann"))      # with .. from a project
        self.assertTrue(out([json.dumps({"files": [his]})], "ann"))                             # inside JSON
        self.assertFalse(out(["chapters/one.md", "../bib/volume.bib", "and/or", "/", "a line\n/etc/passwd\nof text"], "ann"))

    def test_a_job_is_its_persons(self):
        import exports as X
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        self.WHO.set_user("ann")
        jid = X.start_job("t", ["true"], Path(self.tmp.name), dict(os.environ), project=None)
        self.WHO.set_user(None)
        self.assertEqual(self.req("ann", f"/api/job/{jid}")[0], 200)
        self.assertEqual(self.req("bob", f"/api/job/{jid}")[0], 404)

    def test_a_zip_cannot_bring_settings_that_run_programs(self):
        import io
        import subprocess
        import zipfile
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("p/paper.md", "Text.\n")
            z.writestr("p/.git/HEAD", "ref: refs/heads/main\n")
            z.writestr("p/.git/config", '[core]\n\tfsmonitor = touch x\n[include]\n\tpath = /x\n[remote "origin"]\n\turl = https://example.org/a.git\n'
                                        '[remote "other"]\n\turl = /srv/someone\n')
            z.writestr("p/.git/hooks/pre-commit", "#!/bin/sh\n")
            z.writestr("p/.git/objects/info/alternates", "/srv/someone/objects\n")
        self.WHO.set_user("ann")
        self.addCleanup(self.WHO.set_user, None)
        self.WS.open_zip("ann", b.getvalue(), "p.zip")
        g = self.WS.projects_dir("ann") / "p" / ".git"
        cfg = subprocess.run(["git", "config", "--file", str(g / "config"), "--list"], capture_output=True, text=True).stdout
        self.assertIn("remote.origin.url=https://example.org/a.git", cfg)
        for bad in ("fsmonitor", "include", "/srv/someone"):
            self.assertNotIn(bad, cfg)
        self.assertFalse((g / "hooks").exists() or (g / "objects" / "info" / "alternates").exists())

    def test_a_file_no_version_holds_yet_is_unsaved_work(self):
        import subprocess
        run = lambda *a, cwd: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.org", *a], cwd=cwd, check=True, capture_output=True)  # noqa: E731
        p = self.WS.projects_dir("ann") / "p"
        far = Path(self.tmp.name) / "far.git"
        p.mkdir(parents=True)
        run("init", "-q", "--bare", str(far), cwd=self.tmp.name)
        run("init", "-q", "-b", "main", cwd=p)
        (p / "paper.md").write_text("x")
        run("add", "-A", cwd=p)
        run("commit", "-qm", "one", cwd=p)
        run("remote", "add", "origin", str(far), cwd=p)
        run("push", "-qu", "origin", "main", cwd=p)
        self.assertTrue(self.WS.describe("ann", str(p))["saved"])
        (p / "new-chapter.md").write_text("words")
        d = self.WS.describe("ann", str(p))
        self.assertFalse(d["saved"])
        self.assertGreater(d["deleted_after"], time.time() + 29 * 86400)

    def test_a_new_password_ends_the_old_one(self):
        old = {"Authorization": "Basic " + base64.b64encode(b"bob:b-long-password").decode()}
        self.assertEqual(self.req("x", "/webmode/whoami", headers=old)[0], 200)
        self.acc.add("bob", "another-long-one")
        self.assertEqual(self.req("x", "/webmode/whoami", headers=old)[0], 401)

    def test_unused_copies_are_swept(self):
        self.sign_in("ann", "a-long-password")
        self.req("ann", "/webmode/projects/zip?name=b.zip", self.zip_of(self.root), {"X-Token": SV.TOKEN})
        copy = self.WS.home("ann") / "Documents" / "Volumes" / "My Book"
        self.assertEqual(self.WS.sweep(time.time() + 3 * 86400), [])
        self.assertEqual(self.WS.sweep(time.time() + 8 * 86400), ["ann: My Book"])
        self.assertFalse(copy.exists())
        self.assertNotIn(b"Delete from the server</button>", self.req("ann", "/webmode/projects")[1])

    def test_admins_invite(self):
        from urllib.parse import urlencode
        self.sign_in("ann", "a-long-password")
        self.sign_in("bob", "b-long-password")
        self.assertEqual(self.req("bob", "/webmode/accounts")[0], 403)
        body = self.req("ann", "/webmode/accounts/act", urlencode({"token": SV.TOKEN, "act": "invite", "full": "Cy Young", "email": "cy@example.org"}).encode())[1].decode()
        code_ = re.search(r"/invite/([\w-]+)", body).group(1)
        self.assertIn(b"Welcome to Suntagma, Cy Young", self.req("cy", f"/invite/{code_}")[1])
        self.assertIn(b"value=\"cy\"", self.req("cy", f"/invite/{code_}")[1])
        code, _, hd = self.req("cy", f"/invite/{code_}", urlencode({"name": "cy", "password": "c-long-password", "again": "c-long-password"}).encode())
        self.assertEqual((code, hd["Location"]), (303, "/webmode/projects"))
        self.assertEqual(json.loads(self.req("cy", "/webmode/whoami")[1])["user"], "cy")
        self.assertIn(b"no longer works", self.req("dee", f"/invite/{code_}")[1])
        self.req("ann", "/webmode/accounts/act", urlencode({"token": SV.TOKEN, "act": "remove", "name": "cy"}).encode())
        self.assertEqual(self.req("cy", "/webmode/whoami")[0], 401)

    def test_first_account_on_a_fresh_start(self):
        from urllib.parse import urlencode
        import webaccounts as WA
        fresh = WA.Accounts(Path(self.tmp.name) / "fresh.json", legacy=Path(self.tmp.name) / "none.txt")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), W.make_handler(SV, fresh, log=False))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_address[1]
        code, _, hd = self.req("me", "/", headers={"Accept": "text/html"})
        self.assertEqual((code, hd["Location"]), (303, "/first-account"))
        self.assertIn(b"Make the first account", self.req("me", "/first-account")[1])
        self.assertIn(b"not the same", self.req("me", "/first-account", urlencode({"name": "me", "password": "a-long-password", "again": "x"}).encode())[1])
        code, _, hd = self.req("me", "/first-account", urlencode({"name": "me", "full": "Me Myself", "password": "a-long-password", "again": "a-long-password"}).encode())
        self.assertEqual((code, hd["Location"]), (303, "/webmode/projects"))
        self.assertTrue(fresh.is_admin("me"))
        self.assertEqual(json.loads(self.req("me", "/webmode/whoami")[1])["user"], "me")
        self.assertEqual(self.req("me", "/", headers={"Accept": "text/html"})[2]["Location"], "/webmode/projects")


if __name__ == "__main__":
    unittest.main()
