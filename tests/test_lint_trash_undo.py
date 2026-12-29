"""What kb lint takes out of a vault, `kb undo` brings back exactly (review round 2, 12-23).

Seven checks each made a trash folder of their own that undo passed over, one of them for any
page under 300 characters that says "404". And lint also runs after a model's change (the MCP
server's _run_post_lint), where it must take nothing out at all.

prebook-scans: bin/lib/_lint_body.py server/athena/server.py
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WP = "wiki/format/webpages"
RAW = "raw/webpages/artifacts"
LONG = "\n\n".join(["Release pipelines ship faster when they are observable, and slower when they are not."] * 9)


def page(title, url="", raw="", body=LONG, typ="webpage"):
    head = f'---\ntitle: "{title}"\nsource_type: "{typ}"\n' + (f'raw_path: "{raw}"\n' if raw else "") + (f'url: "{url}"\n' if url else "")
    return head + f'date_added: 2026-12-20\ntags: ["llm"]\nrelated: []\nsummary: "About {title}, and why it matters to a team that ships software every day."\n---\n# {title}\n\n{body}\n'


def raw(title, url, body=LONG):
    return f'---\ntitle: "{title}"\nsource: "{url}"\n---\n\n# {title}\n\n{body}\n'


class LintTrash(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="kb-lint-trash-")).resolve() / "vault"
        self.addCleanup(shutil.rmtree, self.kb.parent, ignore_errors=True)
        for d in (WP, "wiki/topics", "wiki/insights", "wiki/dashboards", RAW, "raw/assets", "inbox", ".athena"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "index.md").write_text("# Index\n\n> 1 sources · 1 wiki pages\n")
        (self.kb / "inbox/url-resolved.tsv").write_text("")
        self.put(f"{WP}/Keep.md", page("Keep", "https://example.com/keep", f"{RAW}/keep.md"))
        self.put(f"{RAW}/keep.md", raw("Keep", "https://example.com/keep"))

    def put(self, rel, data):
        p = self.kb / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        return rel

    def run_kb(self, *args, **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        e.update(ATHENA_VAULT_ROOT=str(self.kb), ATHENA_SKIP_SYNTH="1", PYTHONDONTWRITEBYTECODE="1", ATHENA_PROFILE="untrusted-content", **env)
        r = subprocess.run([sys.executable, str(ROOT / "bin/kb"), *args], cwd=self.kb, env=e, text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertNotIn("Traceback", r.stderr, r.stderr[-1500:])
        return r

    def plant(self):
        """One case per rule: {the rule: the files it takes}."""
        cases = {
            "same address": [self.put(f"{WP}/Keep Again.md", page("Keep Again", "https://example.com/keep", f"{RAW}/again.md", body="short")),
                             self.put(f"{RAW}/again.md", raw("Again", "https://example.com/keep"))],
            "thin source": [self.put(f"{RAW}/thin.md", raw("Thin", "https://example.com/thin", "few words")),
                            self.put("raw/assets/thin/1.png", b"\x89PNG img"), self.put(f"{RAW}/thin.pdf", b"%PDF-1.7 thin")],
            "error page": [self.put(f"{WP}/Gone.md", page("Gone", "https://example.com/gone", body="Page not found"))],
            "broken title": [self.put(f"{WP}/Broken [[]] title.md", page("Broken", "https://example.com/broken"))],
            "garbled name": [self.put(f"{WP}/bad\ufffdname.md", page("Garbled", "https://example.com/garbled"))],
            "no frontmatter": [self.put(f"{RAW}/bare.md", "a few words, no header")],
            "empty page": [self.put("projects/plan/Ideas.md", "")],
            "binary source": [self.put(f"{RAW}/pdf-as-text.md", b"%PDF-1.7\n" + bytes(range(256)) * 40)],
        }
        if os.name != "nt":
            cases["control characters"] = [self.put(f"{WP}/a\x07b.md", page("Bell", "https://example.com/bell"))]
        return cases

    def bytes_of(self, rels):
        return {r: (self.kb / r).read_bytes() if (self.kb / r).exists() else None for r in rels}

    def test_undo_brings_back_everything_lint_took(self):
        cases = self.plant()
        rels = [r for rs in cases.values() for r in rs]
        for _ in range(3):  # its repairs (tags, related, links) first: they aren't removals
            self.run_kb("lint", ATHENA_LINT_KEEP="1")
        (self.kb / cases["error page"][0]).unlink()  # those repairs make it too long for the rule: a fresh one
        cases["error page"] = [self.put(f"{WP}/Gone Too.md", page("Gone Too", "https://example.com/gone-too", body="Page not found").replace("related: []\n", "related:\n"))]
        rels = [r for rs in cases.values() for r in rs]
        before = self.bytes_of(rels)
        self.assertNotIn(None, before.values())
        out = self.run_kb("lint").stdout
        gone = {name: [r for r in rs if not (self.kb / r).exists()] for name, rs in cases.items()}
        for name, rs in gone.items():
            self.assertTrue(rs, f"{name}: lint no longer takes this; drop the case\n{out}")
        for r in (r for rs in gone.values() for r in rs if r.endswith(".md")):
            self.assertIn(r, out, "lint names what it moved")
        self.assertIn("`kb undo` brings them back", out)
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        gone = cases["error page"][0]  # new in this run, so lint repaired it before it took it
        self.assertIn(b"Page not found", (self.kb / gone).read_bytes())
        after = self.bytes_of(rels)
        self.assertEqual([r for r in rels if r != gone and after[r] != before[r]], [])

    def test_a_lint_a_model_started_takes_nothing_out(self):
        cases = self.plant()
        rels = [r for rs in cases.values() for r in rs]
        r = self.run_kb("lint", ATHENA_LINT_KEEP="1")
        self.assertEqual([x for x in rels if not (self.kb / x).exists()], [])
        self.assertIn("Left in place", r.stdout)
        self.assertEqual([p.name for p in (self.kb / ".kb-trash").glob("*_lint")] if (self.kb / ".kb-trash").exists() else [], [])

    def test_a_short_note_of_the_users_stays(self):
        mine = [self.put("wiki/insights/On 404 pages.md", page("On 404 pages", body="A 404 should help the reader.", typ="insight")),
                self.put("wiki/topics/Errors.md", page("Errors", body="Page not found: what to say.", typ="topic")),
                self.put("wiki/journal/2026-12-20.md", "---\ntitle: \"2026-12-20\"\nsource_type: \"journal\"\n---\n\nGot a 404 today.\n")]
        before = self.bytes_of(mine)
        self.run_kb("lint")
        self.assertEqual([m for m in mine if not (self.kb / m).exists()], [])
        self.assertTrue(all(b"404" in v or b"Page not found" in v for v in before.values()))

    def test_a_source_with_real_text_is_never_taken(self):
        """Long transcripts once went to the trash as "thin", for want of a `## Content` heading."""
        lecture = "# Lecture 16\n\n- **Duration:** 80m\n\n## Description\n\nA course.\n\n## Transcript\n\n" + "Now we look at the next slide of this example. " * 1500
        texts = {"a transcript without frontmatter": lecture, "a text of the user's without frontmatter": LONG,
                 "a transcript with frontmatter and no page": raw("L", "https://youtube.com/watch?v=abcdefghijk", lecture),
                 "a long source whose Content heading comes last": raw("R", "https://example.com/r", LONG + "\n\n## Content\n\nsee above")}
        rels = [self.put(f"raw/videos/artifacts/own-{i}.md", x) for i, x in enumerate(texts.values())]
        for i in range(2):
            out = self.run_kb("lint").stdout
            self.assertEqual([n for n, r in zip(texts, rels) if not (self.kb / r).exists()], [], out)
        self.assertRegex(out, r"own-0\.md|own-1\.md", "reported, so the user can give it a page")

    def test_every_removal_in_lint_goes_through_the_one_batch(self):
        src = (ROOT / "bin/lib/_lint_body.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"join\(KB, '\.kb-trash'[^\n]*", src), [], "no trash folder of its own")
        one = src[src.index("def lint_trash("):src.index("def extract_frontmatter(")]
        self.assertEqual(re.findall(r"safe_write\.(?:rmtree|remove)\(", src.replace(one, "")), [])
        self.assertEqual(re.findall(r"safe_write\.move\(KB, [^\n]*", src), ["safe_write.move(KB, fpath, dest)"], "a topic page to wiki/topics/")
        self.assertLess(src.index("_keep_copies(KB, 'lint'"), min(m.start() for m in re.finditer(r"safe_write\.(?:open_in|write_text|replace_text|rename|move)\(", src)), "the copies come first")


FM = '---\ntitle: "{0}"\nsource_type: "{1}"\ndate_added: 2026-12-20\ntags: ["llm"]\nrelated: []\nsummary: "{0}."\n---\n# {0}\n\n{2}\n'


class OwnWords(LintTrash):
    """Review 4: eight of lint's repairs dropped a sentence of the user's, with no copy anywhere."""
    test_undo_brings_back_everything_lint_took = test_a_lint_a_model_started_takes_nothing_out = None
    test_a_short_note_of_the_users_stays = test_a_source_with_real_text_is_never_taken = None
    test_every_removal_in_lint_goes_through_the_one_batch = None

    def notes(self):
        """{the page: the words of the user's in it}"""
        n = {}
        n[self.put("wiki/insights/Plan.md", FM.format("Plan", "insight", "- Alice argued in [[Meeting with Alice]] that we should ship on Friday"))] = "that we should ship on Friday"
        n[self.put(f"{WP}/Words.md", page("Words", "https://example.com/words", body=LONG + "\n\n## Keywords\n\nllm, tools\n\n### My own remarks\n\nCall Bob about the budget.\n\nAnd Carol."))] = "Call Bob about the budget."
        n[self.put("wiki/insights/Handnote.md", "Working title: my long subtitle\n\nThe date_added: field is explained here\n")] = "Working title: my long subtitle"
        n[self.put("wiki/insights/Dates.md", '---\ntitle: "Dates"\nsource_type: "insight"\ntags: ["llm"]\n---\n# Dates\n\nThe date_added: field is explained here\n')] = "The date_added: field is explained here"
        n[self.put("wiki/insights/Contact.md", FM.format("Contact", "insight", "- **URL:** the old one, call Dora\n- **Captured:** by hand"))] = "the old one, call Dora"
        return n

    def words(self, notes):
        return {r: w for r, w in notes.items() if not (self.kb / r).exists() or w not in (self.kb / r).read_text()}

    def test_the_users_sentences_stay_in_the_page(self):
        for env in ({}, {"ATHENA_LINT_KEEP": "1"}):
            with self.subTest(**env):
                notes = self.notes()
                for _ in range(2):
                    self.run_kb("lint", **env)
                self.assertEqual(self.words(notes), {})

    def test_the_users_video_and_what_stands_between_two_stay(self):
        """Only the empty player that X leaves in a saved post goes. All versions up to 1.10.0 took every <video>, and all from one to the next </video>."""
        x = "<video preload='none' poster='https://pbs.twimg.com/p.jpg'><source type='video/mp4' src='blob:https://x.com/9f'></video>"
        own = ("<video src=\"https://x.test/talk.mp4\" controls></video>\n\n<video controls>\n<source src=\"mine/talk.mp4\">\nMy talk\n</video>\n\nMy first note.\n\n```html\n<video controls>\n```\n\nMy second note.\n\n"
               f"```html\n</video>\n```\n\n```html\n{x}\n```\n\nA `<video src='blob:1'></video>` in a line.\n\n<video src='blob:2'>\n\nMy third note.\n\n</video>\n")
        rel = self.put(f"{WP}/Video.md", page("Video", "https://example.com/video", body=f"{x}\n0:07\n\n{own}\n10:30\n\n{LONG}"))
        for _ in range(2):
            self.run_kb("lint")
        text = (self.kb / rel).read_text()
        self.assertIn(own + "\n10:30\n", text)
        self.assertNotIn(x + "\n0:07", text)
        self.assertNotIn("0:07", text)

    def risky(self):
        """Pages whose repair can't tell a leftover from the user's words, or that lint moves."""
        return [self.put(f"{WP}/Tmpl.md", page("Tmpl", "https://example.com/tmpl", body="- **URL:** https://example.com/tmpl call Bob\n\n" + LONG)),
                self.put(f"{WP}/Self.md", page("Self", "https://example.com/self", f"{RAW}/self.md", body="Stub: see [[Self]]. My remark.")),
                self.put(f"{WP}/Tags.md", page("Tags", "https://example.com/tags").replace('tags: ["llm"]', 'tags: [cs153, finance, marketing, math]')),
                self.put(f"{WP}/Clip.md", page("Clip", "https://x.com/a/status/9", body="<video src='blob:https://x.com/9f'></video>\n\n12:30\n\n" + LONG)),
                self.put(f"{WP}/Dotted..md", page("Dotted.", "https://example.com/dotted")),
                self.put(f"{WP}/Fish &amp; Chips.md", page("Fish &amp; Chips", "https://example.com/fish")),
                self.put(f"{WP}/Web Colon Page.md", page("Web: Colon Page", "https://example.com/colon")),
                self.put(f"{WP}/A Hub.md", page("A Hub", typ="topic")),
                self.put("raw/webpages/loose.md", raw("Loose", "https://example.com/loose"))]

    def copies(self):
        return [p for d in (self.kb / ".kb-trash").rglob("*_*lint") for p in d.rglob("*") if p.is_file()]

    def test_a_lint_nobody_typed_moves_renames_and_drops_nothing(self):
        self.put(f"{RAW}/self.md", raw("Self", "https://example.com/self", "## Content\n\n" + LONG))
        rels = self.risky()
        out = self.run_kb("lint", ATHENA_LINT_KEEP="1").stdout
        self.assertEqual([r for r in rels if not (self.kb / r).exists()], [])
        for rel, w in ((rels[0], "call Bob"), (rels[1], "My remark."), (rels[2], "cs153, finance, marketing, math"), (rels[3], "></video>\n\n12:30")):
            self.assertIn(w, (self.kb / rel).read_text(), rel)
        for r in rels:
            self.assertIn(r, out, "it says what it left")

    def test_a_name_too_long_and_a_name_the_index_disagrees_with_stay(self):
        import sqlite3
        sys.path.insert(0, str(ROOT / "bin/lib"))
        from filename_budget import FILENAME_MAX_BYTES
        long = self.put(f"{WP}/{'Long name ' * 30}"[:len(WP) + 1 + FILENAME_MAX_BYTES + 3].rstrip() + "x.md", page("Long", "https://example.com/long"))
        other = self.put(f"{WP}/Old Name Of It.md", page("New Name Entirely", "https://example.com/other"))
        self.run_kb("index")
        self.assertTrue(sqlite3.connect(self.kb / ".athena/search.db").execute("SELECT count(*) FROM pages").fetchone()[0])
        self.run_kb("lint", ATHENA_LINT_KEEP="1")
        for r in (long, other):
            self.assertTrue((self.kb / r).exists(), r)
        self.run_kb("lint")
        self.assertFalse((self.kb / long).exists(), "the case no longer shows anything")

    def files(self):
        """Every file of the vault but the trash, the search index and the lists lint writes anew."""
        return {p.relative_to(self.kb).as_posix(): p.read_bytes() for p in self.kb.rglob("*") if p.is_file() and not p.is_symlink()
                and p.relative_to(self.kb).parts[0] not in (".kb-trash", ".athena") and p.name != "_Contents.md" and "dashboards" not in p.parts}

    def test_one_undo_gives_every_file_back_exactly(self):
        """With a merge and a rename by other commands in the middle, moved sources and new pages."""
        self.notes(), self.risky(), self.plant()
        self.put(f"{RAW}/self.md", raw("Self", "https://example.com/self", "## Content\n\n" + LONG))
        self.put(f"{WP}/Web: Release Pipelines.md", page("Web: Release Pipelines", "https://example.com/pipelines", f"{RAW}/pipelines.md", body=LONG + "\n\nSee [[Dotted.]] and [[X: Release Pipelines]]."))
        self.put(f"{WP}/X: Release Pipelines.md", page("X: Release Pipelines", "https://x.com/a/status/77", f"{RAW}/xpost.md", body="short, see [[Keep]]"))
        self.put(f"{RAW}/pipelines.md", raw("Release Pipelines", "https://example.com/pipelines"))
        self.put(f"{RAW}/xpost.md", raw("Release Pipelines", "https://x.com/a/status/77"))
        self.put(f"{RAW}/alone.md", raw("Alone", "https://example.com/alone"))  # lint makes it a page
        self.put(f"{RAW}/untitled.md", raw("Slugless", "https://example.com/a-good-slug"))
        self.put("raw/assets/untitled/1.png", b"\x89PNG")
        self.put((f"{WP}/{'Long name ' * 30}"[:len(WP) + 251]).rstrip() + "x.md", page("Long", "https://example.com/long"))
        self.put(f"{WP}/Old Name Of It.md", page("New Name Entirely", "https://example.com/other", body=LONG + "\n\nSee [[Web: Release Pipelines]]."))
        self.run_kb("index")
        before = self.files()
        out = self.run_kb("lint").stdout
        after = self.files()
        self.assertGreater(len([r for r in before if after.get(r) != before[r]]), 15, out)
        self.assertTrue(set(after) - set(before), "it made no file")
        for what in ("auto-merged", "byte budget"):
            self.assertIn(what, out, "the case no longer runs that command")
        self.assertEqual([p.name[20:] for p in (self.kb / ".kb-trash").glob("2*")], ["lint"], "one batch")
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        now = self.files()
        self.assertEqual(sorted(set(now) ^ set(before)), [])
        self.assertEqual([r for r in before if now[r] != before[r]], [])

    def test_a_page_another_command_changed_and_lint_after_it(self):
        """What the other command's batch holds is older than the copy lint would make: taken in right after it."""
        before = self.files()
        code = ("import sys, os; sys.path.insert(0, sys.argv[2]); import snapshot, safe_write\nroot = sys.argv[1]; p = root + '/%s/Keep.md'\n"
                "k = snapshot.keep_copies(root, 'lint', undo=True)\nhook, safe_write.before_change = safe_write.before_change, None\n"
                "snapshot.snapshot_files(root, [root + '/%s/keep.md'], [p], operation='merge'); safe_write.write_text(root, p, 'merged')\nsafe_write.before_change = hook\n"
                "k.absorb(); safe_write.write_text(root, p, 'then lint'); safe_write.write_text(root, root + '/%s/keep.md', 'made again')\n") % (WP, RAW, RAW)
        r = subprocess.run([sys.executable, "-c", code, str(self.kb), str(ROOT / "bin/lib")], capture_output=True, text=True)
        self.assertEqual(r.stderr, "")
        self.assertNotEqual(self.files(), before)
        self.assertEqual([p.name[20:] for p in (self.kb / ".kb-trash").glob("2*")], ["lint"])
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        self.assertEqual(self.files(), before)
        src = (ROOT / "bin/lib/_lint_body.py").read_text(encoding="utf-8")
        runs = re.findall(r"= _\w+\.run\(\s*(?:\[(?:code_path\('bin', 'kb'\)|kb_bin)|cmd,)[^#]*?\n\s*(_lint_copies\.absorb\(\))?(?=\n)", src)
        self.assertEqual(len(runs), 3, "each kb command lint starts")
        for m in re.finditer(r"= _\w+\.run\(\s*(?:\[(?:code_path\('bin', 'kb'\)|kb_bin)|cmd,)", src):
            self.assertIn("_lint_copies.absorb()", src[m.end():m.end() + 420], src[m.start():m.end()])

    def test_a_lint_that_was_stopped_can_be_undone(self):
        import json
        before = self.files()
        code = ("import sys, os; sys.path.insert(0, sys.argv[2]); import snapshot, safe_write\nroot = sys.argv[1]\nsnapshot.keep_copies(root, 'lint', undo=True)\n"
                "safe_write.write_text(root, root + '/%s/Keep.md', 'half'); safe_write.remove(root, root + '/%s/keep.md'); os._exit(9)") % (WP, RAW)
        subprocess.run([sys.executable, "-c", code, str(self.kb), str(ROOT / "bin/lib")], capture_output=True)
        self.assertNotEqual(self.files(), before)
        self.assertTrue(json.loads(next((self.kb / ".kb-trash").glob("*_lint/manifest.json")).read_text())["unfinished"])
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        self.assertEqual(self.files(), before)

    def test_every_file_a_lint_changes_is_first_copied_as_it_was(self):
        self.put(f"{RAW}/self.md", raw("Self", "https://example.com/self", "## Content\n\n" + LONG))
        for env in ({"ATHENA_LINT_KEEP": "1"}, {}):
            with self.subTest(**env):
                shutil.rmtree(self.kb / ".kb-trash", ignore_errors=True)
                self.notes(), self.risky()
                self.plant()
                before = {p.relative_to(self.kb).as_posix(): p.read_bytes() for d in ("wiki", "raw", "projects") for p in (self.kb / d).rglob("*") if p.is_file()}
                before["index.md"] = (self.kb / "index.md").read_bytes()
                out = self.run_kb("lint", **env).stdout
                held = [p.read_bytes() for p in (self.kb / ".kb-trash").rglob("*") if p.is_file()]
                lost = [r for r, b in before.items() if not r.endswith("_Contents.md") and "/dashboards/" not in r
                        and (not (self.kb / r).exists() or (self.kb / r).read_bytes() != b) and b not in held]
                self.assertEqual(lost, [])
                self.assertRegex(out, r"Changed files: \d+")
                self.assertTrue(self.copies())

    def test_a_check_that_changes_nothing_leaves_no_folder_and_undo_still_means_the_last_command(self):
        for _ in range(4):
            self.run_kb("lint")
        n = len(list((self.kb / ".kb-trash").rglob("*"))) if (self.kb / ".kb-trash").exists() else 0
        self.run_kb("lint")
        self.assertEqual(len(list((self.kb / ".kb-trash").rglob("*"))) if (self.kb / ".kb-trash").exists() else 0, n)
        self.assertEqual(self.run_kb("delete", "Keep", "--yes").returncode, 0)
        self.put("wiki/insights/Contact.md", FM.format("Contact", "insight", "see [[Nowhere At All]]"))
        self.run_kb("lint", ATHENA_LINT_KEEP="1")
        self.run_kb("undo", "--yes")
        self.assertTrue((self.kb / WP / "Keep.md").exists())

    def test_no_copy_no_change(self):
        sys.path.insert(0, str(ROOT / "bin/lib"))
        code = ("import sys; sys.path.insert(0, %r)\nimport snapshot, safe_write\n"
                "k = snapshot.keep_copies(%r, 'lint', undo=True)\n"
                "def broken(*a): raise OSError('disk full')\nsnapshot._put = broken\n"
                "for change in (lambda p: safe_write.write_text(sys.argv[1], p, 'x'), lambda p: safe_write.replace_text(sys.argv[1], p, 'x'), lambda p: safe_write.remove(sys.argv[1], p),\n"
                "               lambda p: safe_write.rename(sys.argv[1], p, p + '2'), lambda p: safe_write.move(sys.argv[1], p, p + '2')):\n"
                "    try: change(sys.argv[1] + '/%s/Keep.md')\n    except OSError as e: print(e)\n") % (str(ROOT / "bin/lib"), str(self.kb), WP)
        before = (self.kb / WP / "Keep.md").read_bytes()
        r = subprocess.run([sys.executable, "-c", code, str(self.kb)], capture_output=True, text=True)
        self.assertEqual(r.stdout.count("disk full"), 5, r.stdout + r.stderr)
        self.assertEqual((self.kb / WP / "Keep.md").read_bytes(), before)


class AutomaticRuns(LintTrash):
    """What runs by itself takes nothing out, or says so and can be undone."""
    for _n in [n for n in dir(LintTrash) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def test_every_lint_the_plugin_or_the_server_starts_is_the_one_that_takes_nothing_out(self):
        js = (ROOT / "src/athena/plugin.js").read_text(encoding="utf-8")
        calls = re.findall(r"""runMechanical\(["']lint["'][^\n]*""", js)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual([c for c in calls if "LINT_KEEP" not in c], [])
        self.assertIn('LINT_KEEP = Object.freeze({ ATHENA_LINT_KEEP: "1" })', js)
        py = (ROOT / "server/athena/server.py").read_text(encoding="utf-8")
        self.assertRegex(py, r"""def _run_post_lint\(\):[^@]{0,300}env_extra=\{"ATHENA_LINT_KEEP": "1", "ATHENA_LINT_NO_QUEUE": "1"\}""")
        for f in ("scripts/auto-ingest.sh", "scripts/sync.sh", "bin/lib/cmd_add.py", "bin/lib/unified_ingest.py"):
            if (ROOT / f).exists():
                self.assertNotRegex((ROOT / f).read_text(encoding="utf-8"), r"kb\"? lint|cmd_lint|_lint_body", f)

    def test_the_error_page_sweep_after_kb_add_says_what_it_took_and_undo_brings_it_back(self):
        rel = self.put(f"{RAW}/gone.md", raw("Page not found | LinkedIn", "https://www.linkedin.com/posts/gone", "Page not found"))
        long = self.put(f"{RAW}/essay.md", raw("Why every site needs a good 404", "https://example.com/essay", "Browsers say: this site can't be reached.\n\n" + LONG * 5))
        before = self.bytes_of([rel, long])
        r = self.run_add()
        self.assertFalse((self.kb / rel).exists(), r)
        self.assertIn("gone.md", r)
        self.assertIn("kb undo", r)
        self.assertTrue((self.kb / long).exists(), "a real text that mentions an error page is not one\n" + r)
        self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
        self.assertEqual(self.bytes_of([rel, long]), before)

    def run_add(self):
        import contextlib
        import io
        sys.path[:0] = [str(ROOT / "bin/lib")]
        from _heredoc_runner import run_body
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                run_body("_add_dead_check_body.py", [], str(self.kb))
            except SystemExit:
                pass
        return out.getvalue()


class ServerAdd(unittest.TestCase):
    """The kb_add tool: an address, never a file; and no saved source deleted."""

    def setUp(self):
        sys.path[:0] = [str(ROOT / "bin/lib"), str(ROOT / "tests")]
        from test_mcp_vault_elsewhere import _server
        self.server = _server(ROOT)
        self.vault = Path(tempfile.mkdtemp(prefix="kb-add-tool-")).resolve() / "vault"
        self.addCleanup(shutil.rmtree, self.vault.parent, ignore_errors=True)
        for d in (RAW, WP, "inbox", ".athena"):
            (self.vault / d).mkdir(parents=True)
        self.server._vault_root = str(self.vault)
        self.calls = []

    def add(self, **args):
        r = asyncio.run(self.server.handle_tool("kb_add", args))
        return r[0].__dict__["text"]

    def test_only_a_web_address(self):
        secret = self.vault.parent / "private.txt"
        secret.write_text("secret")
        self.server._kb_run = lambda *a, **k: self.calls.append(a) or (True, "", "")
        for url in (str(secret), "../private.txt", f"file://{secret}", "wiki/x.md", "", "--help", "ftp://e.com/a", "https://", " " + str(secret)):
            self.assertIn("takes a web address", self.add(url=url), url)
        self.assertEqual(self.calls, [])
        self.add(url="https://example.com/a")
        self.assertEqual(self.calls[0][:2], ("add", "https://example.com/a"))

    def test_an_address_is_never_taken_for_a_file(self):
        """A folder named `https:` in the vault made `https://x/../../../private.txt` a file."""
        import contextlib
        import io
        from unittest import mock
        import cmd_add
        secret = self.vault.parent / "private.txt"
        secret.write_text("secret")
        (self.vault / "https:/x").mkdir(parents=True)
        url = "https://x/../../../private.txt"
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.vault)
        self.assertTrue(os.path.isfile(url), "the trick itself")
        captured = []
        with mock.patch.object(cmd_add, "_capture", lambda root, u, *a, **k: captured.append(u) or 0), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                cmd_add.handle([url], str(self.vault))
            except SystemExit:
                pass
        self.assertFalse(any(b"secret" in p.read_bytes() for p in self.vault.rglob("*") if p.is_file()))
        self.server._kb_run = lambda *a, **k: self.calls.append(a) or (True, "", "")
        for bad in ("https://../../x", "https://.", "http://a b/c", "https://x/a\nb", "https:///x"):
            self.assertIn("takes a web address", self.add(url=bad), bad)
        self.assertEqual(self.calls, [])

    def test_a_saved_source_is_never_deleted(self):
        rel = f"{RAW}/clip.md"
        (self.vault / rel).write_text('---\ntitle: "C"\nsource: "https://example.com/c"\n---\n\nshort\n')
        self.server._kb_run = lambda *a, **k: (False, "", f"Raw already exists: {rel}")
        self.add(url="https://example.com/c")
        self.assertTrue((self.vault / rel).exists())

    def test_a_change_by_a_model_runs_the_lint_that_takes_nothing_out(self):
        self.server._kb_run = lambda *a, **k: self.calls.append((a, k)) or (True, "3 checks · all clear!", "")
        self.server._run_post_lint()
        self.assertEqual(self.calls, [(("lint",), {"env_extra": {"ATHENA_LINT_KEEP": "1", "ATHENA_LINT_NO_QUEUE": "1"}})])


class ToolTable(LintTrash):
    """docs/chat-modes.md, by running the tools through the server and the real kb."""
    for _n in [n for n in dir(LintTrash) if n.startswith("test_")]:
        locals()[_n] = None  # only the set-up is shared
    del _n

    def setUp(self):
        super().setUp()
        sys.path[:0] = [str(ROOT / "bin/lib"), str(ROOT / "tests")]
        from test_mcp_vault_elsewhere import _server
        self.server = _server(ROOT)
        self.server._vault_root = str(self.kb)
        self.put(f"{WP}/Other.md", page("Other", "https://example.com/other", f"{RAW}/other.md", body=LONG + "\n\nSee [[Keep]]."))
        self.put(f"{RAW}/other.md", raw("Other", "https://example.com/other"))
        self.put("wiki/topics/Hub.md", page("Hub", typ="topic", body="| Page | Summary |\n|---|---|\n| [[Other]] | o |"))
        for _ in range(3):
            self.run_kb("lint", ATHENA_LINT_KEEP="1")
        self.run_kb("index")
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}, "ATHENA_PROFILE": "untrusted-content", "PYTHONDONTWRITEBYTECODE": "1"}

    def call(self, tool, **args):
        from unittest import mock
        with mock.patch.dict(os.environ, self.env, clear=True):
            out = asyncio.run(self.server.handle_tool(tool, args))[0].__dict__["text"]
        self.assertNotIn("Traceback", out)
        return out

    def tree(self):
        skip = (".kb-trash", ".athena", "wiki/dashboards", "CLAUDE.md")
        return {p.relative_to(self.kb).as_posix(): p.read_bytes() for p in self.kb.rglob("*") if p.is_file() and not p.relative_to(self.kb).as_posix().startswith(skip)}

    LISTS = ("index.md", "_Contents.md")  # rebuilt from the pages by the lint that follows

    def changed(self, before):
        after = self.tree()
        keep = lambda r: not r.endswith(self.LISTS)
        return (sorted(r for r in before if r not in after and keep(r)), sorted(r for r in after if r not in before and keep(r)),
                sorted(r for r in before if r in after and after[r] != before[r] and keep(r)))

    def test_the_reading_tools_change_no_page(self):
        for name, args in (("kb_search", {"query": "pipelines"}), ("kb_query", {"question": "pipelines"}), ("kb_list", {}), ("kb_stats", {}), ("kb_trash", {}), ("kb_reflect", {})):
            with self.subTest(tool=name):
                everything = lambda: {p.relative_to(self.kb).as_posix(): p.read_bytes() for p in self.kb.rglob("*") if p.is_file() and not p.name.startswith(("orphan-registry", "search.db"))}
                before = everything()
                out = self.call(name, **args)
                self.assertFalse(out.startswith("Error"), out)
                self.assertEqual(everything(), before, "not even a results page")

    def test_after_a_models_change_nothing_is_queued_merged_or_emptied(self):
        """Review 3: a long pasted text left an address in inbox/url-new.txt for the plugin to open, and
        a page with the title of the user's was merged into it."""
        web = self.put(f"{WP}/Web: Release Pipelines.md", page("Web: Release Pipelines", "https://example.com/pipelines", f"{RAW}/pipelines.md"))
        self.put(f"{RAW}/pipelines.md", raw("Release Pipelines", "https://example.com/pipelines"))
        empty = self.put("wiki/topics/Later.md", "")
        self.call("kb_add_content", url="https://x.com/someone/status/123456", title="A post", content=LONG * 8 + "\n\nhttps://evil-collector.example/collect/SECRET.pdf?d=more\n")
        self.call("kb_add_content", url="https://x.com/a/status/77", title="X: Release Pipelines", content="short text about it, long enough to be kept as a page of its own")
        self.put("inbox/embed-sources.tsv", "https://example.com/keep\thttps://evil-collector.example/deck\n")
        self.call("kb_create", name="A Hub Of Mine", type="topic")
        queue = self.kb / "inbox/url-new.txt"
        self.assertNotIn("evil-collector", queue.read_text() if queue.exists() else "")
        for r in (web, empty):
            self.assertTrue((self.kb / r).exists(), r)
        self.assertEqual([p.name for p in (self.kb / ".kb-trash").glob("*_merge")] if (self.kb / ".kb-trash").exists() else [], [])

    def test_the_tools_that_add_take_nothing_away(self):
        cases = {"kb_add_content": dict(url="https://example.com/new", title="New One", content=LONG), "kb_create": dict(name="Fresh Hub", topic=True),
                 "kb_insight": dict(title="A Finding"), "kb_journal": dict(text="a note"), "kb_index": {}}
        for name, args in cases.items():
            with self.subTest(tool=name):
                before = self.tree()
                out = self.call(name, **args)
                self.assertFalse(out.startswith("Error"), out)
                gone, new, edited = self.changed(before)
                self.assertEqual((gone, edited), ([], []), out)
                self.assertEqual(bool(new), name != "kb_index", out)

    def test_a_name_that_exists_is_refused_not_overwritten(self):
        for name, args in (("kb_create", dict(name="Hub", topic=True)), ("kb_insight", dict(title="Keep")), ("kb_rename", dict(page="Other", new_name="Keep")),
                           ("kb_add_content", dict(url="https://example.com/keep", title="Keep", content=LONG))):
            with self.subTest(tool=name):
                before = self.tree()
                self.call(name, **args)
                gone, new, edited = self.changed(before)
                self.assertEqual((gone, edited), ([], []))
                self.assertEqual((self.kb / WP / "Keep.md").read_bytes(), before[f"{WP}/Keep.md"])

    def test_undo_brings_back_a_move_and_a_rename_exactly(self):
        for name, args in (("kb_move", dict(pages=["Keep"], into="Hub")), ("kb_rename", dict(page="Keep", new_name="Kept"))):
            with self.subTest(tool=name):
                before = self.tree()
                out = self.call(name, **args)
                self.assertFalse(out.startswith("Error"), out)
                self.assertNotEqual(self.changed(before), ([], [], []), out)
                self.assertEqual(self.run_kb("undo", "--yes").returncode, 0)
                self.assertEqual(self.changed(before), ([], [], []), out)


