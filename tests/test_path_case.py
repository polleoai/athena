"""A vault reached by a path that differs only in letter case is the same vault.

Witnessed 2026-12-20: `kb` was run as <home>/Projects/<vault>/bin/kb from a shell
in <home>/projects/<vault> (the disk spells it `projects`). `kb remove` refused,
saying the current directory was inside another Athena vault, naming the same
folder in the other letter case. On macOS (APFS, case-insensitive) both are one directory, but os.path.realpath keeps the case it is given, so comparing
realpath strings sees two. getcwd() returns the disk's case; a path built from
__file__ or typed by the user keeps the caller's.

Rules (paths compare by identity, never by spelling):
  1. kb runs when the cwd and its code root are one vault spelled two ways.
  2. make-vault-launcher refuses a code copy, launcher or python inside the vault
     however the vault is spelled (case is not a way out of the check).
  3. Containment checks (export_data.inside, raw_guard, search/snapshot
     _validate_path, the refresh target) accept a path under the root spelled in
     another case, and still refuse a sibling that only shares a prefix
     (/x/athena-old is not inside /x/athena).

Skipped where the filesystem is case-sensitive: there the two spellings are two
directories and refusing is right.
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
MAKE = ROOT / "scripts" / "make-vault-launcher.py"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))


def _case_world():
    """(lower, upper): one vault, as tmp/projects/athena and tmp/Projects/athena.
    None when the filesystem tells the two spellings apart."""
    base = Path(tempfile.mkdtemp(prefix="athena-case-")).resolve()
    lower = base / "projects" / "athena"
    for d in (".athena", "wiki/topics", "wiki/format/webpages", "raw/webpages/artifacts", "inbox"):
        (lower / d).mkdir(parents=True)
    (lower / "CLAUDE.md").write_text("# a vault\n")
    (lower / "raw/webpages/artifacts/r.md").write_text("---\ntitle: R\n---\nraw\n")
    (lower / "wiki/format/webpages/P.md").write_text(
        '---\ntitle: "P"\nraw_path: "raw/webpages/artifacts/r.md"\n---\nbody\n')
    upper = base / "Projects" / "athena"
    if not upper.exists() or not os.path.samefile(lower, upper):
        shutil.rmtree(base, ignore_errors=True)
        return None
    return base, lower, upper


class CaseWorld(unittest.TestCase):
    def setUp(self):
        w = _case_world()
        if w is None:
            self.skipTest("case-sensitive filesystem: the two spellings are two directories")
        self.base, self.lower, self.upper = w
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)


class KbRunsFromEitherSpelling(CaseWorld):
    def test_refuse_foreign_cwd_accepts_the_same_vault_spelled_otherwise(self):
        import vault_env
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.lower)
        env = os.environ.pop(vault_env.ENV, None)
        self.addCleanup(lambda: env is not None and os.environ.__setitem__(vault_env.ENV, env))
        try:
            vault_env.refuse_foreign_cwd(str(self.upper))
        except SystemExit as e:
            self.fail(f"refused its own vault spelled {self.upper} from cwd {self.lower}: exit {e.code}")

    def test_kb_stats_runs_with_the_launcher_and_cwd_spelled_differently(self):
        shutil.copytree(ROOT / "bin", self.lower / "bin")
        env = {k: v for k, v in os.environ.items() if k not in ("ATHENA_VAULT_ROOT", "KB_ROOT")}
        r = subprocess.run([sys.executable, str(self.upper / "bin" / "kb"), "stats"], capture_output=True,
                           text=True, env=env, cwd=str(self.lower), timeout=120)
        self.assertNotIn("another Athena vault", r.stdout + r.stderr)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_different_vault_is_still_refused(self):
        import vault_env
        other = self.base / "other"
        for d in (".athena", "wiki", "raw"):
            (other / d).mkdir(parents=True)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(other)
        with self.assertRaises(SystemExit):
            vault_env.refuse_foreign_cwd(str(self.upper))


class LauncherRefusesThroughCase(CaseWorld):
    def _make(self, vault, code, out):
        return subprocess.run([sys.executable, str(MAKE), "--vault", str(vault), "--code", str(code),
                               "--out", str(out)], capture_output=True, text=True, timeout=60)

    def test_code_or_launcher_inside_the_vault_is_refused_however_it_is_spelled(self):
        (self.lower / "bin").mkdir()
        (self.lower / "bin" / "kb").write_text("#!/bin/sh\n")
        outdir = Path(tempfile.mkdtemp(prefix="athena-case-out-")).resolve()
        self.addCleanup(shutil.rmtree, outdir, ignore_errors=True)
        for vault, code, out in ((self.upper, self.lower, outdir / "kb"),
                                 (self.upper, ROOT, self.lower / "kb"),
                                 (self.lower, ROOT, self.upper / "bin" / "kb2")):
            with self.subTest(vault=str(vault), code=str(code), out=str(out)):
                r = self._make(vault, code, out)
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("inside the vault", r.stdout + r.stderr)
                self.assertFalse(out.exists())


class ContainmentThroughCase(CaseWorld):
    def test_export_inside(self):
        import export_data
        self.assertTrue(export_data.inside(str(self.lower / "wiki"), str(self.upper)))
        self.assertTrue(export_data.inside(str(self.upper), str(self.lower)), "the root itself is inside")

    def test_raw_guard_accepts_a_raw_spelled_otherwise(self):
        import raw_guard
        got = raw_guard._inside_raw(str(self.upper), str(self.lower / "raw/webpages/artifacts/r.md"))
        self.assertTrue(os.path.samefile(got, self.lower / "raw/webpages/artifacts/r.md"), got)
        self.assertEqual(os.path.relpath(got, os.path.realpath(self.upper)), "raw/webpages/artifacts/r.md",
                         "named under the vault's own spelling, so callers' relpath stays inside")

    def test_strict_refuses_the_root_itself(self):
        import path_identity
        self.assertFalse(path_identity.inside(str(self.lower / "raw"), str(self.upper / "raw"), strict=True))
        self.assertTrue(path_identity.inside(str(self.lower / "raw" / "x.md"), str(self.upper / "raw"), strict=True),
                        "a path not yet on disk is placed by its nearest existing ancestor")
        self.assertFalse(path_identity.inside(str(self.lower / "raw" / ".." / ".." / "x"), str(self.upper / "raw")))

    def test_validate_path(self):
        import search
        import snapshot
        p = str(self.lower / "wiki" / "topics")
        self.assertTrue(search._validate_path(str(self.upper), p))
        # a batch names its files relative to the vault, whichever spelling they came in
        rel = snapshot._rel_in(str(self.upper), p)
        self.assertEqual(rel, os.path.join("wiki", "topics"))
        self.assertTrue(snapshot._validate_path(str(self.upper), rel))
        self.assertFalse(snapshot._validate_path(str(self.upper), p), "never an absolute path")

    def test_refresh_target_spelled_otherwise_is_this_vaults_page(self):
        import wiki_page
        page, err = wiki_page._refresh_target(str(self.upper), "raw/webpages/artifacts/r.md", "", "webpages",
                                              target_path=str(self.lower / "wiki/format/webpages/P.md"))
        self.assertIsNone(err, err)
        self.assertEqual(os.path.relpath(page, self.upper), os.path.join("wiki", "format", "webpages", "P.md"),
                         "named under the vault's spelling: the result's wiki_path is relpath(vault)")

    def test_snapshot_files_a_file_named_through_the_other_spelling_inside_the_batch(self):
        import json
        import snapshot
        batch = snapshot.snapshot_files(str(self.upper), [], [str(self.lower / "wiki/format/webpages/P.md")],
                                        operation="t")
        manifest = json.loads(Path(batch, "manifest.json").read_text())
        self.assertEqual(manifest["modified"], [os.path.join("wiki", "format", "webpages", "P.md")])
        self.assertTrue(Path(batch, "modified", "wiki", "format", "webpages", "P.md").is_file())
        self.assertEqual(sorted(os.listdir(self.lower / ".kb-trash")), [os.path.basename(batch)],
                         "nothing filed outside the batch")

    def test_rename_by_a_path_typed_in_another_case(self):
        import io
        import json
        from contextlib import redirect_stdout
        import cmd_rename
        (self.lower / "bin").symlink_to(ROOT / "bin")
        (self.lower / "wiki/topics/T.md").write_text('---\ntitle: "T"\nrelated:\n  - "[[P]]"\n---\nSee [[P]].\n')
        with redirect_stdout(io.StringIO()):
            cmd_rename.handle(["WIKI/format/webpages/P", "--to", "Q", "--yes"], str(self.upper))
        trash = self.lower / ".kb-trash"
        batch = sorted(p for p in trash.iterdir() if p.is_dir())[-1]
        m = json.loads((batch / "manifest.json").read_text())
        everything = m["deleted"] + m["modified"] + m["created"]
        self.assertFalse([r for r in everything if r.startswith("WIKI")], m)
        self.assertNotIn(os.path.join("wiki", "format", "webpages", "P.md"), m["modified"],
                         "the renamed page is deleted, not also listed as modified")


class ZeroInodes(unittest.TestCase):
    """Filesystems reporting st_ino 0 must not make every path 'inside' (review 12-20)."""

    def test_inside_falls_back_to_the_path_when_inodes_are_zero(self):
        from unittest import mock
        import path_identity
        base = Path(tempfile.mkdtemp(prefix="athena-ino0-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        (base / "root").mkdir()
        (base / "other").mkdir()
        real_stat = os.stat

        def zero(p, *a, **k):
            st = real_stat(p, *a, **k)
            return os.stat_result((st.st_mode, 0, st.st_dev, st.st_nlink, st.st_uid, st.st_gid, st.st_size,
                                   int(st.st_atime), int(st.st_mtime), int(st.st_ctime)))
        with mock.patch.object(path_identity.os, "stat", zero):
            self.assertFalse(path_identity.inside(str(base / "other" / "x"), str(base / "root")))
            self.assertTrue(path_identity.inside(str(base / "root" / "x"), str(base / "root")))


class PrefixIsNotContainment(unittest.TestCase):
    """A sibling that shares a prefix is outside (fail-open guard)."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="athena-prefix-")).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        for d in ("athena/raw", "athena-old/raw/x"):
            (self.base / d).mkdir(parents=True)
        (self.base / "athena-old/raw/x/r.md").write_text("x")

    def test_every_containment_check_refuses_a_prefix_sibling(self):
        import export_data
        import raw_guard
        import search
        import snapshot
        root, sib = str(self.base / "athena"), str(self.base / "athena-old" / "raw" / "x")
        self.assertFalse(export_data.inside(sib, root))
        self.assertFalse(search._validate_path(root, sib))
        self.assertIsNone(snapshot._rel_in(root, sib))
        self.assertFalse(snapshot._validate_path(root, os.path.relpath(sib, root)))
        with self.assertRaises(ValueError):
            raw_guard._inside_raw(root, str(self.base / "athena-old/raw/x/r.md"))


if __name__ == "__main__":
    unittest.main()
