"""A row in inbox/url-resolved.tsv belongs to one URL: its third column.

Witnessed 2026-12-15 (live test): capturing https://github.com/Example-Org
dropped the row of https://github.com/Example-Org/Widget, because the writers
removed every line *containing* the captured URL. `kb delete`'s `removed` row also
had the URL twice and no timestamp. Rules:
  1. capture.track_resolved and wiki_page.update_tracking replace only the rows whose
     URL column is the same URL (url_status.norm_url), never a longer URL or a row
     that merely mentions it.
  2. `kb remove` appends `removed<TAB>page<TAB>url<TAB>timestamp`, four columns.

Run from vault root:
    python3 -m pytest tests/test_url_rows_exact.py -v
"""
from __future__ import annotations

import io
import re
import shutil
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
import cmd_remove  # type: ignore  # noqa: E402
import wiki_page  # type: ignore  # noqa: E402

PROFILE = "https://github.com/Example-Org"
REPO = "https://github.com/Example-Org/Widget"
ROWS = (f"captured\tGitHub: Widget — Example-Org\t{REPO}\t2026-12-15T10:14:02\n"
        f"captured\tWeb: Mentions\thttps://example.com/?ref={PROFILE}\t2026-12-15T10:15:00\n"
        f"removed\tWeb: Example Org\t{PROFILE}/\t2026-12-15T10:10:58Z\n")


class _Vault(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kb-url-rows-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "bin").symlink_to(ROOT / "bin")
        for d in ("wiki/format/webpages", "raw/webpages/artifacts", "inbox"):
            (self.tmp / d).mkdir(parents=True, exist_ok=True)
        self.tsv = self.tmp / "inbox" / "url-resolved.tsv"
        self.tsv.write_text(ROWS, encoding="utf-8")

    def rows(self):
        return [l.split("\t") for l in self.tsv.read_text(encoding="utf-8").splitlines() if l.strip()]

    def assert_others_kept(self):
        urls = [r[2] for r in self.rows()]
        self.assertIn(REPO, urls, "a longer URL's row is another URL's row")
        self.assertIn(f"https://example.com/?ref={PROFILE}", urls, "a row that mentions the URL is kept")
        self.assertEqual(sum(1 for r in self.rows() if r[2].rstrip("/") == PROFILE), 1,
                         "the captured URL's old row (same URL, trailing slash) is replaced")


class TrackResolved(_Vault):
    def test_capture_replaces_only_its_own_url_row(self):
        with mock.patch.object(capture, "KB_ROOT", str(self.tmp)):
            capture.track_resolved(PROFILE, "Web: Example Org", 5000)
        self.assert_others_kept()
        self.assertEqual(self.rows()[-1][:3], ["captured", "Web: Example Org", PROFILE])


class UpdateTracking(_Vault):
    def test_page_write_replaces_only_its_own_url_row(self):
        wiki_page.update_tracking(PROFILE, "Web: Example Org", str(self.tmp), regenerate_dashboard=False)
        self.assert_others_kept()
        self.assertEqual(self.rows()[-1][:3], ["captured", "Web: Example Org", PROFILE])


