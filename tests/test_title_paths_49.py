"""A title never puts a file outside its folder.

Titles come from ingested pages (untrusted), the LLM and the user. lint's
orphan-raw builder stripped "/" but not "\\" or ":" (bin/lib/_lint_body.py, since
06-01), so on Windows a raw titled "..\\..\\x" was written outside wiki/; "C:x"
is drive-relative there (os.path.join(dir, "C:x.md") leaves dir) and "x:y"
writes an alternate data stream of "x". kb rename, merge --into, create and
insight checked "..", "/" and "\\" but not ":". Each writer built its own path.

Invariant: every page or folder path built from a title, name or project goes
through title_path.page_path (one function): the name is made a single safe
path component for the platform (Windows rules on Windows), and a result that
would not sit directly in the folder raises UnsafeName; nothing is written.
"""
from __future__ import annotations

import ast
import ntpath
import posixpath
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))

import title_path as tp  # noqa: E402

WIN_DIR = r"C:\vault\wiki\format\webpages"
POSIX_DIR = "/vault/wiki/format/webpages"
HOSTILE = ["..\\..\\x", "..\\..\\..\\Windows\\System32\\x", "C:x", "x:y", "C:\\Windows\\x", "\\\\server\\share\\x",
           "../../x", "..", ".", "...", " ", "", "a\x00b", "CON", "nul", "com1", "LPT9.txt", "x. ", "Web: Foo\\..\\..\\bar",
           'a<b>c"d|e?f*g', "COM¹", "LPT²", "com³.txt"]


class PagePath(unittest.TestCase):
    def check(self, nt: bool, directory: str):
        mod = ntpath if nt else posixpath
        for title in HOSTILE:
            with self.subTest(nt=nt, title=title):
                try:
                    p = tp.page_path(directory, title, nt=nt)
                except tp.UnsafeName:
                    continue
                self.assertEqual(mod.dirname(mod.normpath(p)), mod.normpath(directory), p)
                stem = mod.basename(p)[:-3]
                self.assertTrue(stem and stem.strip(". "), p)
                if nt:
                    self.assertNotRegex(stem, r'[<>:"/\\|?*\x00-\x1f]')
                    self.assertNotRegex(stem.split(".")[0].upper().strip(), r"^(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])$")
                    self.assertFalse(stem.endswith((" ", ".")), p)

    def test_windows_semantics(self):
        self.check(True, WIN_DIR)

    def test_posix_semantics(self):
        self.check(False, POSIX_DIR)

    def test_ordinary_titles_keep_their_names(self):
        # no rename churn: POSIX keeps the naming convention, Windows maps ':' as before
        for t in ("Web: Release Pipelines — Example", "GitHub: owner/repo", "X: a \\ b"):
            with self.subTest(t=t):
                p = tp.page_path(POSIX_DIR, t, nt=False)
                self.assertEqual(posixpath.basename(p), t.replace("/", "-") + ".md")
        self.assertEqual(ntpath.basename(tp.page_path(WIN_DIR, "Web: Foo", nt=True)), "Web — Foo.md")
        # a backslash in a title is mapped on Windows, not refused
        self.assertEqual(ntpath.basename(tp.page_path(WIN_DIR, "X: a \\ b", nt=True)), "X — a - b.md")

    def test_the_folder_check_backs_up_the_name_rules(self):
        # even a stem that slipped past the rules can't leave the folder
        from unittest import mock
        for nt, d, bad in ((True, WIN_DIR, "..\\..\\x"), (True, WIN_DIR, "C:x"), (False, POSIX_DIR, "../x")):
            with self.subTest(nt=nt, bad=bad), mock.patch.object(tp, "filename_stem", lambda n, nt=None: n):
                with self.assertRaises(tp.UnsafeName):
                    tp.page_path(d, bad, nt=nt)

    def test_a_folder_name(self):
        for nt, d in ((True, r"C:\vault\wiki\journal"), (False, "/vault/wiki/journal")):
            for name in ("..", "../..", "..\\..", "C:x"):
                with self.subTest(nt=nt, name=name):
                    try:
                        p = tp.page_path(d, name, ext="", nt=nt)
                    except tp.UnsafeName:
                        continue
                    mod = ntpath if nt else posixpath
                    self.assertEqual(mod.dirname(mod.normpath(p)), mod.normpath(d))


