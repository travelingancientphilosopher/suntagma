#!/usr/bin/env python3
"""
bib_titles.py --- language and capitalization of titles in bib/volume.bib.

Why: pandoc's citeproc treats a BibLaTeX `title` as Title Case and converts it to
sentence case for the Harvard style ("Diogenes Laertius and Platonism" ->
"Diogenes laertius and platonism") UNLESS the entry says it is not English
(`langid`) or the proper nouns are protected with braces ({Diogenes Laertius}).
So, for every entry:

  * non-English title  -> add `langid = {french|german|italian|spanish|portuguese|latin|dutch}`
                          (citeproc then leaves the title as typed);
  * English title in an AUTO-GENERATED entry (typed-bibliography import) -> wrap proper
    nouns, acronyms and words with diacritics in braces, so only the common words are
    lowercased: "Diogenes Laertius and Platonism" -> "{Diogenes Laertius} and {Platonism}".
    (Verified entries -- without the AUTO-GENERATED note, e.g. from Zotero -- are not touched.)

Both are HEURISTICS: run without --apply to see what would change, then check the list.
Entries that already have a `langid` are left alone.

    python3 scripts/bibliography/bib_titles.py                  # report only
    python3 scripts/bibliography/bib_titles.py --apply          # write bib/volume.bib (backup: volume.bib.pre-titles)
    python3 scripts/bibliography/bib_titles.py --bib other.bib

Capital-letter decisions use /usr/share/dict/words (macOS has it) and, if installed, `wordfreq`;
without any dictionary every capitalized word after the first is protected (safe, but keeps more
capitals than needed). Proper-noun lists are at the top of the file: extend them as needed.
parse_bibliography.py calls annotate_fields() for each entry it generates.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import shutil
import sys
from pathlib import Path

try:
    from wordfreq import zipf_frequency
except Exception:                                   # optional
    zipf_frequency = None

TITLE_FIELDS = ("title", "subtitle", "booktitle", "booksubtitle")


# Hand-checked languages for titles the heuristic cannot decide (citekey -> langid). Add your own.
LANG_OVERRIDES = {
    "Damascius-DePrinc-WC": "french", "Aristotle-Top-Ross": "latin",
    "Porphyry-Sent-Lamberz": "latin", "Philoponus-InDeAn-Hayduck": "latin", "Eusebius-PE-Mras": "german",
    "Philoponus-ContraProclum-Rabe": "latin", "Olympiodorus-Prol-Busse": "latin",
    "anquetilduperron1771": "french", "anquetilduperron1801": "latin", "bruckerus1766": "latin", "bysshe1665": "latin",
    "gladisch1879": "german", "gravius1672": "latin", "hyde1700": "latin", "marshamus1672": "latin",
    "patricius1591": "latin", "pererius1576": "latin", "roth1862": "german", "tennemann1798": "german",
    "vossius1657": "latin", "windelband1894": "german", "windelband1900": "german",
}

# ---- language -------------------------------------------------------------------------
STOP = {
    "english": "the of and in on to for with a an from its by at as is are into between their his her "
               "or not how what why who which new studies study history introduction essay essays "
               "notes commentary translation edition critical reading".split(),
    "french": "le la les des du de l' d' et en au aux dans sur pour une un par avec est sont entre "
              "à vers sous chez ou ses leur vies doctrines étude études histoire".split(),
    "german": "der die das des dem den und von zu zur zum im mit bei für über ein eine einer als auf aus "
              "nach vor unter zwischen oder zur beiträge untersuchungen eine".split(),
    "italian": "il lo la le gli di del della dei delle degli nel nella nelle nei negli e ed in per con tra "
               "fra su sul sulla da dal dalla alla alle ai agli un una come tra più nell' dell' all' "
               "sull' d' un' fonti vite storia saggio".split(),
    "spanish": "el los las del y en de la para con por una un su sus sobre entre desde historia".split(),
    "portuguese": "o os as do da dos das em e para com uma um no na nos nas pelo pela ao à entre sobre".split(),
    "latin": "et ad cum sive liber libri contra de ex in secundum quod quae pro per ab".split(),
    "dutch": "de het een van en in op voor met bij naar over uit door".split(),
}
AMBIGUOUS = {"de", "in", "a", "e", "la", "le", "un", "en", "per", "des", "d'", "l'", "no", "o", "na"}
DIACRITIC_HINT = {"german": "üöäß", "french": "çœ", "italian": "", "spanish": "ñ¿¡", "portuguese": "ãõç"}


def _tokens(text: str):
    text = re.sub(r"\\emph\{|[{}\\*_]", " ", text.lower())
    return re.findall(r"[\w']+", text.replace("’", "'"))


def infer_language(texts):
    """('english'|'french'|...|None, score) for the title fields' text; None = not sure."""
    toks = _tokens(" . ".join(t for t in texts if t))
    if len(toks) < 2:
        return "english", 0
    score = {}
    for lang, words in STOP.items():
        ws = set(words)
        score[lang] = 0
        for t in toks:
            if t in ws:
                score[lang] += 0.5 if t in AMBIGUOUS else 1
            elif "'" in t and t.split("'")[0] + "'" in ws:
                score[lang] += 1
    raw = " ".join(texts).lower()
    for lang, chars in DIACRITIC_HINT.items():
        score[lang] += sum(raw.count(c) for c in chars) * 0.7
    best = max(score, key=score.get)
    others = sorted(v for k, v in score.items() if k != best)
    if best == "english":
        return "english", score["english"]
    # non-English: needs real evidence and a clear lead over English and the runner-up
    if score[best] >= 2 and score[best] > score["english"] + 0.5 and score[best] >= (others[-1] + 1 if others else 0):
        return best, score[best]
    if score["english"] >= score[best]:
        return "english", score["english"]
    return None, score[best]


