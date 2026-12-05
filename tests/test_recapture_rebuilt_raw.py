"""athena-26: a fresh capture of the source replaces a raw that is a lint rebuild.

A lint rebuild (raw_rebuilds: lint #15e's stand-in, made from the wiki page
when the real raw was missing) is not the source, so nothing should defend it
as one. Before: capture's handlers stopped at "already exists", and
raw_writer's thin-overwrite guard refused a short capture over a longer raw
(a tweet, ~0.8 KB, over its 2.3 KB rebuilt summary). So the two X posts by
@gengdaJ (12-02) could not be recaptured at all.

Invariants:
  * write_raw over a lint rebuild writes the capture even when it is short,
    and first snapshots the rebuild's bytes to .kb-trash (`kb undo` restores
    them): the user's raw policy, 11-29;
  * a real raw keeps every guard: a thin capture over it is still refused,
    and it is not snapshotted-and-replaced by this path;
  * capture's four handlers go on past "already exists" for a rebuild only;
  * a REAL raw in the same legacy header shape (the plugin's browser capture
    wrote "# Title / - **URL:** / - **Captured:** / ## Content" + the page's
    text before 2026-04-17) is not a rebuild: only a header followed by the
    wiki page's own frontmatter, whose raw_path names this very file, is
    (review, 12-03).
"""
from __future__ import annotations

import glob
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
sys.path.insert(0, str(LIB))
import raw_writer  # noqa: E402

URL = "https://x.com/gengdaJ/status/2049437572959744222"
SLUG = "x-com-gengdaj-status-2049437572959744222"
REBUILD = (f"# X: 逸尘\n\n- **URL:** {URL}\n- **Captured:** 2026-06-26\n\n## Content\n\n---\n"
           f'title: "X: 逸尘"\nraw_path: "raw/webpages/artifacts/{SLUG}.md"\nsummary: "a summary"\n---\n\n## Key Findings\n\n'
           + "- a finding from the wiki page, not the tweet.\n" * 40)
TWEET = "**逸尘 @gengdaJ**\n\n有没有重度 Claude Code / Codex 用户，给一个只会看懂 HTML 和 CSS 的小白，推荐一条完整开发项目的路径？\n"
PLUGIN_REAL = (f"# X Post\n\n- **URL:** {URL}\n- **Captured:** 2026-04-06\n\n## Content\n\n"
               + "The post's own text, captured by the plugin's browser window. " * 40)
REAL = (f'---\ntitle: "X: 逸尘"\nsource: "{URL}"\nclipped_via: "kb-capture"\n---\n# X: 逸尘\n\n## Content\n\n'
        + "The tweet as captured, kept in full. " * 60)


class WriteRaw(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-26-recap-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        for d in ("raw/webpages/artifacts", ".athena", "wiki"):
            (self.kb / d).mkdir(parents=True)
        self.raw = self.kb / "raw" / "webpages" / "artifacts" / f"{SLUG}.md"

    def write(self):
        return raw_writer.write_raw(vault_root=str(self.kb), source_type="webpage", url=URL,
                                    title="X: 逸尘", body=TWEET, slug_override=SLUG)

    def trashed(self):
        return [Path(p) for p in glob.glob(str(self.kb / ".kb-trash" / "**" / f"{SLUG}.md"), recursive=True)]

    def test_a_short_capture_replaces_a_rebuild_after_snapshotting_it(self):
        self.raw.write_text(REBUILD, encoding="utf-8")
        out = self.write()
        self.assertEqual(Path(out), self.raw)
        self.assertIn("推荐一条完整开发项目的路径", self.raw.read_text(encoding="utf-8"))
        self.assertNotIn("a finding from the wiki page", self.raw.read_text(encoding="utf-8"))
        kept = self.trashed()
        self.assertEqual(len(kept), 1, "the rebuild's bytes are in one .kb-trash batch")
        self.assertEqual(kept[0].read_text(encoding="utf-8"), REBUILD)

    def test_a_real_raw_keeps_the_thin_overwrite_guard(self):
        self.raw.write_text(REAL, encoding="utf-8")
        with self.assertRaises(raw_writer.DegradedContentError):
            self.write()
        self.assertEqual(self.raw.read_text(encoding="utf-8"), REAL)
        self.assertEqual(self.trashed(), [])


    def test_a_plugin_era_real_raw_in_the_legacy_shape_is_not_a_rebuild(self):
        import raw_rebuilds
        self.raw.write_text(PLUGIN_REAL, encoding="utf-8")
        self.assertFalse(raw_rebuilds.is_rebuild(self.raw))
        self.assertEqual(raw_rebuilds.rebuilt_raws(str(self.kb)), [])
        try:
            self.write()
        except raw_writer.DegradedContentError:
            pass  # refused: fine, as long as the real text is untouched
        self.assertEqual(self.raw.read_text(encoding="utf-8"), PLUGIN_REAL, "the real text is not overwritten")
        self.assertEqual(self.trashed(), [])

    def test_a_rebuild_must_name_its_own_file(self):
        import raw_rebuilds
        self.raw.write_text(REBUILD.replace(f"{SLUG}.md", "some-other-raw.md"), encoding="utf-8")
        self.assertFalse(raw_rebuilds.is_rebuild(self.raw))


    def test_a_rebuild_with_long_frontmatter_is_replaced_in_place(self):
        # review round 2: raw_writer read 2 KB for the source, is_rebuild 4 KB.
        long_fm = REBUILD.replace('summary: "a summary"', 'summary: "' + "a long summary " * 160 + '"')
        self.assertGreater(long_fm.index("\n---\n\n## Key"), 2048)
        self.raw.write_text(long_fm, encoding="utf-8")
        self.assertEqual(Path(self.write()), self.raw, "lands on the rebuild, not a -2 twin")
        self.assertEqual(len(self.trashed()), 1)

    def test_a_rebuild_matched_by_its_embedded_url(self):
        # 15e embeds the page's old raw_path, which may be empty or another name;
        # the embedded url matching the header URL identifies it as well.
        import raw_rebuilds
        self.raw.write_text(REBUILD.replace(f'raw_path: "raw/webpages/artifacts/{SLUG}.md"',
                                            f'raw_path: ""\nurl: "{URL}"'), encoding="utf-8")
        self.assertTrue(raw_rebuilds.is_rebuild(self.raw))


class CaptureHandlers(unittest.TestCase):
    def test_each_handler_goes_on_past_a_rebuild_only(self):
        src = (LIB / "capture.py").read_text(encoding="utf-8")
        for h in ("handle_webpage", "handle_repo", "handle_video"):
            body = src[src.index(f"def {h}("):][:600]
            self.assertIn("if os.path.isfile(raw_file) and not _replaces_rebuild(raw_file):", body, h)
        paper = src[src.index("def handle_paper("):][:1500]
        self.assertIn("_replaces_rebuild(raw_file)", paper)

    def test_the_helper(self):
        sys.path.insert(0, str(LIB))
        import capture
        d = Path(tempfile.mkdtemp(prefix="athena-26-recap-h-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / f"{SLUG}.md").write_text(REBUILD, encoding="utf-8")  # a rebuild names its own file
        (d / "real.md").write_text(REAL, encoding="utf-8")
        self.assertTrue(capture._replaces_rebuild(str(d / f"{SLUG}.md")))
        self.assertFalse(capture._replaces_rebuild(str(d / "real.md")))
        self.assertFalse(capture._replaces_rebuild(str(d / "missing.md")))


if __name__ == "__main__":
    unittest.main()
