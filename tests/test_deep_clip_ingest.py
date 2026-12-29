"""`kb add <url>` finishes a deep capture itself.

When kb add promotes an X Article or a LinkedIn post to `kb capture-deep`, the
deep capture writes a clip to clippings/ and prints its path on stdout. kb add
used to exit there ("autoingest handles the clip"): no raw, no `Saved:` line, no
page until autoingest ran. The Obsidian plugin's chat kb add hands X Articles to
the CLI and reads `Saved:` (review 1 of the chat X Article fix, 2026-12-19), so
kb add must process that clip now: write the raw, move the clip to
clippings/.processed, print `Saved: <raw>`. If the clip can't be processed it
stays for autoingest and nothing is printed as saved.

Run from vault root:
    python3 -m pytest tests/test_deep_clip_ingest.py -v
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import capture  # type: ignore  # noqa: E402
import process_clip as pc  # type: ignore  # noqa: E402

ARTICLE = {"article": {"rest_id": "1234567890123456789", "title": "An example article (Part 1)"}}


class DeepClipIngest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kb-deep-clip-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / ".athena/deep-clips").mkdir(parents=True)
        (self.tmp / "raw/webpages/artifacts").mkdir(parents=True)
        # Review 2: kb add's deep clips go to a folder nobody watches (launchd
        # autoingest and the plugin watch clippings/), so only kb add takes them.
        self.clip = self.tmp / ".athena/deep-clips" / "deep-0123456789abcdef.md"
        self.clip.write_text('---\ntitle: "T"\nsource: "https://x.com/i/article/1234567890123456789"\n---\n\nbody\n')
        self.raw = self.tmp / "raw/webpages/artifacts/t.md"
        patches = [mock.patch.object(capture, "KB_ROOT", str(self.tmp)),
                   mock.patch.dict("os.environ", {"ATHENA_X_DEEPCAPTURE": "1"})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def deep(self, rc=0, stdout=None):
        out = f"{self.clip}\n" if stdout is None else stdout
        return subprocess.CompletedProcess(["kb", "capture-deep"], rc, stdout=out, stderr="Clip written\n")

    def run_article(self, proc, process=None):
        def fake_process(clip, root):
            self.raw.write_text("raw")
            return self.raw
        out = io.StringIO()
        with mock.patch.object(capture, "_should_deep_capture_article", return_value=True), \
             mock.patch.object(capture, "_helper", return_value=proc) as helper, \
             mock.patch.object(pc, "process_clip", side_effect=process or fake_process), \
             redirect_stdout(out), redirect_stderr(io.StringIO()):
            ok = capture.resolve_x_article(ARTICLE)
        return ok, out.getvalue(), helper

    def test_article_clip_becomes_a_raw_now(self):
        ok, out, helper = self.run_article(self.deep())
        self.assertTrue(ok)
        self.assertIn("Saved: raw/webpages/artifacts/t.md", out)
        self.assertFalse(self.clip.exists(), "the processed clip is moved away")
        self.assertTrue((self.tmp / ".athena/deep-clips/.processed" / self.clip.name).exists())
        kw = helper.call_args.kwargs
        self.assertEqual(kw.get("stdout"), subprocess.PIPE, "the clip path is read from stdout")
        self.assertNotIn("capture_output", kw, "stderr streams (progress keeps the plugin's idle timer alive)")
        self.assertEqual(kw["env"]["ATHENA_DEEP_CLIP_DIR"], str(self.tmp / ".athena/deep-clips"))

    def test_unprocessable_clip_stays_for_autoingest(self):
        def boom(clip, root):
            raise pc.ProcessClipError("no")
        deep = self.deep()
        self.clip.write_text(self.clip.read_text() + "\n<%+ run7431() %> ![[run7431]]\n")
        ok, out, _ = self.run_article(deep, process=boom)
        self.assertTrue(ok, "the deep capture worked; autoingest gets the clip")
        self.assertNotIn("Saved:", out)
        handed = self.tmp / "clippings" / self.clip.name
        self.assertTrue(handed.exists(), "handed to autoingest in clippings/")
        self.assertIn("\n<\u200b%+ run7431() %> !\u200b[[run7431]]\n", handed.read_text(), "it comes into sight there: judged")
        self.assertFalse(self.clip.exists())
        self.assertIn(f"Deep clip pending autoingest: clippings/{self.clip.name}", out,
                      "the plugin reads this and doesn't save the preview as well")

    def test_a_path_outside_the_deep_clip_folder_is_not_processed(self):
        other = self.tmp / "raw/webpages/artifacts/x.md"
        other.write_text("x")
        called = []
        ok, out, _ = self.run_article(self.deep(stdout=f"{other}\n"),
                                      process=lambda c, r: called.append(c) or self.raw)
        self.assertEqual(called, [])
        self.assertNotIn("Saved:", out)

    def test_failed_deep_capture_keeps_the_preview(self):
        ok, out, _ = self.run_article(self.deep(rc=3, stdout=""))
        self.assertFalse(ok)
        self.assertNotIn("Saved:", out)

    def test_linkedin_promotion_processes_its_clip_too(self):
        marker = self.tmp / "marker"
        state = {}
        out = io.StringIO()
        def fake_process(clip, root):
            self.raw.write_text("raw")
            return self.raw
        isfile = os.path.isfile  # the real one: since Python 3.14 Path.is_file() asks os.path.isfile, the mock itself
        with mock.patch.object(capture.os.path, "isfile", side_effect=lambda p: True if str(p).endswith(".athena-auth-confirmed") else isfile(p)), \
             mock.patch.dict("os.environ", {"ATHENA_DISABLE_PLAYWRIGHT_PROMOTE": ""}), \
             mock.patch.object(capture, "_helper", return_value=self.deep()), \
             mock.patch.object(pc, "process_clip", side_effect=fake_process), \
             redirect_stdout(out), redirect_stderr(io.StringIO()):
            url, should_exit = capture.resolve_linkedin("https://www.linkedin.com/posts/a_b-activity-1", state)
        self.assertTrue(should_exit)
        self.assertIn("Saved: raw/webpages/artifacts/t.md", out.getvalue())
        self.assertFalse(self.clip.exists())



class CaptureDeepStdout(unittest.TestCase):
    """The compiled kb runs `kb capture-deep` in-process and reads its stdout
    through redirect_stdout, which a child's own stdout bypasses. So
    cmd_capture_deep prints node's stdout (the clip path) itself."""

    def test_node_stdout_goes_through_python(self):
        import cmd_capture_deep  # type: ignore
        done = subprocess.CompletedProcess(["node"], 0, stdout="/v/clippings/deep-1.md\n")
        out = io.StringIO()
        with mock.patch.object(cmd_capture_deep.subprocess, "run", return_value=done) as run, \
             mock.patch.object(cmd_capture_deep, "proxy_for", lambda url: False), redirect_stdout(out):
            rc = cmd_capture_deep.handle(["https://x.com/i/article/1"], "/v")
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue(), "/v/clippings/deep-1.md\n")
        self.assertEqual(run.call_args.kwargs.get("stdout"), subprocess.PIPE)
        self.assertNotIn("stderr", run.call_args.kwargs, "login help and progress stay on the terminal")

    def test_behind_a_proxy_it_stops_and_says_so(self):
        import cmd_capture_deep  # type: ignore
        err = io.StringIO()
        with mock.patch.object(cmd_capture_deep.subprocess, "run") as run, \
             mock.patch.object(cmd_capture_deep, "proxy_for", lambda url: True), \
             mock.patch.object(sys, "stderr", err):
            self.assertEqual(cmd_capture_deep.handle(["https://x.com/i/article/1"], "/v"), 1)
        self.assertFalse(run.called)
        self.assertIn("uses a proxy", err.getvalue())


