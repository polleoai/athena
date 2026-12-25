"""What a vault may not make Athena read or open (review round 2, 12-23).

A link in a vault brought a file from outside into lists, searches, pages and a model's
answers; a journal planted beside the search index made SQLite delete any file. The reads go
through one hook (safe_write.guard_reads), the index through one opener (search.open_index).
tests/test_vault_writes.py is the other half.

prebook-scans: bin/ server/ scripts/
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_vault_writes import COMMANDS, MARK, ROOT, WP, Vault, _page, _sources  # noqa: E402


class Index(Vault):
    def journal(self, victim):
        """A rollback journal beside the index that names `victim` as its super-journal: SQLite
        replays such a journal when it opens the database, then deletes the file it names."""
        db = self.kb / ".athena/search.db"
        head = db.read_bytes()[:18]
        size = int.from_bytes(head[16:18], "big")
        size = 65536 if size == 1 else size
        pages = db.stat().st_size // size
        magic = bytes.fromhex("d9d505f920a163d7")
        j = (magic + b"".join(n.to_bytes(4, "big") for n in (0, 0, pages, 512, size))).ljust(512, b"\0")
        name = os.fsencode(victim)
        j += (1).to_bytes(4, "big") + name + len(name).to_bytes(4, "big") + (sum(name) & 0xFFFFFFFF).to_bytes(4, "big") + magic
        (self.kb / ".athena/search.db-journal").write_bytes(j)

    def test_a_planted_journal_deletes_nothing_and_is_kept(self):
        for name in ("search", "query", "index", "see-also", "topics", "entities", "analyze", "lint"):
            for spelled in ("absolute", "relative"):
                with self.subTest(command=name, name=spelled):
                    self.build()
                    self.assertEqual(self.kb_(COMMANDS["index"]).returncode, 0)
                    keep = self.out / "keep.txt"
                    keep.write_text("keep")
                    self.journal(str(keep) if spelled == "absolute" else "../outside/keep.txt")
                    planted = (self.kb / ".athena/search.db-journal").read_bytes()
                    args = {"see-also": ["see-also", "Alpha"]}.get(name, COMMANDS.get(name, [name]))
                    r = self.kb_(args)
                    self.assertTrue(keep.exists(), f"kb {name} deleted a file outside the vault\n{r.stdout}{r.stderr}")
                    self.assertNotIn("Traceback", r.stderr)
                    if name in ("search", "query", "index", "see-also", "lint"):  # the others stop before the index here
                        self.assertFalse((self.kb / ".athena/search.db-journal").exists(), r.stdout + r.stderr)
                    kept = [p for p in (self.kb / ".athena").rglob("*journal*") if p.is_file()]
                    self.assertEqual([p.read_bytes() for p in kept], [planted], "set aside, not deleted")
                    self.assertEqual(self.kb_(["index"]).returncode, 0)
                    self.assertIn("Alpha", self.kb_(["search", "Alpha"]).stdout, "the index works again")

    def test_a_planted_journal_beside_the_file_a_linked_index_leads_to(self):
        """search.db -> another file of the vault: SQLite looks for the journal beside that one."""
        for where in ("raw/webpages/cats.db", ".athena/other.db"):
            for name in ("search", "index", "lint"):
                with self.subTest(command=name, really=where):
                    self.build()
                    self.assertEqual(self.kb_(COMMANDS["index"]).returncode, 0)
                    keep = self.out / "keep.txt"
                    keep.write_text("keep")
                    self.journal(str(keep))
                    db = self.kb / ".athena/search.db"
                    for s in ("", "-journal"):
                        shutil.move(str(db) + s, str(self.kb / where) + s)
                    db.symlink_to(self.kb / where)
                    r = self.kb_(COMMANDS[name])
                    self.assertTrue(keep.exists(), f"kb {name} deleted a file outside the vault\n{r.stdout}{r.stderr}")
                    self.assertNotIn("Traceback", r.stderr)
                    self.assertTrue((self.kb / where).exists(), "what the link led to stays where it is")

    def test_a_database_that_runs_code_of_its_own(self):
        """Views and triggers in a planted index get no function that could act."""
        import sqlite3
        import search
        self.build()
        self.assertEqual(self.kb_(COMMANDS["index"]).returncode, 0)
        conn = search._ensure_db(str(self.kb))
        self.assertEqual(conn.execute("PRAGMA trusted_schema").fetchone()[0], 0)
        with self.assertRaises(sqlite3.Error):
            conn.execute("SELECT load_extension('x')")
        conn.close()

    def test_sqlites_own_files_as_links(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                self.build()
                self.link(".athena/search.db" + suffix)
                before = self.outside()
                r = self.kb_(COMMANDS["index"])
                self.assertEqual((r.returncode, self.outside()), (1, before), r.stdout + r.stderr)
                self.assertIn("refused", r.stderr)
                self.assertNotIn("Traceback", r.stderr)


class Links(Vault):
    def test_no_command_shows_or_stores_text_a_link_leads_to(self):
        """One link at a time, at every place a command reads."""
        outside = _page(f"Out {MARK}", f"{MARK} pipelines\n\n- [[Alpha]]\n")
        rules = f"# Rules\n\n## Ingest Rules\n\n- {MARK}\n"
        today = __import__("datetime").date.today().isoformat()
        places = {f"{WP}/Linked.md": outside, "wiki/topics/Linked.md": outside, "wiki/insights/Linked.md": outside, f"wiki/journal/{today}.md": outside,
                  "wiki/sessions/last.md": outside, f"wiki/sessions/{today}.md": outside, "RULES.md": rules, "raw/webpages/artifacts/linked.md": outside, "index.md": outside}
        read = {"list": ["list"], "stats": ["stats"], "list recent": ["list", "--recent"], "list journal": ["list", "--journal"], "journal recent": ["journal", "--recent"],
                "insight list": ["insight", "--list"], "rules": ["rules"], "search": ["search", "pipelines"], "query": ["query", "pipelines"],
                "reflect": ["reflect"], "lint": ["lint"], "index": ["index"]}
        for rel, text in places.items():
            for name, args in read.items():
                with self.subTest(link=rel, command=name):
                    self.build()
                    self.victim.write_text(text)
                    self.link(rel)
                    r = self.kb_(args)
                    self.assertNotIn(MARK, r.stdout + r.stderr)
                    self.assertNotIn("Traceback", r.stderr)
                    for at, data in self.tree().items():
                        self.assertNotIn(MARK.encode(), data, at)


class Remembered(Vault):
    def test_a_folder_checked_before_is_checked_again_when_it_is_another(self):
        """The guard remembers folders (lint opens 140,000 files). A folder that became a link, and a page in a known folder that is one, are still refused."""
        import subprocess
        self.build()
        (self.out / "Alpha.md").write_text(MARK)
        code = ("import os, sys; sys.path.insert(0, sys.argv[1]); import safe_write; v, out, wp = sys.argv[2:]; safe_write.guard_reads(v)\n"
                "p = os.path.join(v, wp, 'Alpha.md'); open(p).read(); open(p).read(); assert safe_write._sound, 'nothing remembered'\n"
                "def t(q):\n    try: print('READ', open(q).read())\n    except safe_write.UnsafePath: print('refused')\n"
                "os.symlink(os.path.join(out, 'Alpha.md'), os.path.join(v, wp, 'Link.md')); t(os.path.join(v, wp, 'Link.md'))\n"
                "os.rename(os.path.join(v, wp), os.path.join(v, 'wiki/was')); os.symlink(out, os.path.join(v, wp)); t(p)\n")
        r = subprocess.run([sys.executable, "-c", code, str(ROOT / "bin/lib"), str(self.kb), str(self.out), WP], capture_output=True, text=True)
        self.assertEqual((r.stdout.split(), r.stderr), (["refused", "refused"], ""))


class Structure(unittest.TestCase):
    def test_one_place_opens_a_database(self):
        """SQLite deletes what a planted journal names; only search.open_index looks for one first."""
        found = [f"{n}:{i}" for n, p in _sources() for i, l in enumerate(p.read_text(encoding="utf-8").split("\n"), 1)
                 if re.search(r"sqlite3\.(connect|Connection)\(|\bdbm\.open\(|shelve\.open\(|apsw", l) and not l.lstrip().startswith("#")]
        self.assertEqual([x.split(":")[0] for x in found], ["bin/lib/search.py"], found)

    def test_every_process_that_reads_a_vault_guards_its_reads(self):
        """kb, the bin/ entries and modules run directly (restrict.guard_entry), the MCP server, the scripts."""
        read = lambda n: (ROOT / n).read_text(encoding="utf-8")
        for n in ("bin/lib/kb_dispatch.py", "bin/lib/restrict.py", "server/athena/server.py"):
            self.assertRegex(read(n), r"safe_write\.guard_reads\(", n)
        bad = []
        for n, p in _sources():
            text = p.read_text(encoding="utf-8")
            entry = "__main__" in text and re.search(r"""if __name__ == ['"]__main__['"]""", text)
            if n.startswith("bin/lib/") and entry and not re.search(r"guard_module\(|guard_entry\(|guard_reads\(", text):
                bad.append(n)
            if n.startswith("bin/") and n.count("/") == 1 and n not in ("bin/kb", "bin/kb-capture") and not re.search(r"guard_entry\(|guard_reads\(|runpy|import capture", text):
                bad.append(n)
            if n.startswith("scripts/") and entry and "wiki" in text and not re.search(r"guard_entry\(|guard_reads\(", text):
                bad.append(n)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
