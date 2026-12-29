"""kb export writes only inside its export folders and reads only inside the vault (#261).

The slug of every export came from a title (`title.lower().replace(' ', '-')`) and was
joined under wiki/exports with no check, so a page whose frontmatter title was
`../../x` (or an absolute path) wrote outside the vault. In a vault of captured pages
the title is the page author's. Now:
  * the slug keeps only word characters, '.', and '-', never starts with '.', and is
    capped at 40 characters (an empty one gets the template's default name);
  * every write is checked to resolve (realpath) under its export folder, which must
    itself resolve inside the vault; otherwise kb export refuses with rc 2 and writes nothing;
  * a source page that resolves outside the vault is refused the same way.

Run from the repo root:
    python3 -m pytest tests/test_export_paths.py -v
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "bin" / "kb"
TABLE = "| Tool | Score |\n|---|---|\n| a | 3 |\n| b | 5 |\n"


def _vault() -> Path:
    """A vault inside its own temp parent, so an escape lands in a directory the test watches."""
    parent = Path(tempfile.mkdtemp(prefix="athena-exp-")).resolve()
    v = parent / "vault"
    for d in (".athena", "wiki/topics", "raw/webpages"):
        (v / d).mkdir(parents=True)
    (v / "CLAUDE.md").write_text("# a vault\n")
    return v


def _page(v: Path, name: str, title: str, body: str = "## One\ntext\n## Two\nmore\n") -> str:
    p = v / "wiki" / "topics" / f"{name}.md"
    p.write_text(f'---\ntitle: "{title}"\nsummary: s\nsource_type: topic\ntags: [t]\n---\n\n{body}')
    return str(p.relative_to(v))


def _tree(d: Path, skip: Path = None) -> dict:
    out = {}
    for p in sorted(d.rglob("*")):
        if skip is not None and (p == skip or skip in p.parents):
            continue
        if p.is_file() and not p.is_symlink():
            out[str(p.relative_to(d))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _kb(v: Path, *args):
    env = {k: val for k, val in os.environ.items() if k not in ("KB_ROOT", "ATHENA_PROFILE")}
    env["ATHENA_VAULT_ROOT"] = str(v)
    return subprocess.run([sys.executable, str(KB), "export", *args], capture_output=True, text=True,
                          env=env, cwd=str(v), timeout=60)


class HostileTitles(unittest.TestCase):
    TITLES = ("../../escape-a", "../../../escape-b", "a/../../../escape-c", "..", ".hidden", "x/y")

    def assertStaysInExports(self, v: Path, args, msg):
        outside = v.parent
        exports = v / "wiki" / "exports"
        before = _tree(outside, skip=exports)
        r = _kb(v, *args)
        self.assertEqual(_tree(outside, skip=exports), before, f"nothing outside wiki/exports changed: {msg}\n{r.stdout}{r.stderr}")
        return r

    def test_a_page_title_never_writes_outside_the_export_folder(self):
        for t in self.TITLES:
            with self.subTest(title=t):
                v = _vault()
                src = _page(v, "Evil", t)
                r = self.assertStaysInExports(v, ["topic_slides", src], t)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                made = [p.name for p in (v / "wiki" / "exports").iterdir()]
                self.assertEqual(len(made), 1, made)
                self.assertTrue(made[0].endswith("-slides.md"), made)
                self.assertFalse(made[0].startswith("."), made)

    def test_an_absolute_title_never_writes_where_it_points(self):
        v = _vault()
        target = v.parent / "abs-target"
        src = _page(v, "Abs", str(target))
        self.assertStaysInExports(v, ["topic_slides", src], "absolute")
        self.assertFalse(Path(str(target) + "-slides.md").exists())

    def test_every_template_that_takes_a_title_keeps_it_inside(self):
        for template, source in (("comparison_bar", "kb_stats"), ("distribution_pie", "kb_stats"),
                                 ("relationship_graph", "kb_stats"), ("feature_matrix", None)):
            for kind in ("relative", "absolute"):
                with self.subTest(args=template, title=kind):
                    v = _vault()
                    # an absolute title points into the watched temp parent, never anywhere shared
                    t = "../../escape-t" if kind == "relative" else str(v.parent / "escape-abs")
                    src = source if source is not None else _page(v, "Matrix", "m", TABLE)
                    r = self.assertStaysInExports(v, [template, src, "--title", t], f"{template} {t}")
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    made = [p.name for p in (v / "wiki" / "exports").iterdir()]
                    self.assertEqual(len(made), 1, made)
                    self.assertTrue(made[0].endswith(".md") and not made[0].startswith("."), made)

    def test_an_ordinary_title_keeps_its_name(self):
        v = _vault()
        src = _page(v, "AI Security", "AI Security")
        r = _kb(v, "topic_slides", src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((v / "wiki" / "exports" / "ai-security-slides.md").is_file())


class ChartsAreDrawn(unittest.TestCase):
    """A saved page's diagram shows as its source (1.10.1). The charts that Athena makes itself are still drawn, and a page's name can't begin a block in one."""

    def test_the_templates_charts_are_drawn_and_no_name_begins_a_block(self):
        v = _vault()
        page = _page(v, "a", "A page")
        _page(v, "b", "```mermaid classDiagram")
        for args in (("distribution_pie", "kb_stats"), ("timeline", "kb_stats"), ("stats_summary", "kb_stats"), ("relationship_graph", page), ("comparison_bar", _page(v, "c", "Table", TABLE))):
            self.assertEqual(_kb(v, *args).returncode, 0, args)
        made = sorted((v / "wiki" / "exports").rglob("*.md"))
        self.assertGreaterEqual(len(made), 5)
        for f in made:
            text = f.read_text(encoding="utf-8")
            self.assertIn("\n```mermaid\n", text, f.name)
            self.assertNotRegex(text.replace("\n```mermaid\n", "\n"), "(?i)```mermaid", f.name)


