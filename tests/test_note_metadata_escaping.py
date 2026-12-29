"""Captured metadata can't become live syntax in a note (#248).

Athena builds its notes itself from captured metadata (arcus's JSON sidecar,
X syndication JSON, the GitHub API), so arcus's own escaping (arcus#24) never
reaches them. Every field athena writes, in the body or the frontmatter, is
untrusted. The oracle is the red-team oracle's obsidian_exec (vendored in
tests/fixtures/obsidian_exec.py), applied to the note as written.

Rules (PGM 2026-11-25, the arcus#24 policy):
  1. Body: no executable span (fence, inline query, Templater), no raw HTML tag,
     no wikilink or embed, no non-http(s) link, no Dataview `key::` field.
  2. Frontmatter: the block Obsidian sees (first line `---` to the next) parses
     as YAML to exactly the intended keys, and each value reads back unchanged.

Run from vault root:
    python3 -m pytest tests/test_note_metadata_escaping.py -v
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

# prebook-scans: bin/lib/ bin/kb- scripts/
# (it reads these dirs whole; scripts/lib/prebook.sh runs it when a path under them changes)
ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
sys.path.insert(0, str(LIB))

_spec = importlib.util.spec_from_file_location("obsidian_exec", ROOT / "tests/fixtures/obsidian_exec.py")
ox = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ox)

PAYLOAD_LINES = [ln for lines in ox.PAYLOADS.values() for ln in lines]
EXTRA = ['<img src="https://example.com/p.png" onerror="alert(1)">', "[[Planted]]", "![[Embedded]]",
         "[click](javascript:alert(1))", "evil:: 1", "[inl:: 2]", "(par:: 3)"]
# One line: everything a single-line field (title, author) can carry.
EVIL = " ".join(PAYLOAD_LINES + EXTRA)
# Multi-line: also tries to close the frontmatter and start a key or a fence.
EVIL_ML = EVIL + "\n---\ninjected: 1\n" + "\n".join(PAYLOAD_LINES + EXTRA)

LIVE_TAG = re.compile(r"<(?:[A-Za-z]|%)")
WIKILINK = re.compile(r"\[\[(?:Planted|Embedded)")
BAD_LINK = re.compile(r"(?<!\\)\]\(javascript:")
DV_FIELD = re.compile(r"\b(?:evil|inl|par)::")


def frontmatter(note: str) -> dict:
    """The frontmatter as Obsidian reads it: from a first line `---` to the next `---` line."""
    lines = note.split("\n")
    assert lines[0] == "---", note[:200]
    end = lines.index("---", 1)
    text = "\n".join(lines[1:end])
    assert "<%" not in text, text
    # The values hold the rule's zero-width spaces themselves: taken out here, as fm_value does.
    return yaml.safe_load(text.replace("\u200b", "")) or {}


class Checks(unittest.TestCase):
    def assert_body_inert(self, note: str, where: str):
        # Templater and plugins that scan raw text see the whole file, frontmatter too.
        spans = ox.executable_spans(note)
        self.assertEqual(spans, [], f"{where}: executable syntax {spans[:3]}")
        # Markup renders only in the body; a frontmatter value keeps the true text.
        if note.startswith("---\n"):
            lines = note.split("\n")
            note = "\n".join(lines[lines.index("---", 1) + 1:])
        for name, rx in (("raw HTML tag or Templater", LIVE_TAG), ("wikilink/embed", WIKILINK),
                         ("javascript: link", BAD_LINK), ("Dataview inline field", DV_FIELD)):
            m = rx.search(note)
            self.assertIsNone(m, f"{where}: {name} {note[max(0, m.start() - 40):m.end() + 40]!r}" if m else "")

    def assert_one_line(self, note: str, where: str):
        # A one-line field (title, author, hint) keeps its newlines out of the note.
        self.assertNotIn("\ninjected: 1", note, f"{where}: a one-line field spans lines")

    def assert_fm(self, note: str, where: str, expect: dict):
        fm = frontmatter(note)
        self.assertNotIn("injected", fm, f"{where}: frontmatter key injected")
        for k, v in expect.items():
            # A "$" that could open a formula has a blank behind it (note_safety._dollars_apart).
            self.assertEqual(str(fm.get(k)).strip().replace("$ ", "$"), v.strip().replace("$ ", "$"), f"{where}: {k} does not read back")


class RawWriter(Checks):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-248-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault")

    def test_title_and_extras(self):
        import raw_writer
        p = raw_writer.write_raw(vault_root=self.kb, source_type="webpage", url="https://example.org/a",
                                 title=EVIL_ML, body="## Content\n\nok", extra={"authors": EVIL_ML})
        note = p.read_text()
        self.assert_body_inert(note, "raw_writer")
        self.assert_one_line(note, "raw_writer")
        self.assert_fm(note, "raw_writer", {"title": EVIL_ML, "authors": EVIL_ML})


class BodyBuilders(Checks):
    def test_arcus_file_authors(self):
        import arcus_file
        body = arcus_file._build_athena_body(title=EVIL, source_kind="pdf", downloaded_basename="a.pdf",
                                             authors=EVIL_ML, text="ok", date_str="2026-11-25")
        self.assert_body_inert(body, "arcus_file authors")
        self.assert_one_line(body, "arcus_file authors")

    def test_arcus_html_hints(self):
        import arcus_html
        body = arcus_html._build_athena_body("ok", date_str="2026-11-25", content_lines=1,
                                             desc_hint=EVIL_ML, keywords_hint=EVIL_ML, category_hint=EVIL_ML)
        self.assert_body_inert(body, "arcus_html hints")
        self.assert_one_line(body, "arcus_html hints")

    def test_arcus_video_channel_description_hints(self):
        import arcus_video
        body = arcus_video._build_athena_body("ok", channel=EVIL_ML, duration_str="1:00", date_str="2026-11-25",
                                              video_description=EVIL_ML, desc_hint=EVIL_ML,
                                              keywords_hint=EVIL_ML, category_hint=EVIL_ML)
        self.assert_body_inert(body, "arcus_video")

    def test_capture_user_suggestions(self):
        import capture
        out: list[str] = []
        capture.write_user_suggestions(out, EVIL_ML, EVIL_ML, EVIL_ML)
        self.assert_body_inert("\n".join(out), "capture user suggestions")
        self.assert_one_line("\n".join(out), "capture user suggestions")


class Tweets(Checks):
    def data(self, **kw):
        d = {"user": {"name": EVIL, "screen_name": "h"}, "text": EVIL_ML,
             "quoted_tweet": {"user": {"name": EVIL, "screen_name": "q"}, "text": EVIL_ML}}
        d.update(kw)
        return d

    def test_tweet(self):
        import fetch_tweet
        note = fetch_tweet.build_raw("https://x.com/h/status/1", self.data())
        self.assert_body_inert(note, "tweet")
        self.assert_fm(note, "tweet", {"author": EVIL + " @h"})

    def test_x_article(self):
        import fetch_tweet
        note = fetch_tweet.build_raw("https://x.com/h/status/2", self.data(
            article={"title": EVIL, "preview_text": EVIL_ML, "rest_id": "9"}))
        self.assert_body_inert(note, "x article")
        self.assert_fm(note, "x article", {"title": EVIL[:200]})  # capped by design


class WikiPage(Checks):
    def test_title_summary(self):
        import wiki_page
        page = wiki_page.build_wiki_page(EVIL_ML, EVIL_ML, [], [], "", "webpage",
                                         "raw/webpages/artifacts/a.md", url="https://example.org/a")
        self.assert_body_inert(page, "wiki page")
        self.assert_one_line(page, "wiki page")
        fm = frontmatter(page)
        self.assertNotIn("injected", fm)
        self.assertEqual(fm["title"].replace("$ ", "$"), EVIL_ML.replace("$ ", "$"))  # as in assert_fm


class AllPagesDashboard(Checks):
    """The All Pages dashboard decodes a page's title/summary (fm_value),
    which turns yaml_str's form back into `<%` and a backtick;
    it writes them into a note's body, so they go through md_text there."""

    def test_title_summary_from_frontmatter_stay_inert(self):
        # The dashboard keeps a summary's first 140 chars: the payload goes first.
        SHORT_EVIL = "<% tp.system.prompt() %> `$= dv.page()` <script>x</script>\ninjected: 1"
        import note_safety
        import wiki_page
        kb = Path(tempfile.mkdtemp(prefix="athena-allpages-"))
        self.addCleanup(shutil.rmtree, kb, ignore_errors=True)
        d = kb / "wiki/format/webpages"
        d.mkdir(parents=True)
        (d / "P.md").write_text(f"---\ntitle: {note_safety.yaml_str(EVIL_ML)}\n"
                                f"summary: {note_safety.yaml_str(SHORT_EVIL)}\ndate_added: 2026-05-07\n---\nbody\n",
                                encoding="utf-8")
        wiki_page.generate_page_index(str(kb))
        note = (kb / "wiki/dashboards/All Pages.md").read_text(encoding="utf-8")
        self.assert_body_inert(note, "All Pages dashboard")
        self.assert_one_line(note, "All Pages dashboard")


