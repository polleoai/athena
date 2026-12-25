"""`kb recapture <page>` re-captures a webpage raw in place.

The fresh capture replaces the raw only when the tables are what it adds: the
text outside tables must match the old raw (word for word, after markup,
entities and link targets are set aside; cell text that sat flat in the old raw
and is now inside a table counts as unchanged). If the page itself changed
(rewritten, paywalled, gone) the old raw is kept and the percent changed is
reported. A write goes through raw_guard: the old raw lands in a .kb-trash
batch, the audit log records it, and `kb undo` restores it. The frontmatter and
the capture header are kept; only the captured body is replaced. Without
--yes nothing is written: the command reports what it would do.

Fence: every test runs in its own temp vault, and the module swaps the real
fetcher for one that raises, so nothing here reaches the network or the
user's vault.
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

import cmd_recapture as rc  # noqa: E402


def _no_network(url):
    raise AssertionError(f"test reached the real fetcher for {url}")


_FENCE = mock.patch.object(rc, "fetch_body", _no_network)


def setUpModule():
    _FENCE.start()


def tearDownModule():
    _FENCE.stop()


URL = "https://example.com/docs/recipe-cards"
RAW = "raw/webpages/artifacts/example-com-docs-recipe-cards.md"
PAGE = "Web: Recipe Cards"

PARAS = [
    "A recipe card is the global description of one dish for use in every kitchen of the company.",
    "A kitchen copy is the local version for use in a specific kitchen and it keeps that oven's settings.",
    "When the head cook approves a card a kitchen copy is written into the binder of each kitchen.",
    "The recipe card serves as the model from which the usual amounts and cooking times are taken.",
]
FLAT_CELLS = "Step\nDescription\n1\nWrite the card in the main kitchen\n2\nApproval writes a kitchen copy\n"
TABLE = ("| Step | Description |\n|---|---|\n| 1 | Write the card in the main kitchen |\n"
         "| 2 | Approval writes a kitchen copy |\n")

OLD_BODY = "\n\n".join(PARAS[:2]) + "\n\n" + FLAT_CELLS + "\n" + "\n\n".join(PARAS[2:]) + "\n"
FM = (f'---\ntitle: "Recipe Cards"\nsource: "{URL}"\ncaptured_at: "2026-05-08T12:00:00Z"\n'
      f'clipped_via: "kb-capture"\nclipped_at: "2026-05-07"\n---\n\n')
HEADER = "# Recipe Cards\n- **Clipped:** 2026-05-07\n- **Content fetched:** yes (12 lines)\n\n## Content\n\n"
OLD_RAW = FM + HEADER + OLD_BODY

NEW_TABLES = "\n\n".join(PARAS[:2]) + "\n\n" + TABLE + "\n" + "\n\n".join(PARAS[2:]) + "\n"
# Same words, new markup: bold, a heading level, an entity, a link with a target.
NEW_FORMAT = ("## " + PARAS[0].replace("global", "**global**") + "\n\n" + PARAS[1].replace(" is ", " is&nbsp;", 1).replace("specific kitchen", "[specific kitchen](https://example.com/x)")
              + "\n\n" + TABLE + "\n" + "\n\n".join(PARAS[2:]) + "\n")
NEW_REWRITTEN = ("Writing a new card now starts from the planning page and a guided wizard.\n\n"
                 "Pick a kitchen in the drop-down; one kitchen is enough for most small cafes and their guests.\n\n"
                 + TABLE)
NEW_PAYWALL = "Subscribe to keep reading.\n\n" + TABLE
NEW_SAME = OLD_BODY


class Vault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-recapture-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        for d in (".athena", "raw/webpages/artifacts", "raw/papers", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / RAW).write_text(OLD_RAW, encoding="utf-8")
        self.page(PAGE, RAW)

    def page(self, name, raw, url=URL):
        (self.kb / "wiki/format/webpages" / f"{name}.md").write_text(
            f'---\ntitle: "{name}"\nsource_type: "webpage"\nurl: "{url}"\nraw_path: "{raw}"\n'
            f'related:\nsummary: "s"\n---\n\nBody.\n', encoding="utf-8")

    def run_with(self, body, *extra, page=PAGE):
        """Run the handler with a fetcher that returns body; (rc, stdout, urls fetched)."""
        seen = []

        def fetch(url):
            seen.append(url)
            if isinstance(body, Exception):
                raise body
            return body

        out = []
        with mock.patch.object(rc, "fetch_body", fetch), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(str(x) for x in a))):
            code = rc.handle([page, *extra], str(self.kb))
        return code, "\n".join(out), seen

    def raw_text(self):
        return (self.kb / RAW).read_text(encoding="utf-8")

    def batches(self):
        t = self.kb / ".kb-trash"
        return sorted(p for p in t.iterdir() if p.is_dir()) if t.exists() else []

    def audit(self):
        p = self.kb / ".athena" / "audit.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


class TableOnly(Vault):
    def test_a_capture_that_adds_only_tables_is_written_through_raw_guard(self):
        code, out, seen = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [URL])
        new = self.raw_text()
        self.assertIn(TABLE.strip(), new)
        self.assertNotIn("Step\nDescription\n1\n", new, "the flat cells are replaced by the table")
        self.assertIn("written", out)
        # The old bytes are in one .kb-trash batch; the audit log says kb recapture.
        self.assertEqual(len(self.batches()), 1)
        saved = list(self.batches()[0].rglob("*.md"))
        self.assertTrue(any(p.read_text(encoding="utf-8") == OLD_RAW for p in saved), saved)
        self.assertTrue(any(e.get("tool") == "kb recapture" for e in self.audit()), self.audit())

    def test_frontmatter_and_header_are_kept_and_the_recapture_is_stamped(self):
        self.run_with(NEW_TABLES, "--yes")
        new = self.raw_text()
        fm_end = new.index("\n---\n", 4)
        fm = new[:fm_end]
        for line in FM.strip().splitlines()[1:-1]:
            self.assertIn(line, fm)
        self.assertIn("recaptured_at:", fm)
        self.assertRegex(fm, r'recaptured_with: "arcus-provider-runtime [^"]+"')
        self.assertIn(HEADER, new, "the capture header up to ## Content is unchanged")
        self.assertTrue(new.endswith(NEW_TABLES), "the body is the fresh capture")

    def test_markup_entities_and_link_targets_are_not_a_change(self):
        code, out, _ = self.run_with(NEW_FORMAT, "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn(TABLE.strip().splitlines()[0], self.raw_text())

    def test_kb_undo_restores_the_old_raw(self):
        self.run_with(NEW_TABLES, "--yes")
        import snapshot
        snapshot.restore_last(str(self.kb), reason="test")
        self.assertEqual(self.raw_text(), OLD_RAW)

    def test_the_wiki_page_is_not_touched_and_the_next_step_is_named(self):
        wiki = self.kb / "wiki/format/webpages" / f"{PAGE}.md"
        before = wiki.read_bytes()
        code, out, _ = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(wiki.read_bytes(), before)
        self.assertIn(f'kb refresh-wiki "{PAGE}"', out)


class Guard(Vault):
    def assert_kept(self, body, *extra, rc_expected=3):
        code, out, _ = self.run_with(body, "--yes", *extra)
        self.assertEqual(code, rc_expected, out)
        self.assertEqual(self.raw_text(), OLD_RAW)
        self.assertEqual(self.batches(), [])
        return out

    def test_a_rewritten_page_keeps_the_old_raw_and_reports_the_percent(self):
        out = self.assert_kept(NEW_REWRITTEN)
        self.assertRegex(out, r"\b\d+(\.\d)?% changed")
        self.assertIn("kept", out)

    def test_a_paywalled_page_keeps_the_old_raw(self):
        self.assert_kept(NEW_PAYWALL)

    def test_an_empty_capture_keeps_the_old_raw(self):
        self.assert_kept("")

    def test_one_new_sentence_outside_a_table_is_a_change(self):
        extra = " ".join(["Additional sentence about kitchens and approval steps"] * 4) + ".\n\n"
        self.assert_kept(extra + NEW_TABLES)

    def test_the_limit_is_a_flag(self):
        extra = "Additional sentence about kitchens and approval steps and owners here.\n\n"
        pct = rc.change_percent(OLD_BODY, extra + NEW_TABLES)
        self.assertGreater(pct, 5.0)
        code, out, _ = self.run_with(extra + NEW_TABLES, "--yes", "--max-change", str(pct + 1))
        self.assertEqual(code, 0, out)

    def test_same_text_with_no_new_table_writes_nothing(self):
        code, out, _ = self.run_with(NEW_SAME, "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn("no new table", out)
        self.assertEqual(self.raw_text(), OLD_RAW)
        self.assertEqual(self.batches(), [])

    def test_a_fetch_failure_changes_nothing(self):
        code, out, _ = self.run_with(RuntimeError("HTTP 403"), "--yes")
        self.assertEqual(code, 1, out)
        self.assertIn("403", out)
        self.assertEqual(self.raw_text(), OLD_RAW)
        self.assertEqual(self.batches(), [])


class DryRun(Vault):
    def test_without_yes_it_reports_and_writes_nothing(self):
        code, out, _ = self.run_with(NEW_TABLES)
        self.assertEqual(code, 0, out)
        self.assertIn("would write", out)
        self.assertIn("--yes", out)
        self.assertEqual(self.raw_text(), OLD_RAW)
        self.assertEqual(self.batches(), [])
        self.assertEqual(self.audit(), [])


class Layouts(Vault):
    def test_a_web_clipper_raw_keeps_its_frontmatter_and_replaces_the_body(self):
        raw = "raw/webpages/artifacts/clip.md"
        fm = f'---\ntitle: "Clip"\nsource: "{URL}"\ntags:\n  - "clippings"\n---\n'
        (self.kb / raw).write_text(fm + OLD_BODY, encoding="utf-8")
        self.page("Clip Page", raw)
        code, out, _ = self.run_with(NEW_TABLES, "--yes", page="Clip Page")
        self.assertEqual(code, 0, out)
        new = (self.kb / raw).read_text(encoding="utf-8")
        self.assertTrue(new.startswith('---\ntitle: "Clip"\nsource: "' + URL + '"\ntags:\n  - "clippings"\n'), new[:200])
        self.assertTrue(new.endswith(NEW_TABLES))


class Refusals(Vault):
    def refused(self, *argv, expect=None):
        seen = []
        out = []
        with mock.patch.object(rc, "fetch_body", lambda u: seen.append(u) or NEW_TABLES), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(str(x) for x in a))):
            code = rc.handle(list(argv), str(self.kb))
        text = "\n".join(out)
        self.assertNotEqual(code, 0, text)
        self.assertEqual(seen, [], "nothing is fetched when the page is refused")
        if expect:
            self.assertIn(expect, text)
        self.assertEqual(self.raw_text(), OLD_RAW)

    def test_no_page_name(self):
        self.refused("--yes", expect="Usage")

    def test_unknown_page(self):
        self.refused("No Such Page", "--yes", expect="not found")

    def test_a_page_without_raw_path(self):
        (self.kb / "wiki/format/webpages" / "Bare.md").write_text('---\ntitle: "Bare"\n---\n\nx\n')
        self.refused("Bare", "--yes", expect="raw_path")

    def test_a_raw_outside_raw_webpages(self):
        raw = "raw/papers/p.md"
        (self.kb / raw).write_text(f'---\nsource: "{URL}"\n---\n\nx\n')
        self.page("Paper", raw)
        self.refused("Paper", "--yes", expect="raw/webpages")

    def test_a_raw_whose_source_is_not_http(self):
        raw = "raw/webpages/artifacts/local.md"
        (self.kb / raw).write_text('---\nsource: "file:///etc/passwd"\n---\n\nx\n')
        self.page("Local", raw)
        self.refused("Local", "--yes", expect="source")

    def test_x_linkedin_and_youtube_have_their_own_capture(self):
        for i, u in enumerate(("https://x.com/a/status/1", "https://www.linkedin.com/posts/a",
                               "https://www.youtube.com/watch?v=a")):
            with self.subTest(url=u):
                raw = f"raw/webpages/artifacts/s{i}.md"
                (self.kb / raw).write_text(f'---\nsource: "{u}"\n---\n\nx\n')
                self.page(f"S{i}", raw, url=u)
                self.refused(f"S{i}", "--yes", expect="own capture")

    def test_a_raw_path_that_leaves_the_vault(self):
        (self.kb / "wiki/format/webpages" / "Esc.md").write_text(
            '---\ntitle: "Esc"\nraw_path: "raw/webpages/../../../etc/hosts"\n---\n\nx\n')
        self.refused("Esc", "--yes")


class ReviewOne(Vault):
    """Review r1: what the first version let through."""

    def write_raw(self, text, raw=RAW):
        (self.kb / raw).write_text(text, encoding="utf-8")
        return text

    def test_a_user_suggestions_block_before_content_is_kept(self):
        header = ("# Recipe Cards\n- **Clipped:** 2026-05-07\n- **Content fetched:** yes (12 lines, via arcus)\n\n"
                  "## User Suggestions\n\n<!-- hints -->\n\n- **Description:** my note on consent\n"
                  "- **Keywords:** recipes, kitchens\n\n## Content\n\n")
        self.write_raw(FM + header + OLD_BODY)
        code, out, _ = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(code, 0, out)
        new = self.raw_text()
        self.assertIn(header, new, "the capture header and the user's hints are kept as they were")
        self.assertTrue(new.endswith(NEW_TABLES))

    def test_old_local_asset_links_refuse_the_write(self):
        for link in ("![chart](../../assets/example-com-docs/0a1b.png)", "![[raw/assets/example-com-docs/0a1b.png]]",
                     "![chart](raw/assets/example-com-docs/0a1b.png)"):
            with self.subTest(link=link):
                old = self.write_raw(FM + HEADER + OLD_BODY + "\n" + link + "\n")
                code, out, _ = self.run_with(NEW_TABLES + "\n![chart](https://example.com/chart.png)\n", "--yes")
                self.assertEqual(code, 3, out)
                self.assertIn("local asset", out)
                self.assertEqual(self.raw_text(), old)
                self.assertEqual(self.batches(), [])

    def test_page_chrome_is_cleaned_as_kb_add_cleans_it(self):
        code, out, _ = self.run_with("# Recipe Cards\n\n-\n-\n\n" + NEW_TABLES, "--yes")
        self.assertEqual(code, 0, out)
        body = self.raw_text().split("## Content\n\n", 1)[1]
        self.assertEqual(body, NEW_TABLES, "the duplicate title and empty share bullets are stripped")

    def test_one_word_dropped_is_a_change_by_default(self):
        new = NEW_TABLES.replace("is the local version", "is the version", 1)
        self.assertNotEqual(new, NEW_TABLES)
        code, out, _ = self.run_with(new, "--yes")
        self.assertEqual(code, 3, out)
        self.assertIn("local", out, "the changed words are shown")
        self.assertEqual(self.raw_text(), OLD_RAW)

    def test_reordered_paragraphs_are_a_change(self):
        new = "\n\n".join(PARAS[2:]) + "\n\n" + TABLE + "\n" + "\n\n".join(PARAS[:2]) + "\n"
        self.assertGreater(rc.change_percent(OLD_BODY, new), 0.0)
        code, out, _ = self.run_with(new, "--yes")
        self.assertEqual(code, 3, out)

    def test_new_table_rows_are_free_but_text_outside_them_is_not(self):
        bigger = NEW_TABLES.replace(TABLE, TABLE + "| 3 | Owners manage the registration |\n")
        self.assertEqual(rc.change_percent(OLD_BODY, bigger), 0.0)

    def test_max_change_must_be_a_finite_percent(self):
        for bad in ("nan", "inf", "-1", "101", "x"):
            with self.subTest(value=bad):
                code, out, seen = self.run_with(NEW_REWRITTEN, "--yes", "--max-change", bad)
                self.assertEqual(code, 1, out)
                self.assertIn("--max-change", out)
                self.assertEqual(seen, [])
                self.assertEqual(self.raw_text(), OLD_RAW)

    def test_single_quoted_frontmatter_values_are_read(self):
        self.write_raw(FM.replace(f'source: "{URL}"', f"source: '{URL}'") + HEADER + OLD_BODY)
        code, out, seen = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(seen, [URL], out)
        self.assertEqual(code, 0, out)

    def test_crlf_raw_is_refused_by_name(self):
        self.write_raw(OLD_RAW.replace("\n", "\r\n"))
        code, out, seen = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(code, 1, out)
        self.assertIn("CRLF", out)
        self.assertEqual(seen, [])

    def test_every_page_on_a_shared_raw_is_named_for_refresh(self):
        self.page("Web: Recipe Cards (twin)", RAW)
        code, out, _ = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn('kb refresh-wiki "Web: Recipe Cards"', out)
        self.assertIn('kb refresh-wiki "Web: Recipe Cards (twin)"', out)

    def test_the_chat_route_passes_max_change(self):
        js = ("const {detectMechanicalCommand:m}=require('./src/athena/kb-commands');"
              "console.log(JSON.stringify(m('kb recapture Web: Recipe Cards --max-change 2')));")
        r = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["args"], ["Web: Recipe Cards", "--max-change", "2"])


class ReviewTwo(Vault):
    """Review r2 and the commit security review."""

    def write_raw(self, text, raw=RAW):
        (self.kb / raw).write_text(text, encoding="utf-8")
        return text

    PRICING = "| Plan | Price |\n|---|---|\n| Basic | ten dollars |\n| Pro | forty dollars |\n| Team | ninety dollars |\n"
    OTHER = "| Region | Zone |\n|---|---|\n" + "".join(f"| r{i} | z{i} |\n" for i in range(6))

    def test_an_old_table_that_vanished_is_a_change(self):
        old = "\n\n".join(PARAS) + "\n\n" + self.PRICING
        self.write_raw(FM + HEADER + old)
        new = "\n\n".join(PARAS) + "\n\n" + self.OTHER
        self.assertGreater(rc.change_percent(old, new), 0.0)
        code, out, _ = self.run_with(new, "--yes")
        self.assertEqual(code, 3, out)

    def test_a_body_that_is_only_a_table_is_measured(self):
        self.assertGreater(rc.change_percent(self.PRICING, self.OTHER), 0.0)

    def test_old_table_rows_kept_in_a_bigger_table_are_unchanged(self):
        old = "\n\n".join(PARAS) + "\n\n" + self.PRICING
        new = "\n\n".join(PARAS) + "\n\n" + self.PRICING + "| Enterprise | call us |\n"
        self.assertEqual(rc.change_percent(old, new), 0.0)

    def test_a_lint_layout_header_is_kept(self):
        header = "# Recipe Cards\n\n## Content\n\n"
        self.write_raw(FM + header + OLD_BODY)
        code, out, _ = self.run_with(NEW_TABLES, "--yes", "--max-change", "2")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.raw_text().endswith("---\n\n" + header + NEW_TABLES), self.raw_text()[-400:])

    def test_a_content_heading_inside_prose_is_refused(self):
        old = self.write_raw(FM + "Intro paragraph of the article itself.\n\n## Content\n\n" + OLD_BODY)
        code, out, seen = self.run_with(NEW_TABLES, "--yes")
        self.assertEqual(code, 1, out)
        self.assertIn("## Content", out)
        self.assertEqual(seen, [])
        self.assertEqual(self.raw_text(), old)

    def test_the_line_diff_has_a_size_cap(self):
        with mock.patch.object(rc, "LINE_CAP", 4), mock.patch.object(rc, "BLOCK_CAP", 10 ** 12):
            self.assertEqual(rc.change_percent(OLD_BODY, NEW_TABLES), 100.0)

    def test_the_word_diff_has_a_size_cap(self):
        new = NEW_TABLES.replace("is the local", "is the very local")
        with mock.patch.object(rc, "BLOCK_CAP", 4):
            capped = rc.change_percent(OLD_BODY, new)
        self.assertGreater(capped, rc.change_percent(OLD_BODY, new))

    def test_cleaning_that_drops_text_the_old_raw_had_is_not_used(self):
        crumb = "Docs Home\n\n"
        self.write_raw(FM + HEADER + crumb + OLD_BODY)
        code, out, _ = self.run_with(crumb + "# Recipe Cards\n\n" + NEW_TABLES, "--yes", "--max-change", "5")
        self.assertEqual(code, 0, out)
        self.assertIn("Docs Home", self.raw_text(), "the cleaner's cut would have dropped a line the old raw kept")

    def test_user_attachments_and_local_images_refuse_the_write(self):
        for link in ("![[Pasted image 20260101.png]]", "![[img.png]]", '<img src="../../assets/a/b.png">',
                     "![x](./assets/b.png)", "![x](attachments/b.png)"):
            with self.subTest(link=link):
                old = self.write_raw(FM + HEADER + OLD_BODY + "\n" + link + "\n")
                code, out, _ = self.run_with(NEW_TABLES, "--yes")
                self.assertEqual(code, 3, out)
                self.assertIn("local", out)
                self.assertEqual(self.raw_text(), old)

    def test_a_remote_image_is_not_a_local_link(self):
        self.write_raw(FM + HEADER + OLD_BODY + "\n![x](https://example.com/b.png)\n")
        code, out, _ = self.run_with(NEW_TABLES + "\n![x](https://example.com/b.png)\n", "--yes")
        self.assertEqual(code, 0, out)

    def test_a_page_with_long_frontmatter_on_a_shared_raw_is_named(self):
        long_rel = "related:\n" + "".join(f'  - "[[Page {i:04d} with a long enough name]]"\n' for i in range(200))
        (self.kb / "wiki/format/webpages" / "Long Twin.md").write_text(
            f'---\ntitle: "Long Twin"\n{long_rel}raw_path: "{RAW}"\n---\n\nx\n', encoding="utf-8")
        code, out, _ = self.run_with(NEW_TABLES, "--yes")
        self.assertIn('kb refresh-wiki "Long Twin"', out)
        self.assertIn(f'kb refresh-wiki "{PAGE}"', out)

    def test_chat_accepts_yes_and_flags_in_either_order(self):
        cases = {"kb recapture P --yes": ["P"],
                 "kb recapture P --max-change 2 --yes": ["P", "--max-change", "2"],
                 "kb recapture P --yes --max-change 2": ["P", "--max-change", "2"]}
        js = ("const {detectMechanicalCommand:m}=require('./src/athena/kb-commands');"
              f"console.log(JSON.stringify({json.dumps(list(cases))}.map(t => m(t).args)));")
        r = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), list(cases.values()))


class Measure(unittest.TestCase):
    """The guard's measure, held directly (mutation found three cases no test held)."""

    def test_link_targets_are_not_words(self):
        old = "See the setup guide and the approval notes for details on kitchens."
        new = ("See the [setup guide](https://learn.example.com/a/b/c?view=graph-rest-1.0) and the "
               "[approval notes](https://learn.example.com/approval/overview#section-two) for details on kitchens.")
        self.assertEqual(rc.change_percent(old, new), 0.0)

    def test_entities_are_read_as_their_characters(self):
        old = "Tom’s café & bar — open late; prices < 10 > 2."
        new = "Tom&rsquo;s caf&eacute; &amp; bar &mdash; open&nbsp;late; prices &lt; 10 &gt; 2."
        self.assertEqual(rc.change_percent(old, new), 0.0)

    def test_flat_cells_moved_into_a_table_are_unchanged(self):
        self.assertEqual(rc.change_percent(OLD_BODY, NEW_TABLES), 0.0)

    def test_a_separator_line_is_not_a_row(self):
        self.assertEqual(rc.table_rows(TABLE), 3)
        self.assertEqual(rc.table_rows("| a | b |\n| :--- | ---: |\n|---|---|\n"), 1)


