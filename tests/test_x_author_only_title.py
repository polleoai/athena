"""athena-26: a text-only X post is titled from its opening words, not its author.

Witnessed 12-02: 12 posts by @gengdaJ were all titled "X: 逸尘". The capture
titles an X post "<display name> @handle"; naming strips the handle, and the
LLM path kept the bare name, so every post by one author got the same title
(filenames told them apart only by a status-id tail). The user approved
"X: <author> — <the post's opening words>" for the 12 renames; new captures
get the same shape.

Invariants (create_wiki_page, the one writer every X capture goes through,
LLM path and no-LLM fallback alike):
  * an X title that is only the author (name, name @handle, @handle, empty,
    "(see post)") becomes "X: <name> — <opening words>";
  * opening words = the post's first sentence, cut to OPENING_MAX characters
    on a word boundary with "…" when longer; markdown, links and bare URLs out;
  * a title that says something is left alone, and so is a post with no text
    (an image-only post keeps what it had: there are no words to use);
  * non-X pages are untouched.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import wiki_page as wp  # noqa: E402
import x_title  # noqa: E402

URL = "https://x.com/gengdaJ/status/2049047427383210334"


def x_raw(text: str, name: str = "逸尘", handle: str = "gengdaJ") -> str:
    return (f'---\ntitle: "{name} @{handle}"\nsource: "{URL}"\nclipped_via: "kb-capture"\n---\n'
            f"# {name} @{handle}\n\n- **Clipped:** 2026-06-26\n- **Content fetched:** yes\n\n## Content\n\n"
            f"**{name} @{handle}**\n\n{text}\n\n---\n\n**Quoting {name} @{handle}:**\n\nAn older post.\n")


CJK = ("不是哥们，Codex App配合GPT5.5和Image2也太强了吧！🤩这两天搞微信双开，一次性帮我搞定。\n\n"
       "微信双开Skill：https://github.com/mcncarl/yichen-skills/tree/main/mac-wechat-dual-open\n\n"
       "![Image](../../assets/x/433517.png)")


class OpeningWords(unittest.TestCase):
    def test_first_sentence(self):
        self.assertEqual(x_title.opening_words(x_raw(CJK)), "不是哥们，Codex App配合GPT5.5和Image2也太强了吧")

    def test_long_latin_cut_on_a_word_with_ellipsis(self):
        t = ("Spent the weekend wiring a local model into my editor and the latency numbers surprised "
             "everyone on the team including me")
        got = x_title.opening_words(x_raw(t, "Ann", "ann"))
        self.assertTrue(got.endswith("…"), got)
        self.assertLessEqual(len(got), x_title.OPENING_MAX + 1)
        self.assertTrue(t.startswith(got[:-1].rstrip()), got)
        self.assertFalse(got[:-1].endswith(" "), got)

    def test_markdown_and_links_are_not_words(self):
        t = "**Big news**: [our paper](https://example.com/p) is out https://t.co/abc. More soon."
        self.assertEqual(x_title.opening_words(x_raw(t, "Ann", "ann")), "Big news: our paper is out")

    def test_image_only_post_has_no_words(self):
        self.assertEqual(x_title.opening_words(x_raw("![Image](../../assets/x/1.png)")), "")


class CreateWikiPage(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-26-xtitle-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        for d in ("inbox", ".athena", "raw/webpages/artifacts", "wiki/format/webpages"):
            (self.kb / d).mkdir(parents=True)
        (self.kb / "bin").mkdir()
        (self.kb / "bin" / "lib").symlink_to(LIB)
        self.n = 0

    def make(self, text, llm_title=None, url=URL, **kw):
        self.n += 1
        rel = f"raw/webpages/artifacts/x-com-post-{self.n}.md"
        (self.kb / rel).write_text(x_raw(text, **kw).replace(URL, url), encoding="utf-8")
        llm = None
        if llm_title is not None:
            llm = {"title": llm_title, "summary": "s", "tags": ["webpage"], "related": [],
                   "body": "Body text for the page."}
        r = wp.create_wiki_page(str(self.kb), rel, url=url, llm_result=llm)
        self.assertEqual(r["status"], "created", r)
        return r["page_name"]

    def test_llm_title_of_only_the_author(self):
        for i, t in enumerate(("X: 逸尘", "X: 逸尘 @gengdaJ", "逸尘", "X: (see post)")):
            with self.subTest(t=t):
                name = self.make(CJK.replace("不是", f"第{i}个不是"), llm_title=t, url=f"{URL}{i}")
                self.assertEqual(name, f"X: 逸尘 — 第{i}个不是哥们，Codex App配合GPT5.5和Image2也太强了吧")

    def test_no_llm_fallback(self):
        self.assertEqual(self.make(CJK), "X: 逸尘 — 不是哥们，Codex App配合GPT5.5和Image2也太强了吧")

    def test_a_title_that_says_something_stays(self):
        self.assertEqual(self.make(CJK, llm_title="X: Codex App sets up WeChat dual-open in one pass"),
                         "X: Codex App sets up WeChat dual-open in one pass")

    def test_image_only_post_keeps_its_title(self):
        self.assertEqual(self.make("![Image](../../assets/x/1.png)", llm_title="X: 逸尘"), "X: 逸尘")

    def test_not_x(self):
        name = self.make(CJK, llm_title="Ann", url="https://example.com/ann", name="Ann", handle="ann")
        self.assertEqual(name, "Ann")


if __name__ == "__main__":
    unittest.main()