class Merge(Checks):
    """A red-team finding (#248): `kb merge` writes `merged_into:` into the loser's raw,
    and its default name is the first page's name, i.e. the captured title. On POSIX
    the page filename keeps `"`, `<` and backticks. the red-team finding's own case."""
    TITLE = 'Doc <% tp.file.title %> "q" `= "GX" + "DQL" + "3"` [[GXLinkM]]'

    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-248-merge-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        (self.kb / "bin").mkdir()
        (self.kb / "bin" / "lib").symlink_to(LIB)
        for d in ("inbox", ".athena"):
            (self.kb / d).mkdir()

    def pages(self, raw_frontmatter=True):
        import raw_writer, wiki_page
        out = []
        for i in (1, 2):
            t = f"{self.TITLE} {i}"
            raw = raw_writer.write_raw(vault_root=self.kb, source_type="webpage", url=f"https://example.org/m{i}",
                                       title=t, body="ok")
            if not raw_frontmatter:  # a raw with no frontmatter: merge wraps it in one
                raw.write_text("plain raw text\n")
            rel = str(raw.relative_to(self.kb))
            page = wiki_page.build_wiki_page(t, "s", [], [], "body", "webpage", rel, url=f"https://example.org/m{i}")
            d = self.kb / "wiki" / "format" / "webpages"
            d.mkdir(parents=True, exist_ok=True)
            name = wiki_page._safe_filename(t)
            (d / f"{name}.md").write_text(page)
            out.append((name, rel))
        return out

    def merge(self, pages):
        import subprocess
        r = subprocess.run([sys.executable, str(LIB / "_merge_body.py"), str(self.kb), pages[0][0], pages[1][0]],
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                           env={**__import__("os").environ, "HOME": str(self.kb)})
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-1500:])

    def test_loser_raw_merged_into(self):
        for with_fm in (True, False):
            with self.subTest(raw_frontmatter=with_fm):
                self.tearDown_vault()
                ps = self.pages(raw_frontmatter=with_fm)
                self.merge(ps)
                note = (self.kb / ps[1][1]).read_text()
                self.assert_body_inert(note, "merge loser raw")
                fm = frontmatter(note)
                self.assertEqual(fm.get("merged_into"), ps[0][0], "merged_into reads back as the page name")
                merged = (self.kb / "wiki" / "format" / "webpages" / f"{ps[0][0]}.md").read_text()
                self.assert_body_inert(merged, "merged page")
                frontmatter(merged)  # parses

    def test_merged_lists_stay_yaml(self):
        # The merged page's related/tags lists: items are decoded once and written
        # through the serializer (an escaped `"` in an item must not unquote it).
        ps = self.pages()
        d = self.kb / "wiki" / "format" / "webpages"
        p0 = d / f"{ps[0][0]}.md"
        t = p0.read_text()
        t = t.replace("related:\n", 'related:\n  - "[[Other \\"q\\" <% tp.file.title %>]]"\n  - "plain \\" `= x`"\n', 1)
        t = re.sub(r"^tags: .*$", 'tags:\n  - "evil\\" <% tp.file.title %>"\n  - ok', t, count=1, flags=re.M)
        t = re.sub(r'^summary: .*$', lambda _: 'summary: "Old <\\u0025 tp.x %> `= x`"', t, count=1, flags=re.M)
        p0.write_text(t)
        yaml.safe_load(t.split("---")[1])  # the fixture itself is valid YAML
        self.merge(ps)
        merged = p0.read_text()
        self.assert_body_inert(merged, "merged page lists")
        fm = frontmatter(merged)
        self.assertIn('[[Other "q" <% tp.file.title %>]]', fm.get("related") or [])
        self.assertIn('plain " `= x`', fm.get("related") or [])
        self.assertIn('evil" <% tp.file.title %>', fm.get("tags") or [])

    def tearDown_vault(self):
        for sub in ("raw", "wiki", ".kb-trash"):
            shutil.rmtree(self.kb / sub, ignore_errors=True)

    def test_merge_raw_merged_into(self):
        # The sibling writer: `kb merge-raw <raw> --into <page>` marks the twin.
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        import cmd_merge_raw
        ps = self.pages()
        # A twin of page 1's raw: same source (merge-raw refuses any other).
        src = (self.kb / ps[0][1])
        twin = src.with_name("twin-" + src.name)
        twin.write_text(src.read_text().replace("## Content\n\nok", "## Content\n\nfull text " * 3))
        twin_rel = str(twin.relative_to(self.kb))
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("builtins.input", lambda *a: "n"):
            rc = cmd_merge_raw.handle([twin_rel, "--into", ps[0][0], "--yes"], str(self.kb))
        self.assertIn(rc, (0, None), out.getvalue()[-600:])
        note = twin.read_text()
        self.assert_body_inert(note, "merge-raw twin")
        self.assertEqual(frontmatter(note).get("merged_into"), ps[0][0])