# ---- proper nouns in English titles ---------------------------------------------------
PROPER = set("""
Greek Greeks Roman Romans Latin Hellenistic Hellenic Byzantine Christian Christians Jewish Jews Islamic Muslim
Muslims Arabic Arab Arabs Persian Iranian Egyptian Syriac Hebrew Coptic Indian Chinese Ottoman Platonic
Platonist Platonists Platonism Neoplatonic Neoplatonist Neoplatonists Neoplatonism Stoic Stoics Stoicism
Aristotelian Aristotelianism Peripatetic Peripatetics Epicurean Epicureans Epicureanism Pythagorean
Pythagoreans Pythagoreanism Socratic Socratics Presocratic Presocratics Orphic Homeric Attic Ionian Italic
Eleatic Cynic Cynics Sceptic Skeptic Pyrrhonian Pyrrhonism Hermetic Gnostic Manichaean Zoroastrian Magi Mazdean
Medieval Renaissance Enlightenment Reformation Antiquity Middle Ages Bible Biblical Quran Qur'an Torah Talmud
God Gods Hellenism Judaism Christianity Islam Buddhism Hinduism Catholic Protestant Jesuit Sufi Ismaili
Isma'ili Shi'ite Sunni Shiite Hindu Hindus Oxford Cambridge Brill Jacoby Confucian Egypt Antiquity European Europe Asia Africa Mediterranean Oriental Near East Eastern Western
Plato Aristotle Plotinus Proclus Damascius Porphyry Iamblichus Galen Euclid Ptolemy Pythagoras Socrates Zeno
Epicurus Democritus Heraclitus Parmenides Xenophanes Thales Anaximander Empedocles Homer Hesiod Cicero Seneca
Philo Origen Augustine Boethius Avicenna Averroes Maimonides Plutarch Lucretius Aristoxenus Theophrastus Strabo
Herodotus Thucydides Xenophon Isocrates Demosthenes Epictetus Plethon Pletho Psellos Photios Maximus Dionysius
Alexander Simplicius Philoponus Olympiodorus Ammonius Syrianus Hierocles Diogenes Laertius Sextus Empiricus
I II III IV V VI VII VIII IX X
""".split())


_DICT = None
_FIRST_NAMES = set("""Gilbert Hermann Jean Martin Michael John Peter Paul Thomas George Henry William James Charles Francis
Robert Richard Edward Arthur Albert Louis Pierre Jacques Carl Karl Friedrich Johann Wilhelm Ernst Otto Hans
Christopher Daniel David Joseph Samuel Andrew Anthony Stephen Mark Matthew Luke Simon Philip Patrick Raymond
Walter Max Victor Eric Frank Harold Ralph Roger Leon Marcel Claude Alain Henri Andre Rene""".split())


def _load_dict():
    global _DICT
    if _DICT is not None:
        return _DICT
    words = set()
    for p in ("/usr/share/dict/words", "/usr/share/dict/web2"):
        try:
            with open(p, encoding="latin-1") as fh:
                words = {w.strip() for w in fh}
            break
        except OSError:
            continue
    if not words:
        try:
            from english_words import get_english_words_set
            words = get_english_words_set(["web2"], lower=False, alpha=False)
        except Exception:
            words = set()
    _DICT = words
    return words


