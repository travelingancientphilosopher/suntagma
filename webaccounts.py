"""webaccounts.py --- the web version's accounts: who may sign in, who is an admin, invitations and sign-in sessions.

One JSON file (VE_ACCOUNTS_FILE, default ~/accounts.json; /data/accounts.json in the Docker image), private to the
server's user:

    {"users":    {"ann": {"hash": "pbkdf2_sha256$...", "full": "Ann Smith", "email": "...", "admin": true,
                          "created": 1766000000, "last": 1766500000}},
     "invites":  {"<sha256 of the link's code>": {"user": "", "full": "...", "email": "...", "admin": false,
                                                  "kind": "new" | "reset", "expires": ..., "by": "ann"}},
     "sessions": {"<sha256 of the cookie>": {"user": "ann", "expires": ...}}}

Only hashes of passwords, invitation codes and session cookies are kept, so the file does not let anyone in. An older
users.txt ("name:hash" lines, the first web version's) is read once into it; its first account becomes the admin.
Standard library only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

ITERATIONS = 240_000
INVITE_DAYS = 7
SESSION_DAYS = 30
FAIL_LIMIT, FAIL_WINDOW = 10, 600           # this many failed sign-ins from one address in this many seconds: locked out
NAME_RE = re.compile(r"[A-Za-z0-9][\w.@-]{0,63}")
MIN_PASSWORD = 10


def accounts_file() -> Path:
    return Path(os.environ.get("VE_ACCOUNTS_FILE") or Path(os.environ.get("HOME") or Path.home()) / "accounts.json").expanduser()


def legacy_file() -> Path:
    return Path(os.environ.get("VE_USERS_FILE") or Path(os.environ.get("HOME") or Path.home()) / "users.txt").expanduser()


def hash_password(pw: str, salt: bytes | None = None, iterations: int = ITERATIONS) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        algo, it, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), base64.b64decode(salt), int(it))
        return hmac.compare_digest(got, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


def _h(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8", "replace")).hexdigest()


def password_problem(pw: str, again: str | None = None) -> str:
    if again is not None and pw != again:
        return "The two passwords are not the same."
    if len(pw) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    return ""


def name_problem(name: str) -> str:
    if not NAME_RE.fullmatch(name or ""):
        return "A user name is letters, digits and . _ - @, without spaces, up to 64 characters."
    return ""


def suggest_name(full: str, email: str) -> str:
    base = email.split("@")[0] if email else (full.split()[0] if full.split() else "")
    base = re.sub(r"[^\w.-]+", "", base.lower())
    return base[:40] or "user"


class Accounts:
    def __init__(self, path: Path | None = None, legacy: Path | None = None):
        self.path = path or accounts_file()
        self.legacy = legacy or legacy_file()
        self.lock = threading.RLock()
        self._mtime: float | None = -1
        self._d: dict = {}
        self._fails: dict[str, list[float]] = {}
        self._seen: dict[str, float] = {}

    # ---------------------------------------------------------------------------------------------------- the file
    def _load(self) -> dict:
        with self.lock:
            try:
                mt = self.path.stat().st_mtime
            except OSError:
                mt = None
            if mt != self._mtime:
                d = {}
                if mt is not None:
                    try:
                        d = json.loads(self.path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        d = {}
                elif self.legacy.is_file():
                    d = self._from_legacy()
                for k in ("users", "invites", "sessions"):
                    d.setdefault(k, {})
                self._d, self._mtime = d, mt
                if mt is None and d["users"]:
                    self._save()
            return self._d

    def _from_legacy(self) -> dict:
        users = {}
        for ln in self.legacy.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#") and ":" in ln:
                name, _, h = ln.partition(":")
                users[name.strip()] = {"hash": h.strip(), "full": "", "email": "", "admin": not users, "created": int(time.time()), "last": 0}
        return {"users": users}

    def _save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._d, indent=1, ensure_ascii=False), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)
            self._mtime = self.path.stat().st_mtime

    def _prune(self) -> None:
        now = time.time()
        d = self._d
        for k in ("invites", "sessions"):
            for key in [key for key, x in d[k].items() if x.get("expires", 0) < now or (k == "sessions" and x.get("user") not in d["users"])]:
                del d[k][key]

    # ---------------------------------------------------------------------------------------------------- accounts
    def users(self) -> dict[str, dict]:
        return self._load()["users"]

    def has_any(self) -> bool:
        return bool(self.users())

    def is_admin(self, name: str) -> bool:
        return bool(self.users().get(name, {}).get("admin"))

    def add(self, name: str, pw: str, full: str = "", email: str = "", admin: bool = False) -> bool:
        """Make an account, or set a new password for one. True when it is new."""
        if name_problem(name):
            raise ValueError(name_problem(name))
        if password_problem(pw):
            raise ValueError(password_problem(pw))
        with self.lock:
            d = self._load()
            new = name not in d["users"]
            if new and name.lower() in {n.lower() for n in d["users"]}:
                raise ValueError(f"There is already an account called {next(n for n in d['users'] if n.lower() == name.lower())}.")
            u = d["users"].setdefault(name, {"full": "", "email": "", "admin": False, "created": int(time.time()), "last": 0})
            u["hash"] = hash_password(pw)
            u["full"] = full or u.get("full", "")
            u["email"] = email or u.get("email", "")
            u["admin"] = bool(admin or u.get("admin") or not any(x.get("admin") for x in d["users"].values()))
            self._save()
            return new

    def remove(self, name: str) -> bool:
        with self.lock:
            d = self._load()
            if d["users"].pop(name, None) is None:
                return False
            d["sessions"] = {k: s for k, s in d["sessions"].items() if s.get("user") != name}
            d["invites"] = {k: i for k, i in d["invites"].items() if i.get("user") != name}
            self._save()
            return True

    def set_admin(self, name: str, on: bool) -> str:
        with self.lock:
            d = self._load()
            if name not in d["users"]:
                return "There is no such account."
            if not on and sum(1 for x in d["users"].values() if x.get("admin")) <= 1 and d["users"][name].get("admin"):
                return "There has to be at least one admin."
            d["users"][name]["admin"] = bool(on)
            self._save()
            return ""

    # ------------------------------------------------------------------------------------------------------ sign-in
    def locked(self, addr: str) -> bool:
        now = time.time()
        with self.lock:
            f = [t for t in self._fails.get(addr, []) if now - t < FAIL_WINDOW]
            self._fails[addr] = f
            return len(f) >= FAIL_LIMIT

    def check(self, name: str, pw: str, addr: str = "") -> bool:
        u = self.users().get(name)
        if u and check_password(pw, u.get("hash", "")):
            with self.lock:
                self._fails.pop(addr, None)
            return True
        with self.lock:
            self._fails.setdefault(addr, []).append(time.time())
        return False

    def new_session(self, name: str) -> str:
        sid = secrets.token_urlsafe(32)
        with self.lock:
            d = self._load()
            self._prune()
            d["sessions"][_h(sid)] = {"user": name, "expires": int(time.time() + SESSION_DAYS * 86400)}
            if name in d["users"]:
                d["users"][name]["last"] = int(time.time())
            self._save()
        return sid

    def session_user(self, sid: str | None) -> str | None:
        if not sid:
            return None
        key = _h(sid)
        with self.lock:
            d = self._load()
            s = d["sessions"].get(key)
            if not s or s.get("expires", 0) < time.time() or s.get("user") not in d["users"]:
                return None
            now = time.time()
            if now - self._seen.get(key, 0) > 3600:                    # sliding expiry, written at most once an hour
                self._seen[key] = now
                s["expires"] = int(now + SESSION_DAYS * 86400)
                d["users"][s["user"]]["last"] = int(now)
                self._save()
            return s["user"]

    def end_session(self, sid: str | None) -> None:
        if not sid:
            return
        with self.lock:
            d = self._load()
            if d["sessions"].pop(_h(sid), None) is not None:
                self._save()

    # ------------------------------------------------------------------------------------------------------ invites
    def invite(self, full: str = "", email: str = "", admin: bool = False, by: str = "", user: str = "") -> str:
        """A one-time code for a link: a new account (user=""), or a new password for `user`."""
        code = secrets.token_urlsafe(24)
        with self.lock:
            d = self._load()
            self._prune()
            if user and user not in d["users"]:
                raise ValueError("There is no such account.")
            if user:                                            # one reset link at a time
                d["invites"] = {k: i for k, i in d["invites"].items() if i.get("user") != user}
            d["invites"][_h(code)] = {"user": user, "full": full.strip(), "email": email.strip(), "admin": bool(admin),
                                      "kind": "reset" if user else "new", "by": by,
                                      "created": int(time.time()), "expires": int(time.time() + INVITE_DAYS * 86400)}
            self._save()
        return code

    def invite_info(self, code: str) -> dict | None:
        with self.lock:
            i = self._load()["invites"].get(_h(code or ""))
            return dict(i) if i and i.get("expires", 0) >= time.time() else None

    def pending(self) -> list[dict]:
        with self.lock:
            now = time.time()
            return sorted(({"id": k[:16], **i} for k, i in self._load()["invites"].items() if i.get("expires", 0) >= now),
                          key=lambda i: i.get("created", 0), reverse=True)

    def revoke(self, short_id: str) -> bool:
        with self.lock:
            d = self._load()
            keys = [k for k in d["invites"] if k.startswith(short_id)] if len(short_id) >= 8 else []
            for k in keys:
                del d["invites"][k]
            if keys:
                self._save()
            return bool(keys)

    def accept(self, code: str, pw: str, again: str, name: str = "") -> str:
        """Use an invitation: the account's name. Raises ValueError with a sentence for the person."""
        with self.lock:
            i = self.invite_info(code)
            if not i:
                raise ValueError("This link has expired or was already used. Ask for a new one.")
            if password_problem(pw, again):
                raise ValueError(password_problem(pw, again))
            d = self._load()
            if i["kind"] == "reset":
                name = i["user"]
                if name not in d["users"]:
                    raise ValueError("This account no longer exists.")
                d["users"][name]["hash"] = hash_password(pw)
                d["sessions"] = {k: s for k, s in d["sessions"].items() if s.get("user") != name}   # signed out everywhere
            else:
                name = (name or "").strip()
                if name_problem(name):
                    raise ValueError(name_problem(name))
                if name.lower() in {n.lower() for n in d["users"]}:      # Ann and ann would share a folder on a Mac
                    raise ValueError(f"The name {name} is taken; choose another.")
                d["users"][name] = {"hash": hash_password(pw), "full": i.get("full", ""), "email": i.get("email", ""),
                                    "admin": bool(i.get("admin")), "created": int(time.time()), "last": 0}
            d["invites"].pop(_h(code), None)
            self._save()
            return name