class NamesTheUserTypesAreRefusedNotRenamed(unittest.TestCase):
    """kb create / insight / rename refuse a name the platform can't hold as a
    file name (here: a control character) and name the form that works."""

    def setUp(self):
        import tempfile, shutil
        self.kb = Path(tempfile.mkdtemp(prefix="athena-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        for d in ("wiki/topics", "wiki/insights", ".athena", "inbox"):
            (self.kb / d).mkdir(parents=True)

    def test_create_and_insight(self):
        import kb_commands, wiki_page
        r = kb_commands.kb_create(str(self.kb), "Bell\x07Topic", page_type="topic")
        self.assertEqual(r["status"], "error", r)
        self.assertIn("BellTopic", r["message"])
        r = wiki_page.create_insight_page(str(self.kb), "Bell\x07Insight")
        self.assertEqual(r["status"], "error", r)
        self.assertEqual(list((self.kb / "wiki/insights").iterdir()), [])

    def test_rename(self):
        import os, shutil, subprocess
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        (self.kb / "wiki/topics/Old.md").write_text('---\ntitle: "Old"\nsource_type: "topic"\n---\n\nx\n')
        r = subprocess.run([sys.executable, str(self.kb / "bin/kb"), "rename", "Old", "--to", "New\x07Name", "--yes"],
                           cwd=self.kb, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("NewName", r.stdout + r.stderr)
        self.assertTrue((self.kb / "wiki/topics/Old.md").exists())


def _vault(prefix="athena-"):
    import tempfile, shutil
    base = Path(tempfile.mkdtemp(prefix=prefix))
    kb = base / "vault"
    for d in ("wiki/format/webpages", "wiki/topics", "wiki/insights", "raw/webpages/artifacts", ".athena", "inbox"):
        (kb / d).mkdir(parents=True)
    (kb / "CLAUDE.md").write_text("# vault\n")
    (kb / "RULES.md").write_text("# RULES\n")
    shutil.copytree(ROOT / "bin", kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
    return base, kb


def _kb(kb, *args):
    import os, subprocess
    return subprocess.run([sys.executable, str(kb / "bin/kb"), *args], cwd=kb, capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL,
                          env={**os.environ, "HOME": str(kb), "KB_ROOT": str(kb)})


class ReviewOne(unittest.TestCase):
    """What the routing broke or left open."""

    def setUp(self):
        import shutil
        self.base, self.kb = _vault()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    @unittest.skipIf(__import__("os").name == "nt", "fixture names use ':' (POSIX naming); NTFS reads it as a stream")
    def test_a_lint_rename_links_name_the_file_it_wrote(self):
        # url-titled page renamed from its summary: a character the file name can't
        # hold (":" on Windows, U+FFFD everywhere) made the file name differ from
        # the derived title while the links kept the title
        raw = "raw/webpages/artifacts/r.md"
        (self.kb / raw).write_text('---\ntitle: "T"\nsource: "https://e.com/a"\n---\n\n# T\n\nplain words\n')
        stem = "Web: https:  e.com a"
        (self.kb / "wiki/format/webpages" / f"{stem}.md").write_text(
            f'---\ntitle: "{stem}"\nsource_type: "webpage"\nraw_path: "{raw}"\nurl: "https://e.com/a"\n'
            f'date_added: 2026-12-01\ntags: [webpage]\nrelated: []\n'
            f'summary: "Notes on client\ufffdserver release pipelines that ship faster when the boring parts run alone."\n'
            f'---\n\n## Key Findings\n\n- plain bullet without bold.\n')
        (self.kb / "wiki/topics/Hub.md").write_text(f'---\ntitle: "Hub"\n---\n\n- [[{stem}]]\n')
        _kb(self.kb, "lint")
        renamed = [p for p in (self.kb / "wiki/format/webpages").glob("*.md") if "release pipelines" in p.name]
        self.assertEqual(len(renamed), 1, sorted(p.name for p in (self.kb / "wiki/format/webpages").iterdir()))
        hub = (self.kb / "wiki/topics/Hub.md").read_text()
        self.assertIn(f"[[{renamed[0].stem}]]", hub)

    @unittest.skipIf(__import__("os").name == "nt", "fixture names use ':' (POSIX naming); NTFS reads it as a stream")
    def test_lint_finishes_when_a_rebuilt_raw_has_no_slug(self):
        (self.kb / "wiki/format/webpages/Web: IDN.md").write_text(
            '---\ntitle: "Web: IDN"\nsource_type: "webpage"\nraw_path: "raw/webpages/artifacts/gone.md"\n'
            'url: "https://例え.テスト/"\ndate_added: 2026-12-01\ntags: [webpage]\nrelated: []\n'
            'summary: "An internationalized domain page."\n---\n\nbody\n')
        r = _kb(self.kb, "lint")
        self.assertNotIn("Traceback", r.stdout + r.stderr, (r.stdout + r.stderr)[-2000:])
        self.assertNotIn("UnsafeName", r.stdout + r.stderr)
        # review 2: nothing was rebuilt, so it is an open issue, not an auto-fix
        self.assertIn("Missing raw files (url gives no file name)", r.stdout)
        self.assertNotIn("Fixed 1: Missing raw files (auto-created backup)", r.stdout)

    def test_a_project_name_is_judged_by_its_folder(self):
        # the folder is a slug, so a ':' (refused for a page on Windows) is fine,
        # and a name with no slug left is refused, not written to projects/index.md
        import functools
        from unittest import mock
        import kb_commands
        with mock.patch.object(tp, "filename_stem", functools.partial(tp.filename_stem, nt=True)):
            r = kb_commands.kb_create(str(self.kb), "Q1: Launch", page_type="project")
        self.assertEqual(r["status"], "created", r)
        r = kb_commands.kb_create(str(self.kb), "!!!", page_type="project")
        self.assertEqual(r["status"], "error", r)
        self.assertFalse((self.kb / "projects/index.md").exists())

    def test_canvas_does_not_read_outside_the_vault(self):
        (self.base / "outside.md").write_text('---\ntitle: "Outside"\nrelated:\n  - "[[X]]"\n---\n\nsecret\n')
        r = _kb(self.kb, "canvas", "../../../outside")
        self.assertFalse(list((self.kb / "wiki").rglob("*.canvas")), r.stdout + r.stderr)
        self.assertNotIn("Outside", r.stdout)

    def test_merge_raw_into_does_not_reach_outside_the_vault(self):
        (self.kb / "raw/webpages/artifacts/twin.md").write_text('---\ntitle: "T"\nsource: "https://e.com/a"\n---\n\nx\n')
        out = self.base / "outside.md"
        out.write_text('---\ntitle: "Outside"\nraw_path: "raw/webpages/artifacts/twin.md"\n---\n\nkeep\n')
        before = out.read_bytes()
        r = _kb(self.kb, "merge-raw", "raw/webpages/artifacts/twin.md", "--into", "../../outside", "--yes")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("Page not found", r.stdout, "refused at the name, before any file outside is read")
        self.assertEqual(out.read_bytes(), before)


class EveryWriterUsesIt(unittest.TestCase):
    """The writers that build a page or folder path from a title, name or project
    call page_path, and
    none joins a non-literal name + ".md" itself."""

    SITES = {
        "bin/lib/_lint_body.py": 7,       # orphan builder, over-budget, title mismatch, topic, 2a rename, collision rename, url-titled
        "bin/lib/_rename_body.py": 1,
        "bin/lib/_merge_body.py": 1,
        "bin/lib/kb_commands.py": 3,      # create insight, create topic, project folder
        "bin/lib/wiki_page.py": 3,        # insight, journal project, _safe_filename
        "bin/lib/wiki_writer.py": 1,
        "bin/lib/wiki_schema.py": 1,      # redirect stub
        "bin/lib/reflect.py": 1,
        "bin/lib/process_clip.py": 1,
        "bin/lib/cmd_canvas.py": 1,       # review 1: the topic argument
        "bin/lib/cmd_merge_raw.py": 1,    # review 1: --into
    }

    def test_each_site_calls_page_path(self):
        for rel, n in self.SITES.items():
            with self.subTest(rel=rel):
                src = (ROOT / rel).read_text(encoding="utf-8")
                self.assertGreaterEqual(src.count("page_path("), n, rel)

    def test_no_site_joins_a_name_and_md_itself(self):
        def joins_name_md(node):
            # os.path.join(..., X + '.md') / f'{X}.md' / Path / f'{X}.md' with a non-literal X
            for arg in getattr(node, "args", []):
                if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add) and \
                        isinstance(arg.right, ast.Constant) and arg.right.value == ".md" and \
                        not isinstance(arg.left, ast.Constant):
                    return True
                if isinstance(arg, ast.JoinedStr) and arg.values and isinstance(arg.values[-1], ast.Constant) \
                        and str(arg.values[-1].value).endswith(".md") and \
                        any(isinstance(v, ast.FormattedValue) for v in arg.values):
                    return True
            return False
        for rel in self.SITES:
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join" \
                        and joins_name_md(node):
                    with self.subTest(rel=rel, line=node.lineno):
                        self.fail(f"{rel}:{node.lineno} joins a name + '.md' itself; use title_path.page_path")
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and isinstance(node.right, ast.BinOp) \
                        and isinstance(node.right.op, ast.Add) and isinstance(node.right.right, ast.Constant) \
                        and node.right.right.value == ".md":
                    with self.subTest(rel=rel, line=node.lineno):
                        self.fail(f"{rel}:{node.lineno} builds dir / (name + '.md') itself; use title_path.page_path")
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and isinstance(node.right, ast.JoinedStr):
                    vals = node.right.values
                    if vals and isinstance(vals[-1], ast.Constant) and str(vals[-1].value).endswith(".md"):
                        with self.subTest(rel=rel, line=node.lineno):
                            self.fail(f"{rel}:{node.lineno} builds dir / f'...md' itself; use title_path.page_path")


if __name__ == "__main__":
    unittest.main()