class RemoveRow(_Vault):
    def test_removed_row_has_four_columns_and_a_timestamp(self):
        (self.tmp / "raw/webpages/artifacts/p.md").write_text('---\ntitle: "x"\n---\n\nx\n', encoding="utf-8")
        (self.tmp / "wiki/format/webpages/Web: P.md").write_text(
            '---\ntitle: "Web: P"\nsource_type: "webpage"\nraw_path: "raw/webpages/artifacts/p.md"\n'
            f'url: "{REPO}"\ndate_added: 2026-12-15\nrelated:\nsummary: "s"\n---\nbody\n', encoding="utf-8")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = cmd_remove.handle(["Web: P", "--with-raw", "--yes"], str(self.tmp))
        self.assertEqual(rc or 0, 0)
        last = self.rows()[-1]
        self.assertEqual(last[:3], ["removed", "Web: P", REPO])
        self.assertEqual(len(last), 4, last)
        self.assertRegex(last[3], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")



import url_status  # type: ignore  # noqa: E402

MERGED = ('---\ntitle: "Web: Merged"\nsource_type: "webpage"\nurls:\n'
          '  - "https://a.com/one"\n  - "https://b.com/two/"\nraw_paths:\n  - "raw/webpages/artifacts/a.md"\n'
          'related:\nsummary: "mentions https://github.com/Example-Org"\n---\nbody https://c.com/x\n')


class PageUrls(_Vault):
    """Review 1: every dedup that looked for a URL inside a page's text matched
    a longer URL or a mention. A page's URLs are its frontmatter url: and urls:."""

    def test_page_urls_reads_url_and_urls(self):
        self.assertEqual(url_status.page_urls(MERGED), ["https://a.com/one", "https://b.com/two/"])
        self.assertEqual(url_status.page_urls(f'---\nurl: "{REPO}"\n---\n'), [REPO])
        self.assertEqual(url_status.page_urls("no frontmatter " + REPO), [])

    def test_find_page_with_url_is_exact(self):
        w = self.tmp / "wiki/format/webpages"
        (w / "GitHub: Widget.md").write_text(f'---\ntitle: "P"\nurl: "{REPO}"\n---\nb\n', encoding="utf-8")
        (w / "Web: Merged.md").write_text(MERGED, encoding="utf-8")
        self.assertIsNone(url_status.find_page_with_url(str(self.tmp), PROFILE))
        self.assertEqual(url_status.find_page_with_url(str(self.tmp), REPO + "/"), "GitHub: Widget")
        self.assertEqual(url_status.find_page_with_url(str(self.tmp), "https://b.com/two"), "Web: Merged")
        self.assertIsNone(url_status.find_page_with_url(str(self.tmp), "https://c.com/x"), "a body mention")

    def test_norm_url_strips_tracking_before_the_slash(self):
        # cleanCaptureUrl and wiki_page strip the slash after the parameters.
        self.assertEqual(url_status.norm_url("https://blog.com/p/?utm_source=tw"), "https://blog.com/p")
        self.assertEqual(url_status.norm_url("https://X.com/a/status/1?S=12"), "https://x.com/a/status/1")

    def test_mcp_kb_add_and_add_content_use_it(self):
        server = (ROOT / "server/athena/server.py").read_text(encoding="utf-8")
        self.assertTrue("url_status.find_page_with_url(_vault_root, url)" in server, "server.py kb_add dedup")
        import cmd_add_content  # type: ignore
        w = self.tmp / "wiki/format/webpages"
        (w / "GitHub: Widget.md").write_text(f'---\ntitle: "P"\nurl: "{REPO}"\n---\nb\n', encoding="utf-8")
        self.assertIsNone(cmd_add_content._find_existing_by_url(self.tmp, PROFILE))
        self.assertEqual(cmd_add_content._find_existing_by_url(self.tmp, REPO), "GitHub: Widget")


class BatchRetry(unittest.TestCase):
    def test_a_failed_url_stays_unless_its_own_row_is_captured(self):
        import cmd_batch  # type: ignore
        tsv = f"captured\tWidget\t{REPO}\t1\n"
        self.assertTrue(cmd_batch._still_pending(PROFILE, tsv), "a longer URL's row is not this URL")
        self.assertFalse(cmd_batch._still_pending(REPO, tsv))
        self.assertTrue(cmd_batch._still_pending(REPO, f"failed\tWidget\t{REPO}\t1\n"))


class ReconcileLastWins(_Vault):
    def test_the_last_row_for_a_url_wins(self):
        # kb remove appends `removed` after the page's `captured` row.
        self.tsv.write_text(f"captured\tP\t{REPO}\t1\nremoved\tP\t{REPO}/\t2\n", encoding="utf-8")
        wiki_page.reconcile_tracking(str(self.tmp))
        self.assertEqual([r[0] for r in self.rows()], ["removed"])


class RemoveMergedPage(_Vault):
    def test_removing_a_merged_page_records_each_url(self):
        (self.tmp / "raw/webpages/artifacts/a.md").write_text('---\ntitle: "x"\n---\n\nx\n', encoding="utf-8")
        (self.tmp / "wiki/format/webpages/Web: Merged.md").write_text(MERGED, encoding="utf-8")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            cmd_remove.handle(["Web: Merged", "--with-raw", "--yes"], str(self.tmp))
        new = self.rows()[len(ROWS.splitlines()):]
        self.assertEqual([(r[0], r[2]) for r in new],
                         [("removed", "https://a.com/one"), ("removed", "https://b.com/two/")])


class TrackResolvedNewline(_Vault):
    def test_no_row_glued_to_an_unterminated_last_line(self):
        self.tsv.write_text(f"captured\tB\thttps://b.com\t1", encoding="utf-8")
        with mock.patch.object(capture, "KB_ROOT", str(self.tmp)):
            capture.track_resolved(PROFILE, "Web: Example Org", 5000)
        self.assertEqual([r[2] for r in self.rows()], ["https://b.com", PROFILE])



class Review2(_Vault):
    """Round 2 of the review (2026-12-19)."""

    def test_undo_of_a_merged_page_revives_each_url(self):
        (self.tmp / "wiki/format/webpages/Web: Merged.md").write_text(MERGED, encoding="utf-8")
        self.tsv.write_text("removed\tWeb: Merged\thttps://a.com/one\t1\nremoved\tWeb: Merged\thttps://b.com/two/\t1\n",
                            encoding="utf-8")
        revived = url_status.revive_removed(str(self.tmp), only=["wiki/format/webpages/Web: Merged.md"])
        self.assertEqual(revived, ["Web: Merged"])
        self.assertEqual([r[0] for r in self.rows()][-2:], ["captured", "captured"])

    def test_page_urls_keeps_an_apostrophe_and_reads_past_4000_chars(self):
        apos = "https://en.wikipedia.org/wiki/Hilbert's_paradox"
        self.assertEqual(url_status.page_urls(f'---\nurl: "{apos}"\n---\n'), [apos])
        long_fm = '---\ntitle: "x"\nurl: "https://a.com/x"\nsummary: "' + "y" * 5000 + '"\n---\n'
        w = self.tmp / "wiki/format/webpages"
        (w / "Long.md").write_text(long_fm, encoding="utf-8")
        self.assertEqual(url_status.find_page_with_url(str(self.tmp), "https://a.com/x"), "Long")

    def test_cli_orphan_check_is_exact(self):
        """kb add's orphan check: a raw whose name or URL is the head of another
        page's raw or URL is still an orphan."""
        import subprocess
        raws = self.tmp / "raw/webpages/artifacts"
        (raws / "github-com-example-org.md").write_text(
            f'---\ntitle: "x"\nsource: "{PROFILE}"\n---\n\nx\n', encoding="utf-8")
        (raws / "github-com-example-org-widget.md").write_text(
            f'---\ntitle: "x"\nsource: "{REPO}"\n---\n\nx\n', encoding="utf-8")
        (self.tmp / "wiki/format/webpages/GitHub: Widget.md").write_text(
            f'---\ntitle: "P"\nraw_path: "raw/webpages/artifacts/github-com-example-org-widget.md"\n'
            f'url: "{REPO}"\n---\n[[raw/webpages/artifacts/github-com-example-org-widget.md|Local Copy]]\n',
            encoding="utf-8")
        out = subprocess.run([sys.executable, str(LIB / "_add_orphan_check_body.py"), str(self.tmp)],
                             capture_output=True, text=True, cwd=str(self.tmp),
                             env={**__import__("os").environ, "RECONCILE_ALL": "1"})
        self.assertEqual(out.returncode, 0, out.stderr)
        names = [Path(l).name for l in out.stdout.split()]
        self.assertEqual(names, ["github-com-example-org.md"])


if __name__ == "__main__":
    unittest.main()
