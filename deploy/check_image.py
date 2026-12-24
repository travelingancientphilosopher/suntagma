#!/usr/bin/env python3
"""check_image.py IMAGE --- starts the server image and uses it the way people do, over HTTP.

The release workflow runs it before an image is published (.github/workflows/server-image.yml), and it runs anywhere
Docker does:   python3 deploy/check_image.py suntagma

It makes an account, signs in, invites a second person, makes a paper, a volume and a facing translation, builds their PDF
and Word files, hands a project over as a .zip, checks that people see only their own projects, and then replaces the
container, as an update does, to see that accounts and projects are still there. It works with a container and a volume of
its own and removes both at the end. Standard library only.
"""
import http.cookiejar
import io
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

NAME, VOLUME, MEMORY = "suntagma-check", "suntagma-check-data", "900m"      # the memory limit of docker-compose.npm.yml
ANN, BOB = "ann-has-a-long-password", "bob-has-a-long-password"
PAPER = """---
title: "Measuring the Sky"
author:
  - name: Ann Example
---

# Introduction

The Greek for *sky* is οὐρανός.[^1] {>>Is this the right word?<<}

[^1]: A note, with ἀήρ in it.
"""


def docker(*a: str, ok: bool = True, **kw) -> str:
    r = subprocess.run(["docker", *a], capture_output=True, text=True, **kw)
    if ok and r.returncode:
        raise SystemExit(f"docker {' '.join(a)}\n{r.stdout}{r.stderr}")
    return r.stdout + ("" if ok else r.stderr)


def say(what: str) -> None:
    print(f"ok  {what}", flush=True)


def need(cond, what: str, detail="") -> None:
    if not cond:
        raise SystemExit(f"FAILED: {what}\n{detail}\n--- the container's log ---\n{docker('logs', '--tail', '40', NAME, ok=False)}")
    say(what)


def start(image: str) -> str:
    """The container, with the volume; its address once it answers."""
    docker("run", "-d", "--name", NAME, "-v", f"{VOLUME}:/data", "-p", "127.0.0.1::8765", "--memory", MEMORY, "--cpus", "1", image)
    base = "http://" + docker("port", NAME, "8765/tcp").split()[0]
    for _ in range(60):
        try:
            if urllib.request.urlopen(base + "/webmode/health", timeout=3).read() == b"ok":
                return base
        except OSError:
            time.sleep(1)
    need(False, "the app answers")
    return ""


