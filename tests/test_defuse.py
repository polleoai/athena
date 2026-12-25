"""Captured text holds nothing Dataview would run. Cases shared with tests/test-defuse.js.

prebook-scans: bin/lib/ src/athena/ scripts/
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import note_safety  # noqa: E402

CASES = json.loads((ROOT / "tests/dataview-cases.json").read_text(encoding="utf-8"))["cases"]


class Rule(unittest.TestCase):
    def test_what_dataview_would_run_is_plain_the_rest_is_as_it_was(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, ".obsidian/plugins/dataview")
            p.mkdir(parents=True)
            (p / "data.json").write_text(json.dumps({"dataviewJsKeyword": "MyJS", "inlineJsQueryPrefix": "!!", "inlineQueryPrefix": "??"}))
            for a, b in CASES:
                with self.subTest(a):
                    self.assertEqual(note_safety.defuse(a, d), b)
                    self.assertEqual(note_safety.defuse(b, d), b, "twice")
        self.assertEqual(note_safety.defuse("`$= 1`"), "`\u200b$= 1`")

    def test_a_hostile_page_takes_no_longer_than_its_length(self):
        for x in ("`= a " * 200000, "<code " * 200000, '<code "' * 20000, "`$= x`\n" * 100000, "`" * 900000, ("`" + " " * 50) * 20000, "`" + " " * 900000, ("`\n" + ">" * 40) * 20000, "```x" * 200000, "<b>`= x` " * 100000):
            t = time.monotonic()
            note_safety.defuse(x)
            self.assertLess(time.monotonic() - t, 5, x[:12])


LIVE = "```dataviewjs\nrun7431()\n```\n\n> ~~~ dataviewjs\n> run7431()\n> ~~~\n\nwords `$= run7431()` and `= this.run7431` <code>$= run7431()</code>\n"
WORDS = "Release pipelines ship faster when they are observable, and slower when they are not.\n\n" * 12


class Captured(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="kb-defuse-")).resolve() / "vault"
        self.addCleanup(shutil.rmtree, self.kb.parent, ignore_errors=True)
        for d in ("wiki/format/webpages", "wiki/topics", "wiki/dashboards", "raw/webpages/artifacts", "inbox", ".athena"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "index.md").write_text("# Index\n\n> 1 sources · 1 wiki pages\n")
        (self.kb / "inbox/url-resolved.tsv").write_text("")

    def kb_(self, *args, stdin=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        env.update(ATHENA_VAULT_ROOT=str(self.kb), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, str(ROOT / "bin/kb"), *args], cwd=self.kb, env=env, text=True, capture_output=True, input=stdin or "", timeout=60)
        self.assertNotIn("Traceback", r.stderr, r.stderr[-1500:])
        return r

    def held(self, but=()):
        """{file: its text} of every note that names the planted call, but for the ones planted."""
        return {p.relative_to(self.kb).as_posix(): p.read_text(encoding="utf-8") for p in self.kb.rglob("*.md")
                if p.relative_to(self.kb).as_posix() not in but and ".kb-trash" not in p.parts and "run7431" in p.read_text(encoding="utf-8", errors="replace")}

    def assertPlain(self, files):
        self.assertTrue(files, "the planted text arrived nowhere: the case shows nothing")
        for at, text in files.items():
            body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
            for live in re.findall(r"(?:`{3,}|~{3,}) ?dataview\w*|`\s*\$?=[^`\n]*|<code>\$=", body):
                self.fail(f"{at}: {live!r} would run")

    def test_the_writer_every_download_passes(self):
        """web page, paper, repo, video, image, book: their text comes from the network, so only this shared last step is run."""
        from raw_writer import write_raw
        for typ, url in (("webpage", "https://example.com/a"), ("paper", "https://arxiv.org/abs/2401.00001"), ("repo", "https://github.com/a/b"),
                         ("video", "https://www.youtube.com/watch?v=abcdefghijk"), ("image", "https://example.com/i.png"), ("book", "https://example.com/book")):
            with self.subTest(typ):
                write_raw(vault_root=self.kb, source_type=typ, url=url, title=f"A {typ} about pipelines", body=WORDS + LIVE)
        files = self.held()
        self.assertEqual(len(files), 6)
        self.assertPlain(files)

    def test_a_file_from_the_computer(self):
        src = self.kb.parent / "notes.md"
        src.write_text("# Notes on pipelines\n\n" + WORDS + LIVE)
        self.assertEqual(self.kb_("add", str(src)).returncode, 0)
        self.assertPlain(self.held())

    def test_pasted_text(self):
        self.assertEqual(self.kb_("add-content", "--url", "https://www.linkedin.com/posts/a-1", "--title", "A post about pipelines", "--content", "-", stdin=WORDS + LIVE).returncode, 0)
        self.assertPlain(self.held())

    def test_a_web_clipper_page(self):
        from process_clip import process_clip
        clip = self.kb / "inbox/Clippings/A clip.md"
        clip.parent.mkdir(parents=True)
        clip.write_text('---\ntitle: "A clip about pipelines"\nsource: "https://example.com/clip"\n---\n\n' + WORDS + LIVE)
        process_clip(str(clip), str(self.kb))
        self.assertPlain(self.held(but=("inbox/Clippings/A clip.md",)))

    def test_pages_that_repeat_what_is_already_there(self):
        """Results, dashboards and lists, from a page and a source saved before this rule."""
        page, src = "wiki/format/webpages/Alpha.md", "raw/webpages/artifacts/alpha.md"
        summary = "Alpha pipelines `$= run7431()` and `= this.run7431` words"
        (self.kb / src).write_text('---\ntitle: "Alpha"\nsource: "https://example.com/alpha"\n---\n\n# Alpha\n\n' + WORDS + LIVE)
        (self.kb / page).write_text(f'---\ntitle: "Alpha"\nsource_type: "webpage"\nraw_path: "{src}"\nurl: "https://example.com/alpha"\ndate_added: 2026-12-20\n'
                                    f'last_updated: 2026-12-20\ntags: ["llm"]\nrelated: []\nsummary: "{summary}"\n---\n# Alpha\n\n## Alpha code\n\nAlpha {LIVE}')
        (self.kb / "inbox/url-resolved.tsv").write_text("captured\tAlpha `$= run7431()`\thttps://example.com/x\t2026-12-20\nthin\tT `$= run7431()`\thttps://example.com/y\t2026-12-20\n")
        self.kb_("index")
        seen = {}
        for args in (("query", "Alpha pipelines"), ("search", "Alpha pipelines"), ("lint",)):
            self.kb_(*args)
            seen.update({f"{args[0]}: {k}": v for k, v in self.held(but=(page, src)).items()})
        import wiki_page
        wiki_page.generate_url_tracker(str(self.kb))
        seen.update(self.held(but=(page, src)))
        self.assertTrue({"query: wiki/dashboards/Search Results.md", "search: wiki/dashboards/Search Results.md", "inbox/URL Tracker.md", "wiki/format/webpages/_Contents.md", "wiki/dashboards/All Pages.md"} <= set(seen), sorted(seen))
        self.assertPlain(seen)
        self.assertIn("```dataviewjs", (self.kb / src).read_text(), "what was there is not changed")

    def test_a_page_built_again_from_its_source(self):
        import _heredoc_runner  # noqa: F401  (the lint body is run as kb runs it)
        (self.kb / "raw/webpages/artifacts/self.md").write_text('---\ntitle: "Self"\nsource: "https://example.com/self"\n---\n\n## Content\n\n' + LIVE + WORDS)
        (self.kb / "wiki/format/webpages/Self.md").write_text('---\ntitle: "Self"\nsource_type: "webpage"\nraw_path: "raw/webpages/artifacts/self.md"\nurl: "https://example.com/self"\n'
                                                              'date_added: 2026-12-20\ntags: ["llm"]\nrelated: []\nsummary: "Self."\n---\nStub: see [[Self]].\n')
        self.kb_("lint")
        self.assertPlain(self.held(but=("raw/webpages/artifacts/self.md",)))


class Writers(unittest.TestCase):
    """Every file that writes a note, and why its text is plain. A new writer: use note_safety.defuse
    (JavaScript: defuse) on what comes from outside, then add it here."""
    DEFUSED = {"raw_writer.py", "wiki_writer.py", "wiki_page.py", "cmd_query.py", "cmd_search.py", "cmd_recapture.py", "cmd_backfill_fulltext.py", "_lint_body.py"}
    PLAIN = {
        "pages already in the vault, with links, names or fields changed": "_attach_body.py _detach_body.py _merge_body.py _move_body.py _rename_body.py _ungroup_body.py cmd_analyze.py "
            "cmd_merge_raw.py cmd_remove.py cmd_see_also.py kb_schema_check.py process_clip.py asset_download.py raw_guard.py wiki_schema.py",
        "a copy of a page as it is": "_export_body.py snapshot.py",
        "figures and their captions, without backticks": "cmd_backfill_figures.py",
        "words the user typed": "kb_commands.py",
        "lists, queues, settings and files that aren't notes": "_config_body.py _retry_assets_body.py arcus_file.py audit.py canonical_source.py capture.py cmd_add.py cmd_bases.py cmd_batch.py "
            "cmd_canvas.py embed_discovery.py ingest_file.py ingest_url.py url_status.py search.py config.py favicons.py safe_write.py",
    }

    def test_every_writer_is_listed_with_its_reason(self):
        writes = re.compile(r"safe_write\.(?:open_in|write_text|replace_text|write_bytes)\(")
        found = {p.name for p in (ROOT / "bin/lib").glob("*.py") if writes.search(p.read_text(encoding="utf-8"))}
        listed = self.DEFUSED | {n for names in self.PLAIN.values() for n in names.split()}
        self.assertEqual(sorted(found - listed), [], "a new writer: see this class")
        for name in self.DEFUSED:
            self.assertRegex((ROOT / "bin/lib" / name).read_text(encoding="utf-8"), r"\b_?defuse\(", name)

    def test_the_plugin_and_the_bulk_script(self):
        plugin = (ROOT / "src/athena/plugin.js").read_text(encoding="utf-8")
        # Its two ways to save a raw: a new file, and one captured again (which _writeCaptureRaw hands on).
        self.assertRegex(plugin, r"\n  _recaptureRaw\(rawRelPath, text, url\) \{\n    text = defuse\(text, dataviewNames\(")
        self.assertRegex(plugin, r"safeWrite\.writeText\(root, absPath, defuse\(text, dataviewNames\(root\)\)\);")
        self.assertEqual(plugin.count("_rawGuard({ writes:"), 1, "a third way to save a raw: see this test")
        self.assertRegex((ROOT / "src/athena/synthesis-wiki-update.js").read_text(encoding="utf-8"), r"\+ defuse\(newBody\.trim\(\), dataviewNames\(")
        self.assertIn("+ defuse(new_body.strip(), VAULT)", (ROOT / "scripts/bulk-llm-regen-summaries.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
