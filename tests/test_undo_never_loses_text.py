"""kb undo never destroys text it hasn't copied first (security review of 1.10.0).

2026-12-23: remove Alpha, write a week of notes in a topic page that linked to it,
undo: the topic page went back to its pre-remove copy and the notes existed nowhere,
not even in .kb-trash. Same for notes written in a merged page (undo deletes it) and
a renamed one. And `kb refresh-wiki` said "Restore: kb undo" while its snapshot had a
name and shape undo can't see, so undo reversed an older operation instead.

Rules, for every operation undo can reverse (remove, merge, rename, refresh):
  1. Whatever a page holds when undo runs is, after it, either still in the page or
     in a copy under .kb-trash/.undone/. Undo names the pages edited since.
  2. Text written before the operation comes back exactly.
  3. If a copy can't be made, undo refuses and the vault is byte for byte as it was.
     If the restore itself fails half way, everything is put back.
  4. Two undos in a row lose nothing either.
  5. After a refresh, undo restores that page, not an older operation; a refresh
     whose snapshot fails leaves the page alone.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import snapshot  # noqa: E402

LATER = "NOTES WRITTEN AFTER THE OPERATION"
EARLIER = "NOTES WRITTEN BEFORE THE OPERATION"
WP = "wiki/format/webpages"


def _page(title, body="", raw=None, typ="webpage"):
    rawl = f'raw_path: "{raw}"\n' if raw else ""
    return (f'---\ntitle: "{title}"\nsource_type: "{typ}"\n{rawl}url: "https://example.com/{title}"\n'
            f'date_added: 2026-12-20\nlast_updated: 2026-12-20\ntags: ["test"]\nrelated: []\nsummary: "About {title}."\n---\n'
            f"# {title}\n\n**Source:** https://example.com/{title}\n\n{body}\n")


class _Vault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="kb-undo-text-")).resolve()
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        for d in (WP, "wiki/topics", "raw/webpages/artifacts", "inbox", ".athena"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        (self.kb / "index.md").write_text("# Index\n\n> 2 sources · 3 wiki pages\n")
        (self.kb / "inbox/url-resolved.tsv").write_text("")
        for n in ("Alpha", "Beta"):
            raw = f"raw/webpages/artifacts/{n.lower()}.md"
            text = "\n\n".join([f"{n} explains how release pipelines ship faster when they are observable."] * 4)
            (self.kb / raw).write_text(f'---\ntitle: "{n}"\nsource: "https://example.com/{n}"\n---\n\n# {n}\n\n{text}\n')
            (self.kb / WP / f"{n}.md").write_text(_page(n, f"{EARLIER} in {n}", raw))
        self.hub = self.kb / "wiki/topics/Hub.md"
        self.hub.write_text(_page("Hub", f"{EARLIER} in Hub\n\n- [[Alpha]]\n- [[Beta]]", typ="topic"))

    def kb_(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        env.update(ATHENA_VAULT_ROOT=str(self.kb), PYTHONDONTWRITEBYTECODE="1", ATHENA_SKIP_SYNTH="1")
        r = subprocess.run([sys.executable, str(ROOT / "bin/kb"), *args], cwd=self.kb, env=env, text=True,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def ok(self, *args):
        rc, out = self.kb_(*args)
        self.assertEqual(rc, 0, out)
        return out

    def add(self, path, text=LATER):
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n{text}\n")

    def snap(self):
        """The vault's own files (links by their target), without the trash and logs."""
        out = {}
        for p in sorted(self.kb.rglob("*")):
            rel = p.relative_to(self.kb)
            if rel.parts[0] in (".kb-trash", ".athena") or (p.is_dir() and not p.is_symlink()):
                continue
            out[str(rel)] = os.readlink(p) if p.is_symlink() else p.read_bytes()
        return out

    def where(self, text):
        return sorted(str(p.relative_to(self.kb)) for p in self.kb.rglob("*.md")
                      if p.is_file() and text in p.read_text(encoding="utf-8", errors="replace"))

    def kept(self, text, msg=""):
        hits = self.where(text)
        self.assertTrue(hits, f"{text!r} exists nowhere after undo. {msg}")
        return hits