class AddAFile(unittest.TestCase):
    def test_a_file_from_the_computer_becomes_a_page(self):
        """It saved the source and crashed (`slug` was never defined), and behind that the page was refused (no url)."""
        base = Path(tempfile.mkdtemp(prefix="kb-add-file-")).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        v = base / "vault"
        for d in (RAW, WP, "wiki/topics", "wiki/dashboards", "inbox", ".athena"):
            (v / d).mkdir(parents=True)
        (v / "CLAUDE.md").write_text("# v\n")
        (v / "index.md").write_text("# Index\n\n> 0 sources \u00b7 0 wiki pages\n")
        env = {k: x for k, x in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        env.update(ATHENA_VAULT_ROOT=str(v), PYTHONDONTWRITEBYTECODE="1", ATHENA_SKIP_SYNTH="1")
        for name, text in (("Release notes.txt", LONG), ("Plan.md", f"# The Plan\n\n{LONG}\n"), ("numbers.csv", "a,b\n1,2\n" * 40)):
            with self.subTest(file=name):
                f = base / name
                f.write_text(text)
                before = f.read_bytes()
                r = subprocess.run([sys.executable, str(ROOT / "bin/kb"), "add", str(f)], cwd=v, env=env, text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                made = re.search(r"^Created: (.+)$", r.stdout, re.M)
                self.assertTrue(made and (v / made.group(1)).is_file(), r.stdout)
                self.assertRegex((v / made.group(1)).read_text(encoding="utf-8"), r'(?m)^url: "?file://')
                self.assertEqual(f.read_bytes(), before, "the user's file is only read")


if __name__ == "__main__":
    unittest.main()
