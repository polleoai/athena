"""One `kb undo` restores everything a `kb remove` or `kb ungroup` changed.

Witnessed 2026-12-20: `kb delete` of a page printed "Cleaned
references in 2 files", but its trash batch said `"modified": []`. The two topic
pages' links were edited and never copied, so `kb undo` (which says it restores
the operation) would bring the page back with its links still gone.

`kb ungroup` (hub deleted) wrote two batches: the children's edits, then the
hub's trash. One `kb undo` restored only the hub.

Rules:
  1. kb remove's batch lists, and holds pre-edit copies of, every page whose
     references it cleans (and index.md when it rewrites the count).
  2. After kb remove, one kb undo restores the page, its raw and each cleaned
     page byte for byte.
  3. kb ungroup with the hub deleted writes one batch; one kb undo restores the
     hub and every page it edited.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
for p in (LIB, ROOT / "server"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import cmd_remove  # type: ignore  # noqa: E402
import cmd_ungroup  # type: ignore  # noqa: E402
import snapshot  # type: ignore  # noqa: E402


def _page(title, related=(), body="body\n", raw=None):
    rel = "".join(f'  - "[[{r}]]"\n' for r in related)
    rawl = f'raw_path: "{raw}"\n' if raw else ""
    return (f'---\ntitle: "{title}"\nsource_type: "webpage"\n{rawl}url: "https://example.com/{title}"\n'
            f'date_added: 2026-12-20\nlast_updated: 2026-12-20\nrelated:\n{rel}summary: "s"\n---\n{body}')


class _Vault(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kb-undo-links-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "bin").symlink_to(ROOT / "bin")
        for d in ("wiki/format/webpages", "wiki/topics", "raw/webpages/artifacts", "inbox", ".athena"):
            (self.tmp / d).mkdir(parents=True, exist_ok=True)
        (self.tmp / "index.md").write_text("# Index\n\n> 1 sources · 3 wiki pages\n", encoding="utf-8")

    def write(self, rel, text):
        (self.tmp / rel).write_text(text, encoding="utf-8")

    def snap(self):
        return {str(p.relative_to(self.tmp)): p.read_bytes() for p in sorted(self.tmp.rglob("*"))
                if p.is_file() and ".kb-trash" not in p.parts and "bin" not in p.parts[:1]
                and ".athena" not in p.parts}

    def last_manifest(self):
        batches = [p for _n, p in snapshot._ordered_batches(str(self.tmp / ".kb-trash"))]
        return json.loads(Path(batches[-1], "manifest.json").read_text()), len(batches)


class RemoveUndo(_Vault):
    def setUp(self):
        super().setUp()
        self.raw = "raw/webpages/artifacts/a.md"
        self.write(self.raw, '---\ntitle: "A"\n---\nraw\n')
        self.write("wiki/format/webpages/A.md", _page("A", related=["T1"], raw=self.raw,
                                                      body="Self link [[A]] stays with the page.\n"))
        self.write("wiki/topics/T1.md", _page("T1", related=["A"], body="See [[A]] for more.\n| [[A]] | row |\n"))
        self.write("wiki/topics/T2.md", _page("T2", body="Mentions [[A]] inline.\n"))

    def remove(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cmd_remove.handle(["A", "--with-raw", "--yes"], str(self.tmp))
        self.assertEqual(rc or 0, 0, out.getvalue())
        return out.getvalue()

    def test_batch_lists_every_cleaned_page(self):
        out = self.remove()
        self.assertIn("Cleaned references in 2 files", out)
        manifest, _n = self.last_manifest()
        self.assertIn("wiki/topics/T1.md", manifest["modified"])
        self.assertIn("wiki/topics/T2.md", manifest["modified"])

    def test_one_undo_restores_page_raw_and_links(self):
        before = self.snap()
        self.remove()
        self.assertNotIn("[[A]]", (self.tmp / "wiki/topics/T1.md").read_text())
        self.assertFalse((self.tmp / "wiki/format/webpages/A.md").exists(), "the removed page is not rewritten back")
        ok, msg = snapshot.restore_last(str(self.tmp))
        self.assertTrue(ok, msg)
        after = self.snap()
        after.pop("inbox/url-resolved.tsv", None)  # the removed/captured rows are url_status's to append
        before.pop("inbox/url-resolved.tsv", None)
        self.assertEqual(sorted(after), sorted(before))
        for rel in before:
            self.assertEqual(after[rel], before[rel], f"{rel} differs after one undo")


class UngroupUndo(_Vault):
    def setUp(self):
        super().setUp()
        self.write("wiki/topics/Hub.md", _page("Hub", body="| Page | Note |\n|---|---|\n| [[C1]] | one |\n"))
        self.write("wiki/format/webpages/C1.md", _page("C1", related=["Hub"], body="Part of [[Hub]].\n"))
        self.write("wiki/format/webpages/O.md", _page("O", body="Also see [[Hub]].\n"))

    def test_one_undo_restores_hub_and_children(self):
        before = self.snap()
        rc = cmd_ungroup.handle(["Hub", "--yes"], str(self.tmp))
        self.assertEqual(rc or 0, 0)
        self.assertFalse((self.tmp / "wiki/topics/Hub.md").exists(), "--yes deletes the hub")
        _m, n = self.last_manifest()
        self.assertEqual(n, 1, "one operation, one undo batch")
        ok, msg = snapshot.restore_last(str(self.tmp))
        self.assertTrue(ok, msg)
        after = self.snap()
        for rel in before:
            self.assertIn(rel, after, f"{rel} missing after one undo")
            self.assertEqual(after[rel], before[rel], f"{rel} differs after one undo")


class MoveMergeUndo(_Vault):
    """kb move and kb merge rewrite index.md's count too: one undo restores it."""

    def setUp(self):
        super().setUp()
        self.write("wiki/topics/H2.md", _page("H2", body="| Page | Note |\n|---|---|\n"))
        self.write("wiki/format/webpages/P1.md", _page("P1", body="one\n"))
        self.write("wiki/format/webpages/P2.md", _page("P2", body="two\n"))

    def _undo_restores(self, handle, argv):
        before = self.snap()
        rc = handle(argv, str(self.tmp))
        self.assertEqual(rc or 0, 0)
        ok, msg = snapshot.restore_last(str(self.tmp))
        self.assertTrue(ok, msg)
        after = self.snap()
        after.pop("inbox/url-resolved.tsv", None)
        before.pop("inbox/url-resolved.tsv", None)
        self.assertEqual(sorted(after), sorted(before), "a page the command created is gone after undo")
        for rel in before:
            self.assertEqual(after.get(rel), before[rel], f"{rel} differs after one undo")

    def test_merge_into_an_existing_source_with_an_alias_link(self):
        # review 12-20: the surviving page and an alias-only link weren't snapshotted.
        import cmd_merge  # type: ignore
        self.write("wiki/topics/T.md", _page("T", body="See [[P2|the second]].\n"))
        self._undo_restores(cmd_merge.handle, ["P1", "P2", "--into", "P1", "--yes"])

    def test_move(self):
        import cmd_move  # type: ignore
        self._undo_restores(cmd_move.handle, ["P1", "--into", "H2"])

    def test_merge(self):
        import cmd_merge  # type: ignore
        self._undo_restores(cmd_merge.handle, ["P1", "P2", "--into", "P12", "--yes"])


