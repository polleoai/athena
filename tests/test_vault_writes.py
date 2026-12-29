"""Nothing kb writes lands outside the vault, whatever links a vault holds (security review of 1.10.0).

2026-12-23: a link planted at `<page>.md.tmp`, the name kb wrote before renaming, sent
the write to wherever it pointed. Through an --untrusted launcher it replaced the code
copy's own bin/kb. Pages that are links, and folders that are, had the same effect.

Rules:
  1. safe_write refuses a write that would land outside, whether the link is the file, the
     temp name or a folder on the way, and before writing anything.
  2. No kb command changes a byte outside the vault when such links are planted.
  3. No code in bin/, server/ or the scripts that edit pages writes except through
     safe_write. An exception says why on its own line: `# vault-write-ok: <reason>`.

prebook-scans: bin/ server/ scripts/
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import os
import re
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

import safe_write  # noqa: E402

WP = "wiki/format/webpages"


class _Tmp(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="kb-writes-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.kb, self.out = base / "vault", base / "outside"
        (self.kb / "wiki").mkdir(parents=True)
        self.out.mkdir()
        self.victim = self.out / "victim.txt"
        self.victim.write_text("outside, untouched\n")
        (self.out / "folder").mkdir()

    def outside(self):
        return {str(p.relative_to(self.out)): (p.read_bytes() if p.is_file() else None) for p in sorted(self.out.rglob("*"))}


def _writers():
    s = safe_write
    return {
        "replace_text": lambda r, p: s.replace_text(r, p, "new"),
        "replace_bytes": lambda r, p: s.replace_bytes(r, p, b"new"),
        "write_text": lambda r, p: s.write_text(r, p, "new"),
        "write_bytes": lambda r, p: s.write_bytes(r, p, b"new"),
        "open w": lambda r, p: s.open_in(r, p, "w").close(),
        "open a": lambda r, p: s.open_in(r, p, "a").close(),
        "open x": lambda r, p: s.open_in(r, p, "x").close(),
    }


class SafeWrite(_Tmp):
    def refused(self, fn, *a):
        before = self.outside()
        with self.assertRaises(safe_write.UnsafePath):
            fn(*a)
        self.assertEqual(self.outside(), before)

    def test_a_target_that_is_a_link_out(self):
        for name, w in _writers().items():
            with self.subTest(name):
                p = self.kb / "wiki" / "A.md"
                for target in (self.victim, self.out / "not-there-yet.txt"):
                    if p.is_symlink():
                        p.unlink()
                    p.symlink_to(target)
                    self.refused(w, self.kb, p)

    def test_a_folder_that_is_a_link_out(self):
        (self.kb / "wiki" / "sub").symlink_to(self.out / "folder", target_is_directory=True)
        for name, w in _writers().items():
            with self.subTest(name):
                self.refused(w, self.kb, self.kb / "wiki" / "sub" / "A.md")
        src = self.kb / "src.md"
        src.write_text("x")
        for fn in (safe_write.move, safe_write.copy, safe_write.rename):
            self.refused(fn, self.kb, src, self.kb / "wiki" / "sub" / "A.md")
        self.refused(safe_write.makedirs, self.kb, self.kb / "wiki" / "sub" / "deeper" / "still")

    def test_a_move_or_delete_never_takes_a_file_from_outside(self):
        (self.kb / "wiki" / "sub").symlink_to(self.out / "folder", target_is_directory=True)
        (self.out / "folder" / "C.md").write_text("c")
        for src in (self.victim, self.kb / "raw" / ".." / ".." / "outside" / "victim.txt", self.kb / "wiki" / "sub" / "C.md"):
            for fn in (safe_write.move, safe_write.rename):
                self.refused(fn, self.kb, src, self.kb / "wiki" / "D.md")
            self.refused(safe_write.remove, self.kb, src)
        self.refused(safe_write.rmtree, self.kb, self.out / "folder")
        self.refused(safe_write.rmtree, self.kb, self.kb)
        before = self.outside()
        safe_write.rmtree(self.kb, self.kb / "wiki" / "sub")  # the link goes, the folder stays
        self.assertEqual((os.path.lexists(self.kb / "wiki" / "sub"), self.outside()), (False, before))

    def test_dot_dot_and_other_roots(self):
        for p in (self.kb / ".." / "outside" / "x.md", self.out / "x.md", self.kb / "wiki" / ".." / ".." / "outside" / "x.md"):
            self.refused(safe_write.write_text, self.kb, p, "new")

    def test_the_temp_name_cannot_be_planted(self):
        p = self.kb / "wiki" / "A.md"
        p.write_text("old")
        for n in ("A.md.tmp", "A.tmp", ".A.md.tmp", "A.md.contents-tmp", "A.md.part"):
            (self.kb / "wiki" / n).symlink_to(self.victim)
        before = self.outside()
        safe_write.replace_text(self.kb, p, "new")
        self.assertEqual((p.read_text(), self.outside()), ("new", before))
        self.assertFalse([x for x in (self.kb / "wiki").iterdir() if x.name.startswith(".kb-write-")])

    def test_a_link_inside_the_vault_still_works(self):
        real = self.kb / "real.md"
        real.write_text("old")
        link = self.kb / "wiki" / "A.md"
        link.symlink_to(real)
        safe_write.replace_text(self.kb, link, "one")
        self.assertEqual((real.read_text(), link.is_symlink()), ("one", True))
        safe_write.write_text(self.kb, link, "two")
        self.assertEqual((real.read_text(), link.is_symlink()), ("two", True))

    def test_a_hard_link_is_not_written_through(self):
        for name, w in _writers().items():
            if name == "open x":
                continue
            with self.subTest(name):
                p = self.kb / "wiki" / "H.md"
                if p.exists():
                    p.unlink()
                os.link(self.victim, p)
                before = self.outside()
                w(self.kb, p)
                self.assertEqual(self.outside(), before)

    def test_append_after_a_hard_link_keeps_the_text(self):
        p = self.kb / "log.tsv"
        os.link(self.victim, p)
        with safe_write.open_in(self.kb, p, "a") as f:
            f.write("more\n")
        self.assertEqual(p.read_text(), "outside, untouched\nmore\n")
        self.assertEqual(self.victim.read_text(), "outside, untouched\n")

    def test_move_and_copy_replace_a_link_and_leave_what_it_points_to(self):
        for fn in (safe_write.move, safe_write.copy, safe_write.rename):
            with self.subTest(fn.__name__):
                src, dst = self.kb / "src.md", self.kb / "wiki" / "D.md"
                src.write_text("moved")
                if dst.is_symlink() or dst.exists():
                    dst.unlink()
                dst.symlink_to(self.victim)
                before = self.outside()
                fn(self.kb, src, dst)
                self.assertEqual((dst.read_text(), dst.is_symlink(), self.outside()), ("moved", False, before))

    def test_a_failed_write_leaves_the_file_and_no_temp(self):
        p = self.kb / "wiki" / "A.md"
        p.write_text("old")
        with self.assertRaises(UnicodeEncodeError):
            safe_write.replace_text(self.kb, p, "\udc8d")
        self.assertEqual([x.name for x in (self.kb / "wiki").iterdir()], ["A.md"])
        self.assertEqual(p.read_text(), "old")

    def test_line_ends_and_mode_are_kept(self):
        p = self.kb / "wiki" / "A.md"
        p.write_text("old")
        os.chmod(p, 0o640)
        safe_write.replace_text(self.kb, p, "a\r\nb\n", newline="")
        self.assertEqual(p.read_bytes(), b"a\r\nb\n")
        if os.name != "nt":
            self.assertEqual(p.stat().st_mode & 0o777, 0o640)

    @unittest.skipIf(os.name == "nt", "no POSIX modes")
    def test_a_file_made_in_a_temp_folder_gets_an_ordinary_mode(self):
        fd, tmp = tempfile.mkstemp()
        os.write(fd, b"%PDF")
        os.close(fd)
        self.addCleanup(os.unlink, tmp)
        safe_write.copy_temp(self.kb, tmp, self.kb / "wiki" / "p.pdf")
        plain = self.kb / "wiki" / "plain"
        plain.write_text("x")
        self.assertEqual((self.kb / "wiki/p.pdf").stat().st_mode & 0o777, plain.stat().st_mode & 0o777)

    def test_vault_glob_leaves_out_what_leads_outside(self):
        (self.kb / "wiki" / "A.md").write_text("a")
        (self.kb / "wiki" / "B.md").symlink_to(self.victim)
        (self.out / "folder" / "C.md").write_text("c")
        (self.kb / "wiki" / "sub").symlink_to(self.out / "folder", target_is_directory=True)
        g = safe_write.vault_glob(str(self.kb))
        names = lambda pat: sorted(os.path.relpath(p, self.kb) for p in g.glob(os.path.join(str(self.kb), pat), recursive=True))
        self.assertEqual(names("wiki/**/*.md") + names("wiki/sub/*.md"), [os.path.join("wiki", "A.md")])


def _page(title, body="", typ="webpage"):
    raw = f'raw_path: "raw/webpages/artifacts/{title.lower()}.md"\n' if typ == "webpage" else ""
    return (f'---\ntitle: "{title}"\nsource_type: "{typ}"\n{raw}url: "https://example.com/{title}"\n'
            f'date_added: 2026-12-20\nlast_updated: 2026-12-20\ntags: ["test"]\nrelated: []\nsummary: "About {title}."\n---\n'
            f"# {title}\n\n**Source:** https://example.com/{title}\n\n{body}\n")


MARK = "ZQX-only-outside"  # in every page planted from outside; no command may bring it in
COMMANDS = {
    "refresh": ["refresh-wiki", "Alpha", "--yes"], "regen": ["refresh-wiki", "Alpha", "--regen", "--yes"],
    "remove": ["remove", "Alpha", "--yes"], "delete": ["delete", "Alpha", "--yes"],  # delete takes the raw too
    "rename": ["rename", "Alpha", "--to", "Omega", "--yes"],
    "merge": ["merge", "Alpha", "Beta", "--into", "Gamma", "--yes"],
    "merge into a source": ["merge", "Alpha", "Beta", "--into", "Alpha", "--yes"],
    "move": ["move", "Alpha", "--into", "Hub"], "ungroup": ["ungroup", "Hub", "--yes"],
    "attach": ["attach", "Alpha", "--to", "Hub"], "detach": ["detach", "Alpha", "--from", "Hub"],
    "lint": ["lint"], "undo": ["undo", "--yes"], "create": ["create", "Fresh", "--topic"],
    "journal": ["journal", "a note"], "insight": ["insight", "Fresh Insight"], "search": ["search", "pipelines"],
    "query": ["query", "what about pipelines?"], "rules": ["rules", "add", "be brief"],
    "config": ["config", "set", "llm", "local", "--base-url", "http://127.0.0.1:11434/v1", "--model", "m"], "bases": ["bases"], "canvas": ["canvas", "Hub"],
    "export": ["export", "topic_slides", "Alpha"], "index": ["index"], "reflect": ["reflect"],
}


class Vault(_Tmp):
    """A small vault, and kb run on it (tests/test_vault_reads.py uses it too)."""

    def build(self):
        shutil.rmtree(self.kb)
        for d in (WP, "wiki/topics", "wiki/dashboards", "wiki/insights", "wiki/journal", "raw/webpages/artifacts", "inbox", ".athena"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "RULES.md").write_text("# RULES\n")
        (self.kb / "RULES.md").write_text("# Rules\n\n## Ingest Rules\n\n- keep it short\n")
        (self.kb / "index.md").write_text("# Index\n\n> 2 sources · 3 wiki pages\n")
        (self.kb / "inbox/url-resolved.tsv").write_text("")
        for n in ("Alpha", "Beta"):
            text = "\n\n".join([f"{n} explains how release pipelines ship faster when they are observable."] * 4)
            (self.kb / f"raw/webpages/artifacts/{n.lower()}.md").write_text(
                f'---\ntitle: "{n}"\nsource: "https://example.com/{n}"\n---\n\n# {n}\n\n{text}\n')
            (self.kb / WP / f"{n}.md").write_text(_page(n))
        (self.kb / "wiki/topics/Hub.md").write_text(_page("Hub", "| Page | Summary |\n|---|---|\n| [[Alpha]] | a |\n| [[Beta]] | b |", typ="topic"))

    def kb_(self, args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        env.update(ATHENA_VAULT_ROOT=str(self.kb), PYTHONDONTWRITEBYTECODE="1", ATHENA_SKIP_SYNTH="1", ATHENA_PROFILE="untrusted-content")
        return subprocess.run([sys.executable, str(ROOT / "bin/kb"), *args], cwd=self.kb, env=env, text=True,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=60)

    def run_all(self, plant, names=None):
        for name in names or COMMANDS:
            with self.subTest(command=name):
                self.build()
                if name == "undo":
                    self.kb_(COMMANDS["remove"])
                plant()
                before = self.outside()
                r = self.kb_(COMMANDS[name])
                self.assertEqual(self.outside(), before, f"kb {' '.join(COMMANDS[name])} wrote outside the vault\n{r.stdout}{r.stderr}")
                self.assertNotIn("Traceback", r.stderr, f"{name}: {r.stderr[-1500:]}")
                for rel, data in self.tree().items():
                    self.assertNotIn(MARK.encode(), data, f"{name}: text from outside the vault is now in {rel}")
                self.assertNotIn(MARK, r.stdout, f"{name} shows text from outside the vault")

    def link(self, rel, to=None):
        p = self.kb / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p)
        p.symlink_to(to or self.victim, target_is_directory=bool(to and Path(to).is_dir()))

    def tree(self):
        return {str(p.relative_to(self.kb)): p.read_bytes() for p in sorted(self.kb.rglob("*")) if p.is_file() and not p.is_symlink()}


class Commands(Vault):
    def test_every_command_does_its_work_with_nothing_planted(self):
        """Or the runs below prove nothing about it."""
        for name, args in COMMANDS.items():
            with self.subTest(command=name):
                self.build()
                if name == "undo":
                    self.kb_(COMMANDS["remove"])
                if name == "detach":
                    self.assertEqual(self.kb_(COMMANDS["attach"]).returncode, 0)
                r = self.kb_(args)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_page_whose_raw_is_outside_is_not_read(self):
        """raw_path is the page's word: it must not bring another file into the vault, or to a model."""
        for raw in ("raw/../../outside/victim.txt", "../outside/victim.txt", "raw/webpages/artifacts/link.md", "CLAUDE.md"):
            with self.subTest(raw_path=raw):
                self.build()
                self.victim.write_text(f"{MARK} " + "words " * 60)
                self.link("raw/webpages/artifacts/link.md")
                p = self.kb / WP / "Alpha.md"
                p.write_text(p.read_text().replace("raw/webpages/artifacts/alpha.md", raw))
                before = self.tree()
                for args in (COMMANDS["refresh"], COMMANDS["regen"]):
                    r = self.kb_(args)
                    self.assertEqual((r.returncode, self.tree()), (1, before), r.stdout + r.stderr)
                    self.assertIn("not a file in raw/", r.stdout + r.stderr)
                sys.path.insert(0, str(ROOT / "scripts"))
                spec = importlib.util.spec_from_file_location("bulk_regen_t", ROOT / "scripts/bulk-llm-regen-summaries.py")
                m = importlib.util.module_from_spec(spec)
                with mock.patch.dict(os.environ, {"ATHENA_VAULT_ROOT": str(self.kb)}):
                    spec.loader.exec_module(m)
                    m.VAULT = self.kb
                    self.assertNotIn(MARK, m.get_raw_body(p, {"raw_path": raw}))
                    self.assertIn("release pipelines", m.get_raw_body(p, {"raw_path": "raw/webpages/artifacts/beta.md"}))

    def test_no_command_takes_text_through_a_raw_path_or_changes_what_it_names(self):
        """merge marks a page's raw, remove trashes it, lint rebuilds and lists from it: only ever a file in raw/."""
        heads = "".join(f"## {MARK} part {i}\n\ntext\n\n" for i in range(5))
        slides = "".join(f"![View image](assets/deck/{MARK}-{i}.png)\n" for i in range(5))
        outside = f"---\ntitle: \"x\"\nsource: \"https://example.com/{MARK}\"\n---\n\n{heads}\n{slides}\n" + f"{MARK} words " * 60
        for raw in ("raw/../../outside/victim.txt", "raw/../../outside/victim.md", "raw/webpages/artifacts/link.md", ".athena/config.json", "wiki/topics/Hub.md"):
            for name in ("merge", "remove", "delete", "lint", "lint stub"):
                with self.subTest(command=name, raw_path=raw):
                    self.build()
                    self.victim.write_text(outside)
                    (self.out / "victim.md").write_text(outside)
                    (self.kb / ".athena/config.json").write_text('{"profile": "untrusted-content"}\n')
                    if raw.endswith("link.md"):
                        self.link(raw, self.out / "victim.md")
                    p = self.kb / WP / "Alpha.md"
                    text = p.read_text().replace("raw/webpages/artifacts/alpha.md", raw)
                    if name == "lint stub":
                        text = text[: text.index("# Alpha")] + "# Alpha\n\nStub \u2014 see [[Alpha]]\n"
                    p.write_text(text)
                    named = {k: (self.kb / k).read_bytes() for k in (".athena/config.json",)}
                    hub = (self.kb / "wiki/topics/Hub.md").exists()
                    before = self.outside()
                    r = self.kb_(COMMANDS[name.split()[0]])
                    self.assertNotIn("Traceback", r.stderr, r.stderr[-1200:])
                    self.assertEqual(self.outside(), before)
                    for rel, data in self.tree().items():
                        self.assertNotIn(MARK.encode(), data, f"text from outside is now in {rel}\n{r.stdout}")
                        self.assertFalse(b"merged_into" in data and not rel.startswith(("raw/", ".kb-trash/")), rel)
                    self.assertNotIn(MARK, r.stdout)
                    self.assertEqual({k: (self.kb / k).read_bytes() if (self.kb / k).exists() else b"GONE" for k in named}, named, r.stdout + r.stderr)
                    self.assertEqual(((self.kb / "wiki/topics/Hub.md").exists(), b"merged_into" in (self.kb / "wiki/topics/Hub.md").read_bytes()), (hub, False))

    def test_remove_takes_only_the_files_of_the_pages_own_raw(self):
        """`raw/x/..` put the whole raw/ folder in the trash, as the "images" of a raw named `..`."""
        for raw in ("raw/x/..", "raw/x/.", "raw/x/", "raw/", "raw", "raw/..", "raw/assets/..", "raw/./x/../..", "raw//x//", "raw/x/..md", "raw\\\\x\\\\.."):
            with self.subTest(raw_path=raw):
                self.build()
                for rel in ("raw/assets/beta/1.png", "raw/assets/2.png"):
                    (self.kb / rel).parent.mkdir(parents=True, exist_ok=True)
                    (self.kb / rel).write_text("img")
                p = self.kb / WP / "Alpha.md"
                p.write_text(p.read_text().replace("raw/webpages/artifacts/alpha.md", raw))
                raws = {k: v for k, v in self.tree().items() if k.startswith("raw/")}
                r = self.kb_(COMMANDS["delete"])
                self.assertEqual({k: v for k, v in self.tree().items() if k.startswith("raw/")}, raws, r.stdout + r.stderr)
                self.assertFalse(p.exists(), r.stdout + r.stderr)

    @unittest.skipIf(os.name == "nt", "a backslash can't be in a file name")
    def test_a_backslash_in_a_raw_path_is_one_path_for_every_reader(self):
        """Checked as a file name, then opened as a path."""
        import wiki_page
        self.build()
        self.victim.write_text("".join(f"## {MARK} {i}\n\ntext\n\n" for i in range(5)))
        name = "a\\..\\..\\..\\..\\outside\\victim.txt.md"
        (self.out / "victim.txt.md").write_text(self.victim.read_text())
        (self.kb / "raw/webpages" / name).write_text('---\ntitle: "Z"\nsource: "https://example.com/z"\n---\n\n' + "words " * 80)
        for raw in (f"raw/webpages/{name}",):
            wiki_page.create_wiki_page(vault_path=str(self.kb), raw_path=raw, url="https://example.com/z", llm_result=None, hint_title="Z", source="t")
        self.assertNotIn(MARK, b"".join(self.tree().values()).decode(errors="replace"))
        self.assertEqual(safe_write.raw_source(self.kb, f"raw/webpages/{name}"), None)
        good = safe_write.raw_source(self.kb, "raw\\webpages\\artifacts\\alpha.md")
        self.assertEqual(good, str(self.kb / "raw/webpages/artifacts/alpha.md"))

    def test_a_raw_that_is_a_link_out_makes_no_page(self):
        import wiki_page
        self.victim.write_text(f"---\ntitle: \"{MARK}\"\nsource: \"https://example.com/z\"\n---\n\n" + f"{MARK} words " * 60)
        self.build()
        self.link("raw/webpages/artifacts/z.md")
        for raw in ("raw/webpages/artifacts/z.md", "raw/../../outside/victim.txt", "../outside/victim.txt"):
            r = wiki_page.create_wiki_page(vault_path=str(self.kb), raw_path=raw, url="https://example.com/z", llm_result=None, hint_title="Z", source="t")
            self.assertEqual(r["status"], "failed", r)
        self.assertNotIn(MARK, "".join(map(str, self.tree())) + b"".join(self.tree().values()).decode(errors="replace"))

    def test_a_clippings_folder_that_is_a_link_out_is_skipped_and_the_rest_runs(self):
        import cmd_add
        (self.out / "folder" / "a.md").write_text("clip a")
        (self.out / "folder" / "b.md").write_text("clip b")
        for rel in ("Clippings", "inbox/clippings"):
            with self.subTest(folder=rel):
                self.build()
                self.link(rel, self.out / "folder")
                (self.kb / "inbox/Real").mkdir()
                before, clips, bodies = self.outside(), [], []
                err = io.StringIO()
                with mock.patch.object(cmd_add, "_run_process_clip", lambda r, c: (clips.append(c), (True, "raw/x.md"))[1]), \
                     mock.patch.object(cmd_add, "run_body", lambda *a, **k: bodies.append(a[0]) or 0), \
                     mock.patch.object(cmd_add, "_capture_stdout_body", lambda *a, **k: ""), \
                     contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    cmd_add.handle([], str(self.kb))
                self.assertEqual((clips, self.outside()), ([], before))
                self.assertIn("_add_dead_check_body.py", bodies, "the steps after the clips still run")
                self.assertIn("leads outside the vault", err.getvalue())

    def test_links_at_the_temp_names(self):
        def plant():
            for rel in (f"{WP}/Alpha.md", f"{WP}/Beta.md", f"{WP}/Gamma.md", f"{WP}/Omega.md", "wiki/topics/Hub.md",
                        "wiki/topics/Fresh.md", "index.md", "inbox/url-dead.txt", "raw/webpages/artifacts/alpha.md", ".athena/config.json"):
                for suffix in (".tmp", ".contents-tmp"):
                    self.link(rel + suffix)
        self.run_all(plant)

    def test_pages_and_ledgers_that_are_links_out(self):
        (self.out / "Out.md").write_text(_page(f"Out {MARK}", "- [[Alpha]]\n- [[Beta]]\n\ntext with trailing spaces   \n"))

        def plant():
            self.link(f"{WP}/Out.md", self.out / "Out.md")
            self.link("wiki/topics/Out Topic.md", self.out / "Out.md")
        self.run_all(plant)

        def ledgers():
            for rel in ("index.md", "inbox/url-resolved.tsv", "inbox/url-dead.txt", "inbox/url-new.txt", ".athena/audit.jsonl",
                        ".athena/config.json.bak", "RULES.md", "wiki/topics/Fresh.md", f"{WP}/Gamma.md", f"{WP}/Omega.md",
                        "wiki/insights/Fresh Insight.md", "wiki/dashboards/All Pages.md", "wiki/dashboards/URL Tracker.md", ".athena/search.db"):
                self.link(rel)
        self.run_all(ledgers)

    def test_a_linked_ledger_or_trash_stops_a_command_before_it_starts(self):
        """Found at the write, it stopped `kb remove` with the page already trashed."""
        places = [r for r in safe_write.FIXED_PLACES if r not in ("wiki", "raw")]
        cases = [("remove", r) for r in places] + [(c, "inbox/url-resolved.tsv") for c in ("merge", "rename", "refresh", "undo", "lint", "journal")]
        for name, rel in cases:
            with self.subTest(command=name, linked=rel):
                self.build()
                self.link(rel, self.out / "folder" if "." not in Path(rel).name[1:] and rel != "index.md" else None)
                before, outside = self.tree(), self.outside()
                r = self.kb_(COMMANDS[name])
                self.assertEqual((r.returncode, self.tree(), self.outside()), (1, before, outside), r.stdout + r.stderr)
                self.assertIn(f"nothing was changed. These lead outside the vault: {rel}", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_lint_does_not_move_a_file_a_page_names_outside_raw(self):
        """Two pages with one URL: lint trashes one and its raw_path. The raw_path is the page's word."""
        def plant():
            for n, raw in (("Alpha", "raw/webpages/artifacts/alpha.md"), ("Copy", "raw/../../outside/victim.txt")):
                (self.kb / WP / f"{n}.md").write_text(_page(n, "x" * (900 if n == "Alpha" else 1)).replace(
                    f"raw/webpages/artifacts/{n.lower()}.md", raw).replace(f'url: "https://example.com/{n}"', 'url: "https://example.com/same"'))
        self.run_all(plant, ["lint"])

    def test_folders_that_are_links_out(self):
        folder = self.out / "folder"
        (folder / "Out.md").write_text(_page(f"Out {MARK}", "- [[Alpha]]\n- [[Beta]]\n"))
        for rel in (".kb-trash", ".kb-trash/.undone", "wiki/format/videos", "wiki/insights", "wiki/journal", "wiki/dashboards",
                    "wiki/exports", "wiki/bases", "wiki/canvas", "wiki/sub", "raw/papers", "inbox"):
            with self.subTest(folder=rel):
                def plant(rel=rel):
                    if rel != ".kb-trash" or not (self.kb / rel).exists():
                        self.link(rel, folder)
                self.run_all(plant, ["refresh", "remove", "delete", "merge", "rename", "lint", "undo", "journal", "insight", "bases", "canvas", "export", "query"])


# ── the source test ──────────────────────────────────────────────────────────────

OK = re.compile(r"#.*\bvault-write-ok: \S")
# The shared writer itself, frozen test oracles, and tools that never touch a vault's files.
NOT_VAULT = {"bin/lib/safe_write.py", "bin/kb-legacy", "bin/kb-setup",
             "scripts/export_public.py", "scripts/model_ab_score.py", "scripts/arcus-health.py",
             "scripts/lib/ingest_wait.py", "scripts/lib/pro_row.py", "scripts/make-vault-launcher.py"}


def _sources():
    names = subprocess.run(["git", "ls-files", "bin", "server", "scripts"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    if not any(names):  # an exported tree without git
        names = [str(p.relative_to(ROOT)) for d in ("bin", "server", "scripts") for p in (ROOT / d).rglob("*") if p.is_file()]
    for n in names:
        p = ROOT / n
        if n in NOT_VAULT or not p.is_file() or "/tests/" in n or n.startswith("scripts/vm-tests/"):
            continue
        if n.endswith(".py"):
            yield n, p
        elif n.startswith("bin/") and "." not in p.name and p.read_bytes()[:40].startswith(b"#!/usr/bin/env python"):
            yield n, p


def unsafe_writes(src):
    """[(line, what)] of the calls in `src` that write without going through safe_write."""
    tree, lines = ast.parse(src), src.split("\n")
    alias, funcs = {}, {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                alias[a.asname or a.name.split(".")[0]] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module in ("os", "shutil", "io"):
            for a in n.names:
                funcs[a.asname or a.name] = f"{n.module}.{a.name}"
    out = []

    def mode(call, at):
        m = call.args[at] if len(call.args) > at else next((k.value for k in call.keywords if k.arg == "mode"), None)
        if m is None:
            return False
        return bool(set(m.value) & set("wax+")) if isinstance(m, ast.Constant) and isinstance(m.value, str) else True

    for c in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        f, what = c.func, None
        if isinstance(f, ast.Name):
            full = funcs.get(f.id, f.id)
        elif isinstance(f, ast.Attribute):
            base = alias.get(f.value.id, f.value.id) if isinstance(f.value, ast.Name) else None
            full = f"{base}.{f.attr}" if base in ("os", "shutil", "io", "safe_write") else f".{f.attr}"
        else:
            continue
        if full.startswith("safe_write."):
            continue
        if full in ("open", "io.open") and mode(c, 1):
            what = "open for writing"
        elif full == ".open" and mode(c, 0) and not (isinstance(f.value, ast.Name) and f.value.id in ("webbrowser", "Image", "tarfile", "zipfile", "wave")):
            what = ".open for writing"
        elif full in (".write_text", ".write_bytes", ".touch", ".symlink_to", ".hardlink_to"):
            what = full
        elif full in (".rename", ".replace") and len(c.args) == 1 and not c.keywords:
            what = full
        elif full in (".mkdir", ".unlink", ".rmdir"):
            what = full
        elif re.fullmatch(r"os\.(replace|rename|renames|link|symlink|makedirs|mkdir|truncate|remove|unlink|rmdir|removedirs)|shutil\.(move|copy|copy2|copyfile|copytree|rmtree)", full):
            what = full
        if what and not OK.search(" ".join(lines[c.lineno - 1:c.end_lineno])):
            out.append((c.lineno, what))
    return sorted(out)


class Source(unittest.TestCase):
    def test_every_write_goes_through_safe_write(self):
        seen, bad = 0, []
        for name, p in _sources():
            seen += 1
            bad += [f"{name}:{ln} {what}" for ln, what in unsafe_writes(p.read_text(encoding="utf-8"))]
        self.assertGreater(seen, 80, "the scan found too few files to mean anything")
        self.assertEqual(bad, [], "writes that don't go through bin/lib/safe_write.py (or say `# vault-write-ok: why`)")

    def test_the_scan_catches_each_kind(self):
        cases = ["open(p, 'w')", "open(p, mode='a')", "open(p, m)", "Path(p).open('w')", "p.write_text('x')", "p.write_bytes(b'x')",
                 "import os\nos.replace(a, b)", "import os as o\no.rename(a, b)", "from os import replace\nreplace(a, b)",
                 "import shutil as s\ns.move(a, b)", "import shutil\nshutil.copy2(a, b)", "p.rename(q)", "p.replace(q)",
                 "import os\nos.makedirs(d)", "d.mkdir(parents=True)", "import io\nio.open(p, 'wb')", "import os\nos.symlink(a, b)",
                 "import os\nos.remove(p)", "p.unlink()", "import shutil as s\ns.rmtree(d)"]
        for c in cases:
            self.assertTrue(unsafe_writes(c), c)
        for c in ["open(p)", "open(p, 'rb')", "s.replace('a', 'b')", "import safe_write\nsafe_write.open_in(r, p, 'w')",
                  "open(p, 'w')  # vault-write-ok: a temp file", "Path(p).open()"]:
            self.assertEqual(unsafe_writes(c), [], c)
        self.assertTrue(unsafe_writes("open(p, 'w')  # vault-write-ok:"), "an exception needs its reason")


if __name__ == "__main__":
    unittest.main()
