#!/usr/bin/env python3
"""volume --- set up and sync a volume-editing project from its Git remote.

    python3 volume.py init [REPO-URL]     first-time setup: clone the volume, pick a branch, set your name, check the tools
    python3 volume.py sync [-m "note"]    bring in what the others pushed, send what you changed
    python3 volume.py status              branch, what you changed, who last touched each chapter
    python3 volume.py doctor              are pandoc, TeX, fonts, Python, Git in order?
    python3 volume.py list | use NAME     several volumes on one computer
    python3 volume.py switch BRANCH       change branch (e.g. to a chapter's working branch)
    python3 volume.py app                 the dashboard in your browser: statuses, what changed, sync

Nothing here is specific to one volume: the repository URL, the folder and the branch are asked for (or given as
options) on first setup, and every volume is remembered in ~/.config/volume-editor/config.json. Standard library only,
so it runs before anything else is installed.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import paths as P

CONFIG = Path(os.environ.get("VOLUME_APP_CONFIG") or Path.home() / ".config" / "volume-editor" / "config.json")
# what `sync --commit` stages without --all: the volume's own content, not scripts or stray files
CONTENT = ["chapters", "bib", "sent", "style", "docs", "project.yaml", "README.md", ".gitattributes", "TODO.md"]


# ------------------------------------------------------------------ small helpers
def die(msg: str, code: int = 1):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def run(cmd: list[str], cwd: Path | None = None, check: bool = False) -> subprocess.CompletedProcess:
    if cwd is not None and not Path(cwd).is_dir():
        die(f"the folder {cwd} is missing; if you moved the volume, `volume init` it again (or edit {CONFIG})")
    env = dict(os.environ)
    if not sys.stdin.isatty():                      # started from the app/launcher: never wait for a password prompt that cannot be answered
        env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    except FileNotFoundError:
        die(f"`{cmd[0]}` is not installed" + (" (macOS: run `xcode-select --install`)" if cmd[0] == "git" else ""))
    if check and r.returncode:
        die(f"{' '.join(cmd[:3])} failed:\n{(r.stderr or r.stdout).strip()}")
    return r


def git(args: list[str], cwd: Path, check: bool = False) -> subprocess.CompletedProcess:
    return run(["git"] + args, cwd, check)


def ask(question: str, default: str | None, yes: bool) -> str:
    if yes:
        return default or ""
    shown = f" [{default}]" if default else ""
    try:
        ans = input(f"{question}{shown}: ").strip()
    except EOFError:
        ans = ""
    return ans or (default or "")


DEFAULT_KEYS = ("repo_url", "branch", "name", "folder")


def load_defaults(explicit: str | None = None) -> dict:
    """Settings shipped with the volume or the app in a `.defaults` file (key = value lines, # comments): what `init`
    offers as its answers (repo_url, branch, name, folder). Looked for in --defaults, $VOLUME_DEFAULTS, the current
    folder, the folder of this script and its parent; the first one found wins. Nothing secret belongs in it."""
    here = Path(__file__).resolve().parent
    cands = [explicit, os.environ.get("VOLUME_DEFAULTS"), Path.cwd() / ".defaults", here / ".defaults", here.parent / ".defaults"]
    for c in cands:
        if c and Path(c).expanduser().is_file():
            out = {"_file": str(Path(c).expanduser())}
            for ln in Path(c).expanduser().read_text(encoding="utf-8").splitlines():
                m = re.match(r"^\s*([A-Za-z_][\w-]*)\s*[=:]\s*(.*?)\s*$", ln)
                if m and not ln.lstrip().startswith("#"):
                    out[m.group(1).lower().replace("-", "_")] = m.group(2).strip("'\"")
            return out
    return {}


def save_credential(url: str, user: str, token: str) -> tuple[bool, str]:
    """Hand a username + personal access token to Git's credential helper (the macOS Keychain), so https
    pushes and pulls work without a terminal. The token is not written anywhere else."""
    m = re.match(r"^(https?)://([^/]+)/", url)
    if not m:
        return False, "this is not an https address (ssh addresses use your SSH key instead)"
    if not run(["git", "config", "--global", "credential.helper"]).stdout.strip():
        helper = {"darwin": "osxkeychain", "win32": "manager"}.get(sys.platform, "store")
        run(["git", "config", "--global", "credential.helper", helper])
    payload = f"protocol={m.group(1)}\nhost={m.group(2)}\nusername={user}\npassword={token}\n\n"
    r = subprocess.run(["git", "credential", "approve"], input=payload, capture_output=True, text=True)
    if r.returncode:
        return False, (r.stderr or r.stdout).strip() or "git could not store the credential"
    t = run(["git", "ls-remote", "--heads", url])
    if t.returncode:
        subprocess.run(["git", "credential", "reject"], input=payload, capture_output=True, text=True)
        return False, "GitHub refused that token for this repository: " + (t.stderr.strip().splitlines() or ["?"])[-1]
    return True, "saved; the repository is reachable"


def load_cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"volumes": [], "default": None}


def save_cfg(cfg: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=1, ensure_ascii=False), encoding="utf-8")


def resolve(name: str | None, path: str | None = None) -> dict:
    """The volume to act on: --path FOLDER, else --volume NAME, else the one the current folder belongs to, else the
    default, else (nothing set up) the Git checkout the current folder is in."""
    cfg = load_cfg()
    if path:
        found = detect(Path(path))
        if not found:
            die(f"{path} is not inside a Git checkout")
        return found
    if name:
        for v in cfg["volumes"]:
            if v["name"] == name:
                return v
        die(f"no volume called {name!r}; `volume list` shows the ones set up here")
    here = Path.cwd().resolve()
    for v in cfg["volumes"]:
        p = Path(v["path"]).resolve()
        if here == p or p in here.parents:
            return v
    for v in cfg["volumes"]:
        if v["name"] == cfg.get("default"):
            return v
    found = detect(Path.cwd())
    if found:
        return found
    die("no volume set up yet: run `volume init`")


def detect(path: Path) -> dict | None:
    """An existing checkout: `path` itself or a folder above it that is a Git work tree.
    -> {name, path, remote, branch, is_volume} with whatever it can read (remote may be ''), or None."""
    path = Path(path).expanduser()
    if not path.is_dir():
        return None
    r = run(["git", "rev-parse", "--show-toplevel"], path)
    if r.returncode:
        return None
    top = Path(r.stdout.strip()).resolve()
    remotes = git(["remote"], top).stdout.split()
    remote = ""
    if remotes:
        which = "origin" if "origin" in remotes else remotes[0]
        remote = git(["remote", "get-url", which], top).stdout.strip()
    branch = git(["rev-parse", "--abbrev-ref", "HEAD"], top).stdout.strip()
    name = ""
    if (top / "project.yaml").exists():
        m = re.search(r"^short-name:\s*['\"]?([^#'\"\n]+?)['\"]?\s*(?:#.*)?$", (top / "project.yaml").read_text(encoding="utf-8"), re.M)
        name = m.group(1).strip() if m else ""
    return {"name": name or (repo_name(remote) if remote else top.name), "path": str(top), "remote": remote,
            "branch": branch if branch != "HEAD" else "", "is_volume": (top / "project.yaml").exists()}


def repo_name(url: str) -> str:
    tail = re.split(r"[/:]", url.rstrip("/"))[-1]
    return re.sub(r"\.git$", "", tail) or "volume"


# ------------------------------------------------------------------ init
def ensure_merge_driver(root: Path) -> None:
    """Chapters are merged paragraph by paragraph (blockmerge.py) instead of line by line: two people editing different
    sentences of one paragraph no longer conflict. The rule travels in .gitattributes; the command is per machine."""
    try:
        ga = root / ".gitattributes"
        txt = ga.read_text(encoding="utf-8") if ga.exists() else ""
        import paths as P
        line = f"{P.chapter_rel(root, P.PAPER_ID)} merge=blocks" if P.is_paper(root) else "chapters/*.md merge=blocks"
        if line not in txt:
            ga.write_text(txt + ("" if not txt or txt.endswith("\n") else "\n") + line + "\n", encoding="utf-8")
        drv = f'"{sys.executable}" "{Path(__file__).resolve().parent / "blockmerge.py"}" %O %A %B %L %P'
        if git(["config", "merge.blocks.driver"], root).stdout.strip() != drv:
            git(["config", "merge.blocks.name", "merge chapters by paragraph and word"], root)
            git(["config", "merge.blocks.driver", drv], root)
    except OSError:
        pass


def finish_setup(dest: Path, yes: bool, ident: tuple[str, str] | None = None) -> None:
    """Common to a fresh clone and an adopted checkout: who you are, per-machine settings."""
    if not git(["config", "user.name"], dest).stdout.strip() or not git(["config", "user.email"], dest).stdout.strip():
        who = (ident or (None, None))[0] or ask("Your name (shown on your commits)", None, yes)
        mail = (ident or (None, None))[1] or ask("Your e-mail (shown on your commits)", None, yes)
        if who and mail:
            git(["config", "user.name", who], dest, check=True)
            git(["config", "user.email", mail], dest, check=True)
        else:
            print("note: no name/e-mail set; set them with `git config user.name ...` before you sync")
    ensure_merge_driver(dest)
    example, local = dest / "local.mk.example", dest / "local.mk"
    if example.exists() and not local.exists():
        mb = ask("Path to your master .bib export (Zotero/BibLaTeX; blank to skip)", "", yes)
        if mb:
            local.write_text(f"MASTERBIB = {Path(mb).expanduser()}\n", encoding="utf-8")
    if not (dest / "project.yaml").exists():
        print("note: no project.yaml in this repository, so it may not be a volume project")


def adopt(found: dict, a) -> bool:
    """Set up from a checkout that is already here: take the remote, branch and name from it. False = declined."""
    yes = a.yes
    root = Path(found["path"])
    print("Found an existing checkout:")
    print(f"  folder  {root}")
    print(f"  remote  {found['remote'] or '(none yet)'}")
    print(f"  branch  {found['branch'] or '(detached)'}")
    print(f"  name    {found['name']}" + ("" if found["is_volume"] else "   (no project.yaml: not obviously a volume)"))
    if ask("Use it as it is? (y/n)", "y", yes).lower().startswith("n"):
        return False
    if not found["remote"]:
        url = a.url or ask("Repository URL to use as `origin` (blank: none for now)", "", yes)
        if url:
            git(["remote", "add", "origin", url], root, check=True)
            found["remote"] = url
    if found["remote"]:
        git(["fetch", "--quiet"], root)
        if git(["rev-parse", "--abbrev-ref", "@{upstream}"], root).returncode and found["branch"]:
            if git(["rev-parse", "--verify", "--quiet", f"origin/{found['branch']}"], root).returncode == 0:
                git(["branch", "--set-upstream-to", f"origin/{found['branch']}"], root)
                print(f"  (now tracking origin/{found['branch']})")
    cfg = load_cfg()
    same = next((v for v in cfg["volumes"] if Path(v["path"]).resolve() == root), None)
    if same:
        same.update(remote=found["remote"], branch=found["branch"])
        print(f"already set up as {same['name']!r}; details refreshed")
        name = same["name"]
    else:
        name = a.name or found["name"]
        taken = {v["name"] for v in cfg["volumes"]}
        n = 2
        base = name
        while name in taken:
            name, n = f"{base}-{n}", n + 1
        cfg["volumes"].append({"name": name, "path": str(root), "remote": found["remote"], "branch": found["branch"]})
        cfg["default"] = cfg.get("default") or name
    save_cfg(cfg)
    finish_setup(root, yes, (getattr(a, "git_name", None), getattr(a, "git_email", None)))
    print(f"\nvolume {name!r} is set up in {root}\nchecking the tools it needs:\n")
    doctor(root)
    print("\nnext: `volume status`, `volume app`, and `volume sync` to share your changes or get the others'.")
    return True


def cmd_init(a) -> None:
    yes = a.yes
    D = load_defaults(getattr(a, "defaults", None))
    if D and not getattr(a, "quiet_defaults", False):
        print(f"(using the defaults in {D['_file']})")
    a.url_given = bool(a.url)                       # only a URL typed by the user can mean "clone somewhere else"
    a.url = a.url or D.get("repo_url") or None
    a.branch = a.branch or D.get("branch") or None
    a.name = a.name or D.get("name") or None
    a.dir = a.dir or D.get("folder") or None
    # a checkout that is already here (the folder given with --dir, or the one you are in): take its details from it
    target = Path(a.dir).expanduser() if a.dir else Path.cwd()
    found = detect(target) if target.is_dir() else None
    if found and a.url_given:
        same = found["remote"] and re.sub(r"(\.git)?/?$", "", found["remote"]) == re.sub(r"(\.git)?/?$", "", a.url)
        if not same:
            if a.dir and found["remote"]:
                die(f"{found['path']} is a checkout of a different repository ({found['remote']}); pick another --dir")
            found = None            # a URL for somewhere else: clone it
    if found and adopt(found, a):
        return
    url = a.url or ask("Repository URL (the volume's Git remote)", None, yes)
    if not url:
        die("a repository URL is needed")
    r = run(["git", "ls-remote", "--symref", url, "HEAD"])
    if r.returncode:
        hint = ""
        if url.startswith("http"):
            hint = ("\nFor a private GitHub/GitLab repository over https, git asks for your username and a personal access "
                    "token (not your password); macOS keeps it in the Keychain after the first time. "
                    "Or use the ssh form of the URL if you have an SSH key set up.")
        die(f"cannot reach {url}:\n{r.stderr.strip()}{hint}")
    m = re.search(r"ref: refs/heads/(\S+)\s+HEAD", r.stdout)
    default_branch = m.group(1) if m else "main"
    heads = sorted(re.findall(r"refs/heads/(\S+)", run(["git", "ls-remote", "--heads", url]).stdout))
    branch = a.branch or ask(f"Branch to work on (available: {', '.join(heads) or default_branch})", default_branch, yes)
    name = a.name or ask("A short name for this volume", repo_name(url), yes)
    cfg = load_cfg()
    if any(v["name"] == name for v in cfg["volumes"]):
        die(f"a volume called {name!r} is already set up here (`volume list`); pick another --name")
    dest = Path(a.dir or ask("Folder to put it in", str(Path.home() / "Documents" / "Volumes" / name), yes)).expanduser().resolve()
    if dest.exists() and any(dest.iterdir()):
        die(f"{dest} exists and is not empty")
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"cloning {url} ({branch}) into {dest} ...")
    c = run(["git", "clone", "--branch", branch, url, str(dest)])
    if c.returncode:
        die(f"clone failed:\n{c.stderr.strip()}")

    finish_setup(dest, yes, (getattr(a, "git_name", None), getattr(a, "git_email", None)))

    cfg["volumes"].append({"name": name, "path": str(dest), "remote": url, "branch": branch})
    cfg["default"] = cfg.get("default") or name
    save_cfg(cfg)
    print(f"\nvolume {name!r} is set up in {dest}")
    print("checking the tools it needs:\n")
    doctor(dest)
    print("\nnext: `volume status`, and `volume sync` whenever you want to share your changes or get the others'.")


# ------------------------------------------------------------------ status / sync / switch
def porcelain(root: Path) -> list[tuple[str, str]]:
    out = []
    for line in git(["status", "--porcelain"], root).stdout.splitlines():
        if line.strip():
            out.append((line[:2].strip() or "?", line[3:].strip().strip('"')))
    return out


def ahead_behind(root: Path) -> tuple[int, int] | None:
    r = git(["rev-list", "--left-right", "--count", "HEAD...@{upstream}"], root)
    if r.returncode:
        return None
    ahead, behind = r.stdout.split()
    return int(ahead), int(behind)


def cmd_status(a) -> None:
    v = resolve(a.volume, a.path)
    root = Path(v["path"])
    if not a.offline:
        f = git(["fetch", "--quiet"], root)
        if f.returncode:
            print(f"(could not reach the remote: {f.stderr.strip().splitlines()[-1] if f.stderr.strip() else 'unknown'})")
    branch = git(["rev-parse", "--abbrev-ref", "HEAD"], root).stdout.strip()
    print(f"{v['name']}  ·  branch {branch}  ·  {root}")
    ab = ahead_behind(root)
    if ab is None:
        print("  no upstream branch yet (the first `volume sync` publishes it)")
    else:
        print(f"  {ab[0]} of your commits not shared yet, {ab[1]} of the others' not brought in yet")
    changes = porcelain(root)
    if changes:
        print(f"\nYour changes not committed yet ({len(changes)}):")
        for code, path in changes[:40]:
            print(f"  {code:2} {path}")
        if len(changes) > 40:
            print(f"  ... and {len(changes) - 40} more")
    else:
        print("\nNo uncommitted changes.")
    chapters = sorted([str(p) for p in P.chapter_files(root)])
    if chapters:
        print("\nLast change per chapter:")
        for p in chapters:
            rel = os.path.relpath(p, root)
            line = git(["log", "-1", "--format=%an, %ar", "--", rel], root).stdout.strip()
            print(f"  {Path(p).stem:42} {line or '(not committed)'}")


def stage(root: Path, everything: bool) -> None:
    if everything:
        git(["add", "-A"], root, check=True)
        return
    import paths as P
    extra = [P.chapter_rel(root, P.PAPER_ID), P.bib_rel(root), ".baselines", "media"] if P.is_paper(root) else []
    paths = [p for p in CONTENT + extra if (root / p).exists()]
    git(["add", "-A", "--"] + paths, root, check=True)


def cmd_sync(a) -> None:
    v = resolve(a.volume, a.path)
    root = Path(v["path"])
    if a.abort:
        r = git(["rebase", "--abort"], root)
        print("gone back to before the sync; your own changes are kept, nothing was lost" if r.returncode == 0
              else "nothing to abort: no sync is half-done")
        return
    if (root / ".git" / "rebase-merge").exists() or (root / ".git" / "rebase-apply").exists():
        die("a sync is half-done (conflicts). Resolve the files below and run `git rebase --continue`, or `volume sync --abort`:\n  "
            + "\n  ".join(git(["diff", "--name-only", "--diff-filter=U"], root).stdout.split()), 2)

    ensure_merge_driver(root)
    if a.message or a.commit:
        stage(root, a.all)
        staged = git(["diff", "--cached", "--name-only"], root).stdout.split()
        if staged:
            chapters = sorted({c for c in (__import__("paths").cid_of(root, p) for p in staged) if c})
            msg = a.message or ("Edited " + ", ".join(chapters[:4]) + (" ..." if len(chapters) > 4 else "") if chapters
                                else f"Updated {len(staged)} file(s)")
            git(["commit", "-m", msg], root, check=True)
            print(f"committed {len(staged)} file(s): {msg}")
        else:
            print("nothing new to commit")
    else:
        left = [p for c, p in porcelain(root) if c != "??"]
        if left:
            print(f"note: {len(left)} changed file(s) are not committed and stay on your computer "
                  f"(`volume sync -m \"what you did\"` commits and shares them)")

    before = git(["rev-parse", "HEAD"], root).stdout.strip()
    f = git(["fetch"], root)
    if f.returncode:
        die(f"cannot reach the remote:\n{f.stderr.strip()}")
    if git(["rev-parse", "--abbrev-ref", "@{upstream}"], root).returncode == 0:
        p = git(["pull", "--rebase", "--autostash"], root)
        if p.returncode:
            files = git(["diff", "--name-only", "--diff-filter=U"], root).stdout.split()
            msg = "the same lines were changed by someone else and by you. Files to resolve:\n  " + "\n  ".join(files or ["(see `git status`)"])
            die(msg + "\nIn the app, the \"Changes to settle\" page shows both versions side by side and carries the sync on when you are done. "
                      "By hand: open each file, keep what you want (the <<<<<<< ======= >>>>>>> marks show both versions; during a sync "
                      "\"others\" is what they wrote and \"yours\" is yours), then `git add FILE` and `git rebase --continue`; "
                      "or `volume sync --abort` to go back to before.", 2)
        after = git(["rev-parse", "HEAD"], root).stdout.strip()
        if after != before:
            files = git(["diff", "--name-only", f"{before}..{after}"], root).stdout.split()
            who = sorted(set(git(["log", "--format=%an", f"{before}..{after}"], root).stdout.split("\n")) - {""})
            chap = sorted({c for c in (__import__("paths").cid_of(root, x) for x in files) if c})
            print(f"brought in {len(files)} changed file(s) from {', '.join(who) or 'others'}"
                  + (f"; chapters: {', '.join(chap)}" if chap else ""))
        else:
            print("nothing new from the others")
        ab = ahead_behind(root)
        if ab and ab[0]:
            push = git(["push"], root)
            if push.returncode:
                die(f"push failed:\n{push.stderr.strip()}")
            print(f"shared {ab[0]} commit(s)")
        else:
            print("nothing of yours to share")
    else:
        branch = git(["rev-parse", "--abbrev-ref", "HEAD"], root).stdout.strip()
        push = git(["push", "-u", "origin", branch], root)
        if push.returncode:
            die(f"push failed:\n{push.stderr.strip()}")
        print(f"published branch {branch}")


def cmd_switch(a) -> None:
    v = resolve(a.volume, a.path)
    root = Path(v["path"])
    if [x for x in porcelain(root) if not x[0].startswith("?")] and not a.force:
        die("you have uncommitted changes; `volume sync -m \"...\"` first (or --force to carry them over)")
    git(["fetch"], root)
    r = git(["switch", a.branch], root)
    if r.returncode:
        die(r.stderr.strip())
    cfg = load_cfg()
    for x in cfg["volumes"]:
        if x["name"] == v["name"]:
            x["branch"] = a.branch
    save_cfg(cfg)
    print(f"now on {a.branch}")


# ------------------------------------------------------------------ doctor
def _ver(cmd: list[str], pat: str) -> tuple[int, ...] | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except OSError:
        return None
    m = re.search(pat, r.stdout + r.stderr)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def doctor(root: Path | None) -> int:
    bad = 0

    def line(ok: bool | None, what: str, hint: str = "") -> None:
        nonlocal bad
        mark = {True: "ok ", False: "!! ", None: "?? "}[ok]
        print(f"  {mark} {what}" + (f"\n        {hint}" if hint and ok is not True else ""))
        bad += ok is False

    py = sys.version_info[:3]
    line(py >= (3, 10), f"Python {'.'.join(map(str, py))} (3.10 or newer needed by the scripts)",
         "macOS: `brew install python` (or https://www.python.org/downloads/)")
    try:
        import yaml  # noqa: F401
        line(True, "PyYAML (the scripts read the chapters' frontmatter with it)")
    except ImportError:
        line(False, "PyYAML not installed", "run: python3 -m pip install pyyaml")
    try:
        import bibtexparser  # noqa: F401
        line(True, "bibtexparser (the citation linker reads volume.bib with it)")
    except ImportError:
        line(False, "bibtexparser not installed", "run: python3 -m pip install 'bibtexparser>=2' (inside the volume's .venv if you use one)")
    g = _ver(["git", "--version"], r"(\d+\.\d+)")
    line(bool(g), f"Git {'.'.join(map(str, g)) if g else 'not found'}", "macOS: `xcode-select --install`")
    pd = _ver(["pandoc", "--version"], r"pandoc (\d+\.\d+(?:\.\d+)?)")
    line(bool(pd and pd >= (3, 0)), f"pandoc {'.'.join(map(str, pd)) if pd else 'not found'} (3.x needed)",
         "macOS: `brew install pandoc`")
    xe = shutil.which("xelatex")
    line(bool(xe), "XeLaTeX " + (xe or "not found") + " (for PDFs of translations and whole volumes; the others use Typst)", "TinyTeX: https://yihui.org/tinytex/ ; then install the packages listed in style/tex-packages.txt")
    if xe and root and (root / "style" / "tex-packages.txt").exists():
        want = [l.strip() for l in (root / "style" / "tex-packages.txt").read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.startswith("#")]
        t = run(["tlmgr", "list", "--only-installed", "--data", "name"])
        if t.returncode == 0:
            have = {x.strip() for x in t.stdout.split()}
            # a package's name is not always its file's name, and a full MacTeX has everything: trust the .sty file if tlmgr does not list the name
            missing = [p for p in want if p not in have and not run(["kpsewhich", p + ".sty"]).stdout.strip()]
            line(not missing, f"TeX packages: {len(want) - len(missing)} of {len(want)} available",
                 "install the missing ones: tlmgr install " + " ".join(missing[:12]) + (" ..." if len(missing) > 12 else "")
                 + "\n        (a MacTeX installation under /usr/local/texlive needs `sudo` in front; TinyTeX does not)")
        else:
            line(None, "TeX packages not checked (no tlmgr: a full MacTeX has them all)")
    fonts = [p for d in ("~/Library/Fonts", "/Library/Fonts", "/System/Library/Fonts", "/usr/share/fonts")
             for p in glob.glob(os.path.expanduser(d) + "/**/*ibertinus*", recursive=True)]
    line(bool(fonts), "Libertinus fonts " + ("found" if fonts else "not found (the PDF falls back to other fonts)"),
         "macOS: `brew install --cask font-libertinus` ")
    if root:
        line((root / "project.yaml").exists(), "project.yaml in the volume", "this folder does not look like a volume project")
    return bad


def cmd_doctor(a) -> None:
    try:
        root = Path(resolve(a.volume, a.path)["path"])
    except SystemExit:
        root = None
    print("Checking this computer:\n")
    bad = doctor(root)
    print("\nAll good." if not bad else f"\n{bad} thing(s) to fix before everything will build.")


def cmd_list(a) -> None:
    cfg = load_cfg()
    if not cfg["volumes"]:
        print("no volumes set up yet: `volume init`")
    for v in cfg["volumes"]:
        print(f"{'*' if v['name'] == cfg.get('default') else ' '} {v['name']:24} {v['branch']:16} {v['path']}\n    {v['remote']}")


def cmd_use(a) -> None:
    cfg = load_cfg()
    if not any(v["name"] == a.name for v in cfg["volumes"]):
        die(f"no volume called {a.name!r}")
    cfg["default"] = a.name
    save_cfg(cfg)
    print(f"{a.name} is now the default volume")


def cmd_app(a) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import server
    if getattr(a, "open", None):
        import volumes
        try:
            print(f"volume: {volumes.adopt(a.open)['name']}")
        except ValueError as ex:
            die(str(ex))
    root = None
    if not load_cfg()["volumes"] or a.path:
        found = detect(Path(a.path) if a.path else Path.cwd())
        root = found["path"] if found else None
    server.serve(a.port, root, not a.no_browser, bool(getattr(a, "window", False)))


def main() -> None:
    ap = argparse.ArgumentParser(prog="volume", description=__doc__.split("\n\n")[0])
    ap.add_argument("--volume", "-V", help="which volume (default: the one you are in, or the default one)")
    ap.add_argument("--path", "-C", help="act on this folder (a Git checkout), whether or not it was set up with `init`")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="first-time setup of a volume from its Git remote")
    p.add_argument("url", nargs="?")
    p.add_argument("--dir"); p.add_argument("--branch"); p.add_argument("--name")
    p.add_argument("--git-name"); p.add_argument("--git-email")
    p.add_argument("--defaults", help="a .defaults file (default: the one next to the app, or in the volume)")
    p.add_argument("--yes", "-y", action="store_true", help="accept the defaults, ask nothing")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("sync", help="bring in the others' changes, share yours")
    p.add_argument("-m", "--message", help="commit your changes with this note first")
    p.add_argument("--commit", action="store_true", help="commit your changes first (note made up from the chapters touched)")
    p.add_argument("--all", action="store_true", help="with a commit: stage every changed file, not only the volume's content")
    p.add_argument("--abort", action="store_true", help="give up a half-done sync (after a conflict)")
    p.set_defaults(fn=cmd_sync)
    p = sub.add_parser("status", help="branch, your changes, who changed each chapter last")
    p.add_argument("--offline", action="store_true")
    p.set_defaults(fn=cmd_status)
    sub.add_parser("doctor", help="check Python, Git, pandoc, TeX, fonts").set_defaults(fn=cmd_doctor)
    sub.add_parser("list", help="the volumes set up on this computer").set_defaults(fn=cmd_list)
    p = sub.add_parser("use", help="make a volume the default")
    p.add_argument("name"); p.set_defaults(fn=cmd_use)
    p = sub.add_parser("app", help="open the dashboard in your browser (runs on this computer only)")
    p.add_argument("--port", type=int, default=8765); p.add_argument("--no-browser", action="store_true"); p.add_argument("--window", action="store_true", help="own window (needs pywebview)"); p.add_argument("--open", metavar="FOLDER", help="add this folder to the list of volumes and make it the current one"); p.set_defaults(fn=cmd_app)
    p = sub.add_parser("switch", help="change branch")
    p.add_argument("branch"); p.add_argument("--force", action="store_true"); p.set_defaults(fn=cmd_switch)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
