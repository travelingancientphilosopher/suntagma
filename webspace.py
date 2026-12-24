"""webspace.py --- each person's own corner of the web version, and projects as temporary copies.

On the web the server is not where projects live: each person keeps a project in their own storage (Codeberg, GitHub or
any Git server; or a .zip they keep on their computer, in Dropbox, wherever) and the server holds a working copy only
while it is used. Each signed-in person has a folder of their own (`home(user)`, under the app's config folder, beside
their settings that who.py keeps there):

    people/<user>/config.json            their list of projects (the desktop's config.json, one per person)
    people/<user>/Documents/Volumes/...  their working copies
    people/<user>/.git-credentials       their Codeberg/GitHub tokens (Git's "store" helper)
    people/<user>/web-state.json         when each copy was last used and last saved to their storage

`install()` makes "~" mean that folder during a request of theirs, so the app's own defaults ("~/Documents/Volumes")
land there; gives Git their own credentials; and gives the app their own list of projects, so no one sees another's.
`outside(...)` is the check that keeps a request's folder paths inside the person's folder.

A copy is "saved" when its storage has everything: a Git copy whose work is committed and pushed, or a .zip copy
downloaded after its last change. `sweep()` deletes copies unused for VE_KEEP_DAYS (7) days that are saved, and any copy
unused for VE_KEEP_MAX_DAYS (30). Standard library only.
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import posixpath
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import who as WHO

HERE = Path(__file__).resolve().parent
SKIP = {"build", "exports", ".venv", "venv", "__pycache__", "node_modules", ".DS_Store"}
MAX_UNZIPPED = 1024 * 1024 * 1024
MAX_FILES = 20000
_LOCK = threading.RLock()
_orig_expanduser = posixpath.expanduser
_TOUCHED: dict[str, float] = {}


def keep_days() -> float:
    return float(os.environ.get("VE_KEEP_DAYS") or 7)


def keep_max_days() -> float:
    return float(os.environ.get("VE_KEEP_MAX_DAYS") or 30)


def people_dir() -> Path:
    import volume as V
    return Path(os.environ.get("VE_PEOPLE_DIR") or V.CONFIG.parent / "people")


def home(user: str) -> Path:
    return people_dir() / user


def projects_dir(user: str) -> Path:
    return home(user) / "Documents" / "Volumes"


# ------------------------------------------------------------------------------------------------------ the person
def _expanduser(path):
    u = WHO.user()
    if u and isinstance(path, str) and (path == "~" or path.startswith("~/")):
        h = home(u)
        h.mkdir(parents=True, exist_ok=True)
        return str(h) + path[1:]
    return _orig_expanduser(path)


def _config_path() -> Path:
    import volume as V
    return home(WHO.user()) / "config.json" if WHO.user() else V.CONFIG


NOT_YOURS = "On the web, projects live in your own space; that folder is outside it."
# A project comes from outside: Git must not run programs it names, follow its links out of its folder, or copy from a
# folder of the server (another person's project)
GIT_SAFE = [("core.symlinks", "false"), ("core.hooksPath", os.devnull), ("core.fsmonitor", "false"),
            ("protocol.file.allow", "never"), ("protocol.ext.allow", "never")]


def _write(p: Path, text: str) -> None:
    """Whole or not at all: another request may be reading it."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}-{threading.get_ident()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def inside(path, user: str) -> bool:
    """A folder inside the person's own (not that folder itself)."""
    try:
        return bool(path) and home(user).resolve() in Path(path).resolve().parents
    except (OSError, RuntimeError, ValueError):
        return False


def _set_expanduser(fn) -> None:
    posixpath.expanduser = os.path.expanduser = fn
    acc = getattr(pathlib, "_NormalAccessor", None)           # Python 3.10: Path keeps a copy of its own
    if acc is not None and hasattr(acc, "expanduser"):
        acc.expanduser = staticmethod(fn)


