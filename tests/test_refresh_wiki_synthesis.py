"""A refresh keeps the page's synthesis.

kb refresh-wiki (and kb-legacy's twin, and the plugin's `kb refresh <url>`;
all through create_wiki_page(overwrite=True)) rebuilt the page with
build_wiki_page, which writes the "Pending synthesis" placeholder in place of
Key Findings and bare links in Connections. Every section the LLM or the user
wrote was dropped: Key Findings, Notable Quotes, Relevance and the annotated
Connections. kb recapture tells the user to run refresh-wiki
next, so every recapture led there.

Invariant: a refresh rewrites what it derives from the raw and the
frontmatter (the Source line, Contents, Keywords) and keeps every other
section byte for byte, in order; the page's own Connections section is kept.
`--regen` is the explicit opt-out: the synthesis goes back to the placeholder
for `kb regen` to fill.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

URL = "https://example.com/pipelines"
RAW = "raw/webpages/artifacts/example-com-pipelines.md"
STEM = "Web: Release Pipelines — Example"
PLACEHOLDER = "*Pending synthesis — run `kb regen` to generate.*"

KEY_FINDINGS = """## Key Findings

- **Seven checks.** §12(a) lists seven kinds of checks; the "blue/green" switch reaches any server behind the balancer.
- **The Second Edition (2025)** narrowed "release when it is ready" to one yes or no.

### Changes

2019, 2020, 2021, 2022, 2023, 2024, 2025.

```text
## not a heading: inside a fence
```
"""
QUOTES = """## Notable Quotes

> "whoever starts a release also watches it until it is done"
"""
RELEVANCE = """## Relevance

Every talk about the next release starts here.
"""
CONNECTIONS = """## Connections

- [[Other Page]] — the rollback rule this guide motivates
"""
USER_NOTES = """## My Notes

