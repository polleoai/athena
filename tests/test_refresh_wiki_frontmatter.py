"""`kb refresh-wiki` reads frontmatter through the YAML parser.

Since #248 every frontmatter writer escapes a double quote inside a value
(note_safety.yaml_str), so `summary: "... \\"blue/green\\" ..."` is an
ordinary page. refresh-wiki read title/summary/raw_path/url with a regex that
stopped at the first quote: the summary came back empty and schema validation
refused the refresh. The raw's `source:` was read the same way, and list entries were
quote-stripped but never unescaped.

Invariant: every value refresh-wiki carries over (title, summary, tags,
related, raw_path, url, the raw's source) is the value a YAML parser reads, so
a refresh keeps it exactly. Frontmatter that isn't valid YAML is refused by
name and the page is left unchanged.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

URL = "https://example.com/pipelines"
RAW = "raw/webpages/artifacts/example-com-pipelines.md"
# An invented summary, with escaped quotes and other marks.
SUMMARY_LINE = (
    'summary: "Guide to release pipelines (chapter 3, § 12) written in October 2020 as a follow-up to '
    'the 2019 edition, reviewed by the build team after a trial at Example Ltd. (site B, '
    'floor 2). It covers seven kinds of checks under §12(a), the \\"blue/green\\" '
    'switch that in practice reaches any server behind the balancer, its later changes (2021, 2022, '
    "2023, the NIGHTLY plan, 2024, 2025 REVIEW), a team's 2024 proposal opposed by "
    'Dora/Ivan/Mei, and *The Second Edition* (2025) narrowing \\"release when it is ready.\\""'
)
STEM = "Web: Release Pipelines — Example"
BODY = "Ordinary page text with enough words to count as a body. " * 6


def fm_of(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), text[:80]
    return yaml.safe_load(text[4:text.index("\n---", 4)])


class RefreshWikiFrontmatter(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-refresh-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        self.raw_source = f'"{URL}"'
        self.write_raw()

    def write_raw(self):
        raw_body = "\n\n".join(["Release pipelines ship faster when the boring parts are automated."] * 4)
        (self.kb / RAW).write_text(f'---\ntitle: "X"\nsource: {self.raw_source}\n---\n\n# X\n\n{raw_body}\n',
                                   encoding="utf-8")

    def page(self, *, title=f'"{STEM}"', summary_line=SUMMARY_LINE, related='related:\n  - "[[Other Page]]"',
             tags="tags: [security, webpage]"):
        p = self.kb / "wiki/format/webpages" / f"{STEM}.md"
        p.write_text(f'---\ntitle: {title}\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "{URL}"\n'
                     f'date_added: 2026-05-07\nlast_updated: 2026-05-07\n{tags}\n{related}\n{summary_line}\n'
                     f'---\n\n{BODY}\n', encoding="utf-8")
        return p

    def kb_run(self, *args):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), *args], cwd=self.kb,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def refresh_ok(self, p):
        before = fm_of(p)
        r = self.kb_run("refresh-wiki", STEM)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Done.", r.stdout, r.stdout + r.stderr)
        return before, fm_of(p)

    def test_escaped_quotes_in_summary_survive_a_refresh(self):
        before, after = self.refresh_ok(self.page())
        self.assertIn('"blue/green"', before["summary"])  # the fixture is what YAML reads
        self.assertEqual(after["summary"], before["summary"])

    def test_title_and_related_with_escaped_quotes_survive(self):
        title = f'"{STEM} \\"quoted\\""'
        p = self.page(title=title, related='related:\n  - "[[Say \\"hi\\" page]]"')
        before, after = self.refresh_ok(p)
        self.assertEqual(after["title"], before["title"])
        self.assertEqual(after["related"], before["related"])
        self.assertEqual(after["summary"], before["summary"])

    def test_tags_flow_list_kept(self):
        before, after = self.refresh_ok(self.page())
        self.assertEqual(after["tags"], before["tags"])

    def test_date_added_is_kept(self):
        # A refresh rewrites the page; the page was still added when it was added.
        before, after = self.refresh_ok(self.page())
        self.assertEqual(str(before["date_added"]), "2026-05-07")
        self.assertEqual(str(after["date_added"]), "2026-05-07")

    def test_no_date_added_becomes_today(self):
        import datetime
        p = self.page()
        p.write_text(p.read_text(encoding="utf-8").replace("date_added: 2026-05-07\n", ""), encoding="utf-8")
        _, after = self.refresh_ok(p)
        self.assertEqual(str(after["date_added"]), datetime.date.today().isoformat())

    def test_aliased_related_round_trips(self):
        before, after = self.refresh_ok(self.page(related='related:\n  - "[[Other Page|shown name]]"'))
        self.assertEqual(after["related"], ["[[Other Page|shown name]]"])

    def test_plain_related_kept_not_wrapped_twice(self):
        before, after = self.refresh_ok(self.page())
        self.assertEqual(before["related"], ["[[Other Page]]"])
        self.assertEqual(after["related"], before["related"])

    def test_raw_source_is_read_through_yaml(self):
        # The raw's source is the provenance link refresh writes to the wiki url.
        self.raw_source = '"https://example.com/pipelines?q=\\"x\\""'
        self.write_raw()
        _, after = self.refresh_ok(self.page())
        self.assertEqual(after["url"], 'https://example.com/pipelines?q="x"')

    def test_frontmatter_that_is_not_yaml_is_refused_unchanged(self):
        p = self.page(summary_line='summary: "unterminated')
        text = p.read_bytes()
        r = self.kb_run("refresh-wiki", STEM)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("not valid YAML", r.stdout + r.stderr)
        self.assertEqual(p.read_bytes(), text)


if __name__ == "__main__":
    unittest.main()