class AuditAndOutsideLinks(_Vault):
    def test_ungroup_logs_the_hub_trash(self):
        self.write("wiki/topics/Hub.md", _page("Hub", body="| Page | Note |\n|---|---|\n| [[C1]] | one |\n"))
        self.write("wiki/format/webpages/C1.md", _page("C1", related=["Hub"]))
        cmd_ungroup.handle(["Hub", "--yes"], str(self.tmp))
        lines = [json.loads(l) for l in (self.tmp / ".athena/audit.jsonl").read_text().splitlines() if l.strip()]
        self.assertGreaterEqual(sum(1 for e in lines if e.get("tool") == "kb ungroup"), 2,
                                "the hub's move to trash is its own audit entry (#180)")

    def test_remove_skips_a_page_linked_in_from_outside_the_vault(self):
        # review 12-20: a referencing page behind a link out of the vault made the
        # snapshot raise before anything was removed.
        elsewhere = Path(tempfile.mkdtemp(prefix="kb-undo-out-")).resolve()
        self.addCleanup(shutil.rmtree, elsewhere, ignore_errors=True)
        (elsewhere / "T.md").write_text(_page("T", body="See [[A]].\n"), encoding="utf-8")
        (self.tmp / "wiki" / "shared").symlink_to(elsewhere)
        self.write("wiki/format/webpages/A.md", _page("A"))
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cmd_remove.handle(["A", "--yes"], str(self.tmp))
        self.assertEqual(rc or 0, 0, out.getvalue())
        self.assertFalse((self.tmp / "wiki/format/webpages/A.md").exists())
        self.assertIn("[[A]]", (elsewhere / "T.md").read_text(), "nothing outside the vault is written")
        self.assertIn("outside the vault", out.getvalue())


if __name__ == "__main__":
    unittest.main()