class EditsSinceTheOperation(_Vault):
    def test_remove(self):
        before = self.snap()
        self.ok("remove", "Alpha", "--yes")
        self.add(self.hub)
        out = self.ok("undo", "--yes")
        self.assertTrue(all(h.startswith(".kb-trash/.undone/") for h in self.kept(LATER, out)))
        self.assertIn("wiki/topics/Hub.md", out, "undo names the page it replaced")
        self.assertIn(".kb-trash/.undone/", out, "and says where the copy is")
        after = self.snap()
        after.pop("inbox/url-resolved.tsv"), before.pop("inbox/url-resolved.tsv")
        self.assertEqual(after, before)

    def test_merge_into_a_new_page(self):
        self.ok("merge", "Alpha", "Beta", "--into", "Gamma", "--yes")
        g = next(self.kb.glob("wiki/**/Gamma.md"))
        self.add(g)
        out = self.ok("undo", "--yes")
        self.assertFalse(g.exists())
        self.kept(LATER, out)
        self.assertIn("Gamma.md", out)
        self.assertIn(f"{EARLIER} in Alpha", (self.kb / WP / "Alpha.md").read_text())

    def test_merge_into_a_source(self):
        self.ok("merge", "Alpha", "Beta", "--into", "Alpha", "--yes")
        a = next(self.kb.glob("wiki/**/Alpha.md"))
        self.add(a)
        self.kept(LATER, self.ok("undo", "--yes"))
        self.assertIn(f"{EARLIER} in Alpha", (self.kb / WP / "Alpha.md").read_text())
        self.assertTrue((self.kb / WP / "Beta.md").exists())

    def test_rename(self):
        self.ok("rename", "Alpha", "--to", "Omega", "--yes")
        self.add(self.kb / WP / "Omega.md")
        self.add(self.hub, LATER + " hub")
        out = self.ok("undo", "--yes")
        self.kept(LATER, out)
        self.kept(LATER + " hub", out)
        self.assertFalse((self.kb / WP / "Omega.md").exists())
        self.assertIn(f"{EARLIER} in Alpha", (self.kb / WP / "Alpha.md").read_text())

    def test_rename_by_letter_case_only(self):
        self.ok("rename", "Alpha", "--to", "ALPHA", "--yes")
        self.add(next(p for p in (self.kb / WP).iterdir() if p.name == "ALPHA.md"))
        out = self.ok("undo", "--yes")
        self.kept(LATER, out)
        self.assertIn("Alpha.md", [p.name for p in (self.kb / WP).iterdir()], out)
        self.assertIn(f"{EARLIER} in Alpha", (self.kb / WP / "Alpha.md").read_text())

    def test_refresh(self):
        page = self.kb / WP / "Alpha.md"
        before = page.read_bytes()
        self.ok("remove", "Beta", "--yes")  # an older operation undo must not touch
        self.ok("refresh-wiki", "Alpha", "--regen", "--yes")
        self.assertNotEqual(page.read_bytes(), before)
        self.add(page)
        out = self.ok("undo", "--yes")
        self.assertEqual(page.read_bytes(), before, out)
        self.assertFalse((self.kb / WP / "Beta.md").exists(), "undo reversed the older remove instead")
        self.kept(LATER, out)

    def test_nothing_edited_since_says_nothing_extra(self):
        self.ok("remove", "Alpha", "--yes")
        self.assertNotIn(".undone", self.ok("undo", "--yes"))