def _in_dict_lower(lw: str, W) -> bool:
    """lowercase word (or its plain inflection) is in the dictionary."""
    if lw in W:
        return True
    stems = []
    if lw.endswith("ies"):
        stems.append(lw[:-3] + "y")
    if lw.endswith("es"):
        stems.append(lw[:-2])
    if lw.endswith("s"):
        stems.append(lw[:-1])
    if lw.endswith("ed"):
        stems += [lw[:-2], lw[:-1]]
    if lw.endswith("ing"):
        stems += [lw[:-3], lw[:-3] + "e"]
    if lw.endswith("ers"):
        stems.append(lw[:-1])
    return any(len(s) >= 4 and s in W for s in stems)


def _common(word: str) -> bool:
    """True if this capitalized word is an ordinary English word (sentence case will lowercase it)."""
    if word in PROPER or word in _FIRST_NAMES:
        return False
    W = _load_dict()
    lw = word.lower()
    if W:
        if _in_dict_lower(lw, W):
            return True
        if zipf_frequency is not None and word.capitalize() not in W:
            return zipf_frequency(lw, "en") >= 3.0
        return False
    if zipf_frequency is None:
        return False                      # no dictionary at all: protect (safe)
    return zipf_frequency(lw, "en") >= 3.4


_LEAD = re.compile(r"^((?:\\emph\{|\{|[(\"'“‘\[])*)(.*?)((?:\}|[.,;:?!)\"'”’\]])*)$", re.S)


def _protect_word(word: str, sentence_start: bool) -> str:
    m = _LEAD.match(word)
    lead, core, trail = m.groups()
    if not core or "{" in core or "}" in core or "\\" in core:
        return word
    parts = core.split("-")
    out = []
    changed = False
    for i, p in enumerate(parts):
        first = i == 0
        if not p or not p[0].isupper():
            out.append(p)
            continue
        base = p.split("'")[0].split("’")[0]
        acr = len(p) >= 2 and p.isupper()
        inner_cap = any(c.isupper() for c in p[1:]) and not acr
        nonascii = any(ord(c) > 127 and c not in "’“”‘" for c in p)
        need = acr or inner_cap or nonascii or (not (first and sentence_start) and not _common(base))
        # a sentence-initial common word keeps its capital anyway
        if first and sentence_start and not (acr or inner_cap or nonascii) and _common(base):
            need = False
        if first and sentence_start and not acr and not inner_cap and not nonascii and not _common(base):
            need = False          # initial capital is kept by sentence case; names there need no braces
        if need:
            out.append("{" + p + "}")
            changed = True
        else:
            out.append(p)
    return lead + "-".join(out) + trail if changed else word


def protect_english(text: str, sentence_start: bool = True) -> str:
    """Wrap proper nouns etc. in braces; merge adjacent protected words ({A} {B} -> {A B})."""
    words = text.split(" ")
    res, start = [], sentence_start
    for w in words:
        res.append(_protect_word(w, start))
        start = bool(re.search(r"[:.?!]([\"'”’)\}]*)$", w))
    s = " ".join(res)
    return re.sub(r"\}( +)\{", r"\1", s)


# ---- entry level -----------------------------------------------------------------------
ARABIC_WORDS = {"al", "wa", "ibn", "abū", "abu", "b", "bint", "risāla", "rasāʾil", "rasā'il", "kitāb", "kitab", "min", "fī", "fi"}


def is_transliterated(text: str) -> bool:
    """Transliterated Arabic/Persian etc. (al-, wa-, ibn, ʿ ʾ and dotted letters)."""
    toks = _tokens(text)
    hits = sum(1 for t in toks if t in ARABIC_WORDS or t.startswith(("al-", "wa-")))
    marks = sum(text.count(c) for c in "ʿʾṣḥṭḍẓ")
    return bool(toks) and (hits >= 1 and marks >= 1 or marks >= 3)