# A metadata variable interpolated straight into a heading or a `**Label:**` line,
# not through note_safety.md_text. Catches the writers that need the network to run
# (GitHub README, capture.py handlers) and any new one.
META = r"(?:title|full_name|new_title|authors?|channel|desc(?:_hint)?|keywords(?:_hint)?|category(?:_hint)?|byline|q_by|label|repo_lang|repo_topics|preview)"
RAW_INTERP = re.compile(r"""f(['"])(?:\\n)*(?:#{1,6} |- \*\*[^*]+:\*\* |\*\*|> )\{(?:%s)\b""" % META)


# A frontmatter value written by f-string, `key: "{value}"`, instead of through the
# serializer (red-team finding: kb merge's merged_into). Same root cause as #248.
# `^`: a line of a triple-quoted f-string starts with the key (kb create).
# yaml_escape-style names below all delegate to note_safety.yaml_inner since #248.
FM_INTERP = re.compile(r"""(?:^|[\s'"(]|\\n)([a-z_][a-z0-9_]*): ['"]\{(?!(?:_?yaml_inner|yaml_str|_yaml_escape|_yaml_dq|_escape_double_quotes)\(|safe_|safe\})""")
# A frontmatter list line by f-string, `  - "{value}"` / `  - "[[{name}]]"`, that
# WRITES (a matcher on an existing line's text is fine): related/raw_paths items.
LIST_INTERP = re.compile(r"""f['"][ ]+-\s+['"](?:\[\[)?\{(?!(?:_?yaml_inner|yaml_str|_yaml_escape|_yaml_dq|_escape_double_quotes)\()""")
# The same with the key itself interpolated: f'{field_name}: "{value}"'.
KEYED_INTERP = re.compile(r"""\{[a-z_]+\}: ['"]\{(?!(?:_?yaml_inner|yaml_str|_yaml_escape|_yaml_dq|_escape_double_quotes)\()""")
FM_FILES = ("bin/lib/*.py", "bin/kb-*", "scripts/*.py")


class NoRawInterpolation(unittest.TestCase):
    def test_frontmatter_values_go_through_the_serializer(self):
        hits = []
        for pat in FM_FILES:
            for f in sorted(ROOT.glob(pat)):
                if f.name == "kb-legacy" or not f.is_file():
                    continue  # kb-legacy: the frozen parity oracle, never run
                for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if (FM_INTERP.search(line) or LIST_INTERP.search(line) or KEYED_INTERP.search(line)) and "# trusted:" not in line \
                            and "print(" not in line:
                        hits.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()}")
        self.assertEqual(hits, [], "frontmatter written by f-string, not note_safety.yaml_str/yaml_inner:\n"
                         + "\n".join(hits))


    def test_writers_escape_metadata(self):
        hits = []
        for f in sorted(LIB.glob("*.py")):
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if RAW_INTERP.search(line) and "# trusted:" not in line:
                    hits.append(f"{f.name}:{n}: {line.strip()}")
        self.assertEqual(hits, [], "metadata written without note_safety.md_text:\n" + "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