class TwoUndosInARow(_Vault):
    def test_two_removes(self):
        before = self.snap()
        self.ok("remove", "Alpha", "--yes")
        self.add(self.hub, "FIRST LATER NOTE")
        self.ok("remove", "Beta", "--yes")
        self.add(self.hub, "SECOND LATER NOTE")
        self.ok("undo", "--yes")
        self.assertIn("FIRST LATER NOTE", self.hub.read_text(), "Beta's undo keeps what was there before it")
        self.kept("SECOND LATER NOTE")
        self.add(self.hub, "THIRD LATER NOTE")
        self.ok("undo", "--yes")
        for t in ("FIRST LATER NOTE", "SECOND LATER NOTE", "THIRD LATER NOTE"):
            self.kept(t)
        after = self.snap()
        after.pop("inbox/url-resolved.tsv"), before.pop("inbox/url-resolved.tsv")
        self.assertEqual(after, before)

    def test_rename_then_refresh(self):
        self.ok("rename", "Alpha", "--to", "Omega", "--yes")
        self.ok("refresh-wiki", "Omega", "--regen", "--yes")
        self.add(self.kb / WP / "Omega.md")
        self.ok("undo", "--yes")
        self.assertIn(EARLIER, (self.kb / WP / "Omega.md").read_text())
        self.ok("undo", "--yes")
        self.assertIn(EARLIER, (self.kb / WP / "Alpha.md").read_text())
        self.kept(LATER)


class ACopyThatFails(_Vault):
    def _after_ops(self):
        yield "remove", ("remove", "Alpha", "--yes"), lambda: self.hub
        yield "merge", ("merge", "Alpha", "Beta", "--into", "Gamma", "--yes"), lambda: next(self.kb.glob("wiki/**/Gamma.md"))
        yield "rename", ("rename", "Alpha", "--to", "Omega", "--yes"), lambda: self.kb / WP / "Omega.md"
        yield "refresh", ("refresh-wiki", "Alpha", "--regen", "--yes"), lambda: self.kb / WP / "Alpha.md"

    def test_undo_refuses_and_changes_nothing(self):
        for name, args, page in self._after_ops():
            with self.subTest(op=name):
                self.setUp()
                self.ok(*args)
                p = page()
                self.add(p)
                before = self.snap()
                real = snapshot._copy_one

                def broken(src, dest):
                    if os.path.samefile(src, p):
                        raise OSError(28, "No space left on device")
                    return real(src, dest)
                with mock.patch.object(snapshot, "_copy_one", broken):
                    ok, msg = snapshot.restore_last(str(self.kb))
                self.assertFalse(ok, msg)
                self.assertIn("nothing was changed", msg.lower())
                self.assertEqual(self.snap(), before)
                self.assertEqual(self.where(LATER), [str(p.relative_to(self.kb))], "no half-made copy is left")
                ok, msg = snapshot.restore_last(str(self.kb))  # the batch is still there to undo
                self.assertTrue(ok, msg)
                self.kept(LATER)

    def test_a_short_copy_is_a_failed_copy(self):
        self.ok("remove", "Alpha", "--yes")
        self.add(self.hub)
        before = self.snap()

        def short(src, dest):
            Path(dest).write_bytes(Path(src).read_bytes()[:10])
        with mock.patch.object(snapshot, "_copy_one", short):
            ok, msg = snapshot.restore_last(str(self.kb))
        self.assertFalse(ok, msg)
        self.assertEqual(self.snap(), before)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs file permissions")
    def test_a_page_undo_cannot_read(self):
        self.ok("remove", "Alpha", "--yes")
        before = self.snap()
        os.chmod(self.hub, 0)
        try:
            rc, out = self.kb_("undo", "--yes")
        finally:
            os.chmod(self.hub, 0o644)
        self.assertNotEqual(rc, 0, "a refused undo is not a success: " + out)
        self.assertEqual(self.snap(), before)

    def test_a_restore_that_fails_half_way_is_put_back(self):
        for name, args, page in self._after_ops():
            with self.subTest(op=name):
                self.setUp()
                self.ok(*args)
                self.add(page())
                before = self.snap()
                real, calls = snapshot._put_back, []

                def second_fails(kb_root, src, dest):
                    calls.append(dest)
                    if len(calls) == (1 if name == "refresh" else 2):
                        raise OSError(28, "No space left on device")
                    return real(kb_root, src, dest)
                with mock.patch.object(snapshot, "_put_back", second_fails):
                    ok, msg = snapshot.restore_last(str(self.kb))
                self.assertFalse(ok, msg)
                self.assertEqual(self.snap(), before, msg)