def annotate_fields(fields: dict, protect: bool = True, key: str = "") -> list[str]:
    """In-place: langid for a non-English title, or brace-protect English proper nouns.
    Returns change notes (empty = nothing done)."""
    notes = []
    if fields.get("langid"):
        return notes
    if key in LANG_OVERRIDES:
        fields["langid"] = LANG_OVERRIDES[key]
        return [f"langid={LANG_OVERRIDES[key]} (hand-checked)"]
    main = [fields.get(f, "") for f in ("title", "subtitle")]
    cont = [fields.get(f, "") for f in ("booktitle", "booksubtitle")]
    main_txt, cont_txt = " ".join(main), " ".join(cont)
    _l, _s = infer_language(main) if main_txt.strip() else (None, 0)
    if main_txt.strip() and _l == "english" and _s == 0 and is_transliterated(main_txt):
        for f in ("title", "subtitle"):
            v = fields.get(f)
            if v and not v.startswith("{"):
                fields[f] = "{" + v + "}"
                notes.append(f"{f}: kept as typed (transliteration): {{{v}}}")
        main_lang = "translit"
    else:
        main_lang = infer_language(main)[0] if main_txt.strip() else None
    cont_lang = infer_language(cont)[0] if cont_txt.strip() else None
    lang = main_lang if main_lang not in (None, "translit") else (cont_lang if not main_txt.strip() else None)
    if lang and lang != "english":
        fields["langid"] = lang
        notes.append(f"langid={lang}")
    elif lang == "english" or main_lang == "english":
        # English main title: protect proper nouns; a non-English container title is kept as typed
        if protect:
            for f in ("title", "subtitle"):
                v = fields.get(f)
                if v:
                    new = protect_english(v, True)
                    if new != v:
                        fields[f] = new
                        notes.append(f"{f}: {v}  ->  {new}")
        if cont_lang not in (None, "english"):
            for f in ("booktitle", "booksubtitle"):
                v = fields.get(f)
                if v and not v.startswith("{"):
                    fields[f] = "{" + v + "}"
                    notes.append(f"{f}: kept as typed ({cont_lang}): {{{v}}}")
        elif protect and cont_lang == "english":
            for f in ("booktitle", "booksubtitle"):
                v = fields.get(f)
                if v:
                    new = protect_english(v, True)
                    if new != v:
                        fields[f] = new
                        notes.append(f"{f}: {v}  ->  {new}")
    elif main_lang == "translit" and cont_lang == "english" and protect:
        for f in ("booktitle", "booksubtitle"):
            v = fields.get(f)
            if v:
                new = protect_english(v, True)
                if new != v:
                    fields[f] = new
                    notes.append(f"{f}: {v}  ->  {new}")
    return notes


# ---- CLI over a .bib ---------------------------------------------------------------------
ENTRY = re.compile(r"^@(\w+)\{([^,\s]+),\n(.*?)^\}", re.S | re.M)
FIELD = re.compile(r"^(\s*)(\w+)\s*=\s*\{(.*)\},?\s*$")


def process_bib(text: str):
    report, out, pos = [], [], 0
    for m in ENTRY.finditer(text):
        out.append(text[pos:m.start()])
        etype, key, body = m.groups()
        auto = "AUTO-GENERATED" in body
        lines = body.split("\n")
        fields, idx = {}, {}
        for i, ln in enumerate(lines):
            fm = FIELD.match(ln)
            if fm:
                fields[fm.group(2)] = fm.group(3)
                idx[fm.group(2)] = i
        before = dict(fields)
        # langid for any entry; brace protection only for auto-generated ones
        notes = annotate_fields(fields, protect=auto, key=key)
        if fields != before:
            for f in TITLE_FIELDS:
                if f in fields and fields[f] != before.get(f) and f in idx:
                    lines[idx[f]] = FIELD.sub(lambda mm: f"{mm.group(1)}{f} = {{{fields[f]}}},", lines[idx[f]])
            if "langid" in fields and "langid" not in before:
                last = max((idx[f] for f in TITLE_FIELDS if f in idx), default=0)
                lines.insert(last + 1, f"  langid = {{{fields['langid']}}},")
            report.append((key, notes))
        out.append(f"@{etype}{{{key},\n" + "\n".join(lines) + "}")
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bib", default="bib/volume.bib")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    p = Path(a.bib)
    new, report = process_bib(p.read_text(encoding="utf8"))
    for key, notes in report:
        print(f"{key}")
        for n in notes:
            print("    " + n)
    print(f"\n{len(report)} entr{'y' if len(report) == 1 else 'ies'} changed"
          + ("" if zipf_frequency else "  (wordfreq not installed: all capitalized words protected)"))
    if a.apply:
        shutil.copy(p, p.with_suffix(".bib.pre-titles"))
        p.write_text(new, encoding="utf8")
        print(f"wrote {p} (backup {p.with_suffix('.bib.pre-titles')})")
    else:
        print("(report only; --apply to write)")


if __name__ == "__main__":
    main()