class Wiring(unittest.TestCase):
    def test_kb_dispatch_routes_recapture(self):
        import kb_dispatch
        self.assertIs(kb_dispatch.PORTED["recapture"], rc.handle)

    def test_an_untrusted_content_vault_refuses_it_because_it_fetches(self):
        import restrict
        self.assertIn("recapture", restrict.REFUSED)
        self.assertNotIn("recapture", restrict.ALLOWED)

    def test_help_lists_it(self):
        import cmd_help
        out = []
        with mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(str(x) for x in a))):
            cmd_help.handle([], str(ROOT))
        self.assertIn("kb recapture <page>", "\n".join(out))

    def test_the_plugin_routes_it_and_asks_first(self):
        js = ("const {detectMechanicalCommand:m}=require('./src/athena/kb-commands');"
              "const c=require('./src/athena/kb-confirm');"
              "const x=m('kb recapture Web: Recipe Cards');"
              "console.log(JSON.stringify([x, c.needsConfirm(x), c.confirmedArgs(x), c.describe(x)]));")
        r = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        mech, needs, args, desc = json.loads(r.stdout)
        self.assertEqual(mech["command"], "recapture")
        self.assertEqual(mech["args"], ["Web: Recipe Cards"])
        self.assertTrue(needs)
        self.assertEqual(args, ["Web: Recipe Cards", "--yes"])
        self.assertIn(".kb-trash", desc)
        self.assertIn("kb undo", desc)



class Stamp(unittest.TestCase):
    """_stamp once wrote its two keys by
    f-string; frontmatter values go through note_safety.yaml_str (#248)."""

    def test_stamp_values_are_serialized_on_one_line(self):
        out = rc._stamp('title: "T"', "2026-12-13T00:00:00Z", '0.13.1"\nevil: x')
        lines = out.split("\n")
        self.assertEqual(len(lines), 3, out)
        self.assertFalse(any(ln.startswith("evil:") for ln in lines), out)
        self.assertEqual(lines[2], 'recaptured_with: "arcus-provider-runtime 0.13.1\\"\\nevil: x"')

    def test_ordinary_stamp_is_unchanged(self):
        out = rc._stamp('title: "T"', "2026-12-13T00:00:00Z", "0.13.1")
        self.assertEqual(out.split("\n")[1:], ['recaptured_at: "2026-12-13T00:00:00Z"',
                                               'recaptured_with: "arcus-provider-runtime 0.13.1"'])

if __name__ == "__main__":
    unittest.main()