def install() -> None:
    """Once, by the web server: "~", the list of projects and Git's tokens become the signed-in person's."""
    import volume as V
    if getattr(V, "_web_people", False):
        return
    V._web_people = True
    _set_expanduser(_expanduser)
    load, save = V.load_cfg, V.save_cfg

    def load_cfg() -> dict:
        if not WHO.user():
            return load()
        try:
            cfg = json.loads(_config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"volumes": [], "default": None}
        cfg["volumes"] = [v for v in cfg.get("volumes") or [] if inside(v.get("path", ""), WHO.user())]
        return cfg

    def save_cfg(cfg: dict) -> None:
        if not WHO.user():
            return save(cfg)
        if any(not inside(v.get("path", ""), WHO.user()) for v in cfg.get("volumes") or []):
            raise ValueError(NOT_YOURS)                  # whatever way the folder was named: no one opens another's project
        _write(_config_path(), json.dumps(cfg, indent=1, ensure_ascii=False))

    V.load_cfg, V.save_cfg = load_cfg, save_cfg
    git_env = WHO.git_env

    def git_env_own(env: dict | None = None) -> dict:
        env = git_env(env)
        if WHO.user():                                   # their tokens only: the empty value clears the server's helpers
            n = int(env.get("GIT_CONFIG_COUNT") or 0)
            cred = home(WHO.user()) / ".git-credentials"
            for k, v in [("credential.helper", ""), ("credential.helper", f"store --file={cred}")] + GIT_SAFE:
                env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = k, v
                n += 1
            env["GIT_CONFIG_COUNT"] = str(n)
        return env

    WHO.git_env = git_env_own
    V._web_undo = (load, save, git_env)


def uninstall() -> None:
    """Back to one person (for tests)."""
    import volume as V
    if not getattr(V, "_web_people", False):
        return
    V.load_cfg, V.save_cfg, WHO.git_env = V._web_undo
    _set_expanduser(_orig_expanduser)
    V._web_people = False


def strings(values):
    """Every text in the values, those inside JSON (a list of files, a form's fields) too."""
    for v in values:
        if isinstance(v, str):
            yield v
            if v[:1] in "[{" and len(v) < 1_000_000:
                try:
                    yield from strings([json.loads(v)])
                except (ValueError, RecursionError):
                    pass
        elif isinstance(v, (list, dict)):
            yield from strings(v.values() if isinstance(v, dict) else v)


def outside(values, user: str) -> str:
    """The first value that names a folder or file on the server outside the person's own folder (and the app's), or "".
    Values that are not paths (text, addresses like /workspace) pass. A path without / in front counts from the folder the
    server was started in, or with .. from a project's; the app reads a value without the spaces around it, so this does too."""
    if not user:
        return ""
    mine = home(user).resolve()
    for v in (x.strip() for x in strings(values)):
        if v in ("", "/") or len(v) > 4096 or "\n" in v or (v[0] not in "/~" and "/" not in v and v != ".."):
            continue
        if ".." in re.split(r"[/\\]", v) and v[0] not in "/~":
            try:
                if mine not in (projects_dir(user) / "project" / v).resolve().parents:
                    return v
            except (OSError, RuntimeError, ValueError):
                return v
        p = Path(_expanduser(v) if v.startswith("~") else v)
        try:
            r = p.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if r == mine or mine in r.parents or r == HERE or HERE in r.parents:
            continue
        if not r.exists() and (v[0] not in "/~" or not r.parent.exists() or r.parent == Path("/")):
            continue                                     # "/workspace?v=…" and the like: an address, not a folder
        return v
    return ""


# -------------------------------------------------------------------------------------------- what is saved where
def _state_file(user: str) -> Path:
    return home(user) / "web-state.json"


