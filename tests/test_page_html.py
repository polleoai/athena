"""A page's own HTML becomes Markdown before it is saved (bin/lib/page_html.py). No word, link or picture gets lost."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
from page_html import as_markdown  # noqa: E402

CASES = [
    # text without a tag stays as it is, to the last blank
    ("a < b, c > d  \n\n\n\n1 <- 2, <3, `Vec<T>`, <https://a.test/x>, <me@a.test>\n", None),
    ("```html\n<p>x</p>\n<!-- y -->\n```\nand `<b>` here, \\<b>not a tag\n", None),
    ("    <p>indented code</p>\n", None),
    ("Vec<T> and <path> are no HTML", None),
    ("a <b>bold</b> and <strong> strong </strong> and <i>it</i>, <em>em</em>, <del>gone</del>", "a **bold** and  **strong**  and *it*, *em*, ~~gone~~"),
    ("line<br>next<br/>last", "line\nnext\nlast"),
    ("> q<br>r", "> q\n> r"),
    ("| a<br>b | <b>c</b> |\n|---|---|\n", "| a b | **c** |\n|---|---|\n"),
    ('<a href="https://a.test/x?a=1&amp;b=2">text</a>', "[text](https://a.test/x?a=1&b=2)"),
    ('<a href="#part">p</a> <a name="x"></a><a href="docs/A b.md">doc</a> <a href="javascript:x()">js</a>', "[p](#part) [doc](docs/A%20b.md) js"),
    ('<a href="https://a.test"><img src="b.png" alt="B [x]" width="20"></a>', "[![B (x)|20](b.png)](https://a.test)"),
    ('<img alt="" src="https://a.test/a (1).png">', "![](https://a.test/a%20%281%29.png)"),
    ("<code>a = b &lt; c</code> <kbd>Ctrl</kbd>", "`a = b < c` `Ctrl`"),
    ('<h2 align="center">Head <b>x</b></h2>text', "## Head **x**\n\ntext"),
    ('<p align="center">\n  <b>one</b>\n  <i>two</i>\n</p>\n\nthree', "**one**\n*two*\n\nthree"),
    ("<details>\n<summary>More</summary>\n\n- a\n- b\n\n</details>\nend", "**More**\n\n- a\n- b\n\nend"),
    ("<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>x|y<br>z</td></tr></table>", "| A | B |\n|---|---|\n| 1 | x\\|y z |"),
    ("<table>\n<tr>\n<td>a\n<td>b\n<tr><td>c</table>", "|  |  |\n|---|---|\n| a | b |\n| c |  |"),
    ("<table><tr><td>\n\n```\nx\n```\n\n</td><td>y</td></tr></table>", "```\nx\n```\n\ny"),
    ("10<sup>12</sup> H<sub>2</sub>O x<sup>n</sup> y<sup>[1](#a)</sup>", "10¹² H2O x^n y[1](#a)"),
    ("<ul><li>a</li><li>b</li></ul>", "- a\n- b"),
    ('<video src="https://a.test/v.mp4" controls></video> <iframe src="https://a.test/f"></iframe>', "[https://a.test/v.mp4](https://a.test/v.mp4) [https://a.test/f](https://a.test/f)"),
    ('<picture><source srcset="d.png"><img src="l.png"></picture>', "![](l.png)"),
    ("a <!-- hidden --> b <!-- never closed", "a  b <!-- never closed"),
    ("a</b> b</div> c <b>open", "a b\n\nc open"),
    ("<div>a</div><div>b</div>", "a\n\nb"),
    ("a<hr>b", "a\n\n---\n\nb"),
    ("<script>x()</script>", None),
    ('<table><tr><th>Before</th><th>After</th></tr><tr><td><pre lang="js">a();\nb();</pre></td><td><pre>c();\nd();</pre></td></tr></table>\n\n## Install\n',
     "Before\n\nAfter\n\n```js\na();\nb();\n```\n\n```\nc();\nd();\n```\n\n## Install\n"),
    ('| A | <a href="https://q.test/x"><img src="https://i.test/a.png" alt="S" width="80"></a> | <img src="b.png" width=9> |', "| A | [![S\\|80](https://i.test/a.png)](https://q.test/x) | ![\\|9](b.png) |"),
    ('<b>x</b>\r\n\r\n```sh\r\nnpm <i>\r\n```\r\n\r\n<p>y</p>\r\n', "**x**\n\n```sh\nnpm <i>\n```\n\ny\n"),
    ("<table><tr><td>one</td><td>two</td></tr>\n\nNext", "|  |  |\n|---|---|\n| one | two |\n\nNext"),
    ("<table><tr>lost <td>a</td><td>b</td></tr></table>", "lost\n\n|  |  |\n|---|---|\n| a | b |"),
    ("<ol><li>a<ul><li>b</li><li>c</li></ul></li><li>d</li></ol>", "1. a\n   - b\n   - c\n2. d"),
    ('<a href="https://a.test"><h3>Head</h3></a>', "### [Head](https://a.test)"),
    # a width: Live Preview honors it only in the tag, so a picture of the web keeps that, in one form
    ("<img width='600' alt='A \"b\" <c>' class=x src='https://a.test/i.png?a=1&amp;b=2'>", '<img src="https://a.test/i.png?a=1&amp;b=2" alt="A \'b\' (c)" width="600">'),
    ('| a |\n|---|\n| <img src="https://a.test/i.png" width=80> |', '| a |\n|---|\n| <img src="https://a.test/i.png" alt="" width="80"> |'),
    ('![a](<my pictures/b 1.png>) [n](<A (b).md> "t") `[c](<d e>)`', '![a](my%20pictures/b%201.png) [n](A%20%28b%29.md "t") `[c](<d e>)`'),
    ("1. a\n\n    <b>x</b>\n\n    ```sh\n    <b>y</b>\n    ```\n", "1. a\n\n    **x**\n\n    ```sh\n    <b>y</b>\n    ```\n"),
    ("<b>x</b>\n\n    ```\n    <b>y</b>\n    ```\n    `z`\n", "**x**\n\n    ```\n    <b>y</b>\n    ```\n    `z`\n"),
    ('<a href="https://a.test/1">one <a href="https://a.test/2">two', "[one](https://a.test/1)[https://a.test/2](https://a.test/2) two"),
    ('<a href="cursor://x/y?a=1">c</a> <a href=" java\nscript:x()">j</a>', "[c](cursor://x/y?a=1) j"),
    ('a<pre lang="sh"><code>  <span class="k">if</span> a &lt; b\n    x ``` y\n</code></pre>b', "a\n\n````sh\n  if a < b\n    x ``` y\n````\n\nb"),
    ('<p>\n  <a href="https://a.test/f">\n    <img\n      src="https://a.test/i.png?v=1"\n      width="3%"\n    />\n  </a>\n</p>', "[![](https://a.test/i.png?v=1)](https://a.test/f)"),
]


class PageHtml(unittest.TestCase):
    def test_cases(self):
        for page, want in CASES:
            with self.subTest(page=page):
                self.assertEqual(as_markdown(page), page if want is None else want)
                self.assertNotRegex(as_markdown(page), "[\x02-\x05\x0e-\x12]")

    def test_a_second_time_changes_nothing(self):
        for page, _ in CASES:
            self.assertEqual(as_markdown(as_markdown(page)), as_markdown(page), page)

    def test_a_header_without_a_row(self):
        out = as_markdown("<table><thead><th>Name</th><th>Use</th></thead><tr><td>a</td><td>b</td></tr></table>")
        self.assertIn("| Name | Use |", out)
        self.assertIn("| a | b |", out)

    def test_deep_tables(self):
        t = time.monotonic()
        out = as_markdown("<table>\n" * 15000 + "words" + "<table><tr><td>a" * 3000)
        self.assertLess(time.monotonic() - t, 3)
        self.assertIn("words", out)

    def test_time_grows_with_the_length_only(self):
        for part in ("<b>", "</b>", "<div>", "<a href='", "<", "<!--", "<table><tr><td>", "`", "<b>x</b>", "<td>", "\n<p>", "<x ", "<x \"", "<x \" ' ", " " * 500 + "<br>", "<b>x</b>" + " " * 199000, "<ul><li>", "<b><i>", "```\n", "<a href=x>"):
            t = time.monotonic()
            as_markdown(part * (200000 // len(part)))
            self.assertLess(time.monotonic() - t, 6, part)


if __name__ == "__main__":
    unittest.main()