class RefreshSnapshot(_Vault):
    def test_a_refresh_that_cannot_snapshot_leaves_the_page(self):
        import wiki_page as wp
        page = self.kb / WP / "Alpha.md"
        before = page.read_bytes()
        with mock.patch.object(snapshot, "snapshot_files", side_effect=OSError(28, "No space left on device")):
            r = wp.create_wiki_page(vault_path=str(self.kb), raw_path="raw/webpages/artifacts/alpha.md",
                                    url="https://example.com/Alpha", llm_result=None, hint_title="Alpha",
                                    source="refresh-wiki", overwrite=True, target_path=str(page), regen=True)
        self.assertEqual(r["status"], "failed", r)
        self.assertEqual(page.read_bytes(), before)

    def test_undo_mentions_a_refresh_from_an_older_version(self):
        """1.9.0 left <time>_refresh_wiki/ folders that undo can't restore: never pass over a newer one in silence."""
        self.ok("remove", "Alpha", "--yes")
        old = self.kb / ".kb-trash" / "29991231_235959_refresh_wiki"
        old.mkdir()
        (old / "Beta.md").write_text("the page before a 1.9.0 refresh")
        out = self.ok("undo", "--yes")
        self.assertIn("29991231_235959_refresh_wiki", out)


class HostileManifest(_Vault):
    def test_a_batch_cannot_name_the_vault_itself(self):
        b = Path(snapshot.snapshot_files(str(self.kb), [], [str(self.hub)], operation="remove", description="t"))
        m = json.loads((b / "manifest.json").read_text())
        before = self.snap()
        for rel in (".", "", "wiki/..", ".kb-trash", ".kb-trash/.undone", "wiki/../wiki/topics/Hub.md", str(self.hub), 7):
            m.update(created=[rel], deleted=[], modified=[])
            (b / "manifest.json").write_text(json.dumps(m))
            snapshot.restore_last(str(self.kb))
            self.assertEqual(self.snap(), before, rel)
            und = self.kb / ".kb-trash/.undone" / b.name
            if und.exists():
                shutil.move(str(und), str(b))


class OddBatches(_Vault):
    def test_a_page_that_is_a_link_inside_the_vault_comes_back(self):
        notes = self.kb / "notes"
        notes.mkdir()
        (notes / "L.md").write_text((self.kb / WP / "Alpha.md").read_text().replace("Alpha", "Linky"))
        link = self.kb / WP / "Linky.md"
        link.symlink_to(Path("../../../notes/L.md"))
        self.ok("remove", "Linky", "--yes")
        self.assertFalse(link.is_symlink())
        self.ok("undo", "--yes")
        self.assertEqual((link.is_symlink(), os.readlink(link)), (True, "../../../notes/L.md"))

    def test_undo_says_which_file_the_batch_does_not_hold(self):
        self.ok("remove", "Alpha", "--yes")
        batch = max(p for p in (self.kb / ".kb-trash").iterdir() if p.name != ".undone")
        next(batch.glob("deleted/**/Alpha.md")).unlink()
        self.assertRegex(self.ok("undo", "--yes"), r"Alpha\.md \(not in the trash")

    def test_a_manifest_that_is_not_one_is_passed_over(self):
        self.ok("remove", "Alpha", "--yes")
        for text in ("[]", '"x"', "5", "{", '{"status": "complete", "deleted": 5}',
                     '{"status": "complete", "deleted": ["a\\u0000b"], "created": [{}], "modified": "wiki"}'):
            with self.subTest(manifest=text):
                bad = self.kb / ".kb-trash" / "29991231_235959_000_remove"
                bad.mkdir()
                (bad / "manifest.json").write_text(text)
                before = self.snap()
                _rc, out = self.kb_("undo", "--yes")
                self.assertNotIn("Traceback", out)
                if text.startswith('{"'):  # a batch with nothing usable in it: undone, and nothing changed
                    self.assertEqual(self.snap(), before)
                else:
                    self.assertIn("29991231_235959_000_remove", out)
                    self.assertTrue((self.kb / WP / "Alpha.md").exists(), "the operation before it is undone")
                    self.ok("remove", "Alpha", "--yes")
                shutil.rmtree(bad, ignore_errors=True)