def _state(user: str) -> dict:
    try:
        return json.loads(_state_file(user).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _k(root) -> str:
    try:
        return str(Path(root).resolve())
    except OSError:
        return str(root)


def _put(user: str, path: str, **kw) -> None:
    path = _k(path)
    with _LOCK:
        d = _state(user)
        d.setdefault(path, {}).update(kw)
        _write(_state_file(user), json.dumps(d, indent=1))


def touch(user: str, root: str) -> None:
    """The copy at `root` was used now (written at most once a minute per copy)."""
    if not user:
        return
    k = f"{user}\n{root}"
    if time.time() - _TOUCHED.get(k, 0) < 60:
        return
    _TOUCHED[k] = time.time()
    _put(user, root, used=int(time.time()))


def _git(root: Path, *args, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=timeout,
                          env=dict(WHO.git_env(), GIT_TERMINAL_PROMPT="0"))


def _newest_change(root: Path) -> float:
    newest = 0.0
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP and d != ".git"]
        for f in fns:
            try:
                newest = max(newest, os.stat(os.path.join(dp, f)).st_mtime)
            except OSError:
                pass
    return newest


def describe(user: str, root: str) -> dict:
    """What the person needs to know about one copy: where it is kept, whether that has everything, when it goes."""
    r = Path(root)
    st = _state(user).get(_k(root), {})
    out = {"path": root, "temporary": home(user).resolve() in r.resolve().parents, "source": st.get("source", ""),
           "used": st.get("used", 0), "saved_at": st.get("saved", 0), "remote": "", "web": "", "saved": False, "why": ""}
    remote = ""
    if (r / ".git").exists():
        try:
            remote = _git(r, "remote", "get-url", "origin").stdout.strip()
        except (OSError, subprocess.SubprocessError):
            remote = ""
    if remote:
        out["remote"] = re.sub(r"//[^@/]+@", "//", remote)
        try:
            import remotes as RM
            out["web"] = RM.web_link(r)["url"]
        except Exception:  # noqa: BLE001
            out["web"] = ""
        try:
            st_ = _git(r, "status", "--porcelain")               # a new file that no version holds yet counts too
            dirty = bool(st_.stdout.strip()) or st_.returncode != 0
            up = _git(r, "rev-parse", "--verify", "--quiet", "@{u}").returncode == 0
            ahead = _git(r, "rev-list", "--count", "HEAD", "--branches", "--not", "--remotes")
            ahead_n = int(ahead.stdout.strip() or 0) if up and ahead.returncode == 0 else -1
        except (OSError, subprocess.SubprocessError, ValueError):
            dirty, ahead_n = True, -1
        out["saved"] = not dirty and ahead_n == 0
        out["why"] = ("Changes not yet shared: Sync sends them" if dirty or ahead_n > 0
                      else "Not yet shared: Sync sends it" if ahead_n < 0 else "")
    if not out["saved"] and st.get("saved"):
        out["saved"] = st["saved"] >= _newest_change(r) - 1
        if out["saved"]:
            out["why"] = ""
    if not out["saved"] and not out["why"]:
        out["why"] = "Changed since you last downloaded it" if st.get("saved") else "Not saved to your own storage yet"
    used = max(int(st.get("used") or 0), int(_newest_change(r))) or int(r.stat().st_mtime if r.exists() else time.time())
    out["deleted_after"] = int(used + (keep_days() if out["saved"] else keep_max_days()) * 86400)
    return out


# ---------------------------------------------------------------------------------------------- bringing copies in
def _unique_dir(user: str, name: str) -> Path:
    base = re.sub(r"[^\w.\- ()\[\],]+", "_", name).strip(" ._") or "project"
    d = projects_dir(user)
    d.mkdir(parents=True, exist_ok=True)
    p, i = d / base, 2
    while p.exists():
        p, i = d / f"{base}-{i}", i + 1
    return p


def looks_like_project(root: Path) -> bool:
    return any((root / x).exists() for x in ("project.yaml", "paper.md", "contents.yaml", "chapters", "_toc.yaml"))


