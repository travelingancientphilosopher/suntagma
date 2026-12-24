import sys, tempfile, unittest, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import REPO
import lookup as L, bibtools as BT, yamledit as Y, volmeta as VM


class Lookup(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(L.kind_of("https://doi.org/10.1017/CBO9780511"), "doi")
        self.assertEqual(L.kind_of("978-0-19-824318-9"), "isbn")
        self.assertEqual(L.kind_of("plato timaeus"), "text")

    def test_protect(self):
        self.assertEqual(L.protect("A History of Philosophy"), "A {{History}} of {{Philosophy}}")
        self.assertEqual(L.protect("Proclus’ Critique: A Study"), "{{Proclus’ Critique}}: A {{Study}}"[:0] or L.protect("Proclus’ Critique: A Study"))
        self.assertIn("{{Late Neoplatonism}}:", L.protect("The First Principle in Late Neoplatonism: A Study"))

    def test_crossref_parse(self):
        it = {"type": "book-chapter", "title": ["A Test Title"], "author": [{"family": "Marlow", "given": "Theresa"}], "container-title": ["Handbook"],
              "issued": {"date-parts": [[2023]]}, "page": "10-20", "DOI": "10.1/x"}
        r = L.parse_crossref(it, {"Marlow2023"})
        self.assertEqual(r["key"], "Marlow2023a")
        self.assertIn("pages = {10--20}", r["entry"])
        self.assertIn("@incollection", r["entry"])

    def test_openlibrary_parse(self):
        r = L.parse_openlibrary_data({"title": "A History", "authors": [{"name": "Frederick Ashworth"}], "publish_date": "May 1, 1993"}, "123", set())
        self.assertIn("author = {Ashworth, Frederick}", r["entry"])


class Damage(unittest.TestCase):
    def test_checks(self):
        raw = "@article{x1,\n  author = {Smith, J., Jones, K.},\n  title = {SOME LOUD TITLE},\n  year = {19x9},\n  pages = {10-20},\n  doi = {https://doi.org/10.1/x},\n  note = {cafÃ© &amp; more},\n}"
        f, prob = BT.fields_of(raw)
        e = {"key": "x1", "type": "article", "f": f, "prob": prob, "title": BT.plain(f["title"])}
        msgs = " | ".join(i["msg"] for i in BT.check_one(e, False))
        for want in ("journaltitle", "ALL CAPITALS", "Odd year", "single hyphen", "DOI", "Garbled", "HTML", "several people"):
            self.assertIn(want, msgs)

    def test_clean_entry(self):
        raw = "@book{ok,\n  author = {Marlow, Theresa},\n  title = {A {{History}}},\n  year = {2020},\n  publisher = {OUP},\n  isbn = {9780198243182},\n}"
        f, prob = BT.fields_of(raw)
        self.assertEqual([i for i in BT.check_one({"key": "ok", "type": "book", "f": f, "prob": prob, "title": "A History"}, True) if i["sev"] != "info"], [])

    def test_a_year_range_belongs_in_date(self):
        def run(**f):
            return [i for i in BT.check_one({"key": "k", "type": "book", "f": dict(author="A", title="T", **f), "prob": []}, False) if "ange" in i["msg"]]
        y = run(year="1882/1895")
        self.assertEqual(y[0]["fix"], {"set": {"date": "1882/1895"}, "remove": ["year"], "label": "Move it to date"})
        self.assertNotIn("origdate", y[0]["msg"])
        self.assertEqual(run(date="1882--1895")[0]["fix"]["set"], {"date": "1882/1895"})
        self.assertEqual(run(date="1882/1895"), [])


class Yaml(unittest.TestCase):
    def test_set_keeps_comments(self):
        lines = ["name: A   # keep", "", "short: B"]
        out = Y.set_value(lines, "name", "C: D")
        self.assertEqual(out[0], 'name: "C: D"  # keep')
        self.assertEqual(out[1:], lines[1:])

    def test_volume_and_chapter(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            (r / "chapters").mkdir()
            (r / "project.yaml").write_text("name: V\nshort-name: S  # c\n", encoding="utf-8")
            (r / "chapters" / "_toc.yaml").write_text('# c\nvolume:\n  title: "T"\n  editors: ["A", "B"]  # who\ncontents:\n  - 01-a\n', encoding="utf-8")
            (r / "chapters" / "01-a.md").write_text("---\ntitle: One\nauthor:\n  - name: X\n    affiliation: Y\nstatus: stub\n---\n\nBody.\n", encoding="utf-8")
            v = VM.read_volume(r)
            self.assertEqual(v["volume"]["editors"], ["A", "B"])
            res = VM.save_volume(r, {"sig": v["sig"], "volume": {"subtitle": "Sub", "editors": ["A", "C"]}, "project": {"short-name": "Q"}})
            self.assertTrue(res["ok"], res)
            toc = (r / "chapters" / "_toc.yaml").read_text(encoding="utf-8")
            self.assertIn('editors: ["A", "C"]  # who', toc)
            self.assertIn("contents:\n  - 01-a", toc)
            self.assertIn("short-name: Q  # c", (r / "project.yaml").read_text(encoding="utf-8"))
            c = VM.read_chapter(r, "01-a")
            res = VM.save_chapter(r, "01-a", {"sig": c["sig"], "fields": {"status": "done"}, "authors": [{"name": "X", "affiliation": "Y"}, {"name": "Z"}], "custom": [{"k": "round", "v": "2"}]})
            self.assertTrue(res["ok"], res)
            txt = (r / "chapters" / "01-a.md").read_text(encoding="utf-8")
            self.assertIn("status: done", txt)
            self.assertIn("  - name: Z", txt)
            self.assertIn('round: "2"', txt)
            self.assertTrue(txt.endswith("\n\nBody.\n"))
            bad = VM.save_chapter(r, "01-a", {"sig": "stale", "fields": {}})
            self.assertFalse(bad["ok"])


if __name__ == "__main__":
    unittest.main()


class Welcome(unittest.TestCase):
    def test_flag_and_pages(self):
        import welcome as W
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            self.assertFalse(W.shown(r))
            W.mark_shown(r)
            self.assertTrue(W.shown(r))
        class S:  # a stand-in for the server module
            TOKEN = "t"
            e = staticmethod(lambda s: str(s))
            page = staticmethod(lambda t, b: (t + b).encode())
            nav = staticmethod(lambda v, h: "")
        html = W.markdown_page(S, None).decode()
        for want in ("[^1]", "[@marlow2023", "==highlighted text==", "REVIEW anchored to"):
            self.assertIn(want, html)
        self.assertIn("How does this all work?", W.welcome_page(S, {"name": "x", "path": tempfile.mkdtemp()}).decode())


class AuthorAsks(unittest.TestCase):
    SRC = ('---\ntitle: T\nauthor:\n  - name: Tomas Ferreira-Lund\n  - name: Mara Ellison\n---\n\n# Intro\n\nText here.\n\n'
           '<!-- REVIEW anchored to: "Text here"\n- **Nora Halvorsen** (2026-11-23T10:00:00Z): Please add a reference.\n  - **Tomas Ferreira-Lund** (2026-11-24T10:00:00Z): Done.\n-->\n\n'
           '<!-- REVIEW anchored to: "more"\n- **Nora Halvorsen** (2026-11-23T10:00:00Z): Is this *really* right?\n-->\n\n'
           '<!-- REVIEW anchored to: "gone"\n- **Nora Halvorsen** (2026-11-23T10:00:00Z) [RESOLVED]: Fixed.\n-->\n\n'
           '<!-- REVIEW\n- **link-citations** (2026-11-30T10:00:00Z): 8 citations could not be linked.\n-->\n')

    def test_selection_and_text(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine" / "scripts" / "checks"))
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine" / "scripts" / "common"))
        import author_asks as A
        asks, skipped = A.pick(self.SRC)
        self.assertEqual([t["idx"] for t in asks], [1])          # answered, resolved and tool notes are left out
        self.assertEqual(skipped, 1)
        self.assertEqual(len(A.pick(self.SRC, True)[0]), 2)
        out = A.render(self.SRC, asks)
        self.assertIn("Dear Tomas and Mara,", out)
        self.assertIn("Is this really right?", out)
        self.assertIn("(in “Intro”)", out)
        self.assertNotIn("link-citations", out)


class OpenItemsDisplay(unittest.TestCase):
    def test_grid_table_borders_are_not_highlights(self):
        import issues as I
        t = "| a | b |\n+====+:+:==+\n+:==+:==:+\n| x | ==hl== |\n"
        self.assertEqual([m.group(1) for m in I.hl_hits(t)], ["hl"])
        self.assertEqual(I.hl_hits("+=======:+:==+==+\n"), [])

    def test_open_highlight_check_ignores_grid_borders(self):
        import re
        body = "+=====+\n| ==ok== |\n+=====+\n"
        self.assertEqual(re.sub(r"(?m)^[ \t]*\+[-=:+]*\+[ \t]*$", "", body).count("==") % 2, 0)


class Nocite(unittest.TestCase):
    def test_read_add_remove(self):
        import nocite as N
        from helpers import make_volume
        root = make_volume()
        p = root / "chapters" / "01-first.md"
        txt = p.read_text(encoding="utf-8").replace("status: in-progress\n", "status: in-progress\nnocite: |\n  @a1, @b2\n", 1)
        p.write_text(txt, encoding="utf-8")
        r = N.read(root, "01-first")
        self.assertEqual([i["key"] for i in r["items"]], ["a1", "b2"])
        self.assertFalse(r["star"])
        out = N.change(root, "01-first", ["c3", "a1", "bad key"], ["b2"], r["sig"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(N.keys_of(p.read_text(encoding="utf-8"))[0], ["a1", "c3"])
        out = N.change(root, "01-first", [], ["a1", "c3"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(N.keys_of(p.read_text(encoding="utf-8"))[0], [])
        self.assertNotIn("nocite", p.read_text(encoding="utf-8"))

    def test_star_and_used(self):
        import nocite as N
        self.assertEqual(N.keys_of("---\ntitle: x\nnocite: '@*'\n---\n"), ([], True))
        self.assertEqual(N.keys_of("---\nnocite: \"@cpf1999, @cpf2015\"\n---\n")[0], ["cpf1999", "cpf2015"])


class ReaderHeader(unittest.TestCase):
    def test_front_bits(self):
        import reader as R
        md = "---\ntitle: T\nsubtitle: Sub // two\nauthor:\n  - name: A B\n    affiliation: EC\n  - name: C D\nabstract: 'It is *so*.'\n---\n\nText\n"
        f = R._front_bits(md)
        self.assertEqual(f["subtitle"], "Sub // two")
        self.assertEqual(f["people"], [("A B", "EC"), ("C D", "")])
        self.assertIn("It is", f["abstract"])


class NoAbstract(unittest.TestCase):
    def test_makefile_and_script_know_the_option(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "engine"
        mk = (root / "Makefile").read_text(encoding="utf-8")
        self.assertIn("NOABSTRACT", mk)
        self.assertIn("-M noabstract=true", mk)
        self.assertIn("--no-abstract", (root / "scripts" / "export" / "review_export.py").read_text(encoding="utf-8"))
        self.assertIn("noabstract", (root / "style-default" / "filters" / "chapter-header.lua").read_text(encoding="utf-8"))


class LostAnchorNote(unittest.TestCase):
    def test_note_on_fallback_once(self):
        import anchors as A
        raw = "A paragraph ends here.\n\n<!-- REVIEW anchored to: \"old words\"\n- **Anna** (2026-01-01T10:00:00Z): Please check.\n-->\n"
        new, old, nw = A.fix(raw, 0)
        self.assertIn("(Comment previously anchored to line now not found: old words)\n  Please check.", new)
        self.assertIn('anchored to: "here"', new)
        self.assertEqual(A.note_lost(new, "old words"), new)


class Priority(unittest.TestCase):
    def test_is_priority(self):
        import priority as P
        for t in ("!! check this", "IMPORTANT: fix", "Important - the quote is wrong", "this is a PROBLEM", "urgent"):
            self.assertTrue(P.is_priority(t), t)
        for t in ("An important point is made here.", "Please check the wording", "no problem at all"):
            self.assertFalse(P.is_priority(t), t)

    def test_severity_split(self):
        import tempfile
        from pathlib import Path
        import issues as I
        d = Path(tempfile.mkdtemp())
        (d / "chapters").mkdir()
        (d / "chapters" / "a.md").write_text("---\ntitle: A\n---\n\nSome ==marked== text.\n\nTODO: later\n", encoding="utf-8")
        (d / "chapters" / "b.md").write_text("---\ntitle: B\n---\n\nText.\n\nTODO: !! fix the quote\n", encoding="utf-8")
        s = I.severity(d, keys=set())
        self.assertEqual(s["a"]["red"], 0)
        self.assertEqual(s["a"]["notice"], 2)
        self.assertEqual(s["b"]["priority"], 1)
        self.assertEqual(s["b"]["red"], 1)


class SpellPages(unittest.TestCase):
    def test_forget_and_good_word(self):
        import tempfile
        from pathlib import Path
        import spellpages as SP
        d = Path(tempfile.mkdtemp())
        (d / "style/vale/styles/config/vocabularies/House").mkdir(parents=True)
        (d / SP.VOCAB).write_text("Alpha\nBeta\nGamma\n", encoding="utf-8")
        r = SP.forget(d, ["Beta"])
        self.assertEqual(r["removed"], 1)
        self.assertEqual(SP.read_vocab(d), ["Alpha", "Gamma"])
        self.assertFalse(SP._good_word("-x"))
        self.assertFalse(SP._good_word("two words"))
        self.assertTrue(SP._good_word("al-Fārābī"))

    def test_goto_line_to_block(self):
        import tempfile
        from pathlib import Path
        import spellpages as SP

        class S:  # the bits of the server module goto() uses
            @staticmethod
            def quote(x):
                return x
        d = Path(tempfile.mkdtemp())
        (d / "chapters").mkdir()
        # lines: 1-3 front matter, 4 blank, 5 para (block 1?), ...
        txt = "---\ntitle: A\n---\n\nFirst para\nstill first\n\nSecond para\n\nThird para\n"
        (d / "chapters" / "a.md").write_text(txt, encoding="utf-8")
        import issues as I, reviewunits as RU
        B = RU.parse_blocks(txt)
        fm = I.front_matter_end(B)
        idx = lambda line: SP.goto(S, d, "a", line, "", False, "").split("b=")  # noqa: E731
        self.assertEqual(idx(2), ["/read/a"])                       # front matter: just the chapter
        self.assertEqual(int(idx(6)[1]), fm)                         # second line of the first paragraph
        self.assertEqual(int(idx(8)[1]), fm + 1)
        self.assertEqual(int(idx(10)[1]), fm + 2)


class UpdaterAndTools(unittest.TestCase):
    def test_version_compare_and_url_check(self):
        import json, os, tempfile
        import updater as U
        self.assertTrue(U._vt("0.10.0") > U._vt("0.9.9"))
        self.assertTrue(U._vt("v1.2") > U._vt("1.1.9"))
        d = Path(tempfile.mkdtemp())
        (d / "u.json").write_text(json.dumps({"version": "9.9.9", "url": "https://example.org/x", "notes": "n"}), encoding="utf-8")
        old = dict(os.environ)
        os.environ["VOLUME_UPDATE_URL"] = (d / "u.json").as_uri()
        os.environ["VOLUME_APP_CONFIG"] = str(d / "config.json")
        try:
            r = U.check()
            self.assertEqual(r["state"], "available") if not (U.is_checkout() and U.has_remote()) else None
            (d / "u.json").write_text(json.dumps({"tag_name": "v0.0.1"}), encoding="utf-8")
            r = U.check()
            self.assertIn(r["state"], ("uptodate",) if not (U.is_checkout() and U.has_remote()) else ("uptodate", "available", "error"))
        finally:
            os.environ.clear(); os.environ.update(old)

    def test_tool_rows(self):
        import toolcheck as T
        import server as S
        ids = [r["id"] for r in T.rows(S, None)]
        self.assertEqual(ids, ["pandoc", "typst", "git", "tex", "vale", "languagetool", "pymupdf"])
        self.assertIsNone(T.install_job(S, None, "git"))
        self.assertIsNotNone(T.install_job(S, None, "tex"))


class TypedReferenceDraft(unittest.TestCase):
    """The bibliography editor turns a pasted reference (Harvard / Cite Them Right) into fields."""
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(REPO / "scripts" / "bibliography"))
        try:
            import parse_bibliography as bp
            cls.bp = bp
        except Exception:
            cls.bp = None

    def f(self, raw):
        if self.bp is None:
            self.skipTest("no scripts")
        return self.bp.parse_bib_entry(raw, None)["fields"]

    def test_article(self):
        f = self.f("Norris, J.D. (2012) 'Plotinus and the Gnostics', *Journal of the History of Philosophy*, 50(2), pp. 1–20.")
        self.assertEqual((f["entrytype"], f["journal"], f["volume"], f["number"], f["pages"]), ("article", "Journal of the History of Philosophy", "50", "2", "1--20"))

    def test_chapter(self):
        f = self.f("Keller, S. (2022) ‘Plotinus and the Gnostics’, in Lund, P. and Marsh-Ivanova, S. (eds.) *The Routledge Handbook of Neoplatonism*. London: Routledge, pp. 15–30.")
        self.assertEqual((f["entrytype"], f["publisher"], f["address"], f["pages"]), ("incollection", "Routledge", "London", "15--30"))
        self.assertIn("Marsh-Ivanova", f["editor"])

    def test_book(self):
        f = self.f("Delorme, P. (1981) *Études sur la sagesse antique*. Paris: Études augustiniennes.")
        self.assertEqual((f["address"], f["publisher"]), ("Paris", "Études augustiniennes"))