class Person:
    def __init__(self, base: str):
        self.base = base
        self.jar = http.cookiejar.CookieJar()

        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        self.web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), Stay)

    def req(self, path: str, data=None, **headers):
        if isinstance(data, dict):
            data = urlencode(data).encode()
        r = urllib.request.Request(self.base + path, data=data, headers={k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with self.web.open(r, timeout=120) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as ex:
            return ex.code, ex.read(), ex.headers

    def sign_in(self, name: str, pw: str):
        return self.req("/login", {"name": name, "password": pw})

    def token(self) -> str:
        """What the app's pages send along with every change (new each time the app starts)."""
        m = re.search(rb"name=token value=[\"']([\w-]+)", self.req("/webmode/projects")[1])
        return m.group(1).decode() if m else ""

    def job(self, jid: str, what: str) -> dict:
        t = time.time()
        while time.time() - t < 600:
            j = json.loads(self.req(f"/api/job/{jid}")[1])
            if j["status"] != "running":
                need(j["status"] == "done", f"{what} ({j['secs']} s)", "\n".join(j["lines"][-40:]))
                return j
            time.sleep(0.5)
        need(False, f"{what}: still running after 10 minutes")
        return {}

    def new(self, kind: str, title: str, **more) -> str:
        """A new project, made the way the New project page does; its name in the app."""
        spec = {"kind": kind, "src": "new", "title": title, "history": True, "share": "none", "git_name": "", **more}
        where = self.req("/new/create", {"token": self.token(), "spec": json.dumps(spec)})[2].get("Location") or ""
        jid = re.search(r"/job/(\w+)", where)
        need(jid, f"a new {kind} is started", where)
        self.job(jid.group(1), f"a new {kind} is made")
        to = self.req("/new/open?job=" + jid.group(1))[2].get("Location") or ""
        name = parse_qs(urlparse(to).query).get("v")
        need(name, f"the new {kind} opens", to)
        need(self.req(to)[0] == 200, f"its window is there")
        return name[0]

    def build(self, v: str, what: str, starts: bytes, **form) -> bytes:
        code, body, _ = self.req(f"/layout/run?v={quote(v)}", {"token": self.token(), **form})
        j = json.loads(body) if code == 200 else {}
        need(j.get("ok"), f"{what}: started", body[:500])
        got = self.job(j["job"], what)["output"]
        code, data, _ = self.req(f"/file?p={quote(got)}&v={quote(v)}")
        need(code == 200 and data.startswith(starts) and len(data) > 3000, f"{what}: downloaded, {len(data) // 1024} KB", (code, data[:200]))
        return data


def pdf_text(data: bytes) -> str:
    r = subprocess.run(["docker", "exec", "-i", NAME, "python3", "-c", "import sys,pymupdf;d=pymupdf.open(stream=sys.stdin.buffer.read(),filetype='pdf');"
                        "sys.stdout.buffer.write((str(len(d))+' pages\\n'+''.join(p.get_text() for p in d)).encode())"], input=data, capture_output=True)
    return r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def run(image: str) -> None:
    out = docker("run", "--rm", "-v", f"{VOLUME}:/data", "-e", f"VE_PASSWORD={ANN}", image, "adduser", "ann", "--admin", "--name", "Ann Example")
    need("(admin)" in out, "the first account is made", out)
    base = start(image)
    say("the app starts and answers")
    found = docker("exec", NAME, "python3", "/app/webmode.py", "check", ok=False)
    print(found.rstrip())
    need(not [ln for ln in found.splitlines() if ln.startswith("  NO ") and "optional" not in ln], "everything the builds need is in the image")

    ann, bob, nobody = Person(base), Person(base), Person(base)
    need(nobody.req("/workspace")[0] == 401, "without signing in, there is nothing to see")
    need(b"do not match" in ann.sign_in("ann", "not-the-password")[1], "a wrong password is refused")
    need(ann.sign_in("ann", ANN)[0] == 303 and json.loads(ann.req("/webmode/whoami")[1])["admin"], "ann signs in, as an admin")
    page = ann.req("/webmode/accounts/act", {"token": ann.token(), "act": "invite", "full": "Bob Example"})[1].decode()
    link = re.search(r"/invite/[\w-]+", page)
    need(link and b"Bob Example" in bob.req(link.group(0))[1], "ann's invitation link works")
    need(bob.req(link.group(0), {"name": "bob", "password": BOB, "again": BOB})[0] == 303, "bob makes his account")
    need(bob.req("/webmode/accounts")[0] == 403, "bob cannot manage accounts")

    paper = ann.new("paper", "Measuring the Sky")
    folder = docker("exec", NAME, "sh", "-c", "ls -d /data/.config/suntagma/people/ann/Documents/Volumes/*/").split("\n")[0].rstrip("/")
    subprocess.run(["docker", "exec", "-i", NAME, "sh", "-c", 'cat > "$1/paper.md"', "sh", folder], input=PAPER.encode(), check=True)
    pdf = pdf_text(ann.build(paper, "the paper's PDF", b"%PDF", chapter="paper", fmt="pdf"))
    need("Measuring the Sky" in pdf and "οὐρανός" in pdf and "ἀήρ" in pdf, "the PDF has the title, the Greek and the note", pdf[:1500])
    word = zipfile.ZipFile(io.BytesIO(ann.build(paper, "the paper as a Word file", b"PK", chapter="paper", fmt="docx", aud="press")))
    need("οὐρανός" in word.read("word/document.xml").decode(), "the Word file has the text")
    word = zipfile.ZipFile(io.BytesIO(ann.build(paper, "the Word file with comments", b"PK", chapter="paper", fmt="docx", aud="editors")))
    need("word/comments.xml" in word.namelist() and "right word" in word.read("word/comments.xml").decode(), "the comment is a Word comment")
    ann.build(paper, "the paper as an EPUB", b"PK", chapter="paper", fmt="epub")

    code, data, hd = ann.req(f"/webmode/zip?v={quote(paper)}")
    need(code == 200 and data[:2] == b"PK", "ann downloads the project as a .zip")
    need(bob.req(f"/webmode/zip?v={quote(paper)}")[0] == 404, "bob cannot reach ann's project")
    j = json.loads(bob.req("/webmode/projects/zip?name=" + quote("From Ann.zip"), data, X_Token=bob.token())[1])
    need(j.get("ok"), "bob opens the .zip as his own project", j)
    his = parse_qs(urlparse(j["go"]).query)["v"][0]
    need("οὐρανός" in pdf_text(bob.build(his, "bob's PDF of it", b"%PDF", chapter="paper", fmt="pdf")), "bob's PDF has the text")

    book = ann.new("facing", "Definitions", facing={"left": "grc", "right": "en", "extras": ["intro", "comm", "bib", "idx"],
                                                    "text": "Σημεῖόν ἐστιν, οὗ μέρος οὐθέν.\n\nΓραμμὴ δὲ μῆκος ἀπλατές."})
    text = pdf_text(ann.build(book, "the translation's PDF, with LaTeX", b"%PDF", chapter="@book", fmt="pdf"))
    need("Σημεῖόν" in text, "the translation's PDF has the Greek", text[:1500])

    volume = ann.new("volume", "Essays on the Sky")
    folder = docker("exec", NAME, "sh", "-c", "ls -d /data/.config/suntagma/people/ann/Documents/Volumes/Essays*/").strip().rstrip("/")
    subprocess.run(["docker", "exec", "-i", NAME, "sh", "-c", 'mkdir -p "$1/chapters" && cd "$1/chapters" && cat > 01-sky.md && '
                    'sed -i "s/^contents: *\\[\\]/contents:\\n  - 01-sky/" _toc.yaml', "sh", folder], input=PAPER.encode(), check=True)
    text = pdf_text(ann.build(volume, "the whole volume's PDF, with LaTeX", b"%PDF", chapter="01-sky", scope="volume", fmt="pdf"))
    need("οὐρανός" in text and "ἀήρ" in text, "the volume's PDF has the chapter", text[:1500])
    need(docker("inspect", "-f", "{{.State.OOMKilled}} {{.RestartCount}}", NAME).split() == ["false", "0"], f"{MEMORY} of memory was enough")

    t = time.time()
    docker("stop", NAME)
    need(time.time() - t < 9, f"the app stops when asked ({time.time() - t:.0f} s)")
    docker("rm", NAME)
    again = start(image)
    for p in (ann, bob):
        p.base = again
    need(json.loads(ann.req("/webmode/whoami")[1])["user"] == "ann", "after a new container ann is still signed in")
    need(paper.encode() in ann.req("/webmode/projects")[1], "her projects are still there")
    need(bob.sign_in("bob", BOB)[0] == 303, "bob signs in again")
    need("οὐρανός" in pdf_text(bob.build(his, "his project builds again", b"%PDF", chapter="paper", fmt="pdf")), "with its text")


def clean() -> None:
    docker("rm", "-f", NAME, ok=False)
    docker("volume", "rm", "-f", VOLUME, ok=False)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    clean()
    try:
        run(sys.argv[1])
    finally:
        clean()
    print("The image works.")