def open_zip(user: str, data: io.BufferedIOBase | bytes, filename: str = "project.zip") -> dict:
    """A project folder sent as a .zip: unpacked into the person's folder and added to their projects."""
    import volumes as VOLS
    raw = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
    try:
        z = zipfile.ZipFile(raw)
    except zipfile.BadZipFile:
        raise ValueError("That is not a .zip file.")
    infos = [i for i in z.infolist() if not i.filename.startswith("__MACOSX/") and not i.filename.endswith(".DS_Store")
             and not {".venv", "venv", "node_modules", "__pycache__"} & set(i.filename.split("/"))]
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise ValueError("That .zip is too large for a project (over 1 GB or 20,000 files).")
    for i in infos:
        n = i.filename
        if n.startswith("/") or "\\" in n or any(part == ".." for part in n.split("/")) or stat.S_ISLNK(i.external_attr >> 16):
            raise ValueError("That .zip has files that would land outside its folder; it was not opened.")
    tops = {i.filename.split("/")[0] for i in infos if i.filename.strip("/")}
    single = len(tops) == 1 and any("/" in i.filename.strip("/") for i in infos)
    name = tops.pop() if single else re.sub(r"(-\d{4}-\d{2}-\d{2})?\.zip$", "", Path(filename).name, flags=re.I)
    pd = projects_dir(user)
    pd.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".unzip-", dir=pd))
    try:
        for i in infos:
            z.extract(i, work)
        src = work / name if single else work
        _tame_git(src)
        if not looks_like_project(src):
            raise ValueError("That .zip has no project in it (no project.yaml, paper.md or chapters folder).")
        dest = _unique_dir(user, name)
        shutil.move(str(src), dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    v = VOLS.adopt(str(dest))
    _put(user, str(dest), source="zip", used=int(time.time()), saved=int(time.time()))
    return v


def _tame_git(root: Path) -> None:
    """The history in a .zip is kept, but not what could make Git run a program or read another folder: hooks, links to a
    history elsewhere, and every setting except the shared copy's address and its branches."""
    g = root / ".git"
    if g.is_file():                                          # "the history is in that folder": not in this .zip
        g.unlink()
    if not g.is_dir():
        return
    for p in (g / "hooks", g / "worktrees", g / "modules"):
        shutil.rmtree(p, ignore_errors=True)
    for p in (g / "commondir", g / "config.worktree", g / "objects" / "info" / "alternates"):
        p.unlink(missing_ok=True)
    old = g / "config"
    r = subprocess.run(["git", "config", "--file", str(old), "--no-includes", "--null", "--list"], capture_output=True, text=True) if old.is_file() else None
    old.unlink(missing_ok=True)
    keep = [("core.repositoryformatversion", "0"), ("core.bare", "false")]
    for row in (r.stdout.split("\0") if r and r.returncode == 0 else []):
        k, _, v = row.partition("\n")
        if re.fullmatch(r"remote\..+\.(url|fetch)|branch\..+\.(remote|merge)|core\.(ignorecase|precomposeunicode|autocrlf)", k):
            if not k.endswith(".url") or re.match(r"(https?|ssh)://|[\w.-]+@[\w.-]+:", v):
                keep.append((k, v))
    for k, v in keep:
        subprocess.run(["git", "config", "--file", str(old), "--add", k, v], capture_output=True, text=True)


def clone(user: str, url: str, login: str = "", token: str = "") -> dict:
    """A copy of a project kept in Git storage (Codeberg, GitHub, GitLab, any https Git server)."""
    import volumes as VOLS
    import volume as V
    url = url.strip()
    if not re.match(r"^https://[\w.-]+(:\d+)?/\S+$", url):
        raise ValueError("Give the project's https address, as its page shows under Clone or Code (https://…).")
    if token:
        host = re.match(r"^https://([^/]+)/", url).group(1)
        payload = f"protocol=https\nhost={host}\nusername={login or 'token'}\npassword={token}\n\n"
        subprocess.run(["git", "credential", "approve"], input=payload, capture_output=True, text=True,
                       env=WHO.git_env(), timeout=30)
    dest = _unique_dir(user, V.repo_name(url))
    r = subprocess.run(["git", "clone", "--quiet", url, str(dest)], capture_output=True, text=True, timeout=900,
                       env=dict(WHO.git_env(), GIT_TERMINAL_PROMPT="0"))
    if r.returncode:
        shutil.rmtree(dest, ignore_errors=True)
        msg = (r.stderr or "").strip().splitlines()[-1:] or [""]
        if re.search(r"Authentication|could not read Username|403|401|not found", r.stderr or "", re.I):
            raise ValueError("The copy was refused. For a private project, add your user name and an access token "
                             "from Codeberg or GitHub (with permission to read and write the repository).")
        raise ValueError("The copy did not work: " + msg[0])
    if not looks_like_project(dest):
        shutil.rmtree(dest, ignore_errors=True)
        raise ValueError("That repository has no project in it (no project.yaml, paper.md or chapters folder).")
    v = VOLS.adopt(str(dest))
    _put(user, str(dest), source="git", used=int(time.time()))
    return v


# ------------------------------------------------------------------------------------------------ taking copies out
def zip_name(root: Path) -> str:
    return f"{root.name}-{time.strftime('%Y-%m-%d')}.zip"


def write_zip(user: str, root: Path, out) -> None:
    """The project as a .zip (its history included, the app's working folders left out). `downloaded` notes it as saved,
    once it is sent."""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for dp, dns, fns in os.walk(root):
            dns[:] = sorted(d for d in dns if d not in SKIP)
            for f in sorted(fns):
                if f in SKIP:
                    continue
                p = Path(dp) / f
                if p.is_symlink() or not p.is_file():
                    continue
                z.write(p, Path(root.name) / p.relative_to(root))


def downloaded(user: str, root: Path, at: float) -> None:
    """The person has the .zip that was begun at `at`; what changed since is not in it."""
    _put(user, str(root), saved=int(at))


def remove(user: str, name: str) -> bool:
    """Take a copy off the server (only one inside the person's folder) and out of their list."""
    import volume as V
    cfg = V.load_cfg()
    v = next((x for x in cfg.get("volumes", []) if x["name"] == name), None)
    if not v:
        return False
    p = Path(v["path"]).resolve()
    if home(user).resolve() in p.parents:
        shutil.rmtree(p, ignore_errors=True)
    cfg["volumes"] = [x for x in cfg["volumes"] if x["name"] != name]
    if cfg.get("default") == name:
        cfg["default"] = cfg["volumes"][0]["name"] if cfg["volumes"] else None
    V.save_cfg(cfg)
    with _LOCK:
        d = _state(user)
        if d.pop(_k(v["path"]), None) is not None:
            _write(_state_file(user), json.dumps(d, indent=1))
    return True


def sweep(now: float | None = None) -> list[str]:
    """Delete copies that have waited long enough. Returns what was deleted, as "user: folder"."""
    import volume as V
    now = now or time.time()
    gone = []
    pd = people_dir()
    if not pd.is_dir():
        return gone
    for h in sorted(pd.iterdir()):
        if not h.is_dir():
            continue
        WHO.set_user(h.name)
        try:
            for v in list(V.load_cfg().get("volumes", [])):
                p = Path(v["path"])
                if not p.exists():
                    remove(h.name, v["name"])
                    continue
                if home(h.name).resolve() not in p.resolve().parents:
                    continue
                d = describe(h.name, str(p))
                if now >= d["deleted_after"]:
                    remove(h.name, v["name"])
                    gone.append(f"{h.name}: {p.name}")
        finally:
            WHO.set_user(None)
    return gone


def start_sweeper(every: float = 3600) -> None:
    def loop():
        while True:
            try:
                for g in sweep():
                    print(f"removed the unused copy {g}", flush=True)
            except Exception as ex:  # noqa: BLE001
                print(f"sweep: {ex}", flush=True)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="sweeper").start()
