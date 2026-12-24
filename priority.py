"""Priority marks: how a comment or TODO says "this one matters".

A comment (any message in the thread) or a TODO is a priority item when its text
  * contains `!!`, or
  * starts with one of IMPORTANT / URGENT / PROBLEM / BLOCKER / CRITICAL (any case, optional colon), or
  * has one of those words written in capitals anywhere.
Priority items turn the front-page notice red and get a red "Priority" tag on the Comments page.
"""
import re

WORDS = r"important|urgent|problem|blocker|critical"
_START = re.compile(rf"^\W*(?:{WORDS})\b", re.I)
_CAPS = re.compile(rf"\b(?:{WORDS.upper()})\b")


def is_priority(text: str) -> bool:
    t = text or ""
    return "!!" in t or bool(_START.match(t)) or bool(_CAPS.search(t))


def comment_priority(cm: dict) -> bool:
    return any(is_priority(" ".join(x["lines"])) for x in cm["entries"] if not x.get("resolved"))