class HostileTrash(_Vault):
    """A trash folder that came with someone else's vault (commit review, 12-23)."""

    def setUp(self):
        super().setUp()
        self.out = Path(tempfile.mkdtemp(prefix="kb-undo-out-")).resolve()
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)
        (self.out / "Hub.md").write_text("outside, untouched")

    def batch(self, **manifest):
        b = self.kb / ".kb-trash" / "29991231_235959_000_remove"
        b.mkdir(parents=True)
        m = {"timestamp": "2999-12-31 23:59:59", "operation": "remove", "description": "x", "deleted": [], "modified": [],
             "created": [], "status": "complete", **manifest}
        (b / "manifest.json").write_text(json.dumps(m))
        return b

    def undo(self):
        r = snapshot.restore_last(str(self.kb))
        self.assertEqual({p.name: p.read_text() for p in self.out.iterdir()}, {"Hub.md": "outside, untouched"}, r)
        return r

    def test_a_restored_link_is_not_a_way_out(self):
        # "wiki/sub" is restored as a link out; the next entry goes through it, fails, and the rollback deleted there
        b = self.batch(deleted=["wiki/sub", "wiki/sub/Hub.md"])
        (b / "deleted/wiki").mkdir(parents=True)
        (b / "deleted/wiki/sub").symlink_to(self.out, target_is_directory=True)
        before = self.snap()
        ok, msg = self.undo()
        self.assertFalse(ok, msg)
        self.assertEqual(self.snap(), before)

    def test_the_rollback_does_not_delete_through_a_restored_link(self):
        b = self.batch(deleted=["wiki/sub"], modified=["wiki/sub/Hub.md"])
        (b / "deleted/wiki").mkdir(parents=True)
        (b / "deleted/wiki/sub").symlink_to(self.out, target_is_directory=True)
        (b / "modified/wiki/sub").mkdir(parents=True)
        (b / "modified/wiki/sub/Hub.md").write_text("planted")
        before = self.snap()
        ok, msg = self.undo()
        self.assertFalse(ok, msg)
        self.assertEqual(self.snap(), before)

    def test_a_batch_that_is_read_through_a_link(self):
        b = self.batch(modified=["wiki/topics/Hub.md"])
        (b / "modified/wiki").mkdir(parents=True)
        (b / "modified/wiki/topics").symlink_to(self.out, target_is_directory=True)
        before = self.snap()
        ok, msg = self.undo()
        self.assertFalse(ok, msg)
        self.assertEqual(self.snap(), before)

    def test_purge_never_leaves_the_vault(self):
        old = self.out / "20200101_000000_000_remove"
        old.mkdir()
        (old / "manifest.json").write_text(json.dumps({"timestamp": "2020-01-01 00:00:00"}))
        (self.kb / ".kb-trash").symlink_to(self.out, target_is_directory=True)
        snapshot.purge_old(str(self.kb), days=30)
        self.assertTrue(old.exists())
        (self.kb / ".kb-trash").unlink()
        (self.kb / ".kb-trash").mkdir()
        (self.kb / ".kb-trash" / old.name).symlink_to(old, target_is_directory=True)
        snapshot.purge_old(str(self.kb), days=30)
        self.assertTrue(old.exists())


if __name__ == "__main__":
    unittest.main()
