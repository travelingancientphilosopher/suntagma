"""extras.py --- taking a change back (undo.py): the "Undo" of forms and of the messages the app shows.
Saved versions, where every change is listed, is history.py; Help is helppages.py."""
from __future__ import annotations

from pathlib import Path

import history as HI
import undo as UN

CHANGED = "The text has changed since. Open the change in Saved versions to go back to it anyway."


def undo_do(S, v: dict, form: dict) -> bytes:
    root = Path(v["path"])
    ok, msg = UN.undo(root, (form.get("id") or [""])[0], (form.get("force") or [""])[0] == "1")
    HI.forget(root)
    return HI.page(S, v, {}, "<p class=ok>Undone. The text from before that change is back.</p>" if ok else
                   f"<p class=warn>Not undone: {S.e(CHANGED if msg == 'changed' else msg)}</p>")


def undo_act(S, v: dict, form: dict) -> dict:
    root = Path(v["path"])
    ok, msg = UN.undo(root, (form.get("id") or [""])[0])
    HI.forget(root)
    return {"ok": True} if ok else {"ok": False, "error": CHANGED if msg == "changed" else msg}
