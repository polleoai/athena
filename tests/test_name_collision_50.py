"""A new page never takes a name another page already has.

On the Mac's disk (APFS: case- and normalization-insensitive) "foo" and
"Foo", or "Café" typed as NFC and stored as NFD, are one file; NTFS ignores
case (not normalization). The
writers compared names exactly, so:
  - kb create "foo" opened wiki/topics/Foo.md for writing: the page was gone;
  - kb create --project "my proj" rewrote projects/my-proj/index.md of an
    existing project with the same slug;
  - kb rename --to / merge --into an NFC name over an NFD-named page passed
    the case-only check and wrote over that page.
On a case-sensitive disk the same names made a second page, and [[foo]] then
meant two pages.

One function, page_lookup.name_taken, decides for every writer: names match
by NFC + lower case across wiki/ and projects/ (or the folders in one parent).
A taken name is refused, naming the existing page; nothing is written.
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))

NFC = "Café Notes"
NFD = unicodedata.normalize("NFD", NFC)
ORIGINAL = '---\ntitle: "{t}"\nsource_type: "topic"\n---\n\nThe user\'s own page. Do not lose it.\n'


def _vault():
    base = Path(tempfile.mkdtemp(prefix="athena-"))
    kb = base / "vault"
    for d in ("wiki/format/webpages", "wiki/topics", "wiki/insights", "wiki/journal", "projects",
              "raw/webpages/artifacts", ".athena", "inbox"):
        (kb / d).mkdir(parents=True)
    (kb / "CLAUDE.md").write_text("# vault\n")
    (kb / "RULES.md").write_text("# RULES\n")
    return base, kb


def _disk_ignores_normalization() -> bool:
    d = Path(tempfile.mkdtemp(prefix="athena-nfd-"))
    try:
        (d / f"{NFD}.md").write_text("x")
        return (d / f"{NFC}.md").exists()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _disk_ignores_case() -> bool:
    d = Path(tempfile.mkdtemp(prefix="athena-case-"))
    try:
        (d / "Foo.md").write_text("x")
        return (d / "foo.md").exists()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _kb(kb, *args):
    return subprocess.run([sys.executable, str(kb / "bin/kb"), *args], cwd=kb, capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL,
                          env={**os.environ, "HOME": str(kb), "KB_ROOT": str(kb)})


class NameTaken(unittest.TestCase):
    def setUp(self):
        self.base, self.kb = _vault()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def test_case_and_normalization_are_one_name(self):
        import page_lookup
        (self.kb / "wiki/topics/Foo.md").write_text("x")
        (self.kb / "wiki/format/webpages" / f"{NFD}.md").write_text("x")
        (self.kb / "projects/alpha").mkdir()
        (self.kb / "projects/alpha/Plan.md").write_text("x")
        rel = lambda ps: [os.path.relpath(p, self.kb).replace(os.sep, "/") for p in ps]
        self.assertEqual(rel(page_lookup.name_taken(str(self.kb), "foo")), ["wiki/topics/Foo.md"])
        self.assertEqual(rel(page_lookup.name_taken(str(self.kb), "FOO")), ["wiki/topics/Foo.md"])
        self.assertEqual(len(page_lookup.name_taken(str(self.kb), NFC)), 1, "NFC finds the NFD-named page")
        self.assertEqual(rel(page_lookup.name_taken(str(self.kb), "plan")), ["projects/alpha/Plan.md"])
        self.assertEqual(page_lookup.name_taken(str(self.kb), "Bar"), [])
        self.assertEqual(page_lookup.name_taken(str(self.kb), "foo", exclude=[str(self.kb / "wiki/topics/Foo.md")]), [])

    def test_folder_mode_matches_folder_names_in_one_parent(self):
        import page_lookup
        (self.kb / "projects/My-Proj").mkdir()
        (self.kb / "wiki/journal" / NFD).mkdir()
        self.assertEqual([os.path.basename(p) for p in page_lookup.name_taken(str(self.kb), "my-proj", folder_in="projects")],
                         ["My-Proj"])
        self.assertEqual(len(page_lookup.name_taken(str(self.kb), NFC, folder_in="wiki/journal")), 1)
        self.assertEqual(page_lookup.name_taken(str(self.kb), "other", folder_in="projects"), [])


class WritersRefuseATakenName(unittest.TestCase):
    def setUp(self):
        self.base, self.kb = _vault()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def keep(self, rel, title):
        p = self.kb / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(ORIGINAL.format(t=title), encoding="utf-8")
        return p, p.read_bytes()

    def assert_unchanged(self, p, before):
        self.assertTrue(p.exists(), p)
        self.assertEqual(p.read_bytes(), before, f"{p} was written over")

    def test_create_refuses_a_case_variant_anywhere_in_wiki(self):
        import kb_commands
        for rel in ("wiki/topics/Foo.md", "wiki/format/webpages/Foo.md"):
            with self.subTest(rel=rel):
                p, before = self.keep(rel, "Foo")
                r = kb_commands.kb_create(str(self.kb), "foo", page_type="topic")
                self.assertEqual(r["status"], "exists", r)
                self.assertEqual(r["file_path"].replace(os.sep, "/"), rel)
                self.assert_unchanged(p, before)
                p.unlink()

    def test_create_refuses_an_nfd_named_page(self):
        import kb_commands
        p, before = self.keep(f"wiki/topics/{NFD}.md", NFD)
        r = kb_commands.kb_create(str(self.kb), NFC, page_type="topic")
        self.assertEqual(r["status"], "exists", r)
        self.assert_unchanged(p, before)

    def test_create_project_refuses_a_project_with_the_same_slug(self):
        import kb_commands
        for folder in ("my-proj", "My-Proj"):
            with self.subTest(folder=folder):
                p, before = self.keep(f"projects/{folder}/index.md", "My Proj")
                r = kb_commands.kb_create(str(self.kb), "my proj", page_type="project")
                self.assertEqual(r["status"], "exists", r)
                self.assertIn(folder, r["message"] + r.get("file_path", ""))
                self.assert_unchanged(p, before)
                shutil.rmtree(self.kb / "projects" / folder)

    def test_insight_refuses_a_name_any_page_has(self):
        import wiki_page
        p, before = self.keep("wiki/topics/Foo.md", "Foo")
        r = wiki_page.create_insight_page(str(self.kb), "foo")
        self.assertEqual(r["status"], "exists", r)
        self.assertEqual(r["file_path"].replace(os.sep, "/"), "wiki/topics/Foo.md")
        self.assertEqual(list((self.kb / "wiki/insights").iterdir()), [])
        self.assert_unchanged(p, before)

    def test_journal_refuses_a_project_folder_named_in_another_form(self):
        import wiki_page
        (self.kb / "wiki/journal/My Proj").mkdir()
        r = wiki_page.create_journal_entry(str(self.kb), "an entry", project="my proj")
        self.assertEqual(r["status"], "error", r)
        self.assertIn("My Proj", r["message"])
        self.assertEqual(list((self.kb / "wiki/journal/My Proj").iterdir()), [])
        r = wiki_page.create_journal_entry(str(self.kb), "an entry", project="My Proj")
        self.assertNotEqual(r.get("status"), "error", r)

    def test_reflect_reads_the_project_folder_under_its_own_name(self):
        import reflect, wiki_page
        r = wiki_page.create_journal_entry(str(self.kb), "learned a thing", project="My Proj")
        self.assertNotEqual(r.get("status"), "error", r)
        entries = reflect.gather_journal_entries(str(self.kb), days=2, project="my proj")
        self.assertTrue(entries, "the journal is found")
        self.assertTrue(all(os.sep + "My Proj" + os.sep in e["source_file"] for e in entries),
                        [e["source_file"] for e in entries])

    def test_rename_and_merge_refuse_an_nfd_named_page(self):
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        p, before = self.keep(f"wiki/topics/{NFD}.md", NFD)
        self.keep("wiki/topics/Old.md", "Old")
        self.keep("wiki/topics/Other.md", "Other")
        r = _kb(self.kb, "rename", "Old", "--to", NFC, "--yes")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already exists", r.stdout + r.stderr)
        self.assertIn("wiki/topics/Caf", (r.stdout + r.stderr).replace(os.sep, "/"))
        self.assertTrue((self.kb / "wiki/topics/Old.md").exists())
        self.assert_unchanged(p, before)
        r = _kb(self.kb, "merge", "Old", "Other", "--into", NFC, "--yes")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already exists", r.stdout + r.stderr)
        self.assertTrue((self.kb / "wiki/topics/Old.md").exists())
        self.assert_unchanged(p, before)


class ReviewOne(unittest.TestCase):
    """Review 1."""

    def setUp(self):
        self.base, self.kb = _vault()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))

    def page(self, rel, title):
        p = self.kb / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(ORIGINAL.format(t=title), encoding="utf-8")
        return p

    def capture(self, vault, url):
        import wiki_page
        raw = Path(vault) / "raw/webpages/artifacts/cc.md"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_text(f'---\nsource: "{url}"\ntitle: "Claude Code"\n---\n\n# Claude Code\n\nBody text here.\n',
                       encoding="utf-8")
        return wiki_page.create_wiki_page(str(vault), "raw/webpages/artifacts/cc.md", url=url, source="test",
                                          llm_result={"title": "Claude Code", "summary": "s.", "tags": [],
                                                      "related": [], "body": "Body text here."})

    def test_a_capture_titled_like_a_topic_is_still_written(self):
        # a topic page has no url, which _existing_page_matches_url reads as
        # "the same source": the capture was dropped as 'exists'
        scratch_base, scratch = _vault()
        self.addCleanup(shutil.rmtree, scratch_base, ignore_errors=True)
        stem = self.capture(scratch, "https://example.com/a")["page_name"]
        topic = self.page(f"wiki/topics/{stem}.md", stem)
        before = topic.read_bytes()
        r = self.capture(self.kb, "https://example.com/a")
        self.assertEqual(r["status"], "created", r)
        self.assertTrue(r["wiki_path"].replace(os.sep, "/").startswith("wiki/format/webpages/"), r)
        self.assertEqual(topic.read_bytes(), before)

    def test_renaming_an_nfd_page_to_its_nfc_name_keeps_the_page(self):
        p = self.page(f"wiki/topics/{NFD}.md", NFD)
        r = _kb(self.kb, "rename", NFD, "--to", NFC, "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pages = list((self.kb / "wiki/topics").glob("*.md"))
        self.assertEqual(len(pages), 1, pages)
        text = pages[0].read_text(encoding="utf-8")
        self.assertIn("Do not lose it.", text, "not a redirect stub to itself")

    @unittest.skipUnless(_disk_ignores_normalization(), "the typed path must open the NFD file (APFS)")
    def test_a_rename_by_path_typed_in_another_form_is_not_refused_by_itself(self):
        self.page(f"wiki/topics/{NFD}.md", NFD)
        r = _kb(self.kb, "rename", f"wiki/topics/{NFC}", "--to", "Caf\u00e9 notes", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        pages = list((self.kb / "wiki/topics").glob("*.md"))
        self.assertEqual(len(pages), 1, pages)
        self.assertIn("Do not lose it.", pages[0].read_text(encoding="utf-8"))

    def test_a_journal_typed_in_another_unicode_form_uses_the_folder(self):
        import wiki_page
        (self.kb / "wiki/journal" / unicodedata.normalize("NFD", "Caf\u00e9")).mkdir()
        r = wiki_page.create_journal_entry(str(self.kb), "an entry", project="Caf\u00e9")
        self.assertNotEqual(r.get("status"), "error", r)
        self.assertEqual(len(list((self.kb / "wiki/journal").iterdir())), 1, "no second folder")

    def test_kb_insight_names_the_page_that_has_the_name(self):
        self.page("wiki/topics/Foo.md", "Foo")
        r = _kb(self.kb, "insight", "foo")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wiki/topics/Foo.md", (r.stdout + r.stderr).replace(os.sep, "/"))


class ReviewTwo(unittest.TestCase):
    """Review 2."""

    def setUp(self):
        self.base, self.kb = _vault()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def test_a_name_starting_with_a_dot_is_seen(self):
        # glob("**/*.md") skips dot-files: kb create ".plan" twice wrote over the first
        import kb_commands, page_lookup
        p = self.kb / "wiki/topics/.plan.md"
        p.write_text(ORIGINAL.format(t=".plan"), encoding="utf-8")
        before = p.read_bytes()
        self.assertEqual(len(page_lookup.name_taken(str(self.kb), ".plan")), 1)
        r = kb_commands.kb_create(str(self.kb), ".plan", page_type="topic")
        self.assertEqual(r["status"], "exists", r)
        self.assertEqual(p.read_bytes(), before)

    def test_a_rename_never_writes_its_redirect_stub_over_another_page(self):
        # the stub is named by the old name with ? * " < > dropped: "What?" -> "What"
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        d = self.kb / "wiki/format/webpages"
        (d / "What?.md").write_text('---\ntitle: "What?"\nsource_type: "webpage"\n---\n\nq\n', encoding="utf-8")
        other = d / "What.md"
        other.write_text(ORIGINAL.format(t="What"), encoding="utf-8")
        before = other.read_bytes()
        r = _kb(self.kb, "rename", "What?", "--to", "Question", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(other.read_bytes(), before, "the other page was written over by the stub")
        self.assertIn("Skipped redirect stub", r.stdout)

    def test_a_project_named_like_a_windows_device_is_checked_by_its_folder(self):
        # Windows: page_path makes "con" the folder "_con"; the check asked about "con"
        import kb_commands, title_path
        from unittest import mock
        with mock.patch.object(title_path, "_is_nt", lambda nt: True):
            first = kb_commands.kb_create(str(self.kb), "Con", page_type="project")
            self.assertEqual(first["status"], "created", first)
            idx = self.kb / first["file_path"]
            idx.write_text("the user's project notes\n", encoding="utf-8")
            r = kb_commands.kb_create(str(self.kb), "Con", page_type="project")
        self.assertEqual(r["status"], "exists", r)
        self.assertEqual(idx.read_text(encoding="utf-8"), "the user's project notes\n")

    @unittest.skipUnless(_disk_ignores_case(), "a case-insensitive disk")
    def test_merge_into_a_case_variant_of_a_source_is_allowed(self):
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        d = self.kb / "wiki/format/webpages"
        for t in ("Foo", "Bar"):
            (d / f"{t}.md").write_text(f'---\ntitle: "{t}"\nsource_type: "webpage"\n---\n\n{t} body.\n',
                                       encoding="utf-8")
        r = _kb(self.kb, "merge", "Foo", "Bar", "--into", "foo", "--yes")
        self.assertNotIn("is not one of the merge sources", r.stdout + r.stderr)

    def test_names_match_as_obsidian_and_the_disk_see_them(self):
        # casefold made "Straße" equal "strasse"; APFS and Obsidian keep them apart
        import page_lookup
        (self.kb / "wiki/topics/Straße.md").write_text("x")
        self.assertEqual(page_lookup.name_taken(str(self.kb), "strasse"), [])
        self.assertEqual(len(page_lookup.name_taken(str(self.kb), "STRASSE")), 0)
        self.assertEqual(len(page_lookup.name_taken(str(self.kb), "straße")), 1)

    @unittest.skipUnless(_disk_ignores_case(), "a case-insensitive disk")
    def test_a_rename_by_path_with_the_folder_in_another_case_is_not_refused_by_itself(self):
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        p = self.kb / "wiki/topics/Foo.md"
        p.write_text(ORIGINAL.format(t="Foo"), encoding="utf-8")
        r = _kb(self.kb, "rename", "wiki/Topics/Foo", "--to", "foo", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class EveryWriterUsesIt(unittest.TestCase):
    """Each writer decides through page_lookup.name_taken (one function)."""
    SITES = {
        "bin/lib/kb_commands.py": 2,   # kb create: the page name, a project's folder
        "bin/lib/wiki_page.py": 4,     # insight, journal's project folder, the clipper's create_wiki_page (title, then disambiguated)
        "bin/lib/reflect.py": 1,       # the project's journal folder
        "bin/lib/_rename_body.py": 1,  # --to
        "bin/lib/_merge_body.py": 1,   # --into
        "bin/lib/wiki_writer.py": 1,   # write_wiki (kb add <file>, papers, pasted content): its own folder
    }

    def test_sites(self):
        for rel, n in self.SITES.items():
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
                     and ((isinstance(c.func, ast.Name) and c.func.id in ("name_taken", "_name_taken"))
                          or (isinstance(c.func, ast.Attribute) and c.func.attr == "name_taken"))]
            self.assertEqual(len(calls), n, rel)


if __name__ == "__main__":
    unittest.main()
