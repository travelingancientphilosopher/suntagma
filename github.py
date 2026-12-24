"""github.py --- "Sign in with GitHub" without a pasted token, and the few GitHub calls sharing needs.

Sign-in is GitHub's device flow (https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps):
the app asks GitHub for a short code, opens github.com/login/device in the browser, the person types the code and
approves, and the app picks up the token. The token is handed to Git's credential helper (the macOS Keychain), the
same place Git itself reads it from when it syncs; this app keeps no copy.

The OAuth app's Client ID is public (no secret is used in the device flow). It is CLIENT_ID below, or `github_client_id`
in ~/.config/volume-editor/config.json, or VOLUME_EDITOR_GITHUB_CLIENT_ID.

Standard library only (urllib).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import wording as WD

CLIENT_ID = "Ov23liBi1ousWl8FCsDs"                    # the app's OAuth app on GitHub, whose own name GitHub shows on its approval page (Device Flow enabled)
SCOPE = "repo read:user"            # private repositories need `repo`; OAuth apps have no narrower scope for that
API = "https://api.github.com"
_FLOWS: dict[str, dict] = {}        # device_code -> state of a sign-in in progress
_LOCK = threading.Lock()


def client_id() -> str:
    if os.environ.get("VOLUME_EDITOR_GITHUB_CLIENT_ID"):
        return os.environ["VOLUME_EDITOR_GITHUB_CLIENT_ID"].strip()
    try:
        import volume as V
        cid = (V.load_cfg().get("github_client_id") or "").strip()
        if cid:
            return cid
    except Exception:                                      # noqa: BLE001
        pass
    return CLIENT_ID


def _post_form(url: str, data: dict) -> dict:
    body = "&".join(f"{k}={urllib.request.quote(str(v))}" for k, v in data.items()).encode()
    req = urllib.request.Request(url, data=body, headers={"Accept": "application/json", "User-Agent": WD.APP})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def api(method: str, path: str, token: str, payload: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": WD.APP})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {}


# ------------------------------------------------------------------------------------------------ the Keychain ---

# Git's password store: the Mac's Keychain, Git for Windows' Credential Manager, else a file in the home folder
_HELPER = {"darwin": "osxkeychain", "win32": "manager"}.get(sys.platform, "store")


def _helper() -> None:
    r = subprocess.run(["git", "config", "--global", "credential.helper"], capture_output=True, text=True)
    if not r.stdout.strip():
        subprocess.run(["git", "config", "--global", "credential.helper", _HELPER])


def save_token(login: str, token: str) -> bool:
    _helper()
    payload = f"protocol=https\nhost=github.com\nusername={login}\npassword={token}\n\n"
    return subprocess.run(["git", "credential", "approve"], input=payload, capture_output=True, text=True).returncode == 0


def stored() -> tuple[str, str] | None:
    """(login, token) the credential helper has for github.com, without ever prompting."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/usr/bin/false", SSH_ASKPASS="/usr/bin/false")
    try:
        r = subprocess.run(["git", "-c", "credential.interactive=false", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                           capture_output=True, text=True, timeout=15, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode:
        return None
    kv = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln)
    return (kv.get("username", ""), kv["password"]) if kv.get("password") else None


def whoami() -> dict:
    """{"signed_in": bool, "login": str} from the stored sign-in, checked against GitHub."""
    s = stored()
    if not s:
        return {"signed_in": False, "login": "", "configured": bool(client_id())}
    code, me = api("GET", "/user", s[1])
    if code != 200:
        return {"signed_in": False, "login": "", "configured": bool(client_id()), "error": "the saved GitHub sign-in no longer works"}
    return {"signed_in": True, "login": me.get("login", s[0]), "name": me.get("name") or "", "configured": bool(client_id())}


def sign_out() -> None:
    s = stored()
    if s:
        subprocess.run(["git", "credential", "reject"], input=f"protocol=https\nhost=github.com\nusername={s[0]}\n\n", capture_output=True, text=True)


# ------------------------------------------------------------------------------------------------ device flow ---

def device_start() -> dict:
    cid = client_id()
    if not cid:
        return {"ok": False, "error": "GitHub sign-in is not set up in this copy of the app yet (no Client ID)."}
    try:
        r = _post_form("https://github.com/login/device/code", {"client_id": cid, "scope": SCOPE})
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": f"GitHub could not be reached: {e}"}
    if "device_code" not in r:
        return {"ok": False, "error": r.get("error_description") or r.get("error") or "GitHub refused the request"}
    flow = {"device_code": r["device_code"], "interval": int(r.get("interval", 5)), "expires": time.time() + int(r.get("expires_in", 900)),
            "next": 0.0, "done": False}
    with _LOCK:
        _FLOWS[r["device_code"]] = flow
    return {"ok": True, "user_code": r["user_code"], "verification_uri": r.get("verification_uri", "https://github.com/login/device"),
            "flow": r["device_code"], "interval": flow["interval"]}


def device_poll(flow_id: str) -> dict:
    """One check: {"state": "waiting"|"done"|"expired"|"denied"|"error", ...}. Respects GitHub's interval and slow_down."""
    with _LOCK:
        f = _FLOWS.get(flow_id)
    if not f:
        return {"state": "error", "error": "no sign-in in progress"}
    if time.time() > f["expires"]:
        return {"state": "expired"}
    if time.time() < f["next"]:
        return {"state": "waiting"}
    f["next"] = time.time() + f["interval"]
    try:
        r = _post_form("https://github.com/login/oauth/access_token",
                       {"client_id": client_id(), "device_code": f["device_code"], "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"state": "waiting", "note": str(e)}
    err = r.get("error")
    if err == "authorization_pending":
        return {"state": "waiting"}
    if err == "slow_down":
        f["interval"] = int(r.get("interval", f["interval"] + 5))
        return {"state": "waiting"}
    if err == "expired_token":
        return {"state": "expired"}
    if err == "access_denied":
        return {"state": "denied"}
    if err or not r.get("access_token"):
        return {"state": "error", "error": r.get("error_description") or err or "no token"}
    token = r["access_token"]
    code, me = api("GET", "/user", token)
    login = me.get("login", "") if code == 200 else ""
    if not login or not save_token(login, token):
        return {"state": "error", "error": "signed in, but the sign-in could not be saved in the Keychain"}
    with _LOCK:
        _FLOWS.pop(flow_id, None)
    return {"state": "done", "login": login, "name": me.get("name") or ""}


# ------------------------------------------------------------------------------------------------ sharing ---

def create_repo(token: str, name: str, description: str = "") -> tuple[bool, str, str]:
    """A private repository under the signed-in account: (ok, https clone address or error, html address)."""
    code, r = api("POST", "/user/repos", token, {"name": name, "private": True, "description": description[:300], "auto_init": False})
    if code == 201:
        return True, r["clone_url"], r["html_url"]
    msg = "; ".join(e.get("message", "") for e in r.get("errors", []) if isinstance(e, dict)) or r.get("message", f"HTTP {code}")
    return False, msg, ""


def invite(token: str, full_name: str, who: str) -> tuple[bool, str]:
    """Invite a GitHub user (by GitHub name) to work on the repository."""
    who = who.strip().lstrip("@")
    if not who:
        return False, "empty"
    code, r = api("PUT", f"/repos/{full_name}/collaborators/{who}", token, {"permission": "push"})
    if code in (201, 204):
        return True, "invited" if code == 201 else "already has access"
    return False, r.get("message", f"HTTP {code}")
