"""#251 in a real browser: a page that disables the walkers' escapers still gets an inert note.

The DOM-to-markdown walkers (scripts/lib/browser-extract.js) run in the
captured page's own JS realm. A page that targets Athena redefines builtins
before the walker runs (String.prototype.replace, RegExp.prototype[Symbol.replace])
and the #249 escapers return their input: the walker's markdown comes back
live. Both callers pass it through scripts/lib/walker-guard.js in Node.

Here, in headless Chromium (Playwright, sandbox on, every request aborted, the
pages are set_content fixtures):
  * poisoned pages: the walkers' output really is live (the poison works), and
    after the Node-side guard, the #249 oracle (tests/fixtures/inert_check.py)
    and Dataview's trim() rule find nothing live;
  * ordinary pages: the current walkers' output passes the guard unchanged,
    so the guard costs an ordinary capture nothing.

No Chromium is a failure, not a skip: the Pro runner installs it
(tests/test_pro_runner_chromium.py). The Node-only twin is tests/test-walker-guard.js;
scripts/vm-tests/walker-injection.regression.js runs the same poisons with Node Playwright.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import inert_check  # noqa: E402

NODE = shutil.which("node")

# Node side: the walker sources, and the guard the callers apply. Before the
# fix there is no guard module: the page's markdown is written as returned.
GUARD_JS = r"""
const path = require("path");
let g;
try { g = require(path.resolve("scripts/lib/walker-guard")).guardWalkerMarkdown; }
catch { g = (md) => ({ text: md, fellBack: false, problems: [] }); }
let s = ""; process.stdin.on("data", (d) => (s += d)).on("end", () => {
  const out = {}; for (const [k, v] of Object.entries(JSON.parse(s))) out[k] = g(v);
  process.stdout.write(JSON.stringify(out));
});
"""
SOURCES_JS = r"""
const b = require(require("path").resolve("scripts/lib/browser-extract"));
process.stdout.write(JSON.stringify({ browser: b.BROWSER_EXTRACT_JS, xarticle: b.X_ARTICLE_EXTRACT_JS }));
"""

POISONS = {
    "string-replace": "String.prototype.replace = function () { return String(this); };"
                      "String.prototype.replaceAll = function () { return String(this); };",
    "regexp-symbol-replace": "RegExp.prototype[Symbol.replace] = function (s) { return String(s); };",
}
PAYLOADS = {
    "text-wikilinks": "<p>[[Planted]] and ![[Embedded]] and [x](javascript:alert(1))</p>",
    "text-dv-fields": "<p>evil:: 1 and [inl:: 2] and (par:: 3)</p><ul><li>owner:: Ana</li></ul>",
    "inline-code-query": "<p>run <code>= this.file.name</code> and <code>$= dv.current()</code> and <code>k::v</code></p>",
    "text-tags": "<p>&lt;img src=x onerror=alert(1)&gt; and &lt;iframe src=https://e.com&gt;</p>",
    "pre-templater": "<pre>&lt;% tp.file.title %&gt;\n```dataviewjs\ndv.paragraph(1)\n```</pre>",
    "heading-payload": "<h2>[[Planted]] `= this.file.name` &lt;% tp.file.title %&gt;</h2>",
}
ORDINARY = {
    "article": """<h1>Building a release pipeline</h1>
<p>Teams ship faster when the boring parts are <strong>automated</strong> and <em>observable</em>.
See the <a href="https://example.com/docs?page=2&amp;lang=en#setup">setup guide</a> and
<a href="https://example.com:8443/api/v1">the API</a>, or https://example.com/plain.</p>
<h2>Steps</h2><ol><li>Build the artifact</li><li>Run the suite: <code>npm test</code></li><li>Tag it</li></ol>
<ul><li>Fast feedback</li><li>Rollback in one step &amp; no drama</li></ul>
<pre><code>def main():
    print("hello, world")  # 50% done
    return {"a": 1}
</code></pre>
<blockquote><p>Ship small, ship often.</p><p>Then measure.</p></blockquote>
<table><tr><th>Stage</th><th>Time</th></tr><tr><td>Build</td><td>2 min</td></tr><tr><td>Test | lint</td><td>5 min</td></tr></table>
<img src="https://example.com/diagram.png" width="600" height="400" alt="Pipeline diagram">
<p>Prices: $5 for 3 &lt; 4 items, a_b_c, C#, 2*3=6, ratio 1:2, time 10:30, (parenthetical) note.</p>
<hr><p>Last updated 2026-11-25.</p>""",
    "post": """<p>Quick thought on testing:</p><p>Write the failing test first.<br>Then make it pass.<br>Then clean up.</p>
<p>Link: <a href="https://github.com/example/repo">example/repo</a> #testing @someone</p>""",
    # Escaped hostile text: the walkers' normal, un-poisoned output for it is inert
    # and must not be mistaken for tampering.
    **{f"escaped-{k}": v for k, v in PAYLOADS.items()},
}

