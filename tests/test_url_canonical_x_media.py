"""An X post's media-viewer URL is the post (owner report 11-25).

Sharing an X post's video or photo gives `<handle>/status/<id>/video/1` or
`/photo/2`. That is the same post in X's media viewer, not another source:
it must canonicalize to `<handle>/status/<id>`, so the capture dedupes with
the plain post and its raw names the post. Witnessed: Kiro's
x.com/0xk7ro/status/2125349025897738745/video/1?s=12, 2026-11-25.

Run from vault root:
    python3 -m pytest tests/test_url_canonical_x_media.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
from url_canonical import canonicalize  # noqa: E402

POST = "https://x.com/0xk7ro/status/2125349025897738745"
VARIANTS = [
    POST + "/video/1?s=12",
    POST + "/video/1",
    POST + "/photo/2",
    POST + "/photo/1?s=46&t=abc",
    "https://twitter.com/0xk7ro/status/2125349025897738745/photo/3".replace("twitter.com", "x.com"),
    POST + "/video/1/",
]
KEPT = [  # other paths under a post are other pages, or not posts at all
    POST + "/analytics",
    POST + "/quotes",
    "https://x.com/0xk7ro/photo",
    "https://x.com/i/status/2125349025897738745",
]


class XMediaSuffix(unittest.TestCase):
    def test_media_viewer_urls_are_the_post(self):
        for u in VARIANTS:
            with self.subTest(u=u):
                self.assertEqual(canonicalize(u).url, POST)

    def test_other_paths_kept(self):
        for u in KEPT:
            with self.subTest(u=u):
                self.assertEqual(canonicalize(u).url, u)

    def test_idempotent(self):
        for u in VARIANTS:
            c = canonicalize(u).url
            self.assertEqual(canonicalize(c).url, c)

    def test_the_plugin_cleans_the_same_way(self):
        # plugin.js normalizes capture URLs in JS (scripts/lib/url-clean.js).
        js = ("const {cleanCaptureUrl}=require('./scripts/lib/url-clean');"
              "process.stdout.write(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(cleanCaptureUrl)))")
        out = subprocess.run(["node", "-e", js], cwd=ROOT, input=json.dumps(VARIANTS + KEPT),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout)
        self.assertEqual(got[:len(VARIANTS)], [POST] * len(VARIANTS))
        self.assertEqual(got[len(VARIANTS):], KEPT)

    def test_plugin_uses_the_shared_cleaner(self):
        src = (ROOT / "src" / "athena" / "plugin.js").read_text(encoding="utf-8")
        self.assertNotIn(r"replace(/[?&](utm_\w+|s|t|rcm|ref|usp", src,
                         "plugin.js has a hand copy of the URL cleaner; use cleanCaptureUrl")


class LintRepointsMediaUrls(unittest.TestCase):
    """Operating Principle 6: a page captured before the fix keeps a media URL.
    Lint points its `url:` at the post. The raw stays as it is (raws are
    immutable); a recapture replaces it."""

    def setUp(self):
        import shutil, tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="kb-xmedia-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "bin").symlink_to(ROOT / "bin")
        for d in ("wiki/format/webpages", "raw/webpages/artifacts", "inbox"):
            (self.tmp / d).mkdir(parents=True, exist_ok=True)
        (self.tmp / "inbox/url-new.txt").write_text("", encoding="utf-8")
        self.raw_rel = "raw/webpages/artifacts/kiro.md"
        self.raw_text = f'---\ntitle: "x"\nsource: "{POST}/video/1"\n---\n\n# x\n\n' + "post text " * 60 + "\n"
        (self.tmp / self.raw_rel).write_text(self.raw_text, encoding="utf-8")
        self.page = self.tmp / "wiki/format/webpages/X: holy.md"
        self.page.write_text(
            f'---\ntitle: "X: holy"\nsource_type: "webpage"\nraw_path: "{self.raw_rel}"\n'
            f'url: "{POST}/video/1"\ndate_added: 2026-11-25\nlast_updated: 2026-11-25\n'
            'tags: []\nrelated:\nsummary: "A post."\n---\nbody\n', encoding="utf-8")

    def test_wiki_url_repointed_raw_untouched(self):
        import io
        from contextlib import redirect_stdout
        import cmd_lint  # type: ignore
        out = io.StringIO()
        with redirect_stdout(out):
            cmd_lint.handle([], str(self.tmp))
        text = self.page.read_text(encoding="utf-8")
        self.assertIn(f'url: "{POST}"\n', text, out.getvalue()[-1500:])
        self.assertEqual((self.tmp / self.raw_rel).read_text(encoding="utf-8"), self.raw_text, "the raw is not modified")
        self.assertIn("X media-viewer URL", out.getvalue())


if __name__ == "__main__":
    unittest.main()