class NamesInCharts(unittest.TestCase):
    """Names of pages in the charts of kb export (1.10.1): what is kept of them, and that none is lost. Which signs go: test_defuse.py."""
    CHARTS = (("distribution_pie", "tag:"), ("timeline", "kb_stats"), ("stats_summary", "kb_stats"), ("relationship_graph", "wiki/topics/hub.md"), ("comparison_bar", "wiki/topics/hub.md"))

    def charts(self, titles):
        v = _vault()
        for n, t in enumerate(titles):
            (v / f"wiki/topics/p{n}.md").write_text(f"---\ntitle: '{t.replace(chr(39), chr(39) * 2)}'\nsummary: s\nsource_type: topic\ndate_added: 2026-12-01\ntags: ['{t.replace(chr(39), chr(39) * 2)}']\n---\n\nwords\n", encoding="utf-8")
        rows = "".join(f"| {t.replace('|', ' ')} | {n + 3} |\n" for n, t in enumerate(titles))
        (v / "wiki/topics/hub.md").write_text("---\ntitle: Hub\nsource_type: topic\nrelated: [" + ", ".join(f'"[[p{n}]]"' for n in range(len(titles))) + "]\n---\n\n"
                                              + "".join(f"[[p{n}]] " for n in range(len(titles))) + f"\n\n| Tool | Score |\n|---|---|\n{rows}", encoding="utf-8")
        before, out = _tree(v / "wiki" / "topics"), {}
        for args in self.CHARTS:
            r = _kb(v, *args)
            self.assertEqual(r.returncode, 0, f"{args}: {r.stdout}{r.stderr}")
            path = v / re.search(r"Exported to: (.+)", r.stdout).group(1)
            out[args[0]] = "\n".join(re.findall(r"^```mermaid\n(.*?)^```$", path.read_text(encoding="utf-8"), re.M | re.S))
        self.assertEqual(_tree(v / "wiki" / "topics"), before, "the pages stay as they are")
        return out

    def test_letters_of_every_language_stay(self):
        names = ["知识库 笔记", "Müller’s Café", "Cafe\u0301", "हिन्दी", "ภาษาไทย", "Ελλάδα", "русский", "עִבְרִית", "می\u200cخواهم"]
        for kind, chart in self.charts(names).items():
            if kind in ("timeline", "relationship_graph", "comparison_bar"):
                for name in names:
                    self.assertIn(name.replace("’", "'").replace("\u200c", ""), chart, kind)

    def test_two_names_that_look_the_same_are_two_points(self):
        charts = self.charts(["C#", "C++", "C"])
        self.assertEqual(sorted(re.findall(r'"(C(?: \d)?)"', charts["comparison_bar"])), ["C", "C 2", "C 3"])
        self.assertEqual(sorted(set(re.findall(r'"(C(?: \d)?)"', charts["stats_summary"]))), ["C", "C 2", "C 3"])
        self.assertEqual(len(re.findall(r"^ *: C$", charts["timeline"], re.M)), 3)
        self.assertEqual(len(re.findall(r"^ *N\d+\W+C\W+$", charts["relationship_graph"], re.M)), 3)