class PageUrlForDeepRaw(unittest.TestCase):
    """Review 2: kb add passed the status URL to the page of a deep raw whose
    source is x.com/i/article/<id>, so lint's URL-mismatch check fired on every
    such page. A deep-capture raw's page takes the raw's own source."""

    def test_deep_raw_page_takes_the_raw_source(self):
        import cmd_add  # type: ignore
        tmp = Path(tempfile.mkdtemp(prefix="kb-deep-url-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "raw/webpages/artifacts").mkdir(parents=True)
        deep = tmp / "raw/webpages/artifacts/a.md"
        deep.write_text('---\ntitle: "T"\nsource: "https://x.com/i/article/1"\nclipped_via: "deep-capture"\n---\n\nx\n')
        plain = tmp / "raw/webpages/artifacts/b.md"
        plain.write_text('---\ntitle: "T"\nsource: "https://x.com/a/status/2"\nclipped_via: "tweet-syndication"\n---\n\nx\n')
        self.assertEqual(cmd_add._page_url(str(tmp), "raw/webpages/artifacts/a.md", "https://x.com/a/status/2"), "")
        self.assertEqual(cmd_add._page_url(str(tmp), "raw/webpages/artifacts/b.md", "https://x.com/a/status/2"),
                         "https://x.com/a/status/2")


if __name__ == "__main__":
    unittest.main()
