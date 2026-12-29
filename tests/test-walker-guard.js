/**
 * test-walker-guard.js — node --test
 *
 * #251: the DOM-to-markdown walkers (scripts/lib/browser-extract.js) run in
 * the captured page's own JS realm, so a page that targets Athena can redefine
 * builtins (String.prototype.replace, Array.prototype.join, ...) and turn the
 * #249 escapers into no-ops: the walker's markdown comes back live. Nothing in
 * the page realm can defend against that, so both callers check the returned
 * markdown in Node (scripts/lib/walker-guard.js) and, when anything live is
 * found, write it as plain escaped text (note-safety's mdBlock): formatting
 * lost, still text.
 *
 * Here: markdown a defeated walker returns (each live construct the #249
 * oracle knows) must come out inert by tests/fixtures/inert_check.py; the
 * walkers' ordinary output (the control goldens) must pass through unchanged;
 * and both callers must apply the guard.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const REPO = path.resolve(__dirname, "..");
const PY = process.env.ATHENA_PYTHON || "python3";

// Before the fix there is no guard: what the walker returned is what is written.
let G;
try { G = require(path.join(REPO, "scripts", "lib", "walker-guard")); } catch {
  G = { guardWalkerMarkdown: (md) => ({ text: md, fellBack: false, problems: [] }) };
}

function oracle(cases) {
  const out = execFileSync(PY, [path.join(REPO, "tests", "fixtures", "inert_check.py")],
    { cwd: REPO, input: JSON.stringify(cases), maxBuffer: 64 << 20 });
  return JSON.parse(out.toString());
}

// Beyond the oracle (as walker-injection.regression.js checks): Dataview trims
// a code span with JS trim() before it reads "=" / "$="; no CR; no
// U+2028/2029/0085 outside a fence.
function extraProblems(md) {
  const out = [];
  if (/\r/.test(md)) out.push("CR");
  const outside = md.replace(/^ {0,3}(`{3,})[^\n]*\n[\s\S]*?\n {0,3}\1`*[ \t]*$/gm, "");
  if (/[\u0085\u2028\u2029]/.test(outside)) out.push("U+2028/2029/0085 outside a fence");
  let fence = null;
  for (const line of md.split("\n")) {
    const f = line.match(/^ {0,3}(`{3,}|~{3,})/);
    if (fence) { if (f && f[1][0] === fence[0] && f[1].length >= fence.length && !/\S/.test(line.slice(line.indexOf(f[1]) + f[1].length))) fence = null; continue; }
    if (f && !(f[1][0] === "`" && line.slice(line.indexOf(f[1]) + f[1].length).includes("`"))) { fence = f[1]; continue; }
    const re = /(?<=(?:^|[^\\])(?:\\\\)*)(?<!`)(`+)([^`](?:[\s\S]*?[^`])?)\1(?!`)/g;
    let m;
    while ((m = re.exec(line))) if (/^\$?=/.test(m[2].trim())) out.push(`trimmed inline query ${m[0]}`);
  }
  return out;
}

// What a walker returns when the page has disabled its escapers: page text
// copied through raw, plus the walker's own (legitimate) markup around it.
const DEFEATED = {
  wikilink: "# Notes\n\nSee [[Planted]] and ![[Embedded]] here.",
  "dv-inline-query": "Run `= this.file.name` and `$= dv.current()` now.",
  "dv-inline-query-nbsp": "Run `\u00a0= this.file.name` now.",
  "dv-field": "owner:: Ana\n\n- evil:: 1 and [inl:: 2]",
  templater: "Title <% tp.file.title %> end",
  "templater-unclosed": "Opens <% tp.system.prompt(\"x\")",
  "raw-tag": "Hello <img src=x onerror=alert(1)> and <iframe src=https://e.com></iframe>",
  "js-link": "Click [here](javascript:alert(1)) or [data](data:text/html,x)",
  "exec-fence": "Text\n\n```dataviewjs\ndv.paragraph(1)\n```\n\nMore",
  "exec-fence-in-list": "- item\n  ```js-engine\n  return 1\n  ```",
  "img-alt-break": "<img src=\"https://example.com/a.png\" alt=\"\"><script>x</script>\" width=\"600\">",
  cr: "line one\r[[Planted]]\revil:: 1",
  "line-separator": "line one\u2028[[Planted]]\u2029evil:: 1",
  "joined-field": "a:\u200b:b and evil::\u00a01",
  // Each caught by one rule alone (pre-review mutation).
  "templater-in-code": "Use `<% tp.file.title %>` here\n\n```\n<% tp.system.prompt() %>\n```",
  "cr-only": "line one\rline two",
  "line-separator-only": "line one\u2028line two",
  // Security review of 91765a41: parser differentials the guard must fail closed on.
  "fence-in-quote": "> ```\n[[Planted]] and evil:: 1\n```",
  "fence-in-list": "- ```\n[[Planted]]",
  "escaped-backtick-span": "\\`[[Planted]] and <iframe src=x>`",
  "list-continuation-indented": "- item\n\n    [[Planted]] <b>x</b>",
  "unclosed-fence": "Text\n\n```\nnever closed [[Planted]]",
  // Security review of a882d50a.
  "fence-indented-in-list": "- a\n  ```\n[[Planted]]\n  ```",
  "closer-with-nbsp": "```\nx\n```\u00a0\nhidden\n```\n[[Planted]]\n```",
  // Inside a fence a quoted or listed fence-like line is content, not the close:
  // the next bare fence closes it and what follows is live.
  "closer-in-quote": "```\n> ```\n```\n[[Planted]]\n```",
  "closer-in-list": "```\n- ```\n```\n[[Planted]]\n```",
  "span-across-lines-hides": "`x\ny` [[Planted]] `z",
  "span-across-lines-query": "`\n= this.file.name`",
  // Security review of 5d77eaf1: blocks that hold a fence-like line.
  "html-comment-block": "<!--\n```\n-->\n[[Planted]]\n```",
  "processing-instruction": "<?x\n```\n?>\n[[Planted]]\n```",
  "math-block": "$$\n```\n$$\n[[Planted]]\n```",
  "obsidian-comment-block": "%%\n```\n%%\n[[Planted]]\n```",
  "math-in-code-span": "`$$`\n```\n`$$`\n[[Planted]]\n```",
  "comment-in-code-span": "`%%`\n```\n`%%`\n[[Planted]]\n```",
};

test("a long row of marks takes no time", () => {
  // A line of 40 dashes on an ordinary page froze Obsidian's window for hours: each blank could belong to two marks.
  for (const [unit, n] of [["- ", 40], ["> ", 40], [" - ", 40], ["1. ", 40], ["- ", 50000], ["> ", 50000], [" ", 100000], ["\\", 100000], ["`", 50000], ["-", 100000], ["[", 50000], ["\\`", 50000], ["a` ", 30000]]) {
    for (const [before, after] of [["", ""], ["", "x"], ["```\n", "\n```"], ["words ", " words"]]) {
      const t = Date.now();
      G.guardWalkerMarkdown(before + unit.repeat(n) + after);
      assert.ok(Date.now() - t < 3000, `${JSON.stringify(unit)} x ${n}: ${Date.now() - t} ms`);
    }
  }
});

test("a defeated walker's markdown is written inert", () => {
  const out = {};
  for (const [id, md] of Object.entries(DEFEATED)) {
    const g = G.guardWalkerMarkdown(md);
    out[id] = g.text;
    assert.equal(typeof g.text, "string", id);
  }
  const probs = oracle(out);
  for (const [id, md] of Object.entries(out)) {
    const p = [...(probs[id] || []), ...extraProblems(md)];
    assert.deepEqual(p, [], `${id}: still live after the guard:\n${md}`);
  }
});

test("a defeated walker's markdown is reported as a fallback, and its words survive", () => {
  for (const [id, md] of Object.entries(DEFEATED)) {
    const g = G.guardWalkerMarkdown(md);
    assert.equal(g.fellBack, true, `${id}: the guard let live markdown through`);
    assert.ok(g.problems.length > 0, `${id}: no problem named`);
    // The reader still gets the text: every word of the input is in the output.
    for (const w of md.match(/[A-Za-z]{4,}/g) || []) assert.ok(g.text.includes(w), `${id}: lost "${w}"`);
  }
});

test("the walkers' ordinary output passes through unchanged", () => {
  const golden = JSON.parse(fs.readFileSync(path.join(REPO, "scripts", "vm-tests", "fixtures", "walker-control.json"), "utf8"));
  // The goldens are the walkers' output from before #249 (a raw "<" in text);
  // tests/test_walker_guard_chromium.py runs the same pages through today's walkers.
  void golden;
  const ordinary = {
    "x-post": "Quick thought on testing:\n\nWrite the failing test first.\nThen make it pass.\n\n#testing @someone https://t.co/abc",
    "escaped-hostile": "See \\[\\[Planted\\]\\] and ` \u200b= this.file.name ` and evil:\\: 1 and &lt;% tp %&gt; and &lt;img&gt;",
    "code-fence": "```\n[[not a link]] &lt;% not run %> k:: v\n```",
    "img": "<img src=\"https://pbs.twimg.com/media/x.jpg?name=large\" alt=\"A chart\" width=\"600\">",
    "time": "Meet at 10:30, ratio 1:2, 3 &lt; 4, a link [docs](https://example.com/a?b=1#c).",
  };
  for (const [id, md] of Object.entries(ordinary)) {
    const g = G.guardWalkerMarkdown(md);
    assert.equal(g.fellBack, false, `${id}: ordinary output fell back: ${JSON.stringify(g.problems)}`);
    assert.equal(g.text, md, id);
  }
});

test("a non-string walker result is no text", () => {
  for (const v of [undefined, null, 42, { toString: "x" }, ["[[a]]"]]) {
    const g = G.guardWalkerMarkdown(v);
    assert.equal(g.text, "", JSON.stringify(v));
  }
});

test("both walker callers apply the guard to what the page returned", () => {
  const plugin = fs.readFileSync(path.join(REPO, "src", "athena", "plugin.js"), "utf8");
  const deep = fs.readFileSync(path.join(REPO, "scripts", "capture-deep.js"), "utf8");
  const body = (src, name) => {
    const i = src.search(new RegExp(`(?:async\\s+)?(?:function\\s+)?${name}\\s*\\([^)]*\\)\\s*\\{`));
    assert.ok(i >= 0, `${name} not found`);
    return src.slice(i, i + 1500);
  };
  // browserCapture's one way to return a page goes through _guardBrowserResult, and that through the guard.
  const capture = plugin.slice(plugin.indexOf("async browserCapture("), plugin.indexOf("_guardBrowserResult(result, url) {"));
  assert.deepEqual(capture.match(/\breturn [^;]+;/g).filter((r) => r !== "return null;"), ["return this._guardBrowserResult(page, url);"].concat(capture.match(/return \{ status: "failed"[^;]+;/g) || []),
    "plugin.js browserCapture returns the page's markdown unchecked");
  assert.match(body(plugin, "_guardBrowserResult"), /guardWalkerMarkdown\(result\.text\)[\s\S]*text: g\.text/);
  assert.match(body(deep, "extractXArticleBody"), /guardWalkerMarkdown\(/, "capture-deep extractXArticleBody returns the page's markdown unchecked");
});
