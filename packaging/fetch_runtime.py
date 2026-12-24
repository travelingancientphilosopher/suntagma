#!/usr/bin/env python3
"""fetch_runtime.py --- put the programs the desktop app needs into desktop/runtime/, for the Mac, Windows or Linux.

    python3 packaging/fetch_runtime.py                       # for the system this runs on
    python3 packaging/fetch_runtime.py --make "$(which make)"  # ... and copy a GNU make in too

`cargo tauri build` then puts desktop/runtime/python/ and desktop/runtime/bin/ into the app (tauri.windows.conf.json,
tauri.linux.conf.json; on the Mac tauri.release.conf.json, which packaging/build_mac.sh names), and the app starts its
server with that Python and finds pandoc, Typst and make there. It runs on the system it builds for (on the Mac
build_mac.sh runs it, for the others GitHub Actions, see .github/workflows/desktop.yml): pip installs the packages of
packaging/requirements.txt into the bundled Python, and those have compiled parts for one system only.

What goes in:
    python/   a relocatable CPython (astral-sh/python-build-standalone) with the packages (pywebview left out: the
              desktop app is its own window). On Windows, python3.exe next to python.exe, for the Makefile's recipes.
    bin/      pandoc 3 and Typst (the official builds), and GNU make: the one --make names, or on the Mac conda-forge's
              build (it needs nothing beside it), so that a Mac without Apple's developer tools can export too.
    licenses/ each program's license text, the app's own LICENSE and THIRD-PARTY-NOTICES.md, and SOURCES.txt (the exact
              versions and where their source code is: pandoc and make are under the GPL).
Another program to carry (one file that runs by itself) is one more entry in EXTRA.
Standard library only. Pin the downloads with PYTHON_URL=..., PANDOC_URL=... and TYPST_URL=...; GITHUB_TOKEN avoids the
API's rate limit. pandoc and Python: the newest; Typst: TYPST below, since its new versions change the language.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SKIP = {"pywebview"}          # the desktop app has its own window
TYPST = "0.14.0"              # as in deploy/Dockerfile
# GNU make for the Mac, one file that uses only the system's own library: (address, sha256)
MAC_MAKE = {
    "aarch64": ("https://conda.anaconda.org/conda-forge/osx-arm64/make-4.3-he57ea6c_1.tar.bz2",
                "a011e3e1c4caec821eb4213d0a0154d39e5f81a44d2e8bafe6f84e7840c3909e"),
    "x86_64": ("https://conda.anaconda.org/conda-forge/osx-64/make-4.3-h22f3db7_1.tar.bz2",
               "adef15126b518548b69ecaef24e22f88fa0a6358bd3c11e791af214f7344983b"),
}


def typst_url(os_: str, arch: str) -> str:
    name = {"windows": "x86_64-pc-windows-msvc.zip", "linux": f"{arch}-unknown-linux-musl.tar.xz", "macos": f"{arch}-apple-darwin.tar.xz"}[os_]
    return f"https://github.com/typst/typst/releases/download/v{TYPST}/typst-{name}"


# programs that are one file each: name -> address for this system and chip
EXTRA = {"typst": lambda os_, arch: os.environ.get("TYPST_URL") or typst_url(os_, arch)}


def system() -> str:
    s = platform.system()
    return {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(s, s.lower())


def machine() -> str:
    m = platform.machine().lower()
    return "aarch64" if m in ("arm64", "aarch64") else "x86_64" if m in ("amd64", "x86_64", "x64") else m


def python_triple(os_: str, arch: str) -> str:
    return {"windows": f"{arch}-pc-windows-msvc", "linux": f"{arch}-unknown-linux-gnu", "macos": f"{arch}-apple-darwin"}[os_]


def pandoc_pattern(os_: str, arch: str) -> str:
    if os_ == "windows":
        return r"^pandoc-[0-9.]+-windows-x86_64\.zip$"
    if os_ == "linux":
        return rf"^pandoc-[0-9.]+-linux-{'arm64' if arch == 'aarch64' else 'amd64'}\.tar\.gz$"
    return rf"^pandoc-[0-9.]+-{'arm64' if arch == 'aarch64' else 'x86_64'}-macOS\.zip$"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "suntagma-build"})
    tok = os.environ.get("GITHUB_TOKEN")
    if tok and url.startswith("https://api.github.com/"):
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def latest_asset(repo: str, pattern: str) -> str:
    rx = re.compile(pattern)
    d = json.loads(get(f"https://api.github.com/repos/{repo}/releases/latest"))
    for a in d["assets"]:
        if rx.search(a["name"]):
            return a["browser_download_url"]
    sys.exit(f"no file in the latest release of {repo} matches {pattern}")


def download(url: str, cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    f = cache / url.rsplit("/", 1)[-1].replace("%2B", "+")
    if not f.exists():
        print("downloading", url, flush=True)
        tmp = f.with_suffix(f.suffix + ".part")
        tmp.write_bytes(get(url))
        tmp.replace(f)
    return f


def untar(path: Path, dest: Path) -> None:
    with tarfile.open(path) as t:
        try:
            t.extractall(dest, filter="tar")
        except TypeError:          # Python before 3.12
            t.extractall(dest)


def take_program(name: str, archive: Path, work: Path, out: Path, os_: str) -> Path:
    """The program `name` out of a downloaded .zip or .tar.*, put into bin/."""
    d = work / name
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(d)
    else:
        untar(archive, d)
    exe = name + (".exe" if os_ == "windows" else "")
    found = next((p for p in d.rglob(exe) if p.is_file()), None)
    if not found:
        sys.exit(f"no {exe} in {archive}")
    to = out / "bin" / exe
    shutil.copy2(found, to)
    to.chmod(0o755)
    for lic in d.rglob("*"):                    # the program's own license text goes along with it
        if lic.is_file() and re.match(r"(?i)(copying|licen[cs]e|notice)", lic.name) and lic.stat().st_size < 400_000:
            shutil.copy2(lic, out / "licenses" / f"{name}-{lic.name}")
    return to


# where the source of each program is, from its version (GPL: the source must be offered with the program)
SOURCE = {
    "pandoc": lambda v: f"https://github.com/jgm/pandoc/archive/refs/tags/{v}.tar.gz",
    "typst": lambda v: f"https://github.com/typst/typst/archive/refs/tags/v{v}.tar.gz",
    "make": lambda v: f"https://ftp.gnu.org/gnu/make/make-{v}.tar.gz",
}


def write_licenses(out: Path, versions: dict, py_url: str, pyver: str) -> None:
    """licenses/: the app's own license and notices, the GPL texts, and SOURCES.txt."""
    lic = out / "licenses"
    for f in ("LICENSE", "THIRD-PARTY-NOTICES.md"):
        shutil.copy2(REPO / f, lic / f)
    for f in (REPO / "licenses").glob("*.txt"):
        shutil.copy2(f, lic / f.name)
    for f in [out / "python" / "LICENSE.txt", *(out / "python" / "lib").glob("python3.*/LICENSE.txt"),
              *(out / "python" / "Lib").glob("LICENSE.txt")]:
        if f.is_file():
            shutil.copy2(f, lic / "python-LICENSE.txt")
            break
    lines = ["Programs inside this app, their versions, and where their source code is.", ""]
    for name, v in versions.items():
        lines.append(f"{name} {v}: {SOURCE[name](v) if name in SOURCE else ''}".rstrip(": "))
    lines += [f"Python {pyver}: {py_url} (built from https://www.python.org/ftp/python/{pyver}/Python-{pyver}.tgz)",
              "Suntagma itself: https://github.com/travelingancientphilosopher/suntagma", ""]
    (lic / "SOURCES.txt").write_text("\n".join(lines), encoding="utf-8")


