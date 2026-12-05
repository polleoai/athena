"""#253: `kb merge` leaves a raw the merged page keeps byte-identical.

Seen 11-26 on the owner's Tao book merge: both pages had the same raw_path,
and merge wrote `merged_into:` into that shared raw, because it marked every
raw of every losing page. That raw belongs to the merged page too, so
marking it modifies a raw for nothing (Security Rule 5) and labels the
merged page's own source as merged away.

Kept: a loser's raw that is NOT also the merged page's raw still gets
`merged_into:`, so lint's orphan pass doesn't rebuild the trashed page.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))


class MergeSharedRaw(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-253-merge-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "bin").mkdir()
        (self.kb / "bin" / "lib").symlink_to(LIB)
        for d in ("inbox", ".athena"):
            (self.kb / d).mkdir()
        self.wdir = self.kb / "wiki" / "format" / "webpages"
        self.wdir.mkdir(parents=True)

    def raw(self, i):
        import raw_writer
        p = raw_writer.write_raw(vault_root=self.kb, source_type="webpage",
                                 url=f"https://example.org/r{i}", title=f"Raw {i}", body="ok")
        return str(p.relative_to(self.kb))

    def page(self, title, raw_paths):
        import wiki_page
        text = wiki_page.build_wiki_page(title, "s", [], [], "body", "webpage", raw_paths[0],
                                         url="https://example.org/r1")
        if len(raw_paths) > 1:  # an already-merged page: raw_paths list
            head, rest = text.split("\n", 1)
            rp = f'raw_path: "{raw_paths[0]}"\n'
            assert rp in rest
            rest = rest.replace(rp, "raw_paths:\n" + "".join(f'  - "{r}"\n' for r in raw_paths), 1)
            text = head + "\n" + rest
        name = wiki_page._safe_filename(title)
        (self.wdir / f"{name}.md").write_text(text)
        return name

    def merge(self, *names, into=None):
        cmd = [sys.executable, str(LIB / "_merge_body.py"), str(self.kb), *names]
        if into:
            cmd += ["--into", into]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                           env={**os.environ, "HOME": str(self.kb)})
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-1500:])

    def bytes_of(self, rel):
        return (self.kb / rel).read_bytes()

    def test_shared_raw_stays_byte_identical(self):
        shared = self.raw(1)
        before = self.bytes_of(shared)
        a = self.page("Keeper Page", [shared])
        b = self.page("Twin Page", [shared])
        self.merge(a, b)
        self.assertEqual(self.bytes_of(shared), before, "the merged page's own raw was modified")

    def test_shared_raw_in_keepers_raw_paths_list(self):
        shared, other = self.raw(1), self.raw(2)
        before = self.bytes_of(shared)
        a = self.page("Keeper Page", [other, shared])
        b = self.page("Twin Page", [shared])
        self.merge(a, b)
        self.assertEqual(self.bytes_of(shared), before)

    def test_losers_own_raw_is_still_marked(self):
        mine, theirs = self.raw(1), self.raw(2)
        mine_before = self.bytes_of(mine)
        a = self.page("Keeper Page", [mine])
        b = self.page("Loser Page", [theirs])
        self.merge(a, b)
        self.assertEqual(self.bytes_of(mine), mine_before)
        self.assertIn('merged_into: "Keeper Page"', (self.kb / theirs).read_text())

    def test_into_a_new_name_marks_every_raw_once(self):
        # --into a new page: no page survives, so every source raw is a loser's
        # and is marked; a shared raw gets one marker, not two.
        shared = self.raw(1)
        a = self.page("Page A", [shared])
        b = self.page("Page B", [shared])
        self.merge(a, b, into="Combined")
        self.assertEqual((self.kb / shared).read_text().count("merged_into:"), 1)


if __name__ == "__main__":
    unittest.main()
