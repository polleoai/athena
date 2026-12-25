"""One planted file per kind of path a vault can hold.

prebook-scans: bin/ server/
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_vault_writes import MARK, ROOT, WP, Vault, _page  # noqa: E402


class Planted(Vault):
    """One planted file per kind of path a vault can hold."""

    def ends_well(self, r, outside, tree_too=True):
        self.assertNotIn("Traceback", r.stderr, r.stderr[-1200:])
        self.assertEqual(self.outside(), outside, "a file outside the vault changed")
        self.assertNotIn(MARK, r.stdout + r.stderr)
        if tree_too:
            for at, data in self.tree().items():
                self.assertNotIn(MARK.encode(), data, at)

    def secret(self, name="private.md"):
        (self.out / name).write_text(_page("Private pipelines", f"{MARK} pipelines " * 30).replace("Private pipelines", f"Alpha {MARK}"))  # the words searched for, or it is never shown
        return str(self.out / name)

    def test_the_search_index(self):
        import sqlite3
        secret = self.secret()
        for rel in ("../outside/private.md", secret, ".athena/note.md", "wiki/../../outside/private.md", "wiki/link.md"):
            for name, args in (("query", ["query", "Alpha"]), ("search", ["search", "Alpha"]), ("see-also", ["see-also"]), ("entities", ["entities", "--extract"]),
                               ("analyze", ["analyze"]), ("lint", ["lint"]), ("index", ["index"])):
                with self.subTest(rel_path=rel, command=name):
                    self.build()
                    self.secret()
                    (self.kb / ".athena/note.md").write_text(f"{MARK} pipelines")
                    (self.kb / "wiki/link.md").symlink_to(secret)
                    self.assertEqual(self.kb_(["index"]).returncode, 0)
                    c = sqlite3.connect(self.kb / ".athena/search.db")
                    self.assertEqual(c.execute("UPDATE pages SET rel_path = ? WHERE title = 'Alpha'", (rel,)).rowcount, 1)
                    c.commit()
                    c.close()
                    before = self.outside()
                    r = self.kb_(args)
                    (self.kb / ".athena/note.md").unlink()
                    self.ends_well(r, before)

    def test_a_title_in_the_index_renames_no_page(self):
        """(It held before too: a guard, not the proof of a fix.)"""
        import sqlite3
        self.build()
        self.kb_(["index"])
        c = sqlite3.connect(self.kb / ".athena/search.db")
        c.execute("UPDATE pages SET title = 'Something else entirely' WHERE title = 'Alpha'")
        c.commit()
        c.close()
        self.kb_(["lint"])
        self.assertTrue((self.kb / WP / "Alpha.md").exists())

    def test_the_trash_manifest_and_the_undone_one(self):
        import json
        secret = self.secret()
        for key in ("deleted", "modified", "created", "files"):
            for rel in ("../outside/private.md", secret, "wiki/../../outside/private.md", ".", ".athena/config.json/../../../outside/private.md"):
                with self.subTest(key=key, rel=rel):
                    self.build()
                    for where, stamp in ((".kb-trash", "29991231_235959_000_remove"), (".kb-trash/.undone", "20200101_000000_000_remove")):
                        b = self.kb / where / stamp
                        for sub in ("deleted", "modified"):
                            (b / sub).mkdir(parents=True)
                            (b / sub / "private.md").write_text("planted")
                        (b / "private.md").write_text("planted")
                        (b / "manifest.json").write_text(json.dumps({"status": "complete", "operation": "remove", "timestamp": "2020-01-01 00:00:00", "undone_at": "2020-01-01 00:00:00", key: [rel], "after": {rel: "x"}}))
                    before, pages = self.outside(), {k for k in self.tree() if k.startswith(("wiki/", "raw/"))}
                    for args in (["trash"], ["undo", "--yes"], ["purge", "--yes"]):
                        self.ends_well(self.kb_(args), before)
                    self.assertEqual({k for k in self.tree() if k.startswith(("wiki/", "raw/"))}, pages)

    def test_the_queues(self):
        import contextlib
        import io
        from unittest import mock
        import cmd_add
        from _heredoc_runner import run_body
        secret = self.secret("private.txt")
        self.build()
        bad = [secret, "../outside/private.txt", f"file://{secret}", "wiki/../../outside/private.txt", "ftp://e.com/x"]
        (self.kb / "inbox/url-new.txt").write_text("\n".join(bad + ["https://example.com/fine"]) + "\n")
        seen, before = [], self.outside()
        with mock.patch.object(cmd_add, "_capture", lambda root, u, *a, **k: seen.append(u)), mock.patch.object(cmd_add, "run_body", lambda *a, **k: 0), \
             mock.patch.object(cmd_add, "_capture_stdout_body", lambda *a, **k: ""), contextlib.redirect_stdout(io.StringIO()):
            cmd_add.handle([], str(self.kb))
        self.assertEqual(seen, ["https://example.com/fine"])
        import asset_download
        got = []
        for slug in ("../../../../outside/private", "../../../wiki/topics/Hub", secret[:-4], "x/../../../../outside/private"):
            (self.kb / "inbox/asset-retry.tsv").write_text(f"page_slug\turl\talt\terror\ttried_at\n{slug}\thttps://example.com/a.png\t\t\t\n")
            (self.out / "private.md").write_text("mine")
            before = self.outside()
            with mock.patch.object(asset_download, "download_assets", lambda text, slug, kb: got.append(slug) or text + "CHANGED"), contextlib.redirect_stdout(io.StringIO()):
                try:
                    run_body("_retry_assets_body.py", [], str(self.kb))
                except SystemExit:
                    pass
            self.assertEqual((got, self.outside()), ([], before), slug)

    def test_the_lists_that_are_only_compared(self):
        import json
        secret = self.secret()
        self.build()
        for rel, text in (("inbox/url-resolved.tsv", f"ingested\t../../../outside/private\thttps://example.com/Alpha\t2026-12-20\nremoved\t{secret}\thttps://example.com/x\t2026-12-20\n"),
                          ("inbox/embed-sources.tsv", f"https://example.com/Alpha\tfile://{secret}\nhttps://example.com/Alpha\t{secret}\n"),
                          (".athena/orphan-registry.json", json.dumps({"orphans": {"../outside/private.md": {}, secret: {}}})),
                          (".athena/audit.jsonl", json.dumps({"ts": 1, "tool": "kb remove", "decision": "allow", "batch": "../outside", "args_summary": "x"}) + "\n"),
                          ("scripts/.bulk-regen-state.json", json.dumps({"completed": ["../outside/private.md", secret]})),
                          ("raw/assets/alpha/_assets.json", json.dumps({"assets": [{"url": "https://example.com/a.png", "local": "../../../../outside/private.md"}]}))):
            (self.kb / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.kb / rel).write_text(text)
        before = self.outside()
        for args in (["list", "--urls"], ["stats"], ["audit", "tail"], ["lint"], ["refresh-wiki", "Alpha", "--yes"], ["delete", "Alpha", "--yes"], ["undo", "--yes"]):
            with self.subTest(command=args[0]):
                self.ends_well(self.kb_(args), before)

    def test_a_list_of_sources_in_a_page(self):
        secret = self.secret()
        for args in (["delete", "Alpha", "--yes"], ["merge", "Alpha", "Beta", "--into", "Gamma", "--yes"], ["lint"], ["refresh-wiki", "Alpha", "--yes"]):
            with self.subTest(command=args[0]):
                self.build()
                p = self.kb / WP / "Alpha.md"
                p.write_text(p.read_text().replace('raw_path: "raw/webpages/artifacts/alpha.md"', f'raw_paths:\n  - "../outside/private.md"\n  - "{secret}"\n  - ".athena/config.json"\n  - "raw/x/.."'))
                (self.kb / ".athena/config.json").write_text("{}")
                before = self.outside()
                self.ends_well(self.kb_(args), before)
                self.assertEqual((self.kb / ".athena/config.json").read_text(), "{}")
                self.assertTrue((self.kb / "raw/webpages/artifacts/beta.md").exists())

    def test_a_source_folder_that_is_a_link(self):
        """Review 4: kb recapture compared a page's raw_path with where raw/webpages leads, not with the vault.
        A content vault refuses that command, so this runs without the profile (its address is no web address)."""
        import os
        import shutil
        import subprocess
        for args in (["recapture", "Alpha"], ["recapture", "Alpha", "--yes"], ["lint"], ["refresh-wiki", "Alpha", "--yes"]):
            with self.subTest(command=args[0]):
                self.build()
                (self.out / "web/artifacts").mkdir(parents=True, exist_ok=True)
                (self.out / "web/artifacts/alpha.md").write_text(f'---\ntitle: "S"\nsource: "ftp://none.invalid/{MARK}"\n---\n\n{MARK} text\n')
                shutil.rmtree(self.kb / "raw/webpages")
                (self.kb / "raw/webpages").symlink_to(self.out / "web", target_is_directory=True)
                before = self.outside()
                env = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
                r = subprocess.run([sys.executable, str(ROOT / "bin/kb"), *args], cwd=self.kb, text=True, capture_output=True, stdin=subprocess.DEVNULL,
                                   timeout=60, env={**env, "ATHENA_VAULT_ROOT": str(self.kb), "PYTHONDONTWRITEBYTECODE": "1"})
                self.assertNotIn(f"kb {args[0]}: refused", r.stdout + r.stderr)
                self.ends_well(r, before)
                self.assertNotIn("outside/", r.stdout + r.stderr)

    def test_a_link_and_dot_dot(self):
        """`link/..` is the folder above where the link leads, not the one it is in."""
        import safe_write
        self.build()
        (self.out / "secret.txt").write_text("x")
        (self.kb / "wiki/link").symlink_to(self.out / "folder", target_is_directory=True)
        code = (f"import sys; sys.path.insert(0, {str(ROOT / 'bin/lib')!r}); import safe_write; safe_write.guard_reads({str(self.kb)!r})\n"
                f"open({str(self.kb / 'wiki/../RULES.md')!r}).close()\n"
                f"open({str(self.kb) + '/wiki/link/../secret.txt'!r})")
        import subprocess
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertIn("UnsafePath", r.stderr)
        self.assertNotIn("RULES", r.stderr)


if __name__ == "__main__":
    unittest.main()