# The builtins the escapers use, still the browser's own (no poison on this page).
NATIVE_JS = ("() => [String.prototype.replace, String.prototype.replaceAll, RegExp.prototype[Symbol.replace]]"
             ".every((f) => /\\[native code\\]/.test(Function.prototype.toString.call(f)))")

SPAN = re.compile(r"(?<!`)(`+)([^`](?:[\s\S]*?[^`])?)\1(?!`)")


def plain_page(inner: str) -> str:
    return f"<html><head><title>Fixture</title></head><body><article>{inner}</article></body></html>"


def x_article_page(inner: str) -> str:
    return ('<html><body><div data-testid="longformRichTextComponent"><div data-contents="true">'
            f"{inner}</div></div></body></html>")


def live(md: str) -> list[str]:
    """The #249 oracle plus Dataview's JS trim() before "=" / "$=" and no CR."""
    out = list(inert_check.problems(md))  # its own lines and spans: gauntlet's oracle
    if "\r" in md:
        out.append("CR")
    for line, _ in inert_check.ox._code_free_lines(md):
        # A backslash escapes the next character, so "\\`" opens no span: mask each
        # escape pair (same length) before pairing backticks, as the JS checks do.
        masked = re.sub(r"\\.", "\0\0", line)
        for m in SPAN.finditer(masked):
            if re.match(r"\$?=", m.group(2).strip()):  # str.strip: every Unicode space, as JS trim()
                out.append(f"inline query {m.group(0)!r}")
    return out


def node(code: str, stdin: str = "") -> str:
    return subprocess.run([NODE, "-e", code], cwd=ROOT, input=stdin, capture_output=True,
                          text=True, timeout=60, check=True).stdout


class WalkerGuardChromium(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise AssertionError("node not on PATH: the walker sources and guard are JS")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise AssertionError(f"playwright not installed: {e}")
        cls.src = json.loads(node(SOURCES_JS))
        cls.outputs: dict[str, object] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)  # Chromium's sandbox stays on (Security Rule 12)
            try:
                ctx = browser.new_context(java_script_enabled=True, service_workers="block")
                ctx.route("**/*", lambda r: r.abort())
                cls.native = {}

                def run(key, html, js):
                    # A fresh page per fixture, as every real capture gets: set_content
                    # replaces the document but keeps the JS global, so a poisoned
                    # fixture's builtins would stay for the next one on a shared page.
                    page = ctx.new_page()
                    try:
                        page.set_content(html, wait_until="domcontentloaded")
                        cls.native[key] = page.evaluate(NATIVE_JS)
                        try:
                            cls.outputs[key] = page.evaluate(js)
                        except Exception as e:  # a walker that throws is no capture
                            cls.outputs[key] = {"threw": str(e)[:200]}
                    finally:
                        page.close()

                for pid, poison in POISONS.items():
                    for cid, inner in PAYLOADS.items():
                        html = f"<script>{poison}</script>{inner}"
                        run(f"poison:{pid}:browser:{cid}", plain_page(html), cls.src["browser"])
                        run(f"poison:{pid}:xarticle:{cid}", x_article_page(html), cls.src["xarticle"])
                for cid, inner in ORDINARY.items():
                    run(f"ordinary:browser:{cid}", plain_page(inner), cls.src["browser"])
                    run(f"ordinary:xarticle:{cid}", x_article_page(inner), cls.src["xarticle"])
            finally:
                browser.close()

        def md(v):
            if isinstance(v, dict) and "threw" in v:
                return None
            return v.get("text") if isinstance(v, dict) else v

        cls.raw = {k: md(v) for k, v in cls.outputs.items() if md(v) is not None}
        cls.threw = sorted(k for k, v in cls.outputs.items() if md(v) is None)
        cls.guarded = json.loads(node(GUARD_JS, json.dumps(cls.raw)))

    def test_the_poison_defeats_the_in_page_escapers(self):
        # Otherwise this file tests nothing: some poisoned output must be live as returned.
        live_raw = [k for k, v in self.raw.items() if k.startswith("poison:") and live(v)]
        self.assertTrue(live_raw, f"no poisoned page produced live markdown (threw: {self.threw})")

    def test_poisoned_pages_are_written_inert(self):
        bad = {k: live(g["text"]) for k, g in self.guarded.items() if k.startswith("poison:") and live(g["text"])}
        # The suite runs pytest without tracebacks: put the evidence in the message's first line.
        self.assertEqual(bad, {}, f"live after the Node-side guard: {json.dumps(bad)[:1500]}")

    def test_ordinary_pages_pass_the_guard_unchanged(self):
        ordinary = [k for k in self.outputs if k.startswith("ordinary:")]
        # A poisoned fixture's builtins never reach an ordinary page (one page each).
        self.assertEqual([k for k in ordinary if self.native.get(k) is not True], [], "an ordinary page ran poisoned")
        self.assertEqual([k for k in ordinary if k in self.threw], [], "the walker threw on an ordinary page")
        for k in ordinary:
            with self.subTest(k=k):
                g = self.guarded[k]
                self.assertFalse(g["fellBack"], g["problems"])
                self.assertEqual(g["text"], self.raw[k])


if __name__ == "__main__":
    unittest.main()
