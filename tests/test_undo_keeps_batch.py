"""athena-29: kb undo keeps the batch it restored from, so a restore can be proven.

12-03: the #53 backfill was undone (367 pages), and PGM asked for proof, page
by page, that each restored page equals its pre-run bytes. It could not be
given: restore_last copied the pages back and then rmtree'd the batch, the only
other copy. Undo now sets the batch aside under .kb-trash/.undone/ instead.

Invariants:
  * after kb undo, .kb-trash/.undone/<batch>/ holds the batch, its manifest
    marked undone_at, and every restored page equals its copy there byte for byte;
  * an undone batch is never restored again, and kb trash does not list it;
  * purge removes undone batches past the same age as any other.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
import snapshot  # noqa: E402


class UndoKeepsBatch(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-29-undo-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / ".athena").mkdir()
        (self.kb / "wiki").mkdir()
        self.a, self.b = self.kb / "wiki" / "A.md", self.kb / "wiki" / "B.md"
        self.a.write_bytes(b"A before\n")
        self.b.write_bytes(b"B before\n")

    def edit_and_undo(self):
        batch = snapshot.snapshot_files(str(self.kb), [], [str(self.a), str(self.b)], operation="lint-contents",
                                        description="test")
        self.a.write_bytes(b"A after\n")
        self.b.write_bytes(b"B after\n")
        ok, msg = snapshot.restore_last(str(self.kb))
        self.assertTrue(ok, msg)
        return Path(batch).name

    def test_the_batch_is_kept_and_proves_the_restore(self):
        name = self.edit_and_undo()
        kept = self.kb / ".kb-trash" / ".undone" / name
        self.assertTrue(kept.is_dir())
        manifest = json.loads((kept / "manifest.json").read_text())
        self.assertIn("undone_at", manifest)
        for rel in manifest["modified"]:
            self.assertEqual((self.kb / rel).read_bytes(), (kept / "modified" / rel).read_bytes(), rel)
        self.assertEqual(self.a.read_bytes(), b"A before\n")

    def test_an_undone_batch_is_not_restored_again_or_listed(self):
        self.edit_and_undo()
        self.a.write_bytes(b"A edited by hand\n")
        ok, _msg = snapshot.restore_last(str(self.kb))
        self.assertFalse(ok)
        self.assertEqual(self.a.read_bytes(), b"A edited by hand\n")
        self.assertEqual(snapshot.list_trash(str(self.kb)), [])

    def test_purge_removes_old_undone_batches(self):
        name = self.edit_and_undo()
        kept = self.kb / ".kb-trash" / ".undone" / name
        m = json.loads((kept / "manifest.json").read_text())
        m["undone_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 40 * 86400))
        (kept / "manifest.json").write_text(json.dumps(m))
        snapshot.purge_old(str(self.kb), days=30)
        self.assertFalse(kept.exists())


    def test_purge_never_follows_a_symlink_or_deletes_what_it_cannot_date(self):
        outside = Path(tempfile.mkdtemp(prefix="athena-29-outside-"))
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        (outside / "precious.txt").write_text("keep")
        trash = self.kb / ".kb-trash"
        trash.mkdir(exist_ok=True)
        # .undone itself a symlink to a directory outside the vault
        (trash / ".undone").symlink_to(outside, target_is_directory=True)
        os.utime(outside, (0, 0))
        snapshot.purge_old(str(self.kb), days=30)
        self.assertTrue((outside / "precious.txt").exists(), "a symlinked .undone is never purged through")
        (trash / ".undone").unlink()
        # an entry that is a symlink, one with a non-batch name, one with no manifest
        undone = trash / ".undone"
        undone.mkdir()
        (undone / "20200101_000000_000_x").symlink_to(outside, target_is_directory=True)
        (undone / "not-a-batch").mkdir()
        (undone / "20200101_000000_001_y").mkdir()
        for p_ in undone.iterdir():
            if not p_.is_symlink():
                os.utime(p_, (0, 0))
        snapshot.purge_old(str(self.kb), days=30)
        self.assertTrue((outside / "precious.txt").exists())
        self.assertTrue((undone / "not-a-batch").exists(), "not a batch name: left alone")
        self.assertTrue((undone / "20200101_000000_001_y").exists(), "no manifest to date it by: left alone")


    def test_restored_deleted_files_keep_their_copy_too(self):
        c = self.kb / "wiki" / "C.md"
        c.write_bytes(b"C original\n")
        batch = snapshot.snapshot_files(str(self.kb), [str(c)], [], operation="remove", description="t")
        self.assertFalse(c.exists())
        ok, msg = snapshot.restore_last(str(self.kb))
        self.assertTrue(ok, msg)
        kept = self.kb / ".kb-trash" / ".undone" / Path(batch).name / "deleted" / "wiki" / "C.md"
        self.assertEqual(c.read_bytes(), b"C original\n")
        self.assertEqual(kept.read_bytes(), c.read_bytes())

    def test_purge_survives_a_manifest_that_is_not_a_dict(self):
        trash = self.kb / ".kb-trash" / ".undone" / "20200101_000000_002_z"
        trash.mkdir(parents=True)
        (trash / "manifest.json").write_text("[1, 2]")
        snapshot.purge_old(str(self.kb), days=30)
        self.assertTrue(trash.exists())


    def test_a_partly_restored_plugin_bundle_is_not_restored_again(self):
        out = Path(tempfile.mkdtemp(prefix="athena-29-out-"))
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        bundle = self.kb / ".kb-trash" / "20261204T010000_kb-remove"
        (bundle / "wiki").mkdir(parents=True)
        (bundle / "wiki" / "D.md").write_text("D original")
        (bundle / "x").mkdir()
        (bundle / "x" / "b.md").write_text("b")
        (self.kb / "x").symlink_to(out, target_is_directory=True)  # escapes the vault: skipped
        ok, msg = snapshot.restore_last(str(self.kb))
        d = self.kb / "wiki" / "D.md"
        self.assertEqual(d.read_text(), "D original", msg)
        d.write_text("D edited since")
        snapshot.restore_last(str(self.kb))
        self.assertEqual(d.read_text(), "D edited since", "a second undo never restores the same file again")
        self.assertTrue((bundle / "x" / "b.md").exists(), "the skipped file stays in the trash, restorable")

    def test_a_symlink_restored_over_an_existing_file(self):
        target = self.kb / "wiki" / "A.md"
        link = self.kb / "wiki" / "L.md"
        link.symlink_to(target)
        batch = snapshot.snapshot_files(str(self.kb), [str(link)], [], operation="remove", description="t")
        link.write_text("a file now in its place")
        ok, msg = snapshot.restore_last(str(self.kb))
        self.assertTrue(ok, msg)
        self.assertTrue(link.is_symlink(), "restored as it was")
        self.assertTrue((self.kb / ".kb-trash" / ".undone" / Path(batch).name).is_dir(), "the undo completed")


if __name__ == "__main__":
    unittest.main()