def requirements() -> list[str]:
    out = []
    for ln in (HERE / "requirements.txt").read_text(encoding="utf-8").splitlines():
        ln = ln.split("#", 1)[0].strip()
        if ln and re.split(r"[<>=!~ \[]", ln, 1)[0].lower() not in SKIP:
            out.append(ln)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(REPO / "desktop" / "runtime"))
    ap.add_argument("--python-version", default=os.environ.get("PYVER", "3.12"))
    ap.add_argument("--make", help="a GNU make to copy into bin/ (the build pipeline runs make)")
    ap.add_argument("--cache", default=str(Path(tempfile.gettempdir()) / "suntagma-runtime-cache"))
    a = ap.parse_args()
    os_, arch = system(), machine()
    out, cache = Path(a.out), Path(a.cache)
    if out.exists():
        shutil.rmtree(out)
    (out / "bin").mkdir(parents=True)
    (out / "licenses").mkdir()

    pyver = re.escape(a.python_version)
    py_url = os.environ.get("PYTHON_URL") or latest_asset(
        "astral-sh/python-build-standalone", rf"^cpython-{pyver}\.[0-9]+\+[0-9]+-{python_triple(os_, arch)}-install_only\.tar\.gz$")
    print("Python:", py_url, flush=True)
    work = Path(tempfile.mkdtemp())
    untar(download(py_url, cache), work)
    shutil.move(str(work / "python"), str(out / "python"))
    py = out / "python" / ("python.exe" if os_ == "windows" else "bin/python3")
    if os_ == "windows":
        shutil.copy2(py, out / "python" / "python3.exe")

    reqs = requirements()
    print("Python packages:", ", ".join(reqs), flush=True)
    subprocess.run([str(py), "-m", "pip", "install", "--quiet", "--no-warn-script-location", "--disable-pip-version-check",
                    *reqs], check=True)

    pd_url = os.environ.get("PANDOC_URL") or latest_asset("jgm/pandoc", pandoc_pattern(os_, arch))
    print("pandoc:", pd_url, flush=True)
    programs = [take_program("pandoc", download(pd_url, cache), work, out, os_)]
    for name, url in EXTRA.items():
        u = url(os_, arch)
        print(f"{name}:", u, flush=True)
        programs.append(take_program(name, download(u, cache), work, out, os_))

    if not a.make and os_ == "macos":
        url, want = MAC_MAKE[arch]
        print("make:", url, flush=True)
        f = download(url, cache)
        if hashlib.sha256(f.read_bytes()).hexdigest() != want:
            f.unlink()
            sys.exit(f"{url} is not the file expected; nothing was built")
        programs.append(take_program("make", f, work, out, os_))
    elif a.make:
        m = Path(a.make)
        shutil.copy2(m, out / "bin" / ("make.exe" if os_ == "windows" else "make"))

    # what the app does not need: tests, caches, headers and static libraries
    if os_ != "windows":
        # one python3, a real file: Tauri copies what a link points to, so every link would be another whole Python
        b = out / "python" / "bin"
        real = (b / "python3").resolve()
        real.replace(b / "python3.real")
        for p in b.iterdir():
            if p.name != "python3.real":
                p.unlink()
        (b / "python3.real").replace(b / "python3")
        for pat in ("libtcl*", "libtk*", "itcl*", "tcl*", "tk*", "thread*"):           # the window toolkit
            for p in (out / "python" / "lib").glob(pat):
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        # ... and the Python side of it: linuxdeploy (the AppImage) stops at a module whose library is gone
        for lib in (out / "python" / "lib").glob("python3.*"):
            for p in (*lib.glob("lib-dynload/_tkinter*"), lib / "tkinter", lib / "idlelib", lib / "turtledemo", lib / "turtle.py"):
                shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
        shutil.rmtree(out / "python" / "include", ignore_errors=True)
        shutil.rmtree(out / "python" / "share", ignore_errors=True)
    for pat in ("test", "tests", "idle_test", "__pycache__"):
        for d in list((out / "python").rglob(pat)):
            if d.is_dir() and (pat == "__pycache__" or d.parent.name in ("Lib", "lib") or "python3." in d.parent.name):
                shutil.rmtree(d, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)

    print("\nChecking what was fetched", flush=True)
    versions = {}
    for p in programs + [m for m in (out / "bin").glob("make*") if m not in programs]:
        v = subprocess.run([str(p), "--version"], check=True, capture_output=True, text=True).stdout.splitlines()
        print(v[0] if v else p.name)
        num = re.search(r"\d+\.\d+(\.\d+)*", v[0] if v else "")
        versions[p.stem] = num.group(0) if num else "?"
    pv = subprocess.run([str(py), "-c", "import platform; print(platform.python_version())"],
                        check=True, capture_output=True, text=True).stdout.strip()
    write_licenses(out, versions, py_url, pv)
    subprocess.run([str(py), "-c", "import sys, yaml, lxml, bibtexparser, pymupdf; "
                    "print('python', sys.version.split()[0], '- yaml, lxml, bibtexparser, pymupdf import fine')"], check=True)
    print("ready:", out)


if __name__ == "__main__":
    main()
