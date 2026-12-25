"""Lint's missing-raw_path auto-fix picks the raw whose own source is the
page's URL, never one whose head merely contains it (2026-12-19 review: a
profile page with no raw_path would have been pointed at its repo's raw,
since https://github.com/Example-Org is inside .../Example-Org/Widget)."""
import os, re, sys, shutil, tempfile, subprocess, unittest
from pathlib import Path
KB = os.path.join(os.path.dirname(__file__), "..")
_PAD = ("\n\nPadding paragraph so this raw clears the thin-orphan threshold "
        "and survives the lint pass. " * 8)
PROFILE = "https://github.com/Example-Org"


def _run_lint(vault):
    py = os.environ.get("ATHENA_PYTHON", sys.executable)
    return subprocess.run([py, os.path.join(vault, "bin", "kb"), "lint"],
                          cwd=vault, capture_output=True, text=True,
                          env=dict(os.environ, KB_ROOT=vault))


class RawPathAutofillExact(unittest.TestCase):
    def _vault(self, raws):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        Path(d, "CLAUDE.md").write_text("# vault")
        Path(d, "RULES.md").write_text("# RULES\n")
        for sub in ("wiki/format/webpages", "inbox", "raw/webpages/artifacts"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        for name, src in raws:
            Path(d, "raw/webpages", name).write_text(
                f'---\ntitle: "R"\nsource: "{src}"\n---\n\n# R\n' + _PAD)
        Path(d, "wiki/format/webpages/Web: Example Org.md").write_text(
            f'---\ntitle: "Web: Example Org"\nsource_type: "webpage"\nraw_path: ""\nurl: "{PROFILE}"\n'
            'date_added: 2026-12-15\nlast_updated: 2026-12-15\ntags: [webpage]\nrelated:\n'
            'summary: "A profile page."\n---\n\nBody.\n')
        shutil.copytree(os.path.join(KB, "bin"), os.path.join(d, "bin"))
        return d

    def _raw_path(self, d):
        text = Path(d, "wiki/format/webpages/Web: Example Org.md").read_text()
        m = re.search(r'^raw_path:\s*"?([^"\n]*)"?', text, re.M)
        return m.group(1) if m else None

    def test_a_longer_urls_raw_is_not_taken(self):
        d = self._vault([("widget.md", PROFILE + "/Widget")])
        _run_lint(d)
        self.assertNotIn("widget", self._raw_path(d) or "", "another URL's raw")

    def test_the_pages_own_raw_is_taken(self):
        d = self._vault([("widget.md", PROFILE + "/Widget"), ("profile.md", PROFILE + "/")])
        _run_lint(d)
        self.assertTrue((self._raw_path(d) or "").endswith("/profile.md"), self._raw_path(d))


if __name__ == "__main__":
    unittest.main()
