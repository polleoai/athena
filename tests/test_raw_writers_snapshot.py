"""Every write to an existing raw is undoable, and none changes captured body text (athena-17).

The user's policy (2026-11-29): a raw's captured body text never changes after
capture; its frontmatter and asset links may change, and a fresh capture may
replace it, only after the old bytes are snapshotted to .kb-trash, so
`kb undo` brings them back. Lint's missing-H1 fix wrote an H1 into the raw
body; it is gone (wiki pages are named by title and need no H1).

The writers, both entry points where kb-legacy has its own copy:
  kb lint (check 27, H1)              never writes the raw
  kb migrate-raws                     snapshot; header -> YAML, body kept, no H1
  kb backfill-assets / retry-assets   snapshot; asset links localized
  kb merge (loser raws)               snapshot in the merge's own batch
  plugin re-capture                   tests/test-recapture-snapshot.js
"""
from __future__ import annotations

import base64
import glob
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "bin" / "lib", ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from vault_pages import source_page  # noqa: E402

PARA = "Release pipelines ship faster when the boring parts are automated and observable, teams find."
PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()
ENTRIES = ("kb", "kb-legacy")


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class RawWriters(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-raw-writers-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"),
                        dirs_exist_ok=True)

    def kb_run(self, entry, *args):
        cmd = ([sys.executable] if entry == "kb" else ["/bin/bash"]) + [str(self.kb / "bin" / entry), *args]
        env = {**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb),
               "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")}
        p = subprocess.run(cmd, cwd=self.kb, capture_output=True, text=True, timeout=180,
                           stdin=subprocess.DEVNULL, env=env)
        out = p.stdout + p.stderr
        self.assertNotIn("Traceback", out, out[-2000:])
        return p.returncode, out

    def raw(self, name, text):
        p = self.kb / "raw/webpages/artifacts" / f"{name}.md"
        p.write_text(text, encoding="utf-8")
        return p

    def batches(self):
        return sorted(glob.glob(str(self.kb / ".kb-trash" / "*")))

    def assert_undo_restores(self, entry, raw, before, op):
        self.assertTrue(any(b.endswith(op) for b in self.batches()),
                        f"{entry}: no .kb-trash batch for {op}: {self.batches()}")
        rc, out = self.kb_run(entry, "undo", "--yes")
        self.assertEqual(rc, 0, out[-1500:])
        self.assertEqual(digest(raw), before, f"{entry}: kb undo did not bring back the raw's bytes")

    # ── lint check 27 ────────────────────────────────────────────────
    def test_lint_never_adds_an_h1_to_a_raw(self):
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                self.setUp()
                raw = self.raw("no-h1", f'---\ntitle: "No heading"\nsource: "https://example.com/n"\n---\n\n{PARA}\n')
                source_page(self.kb, "Web: No heading", url="https://example.com/n",
                            raw_path="raw/webpages/artifacts/no-h1.md")
                before = digest(raw)
                rc, out = self.kb_run(entry, "lint")
                self.assertEqual(digest(raw), before, f"{entry}: kb lint wrote the raw")
                self.assertNotIn("missing H1 heading (auto-fixed", out)

    # ── migrate-raws ─────────────────────────────────────────────────
    def test_migrate_raws_snapshots_and_keeps_the_body(self):
        body = f"{PARA}\n\n```\n  indented code\n```\n"
        raw = self.raw("legacy", f"# Legacy page\n\n- **Source:** https://example.com/l\n"
                                 f"- **Clipped:** 2026-04-01\n\n{body}")
        before = digest(raw)
        rc, out = self.kb_run("kb", "migrate-raws")
        self.assertEqual(rc, 0, out[-1500:])
        new = raw.read_text(encoding="utf-8")
        self.assertTrue(new.startswith("---\n"), new[:300])
        self.assertTrue(new.endswith(body), "the captured body text changed")
        self.assertNotIn("\n# Legacy page\n", new.split("\n---\n", 1)[1], "migrate added an H1 to the body")
        self.assert_undo_restores("kb", raw, before, "migrate-raws")

    # ── backfill-assets / retry-assets ───────────────────────────────
    def test_backfill_assets_snapshots_before_localizing(self):
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                self.setUp()
                raw = self.raw("img", f'---\ntitle: "Img"\nsource: "https://example.com/i"\n---\n\n'
                                      f"{PARA}\n\n![dot](data:image/png;base64,{PNG})\n")
                before = digest(raw)
                rc, out = self.kb_run(entry, "backfill-assets")
                self.assertEqual(rc, 0, out[-1500:])
                self.assertNotEqual(digest(raw), before, "the asset link was localized")
                self.assertIn(PARA, raw.read_text(encoding="utf-8"))
                self.assert_undo_restores(entry, raw, before, "backfill-assets")

    def test_retry_assets_snapshots_before_rewriting(self):
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                self.setUp()
                raw = self.raw("retry", f'---\ntitle: "Retry"\nsource: "https://example.com/r"\n---\n\n'
                                        f"{PARA}\n\n![dot](data:image/png;base64,{PNG})\n")
                (self.kb / "inbox/asset-retry.tsv").write_text(
                    "page_slug\turl\talt\terror\ttried_at\nretry\tdata:image/png\tdot\ttimeout\t2026-11-29\n",
                    encoding="utf-8")
                before = digest(raw)
                rc, out = self.kb_run(entry, "retry-assets")
                self.assertEqual(rc, 0, out[-1500:])
                self.assertNotEqual(digest(raw), before)
                self.assert_undo_restores(entry, raw, before, "retry-assets")

    # ── merge: the loser's raw ───────────────────────────────────────
    def test_merge_marks_the_loser_raw_undoably(self):
        for entry in ENTRIES:
            with self.subTest(entry=entry):
                self.setUp()
                a = source_page(self.kb, "Web: Keep", url="https://example.com/k")
                b = source_page(self.kb, "Web: Lose", url="https://example.com/x")
                lose_raw = self.kb / [l for l in b.read_text().splitlines() if l.startswith("raw_path:")][0] \
                    .split('"')[1]
                before, page_before = digest(lose_raw), digest(b)
                rc, out = self.kb_run(entry, "merge", "Web: Keep", "Web: Lose", "--yes")
                self.assertEqual(rc, 0, out[-1500:])
                self.assertIn("merged_into:", lose_raw.read_text(encoding="utf-8"))
                self.assert_undo_restores(entry, lose_raw, before, "merge")
                self.assertEqual(digest(b), page_before, "undo brings the loser page back too")
                self.assertTrue(a.exists())


if __name__ == "__main__":
    unittest.main()