Ask Dora about the 2022 budget.
"""


def fm_and_body(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    end = text.index("\n---", 4)
    return text[:end], text[end + 4:]


class RefreshKeepsSynthesis(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        sections = "\n\n".join(f"## Part {i}\n\n" + "Release pipelines ship faster when automated. " * 4
                               for i in range(1, 5))
        (self.kb / RAW).write_text(f'---\ntitle: "X"\nsource: "{URL}"\n---\n\n# X\n\n{sections}\n',
                                   encoding="utf-8")
        other = self.kb / "wiki/format/webpages/Other Page.md"
        other.write_text('---\ntitle: "Other Page"\nsource_type: "webpage"\ntags: [security]\nrelated: []\n'
                         'summary: "o"\n---\n\nBody.\n', encoding="utf-8")

    def page(self, body: str) -> Path:
        p = self.kb / "wiki/format/webpages" / f"{STEM}.md"
        p.write_text(f'---\ntitle: "{STEM}"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "{URL}"\n'
                     f'date_added: 2026-05-07\nlast_updated: 2026-05-07\ntags: [security, webpage]\n'
                     f'related:\n  - "[[Other Page]]"\nsummary: "A guide to release pipelines."\n---\n'
                     f'[Source]({URL}) · [[{RAW}|Local Copy]]\n\n{body}', encoding="utf-8")
        return p

    def synthesized(self) -> Path:
        return self.page("\n".join([KEY_FINDINGS, QUOTES, RELEVANCE, CONNECTIONS, USER_NOTES,
                                    "## Keywords\n[[security]] · [[webpage]]\n"]))

    def kb_run(self, *args):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), *args], cwd=self.kb,
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def refresh(self, *extra, legacy=False):
        argv = [str(self.kb / "bin" / ("kb-legacy" if legacy else "kb")), "refresh-wiki", STEM, *extra]
        if not legacy:
            argv = [sys.executable, *argv]
        r = subprocess.run(argv, cwd=self.kb, capture_output=True, text=True, timeout=120,
                           stdin=subprocess.DEVNULL,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Done.", r.stdout, r.stdout + r.stderr)
        return r

    def assert_kept(self, body: str):
        for block in (KEY_FINDINGS, QUOTES, RELEVANCE, CONNECTIONS, USER_NOTES):
            self.assertIn(block.strip(), body, block.split("\n")[0])
        self.assertNotIn(PLACEHOLDER, body)
        order = [body.index(b.split("\n")[0]) for b in (KEY_FINDINGS, QUOTES, RELEVANCE, CONNECTIONS, USER_NOTES)]
        self.assertEqual(order, sorted(order), "sections keep their order")
        self.assertEqual(body.count("## Connections"), 1)
        self.assertEqual(body.count("## Keywords"), 1)

    def test_refresh_wiki_keeps_every_synthesis_section(self):
        p = self.synthesized()
        before = p.stat().st_size
        self.refresh()
        _, body = fm_and_body(p)
        self.assert_kept(body)
        self.assertIn("## Contents", body, "what the raw derives is still rebuilt")
        self.assertGreaterEqual(p.stat().st_size, before - 200, "the page lost its synthesis")

    def test_a_second_refresh_changes_nothing_and_spacing_is_kept(self):
        # A real refresh differed by last_updated and one
        # blank line the join added before Connections
        p = self.synthesized()
        self.refresh()
        first = p.read_text(encoding="utf-8")
        self.refresh()
        self.assertEqual(p.read_text(encoding="utf-8"), first)
        self.assertNotIn("\n\n\n## ", fm_and_body(p)[1])

    def test_kb_legacy_refresh_keeps_it_too(self):
        p = self.synthesized()
        self.refresh(legacy=True)
        self.assert_kept(fm_and_body(p)[1])

    def test_the_plugins_refresh_by_url_keeps_it_too(self):
        # the plugin runs wiki_page.py --stdin with overwrite and the page it found
        p = self.synthesized()
        r = subprocess.run([sys.executable, str(self.kb / "bin/lib/wiki_page.py"), "--stdin"],
                           input=json.dumps({"vault": str(self.kb), "raw_path": RAW, "url": URL,
                                             "source": "refresh", "overwrite": True, "target_path": str(p)}),
                           cwd=self.kb, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["status"], "created", r.stdout)
        self.assert_kept(fm_and_body(p)[1])

    def test_a_page_still_pending_synthesis_stays_pending_once(self):
        p = self.page(f"## Key Findings\n\n{PLACEHOLDER}\n\n## Connections\n\n- [[Other Page]]\n")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertEqual(body.count(PLACEHOLDER), 1)
        self.assertEqual(body.count("## Key Findings"), 1)

    def test_regen_drops_the_synthesis_for_kb_regen(self):
        p = self.synthesized()
        self.refresh("--regen")
        body = fm_and_body(p)[1]
        self.assertIn(PLACEHOLDER, body)
        for gone in ("## Notable Quotes", "## Relevance", "## My Notes", "Seven checks"):
            self.assertNotIn(gone, body)

    def test_regen_through_kb_legacy_and_the_plugin(self):
        p = self.synthesized()
        self.refresh("--regen", legacy=True)
        self.assertIn(PLACEHOLDER, fm_and_body(p)[1])
        p = self.synthesized()
        r = subprocess.run([sys.executable, str(self.kb / "bin/lib/wiki_page.py"), "--stdin"],
                           input=json.dumps({"vault": str(self.kb), "raw_path": RAW, "url": URL, "source": "refresh",
                                             "overwrite": True, "target_path": str(p), "regen": True}),
                           cwd=self.kb, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        self.assertEqual(r.returncode, 0, r.stderr)
        body = fm_and_body(p)[1]
        self.assertIn(PLACEHOLDER, body)
        self.assertNotIn("## Notable Quotes", body)

    # ── review 1 ────────────────────────────────────────────────
    def test_intro_text_and_notes_after_keywords_are_kept(self):
        # the page's body is kept; only the Source line, Contents and the Keywords
        # tag line are derived
        p = self.page("An intro the user wrote under the Source line.\n\n" + KEY_FINDINGS + "\n" + CONNECTIONS
                      + "\n## Keywords\n[[security]] · [[webpage]]\n\nMy note typed at the end.\n\n### Todo\n\n- call Dora\n")
        self.refresh()
        body = fm_and_body(p)[1]
        for kept in ("An intro the user wrote", "My note typed at the end.", "### Todo", "- call Dora"):
            self.assertIn(kept, body)
        self.assertEqual(body.count("## Keywords"), 1)

    def test_a_page_with_no_section_keeps_its_body(self):
        p = self.page("Just a paragraph of the user's own text, no headings at all.\n")
        self.refresh()
        self.assertIn("Just a paragraph of the user's own text", fm_and_body(p)[1])

    def test_inline_and_unclosed_fences_never_duplicate_sections(self):
        for odd in ("```bash``` is the syntax to run it.\n", "```python\nunclosed = True\n",
                    "~~~~\n```\n## Connections\n~~~~\n"):
            with self.subTest(odd=odd):
                p = self.page(KEY_FINDINGS + "\n" + odd + "\n" + CONNECTIONS + "\n## Keywords\n[[security]] · [[webpage]]\n")
                self.refresh()
                self.refresh()
                body = fm_and_body(p)[1]
                self.assertLessEqual(body.count("\n## Keywords"), 1, body)
                self.assertIn(CONNECTIONS.strip(), body)
                self.assertEqual(body.count("- [[Other Page]] — the rollback rule"), 1, body)

    def test_two_connections_sections_are_both_kept(self):
        p = self.page(KEY_FINDINGS + "\n" + CONNECTIONS + "\n## Connections\n\n- [[Other Page]] — second note\n")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn("the rollback rule", body)
        self.assertIn("second note", body)

    def test_the_tag_line_follows_the_frontmatter_tags(self):
        p = self.synthesized()
        p.write_text(p.read_text(encoding="utf-8").replace("tags: [security, webpage]", "tags: [webpage]"),
                     encoding="utf-8")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn("## Keywords\n[[webpage]]\n", body)

    def test_the_source_line_follows_the_raws_source(self):
        p = self.synthesized()
        raw = self.kb / RAW
        raw.write_text(raw.read_text(encoding="utf-8").replace(URL, "https://example.org/pipelines-moved"), encoding="utf-8")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn("[Source](https://example.org/pipelines-moved)", body)
        self.assertNotIn(f"[Source]({URL})", body)
        self.assertIn("Seven checks", body)

    def test_a_keywords_example_in_a_code_block_is_left_alone(self):
        # only the real section's tag line follows the tags; fenced examples
        # (with an info-string "closer" and an inline ``` line around them) stay
        example = ("## Example\n\n```bash``` is the syntax to run it.\n\n```\ncode\n```python\n"
                   "## Keywords\n[[fenced-example]]\n```\n")
        p = self.page(KEY_FINDINGS + "\n" + CONNECTIONS + "\n## Keywords\n[[security]] · [[webpage]]\n\n" + example)
        p.write_text(p.read_text(encoding="utf-8").replace("tags: [security, webpage]", "tags: [webpage]"),
                     encoding="utf-8")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn("## Keywords\n[[webpage]]\n", body)
        self.assertIn(example.rstrip("\n"), body)

    def test_an_inline_triple_backtick_line_does_not_hide_the_keywords(self):
        p = self.page(KEY_FINDINGS + "\n```bash``` is the syntax to run it.\n\n" + CONNECTIONS
                      + "\n## Keywords\n[[security]] · [[webpage]]\n")
        p.write_text(p.read_text(encoding="utf-8").replace("tags: [security, webpage]", "tags: [webpage]"),
                     encoding="utf-8")
        self.refresh()
        self.assertIn("## Keywords\n[[webpage]]\n", fm_and_body(p)[1])

    def test_a_kept_digest_stays_marked_done_for_bulk_regen(self):
        # the regen pass rewrites Key Findings for pages not in "completed"
        p = self.synthesized()
        state = self.kb / "scripts/.bulk-regen-state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        rel = str(p.relative_to(self.kb))
        state.write_text(json.dumps({"completed": [rel]}))
        self.refresh()
        self.assertIn(rel, json.loads(state.read_text())["completed"])
        self.refresh("--regen")
        self.assertNotIn(rel, json.loads(state.read_text())["completed"])

    def test_the_plugins_refresh_keeps_related_in_step_with_connections(self):
        p = self.synthesized()
        subprocess.run([sys.executable, str(self.kb / "bin/lib/wiki_page.py"), "--stdin"],
                       input=json.dumps({"vault": str(self.kb), "raw_path": RAW, "url": URL, "source": "refresh",
                                         "overwrite": True, "target_path": str(p)}),
                       cwd=self.kb, capture_output=True, text=True, timeout=120, check=True,
                       env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        import yaml
        fm = yaml.safe_load(fm_and_body(p)[0][4:])
        self.assertEqual(fm["related"], ["[[Other Page]]"])

    # ── review 2 ────────────────────────────────────────────────
    def plugin_refresh(self, p):
        r = subprocess.run([sys.executable, str(self.kb / "bin/lib/wiki_page.py"), "--stdin"],
                           input=json.dumps({"vault": str(self.kb), "raw_path": RAW, "url": URL, "source": "refresh",
                                             "overwrite": True, "target_path": str(p)}),
                           cwd=self.kb, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["status"], "created", r.stdout + r.stderr)

    def test_the_plugins_refresh_keeps_the_written_summary_and_tags(self):
        # the plugin passes no llm_result: the fallback's first-sentence summary
        # and heuristic tags replaced the page's, while the kept digest left the
        # page marked done, so kb regen never wrote the summary again
        p = self.synthesized()
        state = self.kb / "scripts/.bulk-regen-state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        rel = str(p.relative_to(self.kb))
        state.write_text(json.dumps({"completed": [rel]}))
        self.plugin_refresh(p)
        import yaml
        fm = yaml.safe_load(fm_and_body(p)[0][4:])
        self.assertEqual(fm["summary"], "A guide to release pipelines.")
        self.assertEqual(fm["tags"], ["security", "webpage"])
        self.assertIn("## Keywords\n[[security]] · [[webpage]]\n", fm_and_body(p)[1])

    def test_a_page_with_a_bom_gets_one_frontmatter(self):
        p = self.synthesized()
        p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
        self.plugin_refresh(p)
        text = p.read_text(encoding="utf-8")
        self.assertEqual(text.count("raw_path:"), 1, text[:600])
        self.assertEqual(text.count("[[Other Page]]\"") + text.count("[[Other Page]]'"), 1, "related kept once")
        import yaml
        fm = yaml.safe_load(fm_and_body(p)[0].lstrip("﻿")[4:])
        self.assertEqual(fm["title"], STEM)
        self.assertEqual(fm["related"], ["[[Other Page]]"])
        self.assert_kept(fm_and_body(p)[1])

    def test_contents_never_lands_inside_a_code_block(self):
        fence = "```md\n## Example heading\n```"
        p = self.page("Setup notes:\n\n" + fence + "\n\n" + KEY_FINDINGS + "\n" + CONNECTIONS
                      + "\n## Keywords\n[[security]] · [[webpage]]\n")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn(fence, body, "the user's example is unchanged")
        self.assertIn("## Contents\n\n- [[", body)
        self.assertGreater(body.index("## Contents"), body.index(fence) + len(fence))
        self.assertLess(body.index("## Contents"), body.index("## Key Findings"))

    def test_a_fenced_contents_example_does_not_stop_the_real_one(self):
        example = "```markdown\n## Contents\n\n- [[a#b|c]]\n```\n"
        p = self.page(KEY_FINDINGS + "\n" + example + "\n" + CONNECTIONS + "\n## Keywords\n[[security]] · [[webpage]]\n")
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn(example, body)
        self.assertLess(body.index("## Contents\n\n- [[raw"), body.index("## Key Findings"), "the real Contents is added")

    def test_concept_keywords_the_llm_wrote_are_kept(self):
        line = "[[persistent context]] · [[agent memory]] · [[security]]"
        p = self.page(KEY_FINDINGS + "\n" + CONNECTIONS + "\n## Keywords\n" + line + "\n")
        self.refresh()
        self.plugin_refresh(p)
        body = fm_and_body(p)[1]
        self.assertIn("## Keywords\n" + line + "\n", body)
        self.assertEqual(body.count("## Keywords"), 1)

    def test_a_users_link_under_an_empty_keywords_heading_is_never_taken(self):
        p = self.page(KEY_FINDINGS + "\n" + CONNECTIONS + "\n## Keywords\n[[security]] · [[webpage]]\n\n[[Follow-up Page]]\n")
        p.write_text(p.read_text(encoding="utf-8").replace("tags: [security, webpage]", "tags: []"), encoding="utf-8")
        self.refresh()
        self.refresh()
        body = fm_and_body(p)[1]
        self.assertIn("[[Follow-up Page]]", body)
        self.assertNotIn("[[security]] · [[webpage]]", body, "the builder's own line follows tags: []")

    def test_a_page_that_is_not_utf8_is_refused_unchanged(self):
        p = self.synthesized()
        p.write_bytes(p.read_bytes() + b"\n\xff\xfe broken\n")
        before = p.read_bytes()
        r = subprocess.run([sys.executable, str(self.kb / "bin/lib/wiki_page.py"), "--stdin"],
                           input=json.dumps({"vault": str(self.kb), "raw_path": RAW, "url": URL, "source": "refresh",
                                             "overwrite": True, "target_path": str(p)}),
                           cwd=self.kb, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["status"], "failed", r.stdout + r.stderr)
        self.assertEqual(p.read_bytes(), before)

    def test_the_snapshot_still_holds_the_old_page(self):
        p = self.synthesized()
        old = p.read_bytes()
        self.refresh()
        snaps = list((self.kb / ".kb-trash").glob("*_refresh_wiki/modified/**/*.md"))
        self.assertEqual([s.read_bytes() for s in snaps], [old])

    def test_help_names_regen(self):
        r = self.kb_run("refresh-wiki", "--help")
        self.assertIn("--regen", r.stdout)


if __name__ == "__main__":
    unittest.main()