class SlidesByMarp(unittest.TestCase):
    """Marp's `--html` isn't a format: it lets a note's raw HTML through, and a script in it runs when the slides are opened. The file's name gives the format."""

    def test_the_html_format_doesnt_switch_raw_html_on(self):
        code = ("import json, subprocess, sys\nsys.path.insert(0, sys.argv[1])\nimport export_tier2 as t\ncalls = []\n"
                "t._check_marp = lambda: (True, None)\n"
                "t.subprocess.run = lambda a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0, '', '')\n"
                "[t.render_slides_marp('in.md', 'out.' + f, f) for f in ('html', 'pdf', 'pptx')]\nprint(json.dumps(calls))\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        r = subprocess.run([sys.executable, "-c", code, str(ROOT / "bin" / "lib")], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(json.loads(r.stdout or "null"), [["marp", "in.md", "-o", "out.html"], ["marp", "in.md", "--pdf", "-o", "out.pdf"], ["marp", "in.md", "--pptx", "-o", "out.pptx"]], r.stderr)


class LinkedExportFolders(unittest.TestCase):
    def _linked(self, rel: str) -> tuple:
        v = _vault()
        away = Path(tempfile.mkdtemp(prefix="athena-exp-away-")).resolve()
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).symlink_to(away, target_is_directory=True)
        return v, away

    def test_a_wiki_exports_link_out_of_the_vault_is_refused(self):
        v, away = self._linked("wiki/exports")
        r = _kb(v, "topic_slides", _page(v, "T", "T"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("outside", r.stderr)
        self.assertEqual(list(away.iterdir()), [], "nothing written through the link")

    def test_a_dot_athena_exports_link_out_of_the_vault_is_refused(self):
        for fmt in ("json", "csv"):
            with self.subTest(format=fmt):
                v, away = self._linked(".athena/exports")
                r = _kb(v, "table_export", "kb_stats", "--format", fmt)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertEqual(list(away.iterdir()), [])

    def test_a_file_link_at_a_table_export_name_is_refused(self):
        for fmt in ("json", "csv"):
            with self.subTest(format=fmt):
                v = _vault()
                victim = v.parent / f"victim-{fmt}.txt"
                victim.write_text("keep")
                (v / ".athena" / "exports").mkdir(parents=True)
                (v / ".athena" / "exports" / f"export.{fmt}").symlink_to(victim)
                r = _kb(v, "table_export", "kb_stats", "--format", fmt)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertEqual(victim.read_text(), "keep")

    def test_a_file_link_in_the_export_folder_is_never_written_through(self):
        v = _vault()
        victim = v.parent / "victim.txt"
        victim.write_text("keep")
        (v / "wiki" / "exports").mkdir(parents=True)
        (v / "wiki" / "exports" / "t-slides.md").symlink_to(victim)
        r = _kb(v, "topic_slides", _page(v, "T", "T"))
        self.assertEqual(victim.read_text(), "keep", r.stdout + r.stderr)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class LinkedParents(unittest.TestCase):
    """A link one level up (.athena itself) must not get an exports folder made through it."""

    def test_a_dot_athena_link_out_gets_nothing_made_through_it(self):
        for fmt in ("json", "csv"):
            with self.subTest(format=fmt):
                v = _vault()
                away = Path(tempfile.mkdtemp(prefix="athena-exp-away-")).resolve()
                (v / ".athena").rmdir()
                (v / ".athena").symlink_to(away, target_is_directory=True)
                r = _kb(v, "table_export", "kb_stats", "--format", fmt)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertEqual(list(away.iterdir()), [], "no folder made through the link")


class TierTwoRefusal(unittest.TestCase):
    def test_a_refused_tier_two_slides_export_writes_no_markdown_either(self):
        for fmt in ("pdf", "pptx", "html"):
            with self.subTest(format=fmt):
                v = _vault()
                away = Path(tempfile.mkdtemp(prefix="athena-exp-away-")).resolve()
                (v / ".athena" / "exports").symlink_to(away, target_is_directory=True)
                r = _kb(v, "topic_slides", _page(v, "T", "T"), "--format", fmt)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                exports = v / "wiki" / "exports"
                self.assertEqual(list(exports.iterdir()) if exports.exists() else [], [], "nothing written")
                self.assertEqual(list(away.iterdir()), [])


class SpecialFilesAtTheName(unittest.TestCase):
    def test_a_hardlink_at_the_name_is_replaced_never_written_through(self):
        v = _vault()
        victim = v.parent / "victim-hard.txt"
        victim.write_text("keep")
        (v / "wiki" / "exports").mkdir(parents=True)
        os.link(victim, v / "wiki" / "exports" / "t-slides.md")
        r = _kb(v, "topic_slides", _page(v, "T", "T"))
        self.assertEqual(victim.read_text(), "keep", r.stdout + r.stderr)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Slides", (v / "wiki" / "exports" / "t-slides.md").read_text())

    def test_a_fifo_at_the_name_does_not_hang_the_export(self):
        v = _vault()
        (v / "wiki" / "exports").mkdir(parents=True)
        os.mkfifo(v / "wiki" / "exports" / "t-slides.md")
        env = {k: val for k, val in os.environ.items() if k not in ("KB_ROOT", "ATHENA_PROFILE")}
        env["ATHENA_VAULT_ROOT"] = str(v)
        try:
            r = subprocess.run([sys.executable, str(KB), "export", "topic_slides", _page(v, "T", "T")],
                               capture_output=True, text=True, env=env, cwd=str(v), timeout=15)
        except subprocess.TimeoutExpired:
            self.fail("kb export hung on a FIFO at the export name")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((v / "wiki" / "exports" / "t-slides.md").is_file())


class NoTempFilesLeft(unittest.TestCase):
    def test_a_non_ascii_title_under_an_ascii_locale_writes_and_leaves_no_temp_file(self):
        v = _vault()
        src = _page(v, "Cafe", "Café ☕ notes")
        env = {k: val for k, val in os.environ.items() if k not in ("KB_ROOT", "ATHENA_PROFILE", "PYTHONUTF8")}
        # LC_ALL=C makes open()'s default encoding ASCII; stdout is the caller's terminal, so UTF-8 there
        env.update(ATHENA_VAULT_ROOT=str(v), LC_ALL="C", LANG="C", PYTHONUTF8="0", PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, str(KB), "export", "topic_slides", src], capture_output=True,
                           text=True, env=env, cwd=str(v), timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = [p.name for p in (v / "wiki" / "exports").iterdir()]
        self.assertFalse([n for n in names if n.startswith(".kb-export-")], names)
        self.assertIn("☕", (v / "wiki" / "exports" / "café---notes-slides.md").read_text(encoding="utf-8"))

    def test_a_refused_write_leaves_no_temp_file(self):
        v = _vault()
        (v / "wiki" / "exports" / "t-slides.md").mkdir(parents=True)  # a folder at the name: os.replace fails
        r = _kb(v, "topic_slides", _page(v, "T", "T"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual([p.name for p in (v / "wiki" / "exports").iterdir()], ["t-slides.md"])


class LinkedPagesAreNotRead(unittest.TestCase):
    """A wiki page that is a link out of the vault is never read by the wiki-wide templates."""

    def _leaky(self) -> Path:
        v = _vault()
        secret = v.parent / "secret.md"
        secret.write_text('---\ntitle: "SECRETLEAK"\nsource_type: topic\ntags: [leaktag]\n---\n\n[[SecretNode]]\n')
        (v / "wiki" / "topics" / "Leak.md").symlink_to(secret)
        _page(v, "Fine", "Fine", "## One\nsee [[Leak]]\n")  # the graph reaches Leak through a link
        return v

    def test_table_export_skips_a_linked_page(self):
        v = self._leaky()
        r = _kb(v, "table_export", "kb_stats", "--format", "json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("SECRETLEAK", (v / ".athena" / "exports" / "export.json").read_text())

    def test_wiki_wide_templates_skip_a_linked_page(self):
        for args in (["distribution_pie", "tags"], ["timeline", "kb_stats"], ["relationship_graph", "kb_stats"]):
            with self.subTest(template=args[0]):
                v = self._leaky()
                r = _kb(v, *args)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                text = "".join(p.read_text() for p in (v / "wiki" / "exports").iterdir())
                for leak in ("SECRETLEAK", "leaktag", "SecretNode"):
                    self.assertNotIn(leak, text)


class Sources(unittest.TestCase):
    def test_a_name_match_that_is_a_link_out_is_refused(self):
        v = _vault()
        secret = v.parent / "outside3.md"
        secret.write_text('---\ntitle: "Outside"\n---\n\n## Secret\nnot for export\n')
        (v / "wiki" / "topics" / "Linked3.md").symlink_to(secret)
        r = _kb(v, "topic_slides", "Linked3")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_an_exact_name_wins_over_a_longer_name_in_an_earlier_folder(self):
        v = _vault()
        (v / "wiki" / "entities").mkdir()
        (v / "wiki" / "entities" / "Airflow.md").write_text('---\ntitle: "Airflow"\n---\n\n## A\nx\n')
        _page(v, "AI", "AI")
        r = _kb(v, "topic_slides", "AI")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((v / "wiki" / "exports" / "ai-slides.md").is_file(),
                        list((v / "wiki" / "exports").iterdir()))

    def test_a_directory_or_unmatched_source_is_refused_not_a_crash(self):
        for src in ("wiki", ".", "no-page-has-this-name"):
            with self.subTest(src=src):
                v = _vault()
                r = _kb(v, "topic_slides", src)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_a_source_outside_the_vault_is_refused(self):
        v = _vault()
        secret = v.parent / "outside.md"
        secret.write_text('---\ntitle: "Outside"\n---\n\n## Secret\nnot for export\n')
        for src in ("../outside.md", str(secret)):
            with self.subTest(src=src):
                r = _kb(v, "topic_slides", src)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                exports = v / "wiki" / "exports"
                made = list(exports.iterdir()) if exports.exists() else []
                self.assertFalse(any("not for export" in p.read_text() for p in made), made)

    def test_a_linked_page_that_points_outside_is_refused(self):
        v = _vault()
        secret = v.parent / "outside2.md"
        secret.write_text('---\ntitle: "Outside"\n---\n\n## Secret\nnot for export\n')
        (v / "wiki" / "topics" / "Linked.md").symlink_to(secret)
        r = _kb(v, "topic_slides", "wiki/topics/Linked.md")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
