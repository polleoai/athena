"""athena-25 after the 12-03 backfill: the Contents block never loses a line and never moves twice.

12-03 22:00 the #53 backfill put the list right under the Source line, ABOVE
intro text that had no heading of its own; the second lint run took everything
from "## Contents" to the next "## " as the old block and deleted that intro on
156 pages (undone from the snapshots). The same night, lint #37 (tag drift)
judged tags against the first 4000 chars of a body the block had pushed down,
and cleared tags; and auto-ingest re-summarized every page modified in the last
5 minutes, the backfill's 367 included, with no undo.

Invariants:
  * replace_contents removes only the block it writes: "## Contents", a blank
    line, and list lines of its own shape; nothing else is ever dropped;
  * the block goes below the intro, right before the first "## " heading after
    the Source line (at the end when there is none);
  * a 2nd and a 3rd run change nothing; every body line of the input survives;
  * a block someone wrote into (a line that is not ours under the heading) is
    left exactly as it is;
  * a block in tonight's first-run place (above the intro) moves below it;
  * build_wiki_page and the digest regen place it the same way;
  * lint #37 judges tags without the Contents block in its window;
  * auto-ingest re-summarizes the pages that run created, not every page
    anything modified in the last 5 minutes.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import contents_list as cl  # noqa: E402

RAW = "raw/webpages/artifacts/r.md"
SRC = f"[Source](https://e.com) · [[{RAW}|Local Copy]]"
SECTION = cl.contents_section(RAW, "# T\n\n" + "".join(f"## H{i}\n\nx\n\n" for i in range(4)))
INTRO = (f"{SRC}\n\nA Google Drive-hosted PDF titled \"Roadmap\".\n\n"
         "**Note:** Content could not be automatically fetched.\n\n"
         "## Key Findings\n\n- one\n\n## Connections\n\n- none\n")
NO_INTRO = f"{SRC}\n\n## Key Findings\n\n- one\n\n## Connections\n\n- none\n"
NO_HEADING = f"{SRC}\n\nJust text.\n"


def lines(s):
    return [l for l in s.splitlines() if l.strip()]


class Idempotent(unittest.TestCase):
    def check(self, body):
        r1 = cl.replace_contents(body, SECTION)
        r2 = cl.replace_contents(r1, SECTION)
        r3 = cl.replace_contents(r2, SECTION)
        self.assertEqual(r2, r1, "a 2nd run changes nothing")
        self.assertEqual(r3, r1, "a 3rd run changes nothing")
        for l in lines(body):
            self.assertIn(l, r1.splitlines(), f"no body line lost: {l!r}")
        return r1

    def test_block_goes_below_the_intro(self):
        r = self.check(INTRO)
        self.assertLess(r.index("Content could not be automatically fetched"), r.index("## Contents"))
        self.assertLess(r.index("## Contents"), r.index("## Key Findings"))

    def test_without_an_intro_it_sits_under_the_source_line(self):
        r = self.check(NO_INTRO)
        self.assertLess(r.index(SRC), r.index("## Contents"))
        self.assertLess(r.index("## Contents"), r.index("## Key Findings"))

    def test_without_a_heading_it_goes_last(self):
        r = self.check(NO_HEADING)
        self.assertLess(r.index("Just text."), r.index("## Contents"))

    def test_removal_drops_only_the_block(self):
        r = cl.replace_contents(cl.replace_contents(INTRO, SECTION), "")
        self.assertEqual(lines(r), lines(INTRO))
        self.assertEqual(cl.replace_contents(r, ""), r)

    def test_tonights_first_run_placement_moves_below_the_intro(self):
        old = INTRO.replace(f"{SRC}\n\n", f"{SRC}\n\n{SECTION}\n", 1)
        r = self.check(old)
        self.assertEqual(r.count("## Contents"), 1)
        self.assertLess(r.index("Content could not be automatically fetched"), r.index("## Contents"))

    def test_a_block_someone_wrote_into_is_left_alone(self):
        edited = cl.replace_contents(INTRO, SECTION).replace(
            "## Key Findings", "My own note under the list.\n\n## Key Findings", 1)
        self.assertEqual(cl.replace_contents(edited, SECTION), edited)
        self.assertEqual(cl.replace_contents(edited, ""), edited)


class ReviewFindings(unittest.TestCase):
    """Review of f210f089 (12-03 night)."""

    def test_a_users_own_contents_of_plain_links_is_not_ours(self):
        mine = f"{SRC}\n\nintro\n\n## Contents\n\n- [[My Note]]\n- [[Other]]\n\n## Key Findings\n\n- one\n"
        self.assertEqual(cl.replace_contents(mine, SECTION), mine)
        self.assertEqual(cl.replace_contents(mine, ""), mine)
        self.assertEqual(cl.without_contents(mine), mine)

    def test_a_note_inside_the_list_under_the_source_line_is_left_alone(self):
        ours = cl.replace_contents(NO_INTRO, SECTION)
        lines_ = ours.split("\n")
        i = next(n for n, l in enumerate(lines_) if l.startswith("- [[")) + 1
        edited = "\n".join(lines_[:i] + ["my note"] + lines_[i:])
        self.assertEqual(cl.replace_contents(edited, SECTION), edited)
        self.assertEqual(cl.replace_contents(edited, ""), edited)


class OtherWriters(unittest.TestCase):
    def test_build_wiki_page_places_it_like_replace_contents(self):
        import wiki_page as wp
        page = wp.build_wiki_page(title="T", summary="s", tags=["webpage"], related=[], body="b",
                                  url="https://e.com", raw_path=RAW, source_type="webpage", contents=SECTION)
        body = page[page.index("\n---\n", 4) + 5:]
        self.assertEqual(cl.replace_contents(body, SECTION), body, "already in the canonical place")

    def test_the_digest_regen_keeps_the_block_once_and_in_place(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import importlib.util
        spec = importlib.util.spec_from_file_location("regen", ROOT / "scripts" / "bulk-llm-regen-summaries.py")
        regen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(regen)
        d = Path(tempfile.mkdtemp(prefix="athena-25-regen-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        regen.VAULT = d  # it writes only in its own vault
        p = d / "page.md"
        body = cl.replace_contents(INTRO, SECTION)
        p.write_text('---\ntitle: "T"\nsummary: "old"\n---\n' + body, encoding="utf-8")
        regen.update_wiki_digest(p, "new summary", "## Key Findings\n\n- fresh\n")
        out = p.read_text(encoding="utf-8")
        self.assertEqual(out.count("## Contents"), 1)
        new_body = out[out.index("\n---\n", 4) + 5:]
        self.assertEqual(cl.replace_contents(new_body, SECTION), new_body, "the regen leaves it canonical")
        self.assertIn("- fresh", out)


class TagDriftIgnoresTheBlock(unittest.TestCase):
    def test_tags_found_below_a_long_block_are_kept(self):
        kb = Path(tempfile.mkdtemp(prefix="athena-25-tags-"))
        self.addCleanup(shutil.rmtree, kb, ignore_errors=True)
        (kb / "CLAUDE.md").write_text("# vault\n")
        (kb / "RULES.md").write_text("# RULES\n")
        for sub in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (kb / sub).mkdir(parents=True)
        heads = "".join(f"## A long section heading number {i} about nothing much\n\nx\n\n" for i in range(30))
        (kb / RAW).write_text(f'---\ntitle: "T"\nsource: "https://e.com"\n---\n\n# T\n\n{heads}', encoding="utf-8")
        block = cl.contents_section(RAW, (kb / RAW).read_text())
        self.assertGreater(len(block), 4000)
        page = (f'---\ntitle: "Web: T"\nsource_type: "webpage"\nraw_path: "{RAW}"\nurl: "https://e.com"\n'
                f'date_added: 2026-12-01\ntags: [quantum, biology, chess, opera, webpage]\nrelated: []\n'
                f'summary: "s"\n---\n{SRC}\n\n{block}\n## Key Findings\n\n- quantum biology meets chess and opera.\n\n'
                f'## Connections\n\n- none\n')
        (kb / "wiki/format/webpages/Web: T.md").write_text(page, encoding="utf-8")
        shutil.copytree(ROOT / "bin", kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        subprocess.run([sys.executable, str(kb / "bin" / "kb"), "lint"], cwd=kb, capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, env={**os.environ, "HOME": str(kb), "KB_ROOT": str(kb)})
        self.assertIn("tags: [quantum, biology, chess, opera, webpage]",
                      (kb / "wiki/format/webpages/Web: T.md").read_text(encoding="utf-8"))


class AutoIngestResummarizesWhatItCreated(unittest.TestCase):
    def test_a_page_only_modified_is_not_picked(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("regen2", ROOT / "scripts" / "bulk-llm-regen-summaries.py")
        regen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(regen)
        d = Path(tempfile.mkdtemp(prefix="athena-25-sel-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        old = d / "old.md"
        old.write_text("---\ntitle: old\ndate_added: 2026-01-01\n---\n", encoding="utf-8")
        os.utime(old, (time.time() - 86400, time.time() - 86400))
        time.sleep(0.05)
        since = time.time()
        time.sleep(0.05)
        old.write_text(old.read_text() + "lint touched me\n", encoding="utf-8")  # modified, not created
        new = d / "new.md"
        new.write_text("---\ntitle: new\ndate_added: " + time.strftime("%Y-%m-%d") + "\n---\n", encoding="utf-8")
        rewritten = d / "rewritten.md"  # an old page a concurrent lint rewrote via temp + os.replace
        tmp = d / "rewritten.md.tmp"
        tmp.write_text("---\ntitle: r\ndate_added: 2026-01-01\n---\nlint\n", encoding="utf-8")
        os.replace(tmp, rewritten)
        self.assertEqual(regen.created_since([old, new, rewritten], since), [new])
        src = (ROOT / "scripts" / "auto-ingest.sh").read_text(encoding="utf-8")
        self.assertIn("--only-created-since", src)
        self.assertNotIn("--only-newer-than-mins", src.split("bulk-llm-regen-summaries.py", 2)[-1].split("\n", 1)[0])


if __name__ == "__main__":
    unittest.main()


class FencedHeadings(unittest.TestCase):
    """A "## " line inside a fenced code block is not where
    the Contents block goes, also after an old block right under the Source
    line has been taken out (the fenced lines' offsets move with it)."""

    FENCE = "```md\n## Example heading\n```"

    def test_a_moved_block_never_lands_in_a_code_block(self):
        old = f"{SRC}\n\n{SECTION.rstrip(chr(10))}\n\nIntro text.\n\n{self.FENCE}\n\n## Key Findings\n\n- one\n"
        out = cl.replace_contents(old, SECTION)
        self.assertIn(self.FENCE, out, "the user's example is unchanged")
        self.assertGreater(out.index("## Contents"), out.index(self.FENCE))
        self.assertLess(out.index("## Contents"), out.index("## Key Findings"))
        self.assertEqual(cl.replace_contents(out, SECTION), out, "and it stays put")
