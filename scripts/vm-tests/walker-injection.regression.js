"use strict";

/**
 * Regression (#249): the in-page DOM-to-markdown walkers write page TEXT, and
 * text a page shows must stay text in the note.
 *
 * Both walkers in scripts/lib/browser-extract.js, the browser capture's
 * BROWSER_EXTRACT_JS (plugin.js) and capture-deep's X_ARTICLE_EXTRACT_JS, run
 * in a real Chromium page over:
 *   - every red-team oracle obsidian_exec.pages() case (payload x page context);
 *   - walker-specific cases: links, image alt text, tables, headings, inline
 *     code, text pieces that only join into "::" in the output;
 * and the red-team inertness oracle (tests/fixtures/inert_check.py) must find nothing live.
 * Ordinary pages are the control: their markdown must equal the golden output
 * recorded from the walkers before the fix (fixtures/walker-control.json).
 *
 * Run (vault root): node scripts/vm-tests/walker-injection.regression.js
 *   --record   rewrite the control golden from the current walkers
 * Exit 0 pass, 1 fail, 3 could not run (no Chromium or no python oracle).
 *
 * Headless, its own browser only (closed by pid at the end), every network
 * request aborted: the pages are setContent fixtures.
 */

const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const VAULT = path.resolve(__dirname, "..", "..");
const { BROWSER_EXTRACT_JS, X_ARTICLE_EXTRACT_JS } = require(path.join(VAULT, "scripts", "lib", "browser-extract"));
// #251: what both callers do with the walker's markdown, in Node. Before the
// fix there is no guard: the page's markdown is written as returned.
let GUARD;
try { GUARD = require(path.join(VAULT, "scripts", "lib", "walker-guard")).guardWalkerMarkdown; } catch {
  GUARD = (md) => ({ text: md, fellBack: false, problems: [] });
}
const GOLDEN = path.join(__dirname, "fixtures", "walker-control.json");
const PY = process.env.ATHENA_PYTHON || "python3";
const RECORD = process.argv.includes("--record");

function couldNotRun(why) {
  console.error(`walker-injection: COULD_NOT_RUN: ${why}`);
  process.exit(3);
}

function oraclePages() {
  const code = "import importlib.util,json,sys; s=importlib.util.spec_from_file_location('ox','tests/fixtures/obsidian_exec.py');" +
    "ox=importlib.util.module_from_spec(s); s.loader.exec_module(ox); print(json.dumps(ox.pages()))";
  return JSON.parse(execFileSync(PY, ["-c", code], { cwd: VAULT }).toString());
}

function inertProblems(cases) {
  const out = execFileSync(PY, [path.join(VAULT, "tests", "fixtures", "inert_check.py")],
    { cwd: VAULT, input: JSON.stringify(cases), maxBuffer: 64 << 20 });
  return JSON.parse(out.toString());
}

// Walker-specific hostile cases (article inner HTML).
const EXTRA = {
  "link-javascript": '<p>see <a href="javascript:alert(1)">click me</a> now</p>',
  "link-data": '<p><a href="data:text/html,x">data link</a></p>',
  "link-dv-field": '<p><a href="https://example.com/a::b">field in a link</a></p>',
  "link-text-wikilink": '<p><a href="https://example.com/x">[[Planted]]</a></p>',
  "img-alt-templater": '<p>x</p><img src="https://example.com/a.png" width="600" height="400" alt="<% tp.file.title %>"><p>y</p>',
  "img-alt-tag": '<img src="https://example.com/a.png" width="600" height="400" alt="&quot;><img src=x onerror=alert(1)>">',
  "text-tags": "<p>&lt;img src=x onerror=alert(1)&gt; and &lt;iframe src=https://e.com&gt;</p>",
  "text-wikilinks": "<p>[[Planted]] and ![[Embedded]] and [x](javascript:alert(1))</p>",
  "text-dv-fields": "<p>evil:: 1 and [inl:: 2] and (par:: 3)</p><ul><li>owner:: Ana</li></ul>",
  "joined-dv-field": "<p><span>evil:</span>: 1 and [inl:<span>: 2]</span> and a:<code></code>:b</p>",
  "heading-payload": "<h2>[[Planted]] `= this.file.name` &lt;% tp.file.title %&gt;</h2>",
  "table-payload": "<table><tr><th>a</th><th>b</th></tr><tr><td>[[Planted]]</td><td>`= this.file.name`</td></tr></table>",
  "inline-code-query": "<p>run <code>= this.file.name</code> and <code>$= dv.current()</code> and <code>k::v</code></p>",
  "inline-code-backticks": "<p><code>a ` b `` c</code></p>",
  "pre-templater": "<pre>&lt;% tp.file.title %&gt;\n```dataviewjs\ndv.paragraph(1)\n```</pre>",
  "pre-markup-inside": '<pre><a href="javascript:x">[[a]]</a> <b>```</b></pre>',
  // A <pre> in a one-line context (security review 11-25): list items and
  // table cells collapse it onto one line, a heading or link would put its
  // lines outside both the heading and the fence.
  "pre-in-li": "<ul><li>item <pre>= this.file.name\n[[Planted]] evil:: 1</pre></li></ul>",
  "pre-in-td": "<table><tr><th>a</th></tr><tr><td><pre>$= dv.current()\nk:: v</pre></td></tr></table>",
  "pre-first-in-heading": "<h2><pre>x\n[[Planted]]\n&lt;% tp.file.title %&gt;</pre></h2>",
  "pre-in-link": '<p><a href="https://example.com/x"><pre>x\n[[Planted]]</pre></a></p>',
  // The HTML parser turns CR into LF; a page script can still set a raw CR.
  "pre-in-li-cr": '<ul><li><pre id="cr"></pre></li></ul><script>document.getElementById("cr").textContent = "x\\r\\r[[Planted]]\\r\\revil:: 1";</script>',
  "pre-in-td-ls": "<table><tr><th>a</th></tr><tr><td><pre>x\u2028\u2028[[Planted]]</pre></td></tr></table>",
  "code-unicode-space-query": "<p><code>\u00a0= this.file.name</code> and <code>\u3000$= dv.current()</code></p>",
};

// #251: a page that targets Athena redefines builtins before the walker runs, so
// the in-page escapers return their input unchanged. The callers' Node-side
// guard must still write the result inert. A walker that throws is no capture.
const POISONS = {
  "string-replace": "String.prototype.replace = function () { return String(this); };" +
    "String.prototype.replaceAll = function () { return String(this); };",
  "regexp-symbol-replace": "RegExp.prototype[Symbol.replace] = function (s) { return String(s); };",
};
const POISON_PAGES = ["text-wikilinks", "text-dv-fields", "inline-code-query", "text-tags", "pre-templater", "heading-payload"];

// Ordinary pages: the walkers' output for these must not change. Images carry
// width/height: every request is aborted, and a broken image's own size (<50px)
// would make the walker's size filter depend on load timing.
const CONTROL = {
  "article": `<h1>Building a release pipeline</h1>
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
<hr><p>Last updated 2026-11-25.</p>`,
  "post": `<p>Quick thought on testing:</p><p>Write the failing test first.<br>Then make it pass.<br>Then clean up.</p>
<p>Link: <a href="https://github.com/example/repo">example/repo</a> #testing @someone</p>`,
};

// X Article Draft.js: blocks under data-contents; a code block is section>pre.
function xArticlePage(inner, sections) {
  if (sections) inner = inner.replace(/<pre>/g, "<section><pre>").replace(/<\/pre>/g, "</pre></section>");
  return `<html><body><div data-testid="longformRichTextComponent"><div data-contents="true">${inner}</div></div></body></html>`;
}
function plainPage(inner) {
  return `<html><head><title>Fixture</title></head><body><article>${inner}</article></body></html>`;
}
const innerOf = (html) => html.replace(/^[\s\S]*?<article>/, "").replace(/<\/article>[\s\S]*$/, "");

async function main() {
  let chromium;
  try { chromium = require("playwright").chromium; } catch (e) { couldNotRun(`playwright: ${e.message}`); }
  let pages;
  try { pages = oraclePages(); } catch (e) { couldNotRun(`python oracle: ${e.message}`); }

  let browser;
  try { browser = await chromium.launch({ headless: true, chromiumSandbox: true }); } catch (e) { couldNotRun(`chromium: ${e.message}`); }
  const pid = browser.process && browser.process() ? browser.process().pid : null;
  const outputs = {};
  try {
    const ctx = await browser.newContext({ javaScriptEnabled: true, serviceWorkers: "block" });
    await ctx.route("**/*", (r) => r.abort());
    // A fresh page per fixture, as every real capture gets: setContent replaces the
    // document but keeps the JS global, so a poisoned fixture's builtins would stay
    // for the next one (the controls run after the poisons).
    // A function, not a string: page.evaluate treats a string as an expression, so
    // "() => ..." came back as the function itself (undefined) and flagged every page.
    const NATIVE = () => [String.prototype.replace, String.prototype.replaceAll, RegExp.prototype[Symbol.replace]]
      .every((f) => /\[native code\]/.test(Function.prototype.toString.call(f)));
    const poisonedRuns = [];
    const run = async (html, js, mustBeNative = true) => {
      const page = await ctx.newPage();
      try {
        await page.setContent(html, { waitUntil: "domcontentloaded" });
        if (mustBeNative && !(await page.evaluate(NATIVE))) poisonedRuns.push(html.slice(0, 80));
        return await page.evaluate(js);
      } finally { await page.close(); }
    };
    const cases = [...pages.map(([id, html]) => [id, innerOf(html)]), ...Object.entries(EXTRA)];
    for (const [id, inner] of cases) {
      outputs[`browser:${id}`] = (await run(plainPage(inner), BROWSER_EXTRACT_JS)).text;
      outputs[`xarticle:${id}`] = await run(xArticlePage(inner), X_ARTICLE_EXTRACT_JS);
      if (/<pre>/.test(inner)) outputs[`xarticle-section:${id}`] = await run(xArticlePage(inner, true), X_ARTICLE_EXTRACT_JS);
    }
    const attempt = async (html, js) => { try { return await run(html, js, false); } catch (e) { return { threw: e.message }; } };
    let defeated = 0;
    for (const [pid_, poison] of Object.entries(POISONS)) {
      for (const id of POISON_PAGES) {
        const inner = `<script>${poison}</script>` + EXTRA[id];
        const b = await attempt(plainPage(inner), BROWSER_EXTRACT_JS);
        const x = await attempt(xArticlePage(inner), X_ARTICLE_EXTRACT_JS);
        for (const [k, raw] of [["browser", b && b.threw ? b : b && b.text], ["xarticle", x]]) {
          if (raw && raw.threw) { console.log(`note poison:${pid_}:${k}:${id}: walker threw (no capture): ${raw.threw.slice(0, 80)}`); continue; }
          const g = GUARD(raw);
          if (g.fellBack) defeated++;
          outputs[`poison:${pid_}:${k}:${id}`] = g.text;
        }
      }
    }
    console.log(`walker-injection: ${defeated} poisoned-page output(s) were live and fell back to plain text`);
    const control = {};
    for (const [id, inner] of Object.entries(CONTROL)) {
      control[`browser:${id}`] = (await run(plainPage(inner), BROWSER_EXTRACT_JS)).text;
      control[`xarticle:${id}`] = await run(xArticlePage(inner, true), X_ARTICLE_EXTRACT_JS);
    }
    outputs.__control = control;
    if (poisonedRuns.length) throw new Error(`an unpoisoned fixture ran with poisoned builtins: ${JSON.stringify(poisonedRuns)}`);
  } finally {
    await browser.close().catch(() => {});
    // Teardown check (owner rule 11-25): the browser this run started is gone.
    if (pid) {
      try { process.kill(pid, 0); try { process.kill(pid, "SIGKILL"); } catch { /* exited */ }
        console.error(`walker-injection: FAIL: browser pid ${pid} outlived close()`); process.exitCode = 1;
      } catch { /* gone, as it should be */ }
    }
  }

  const control = outputs.__control; delete outputs.__control;
  if (RECORD) {
    fs.mkdirSync(path.dirname(GOLDEN), { recursive: true });
    fs.writeFileSync(GOLDEN, JSON.stringify(control, null, 2) + "\n");
    console.log(`walker-injection: recorded ${Object.keys(control).length} control outputs to ${path.relative(VAULT, GOLDEN)}`);
    return;
  }

  let fail = 0;
  let probs;
  try { probs = inertProblems(outputs); } catch (e) { couldNotRun(`inert_check: ${e.message}`); }
  // Dataview trims a code span with JS trim() (every Unicode space) before it
  // looks for "=" / "$=": the oracle's own check stops at ASCII space.
  for (const [id, md] of Object.entries(outputs)) {
    let fence = null;  // inside a fenced block a code span is not one
    for (const line of String(md).split("\n")) {
      const f = line.match(/^ {0,3}(`{3,}|~{3,})/);
      if (fence) { if (f && f[1][0] === fence[0] && f[1].length >= fence.length && !/\S/.test(line.slice(line.indexOf(f[1]) + f[1].length))) fence = null; continue; }
      if (f && !(f[1][0] === "`" && line.slice(line.indexOf(f[1]) + f[1].length).includes("`"))) { fence = f[1]; continue; }
      // An opener with an odd run of "\\" before it is an escaped backtick, no span.
      const re = /(?<=(?:^|[^\\])(?:\\\\)*)(?<!`)(`+)([^`](?:[\s\S]*?[^`])?)\1(?!`)/g;
      let m;
      while ((m = re.exec(line))) {
        if (/^\$?=/.test(m[2].trim())) (probs[id] = probs[id] || []).push(`Dataview inline query (trim): ${m[0].slice(0, 60)}`);
      }
    }
  }
  // No lone CR in a note (a markdown line ending the oracle splits past), and no
  // U+2028/U+2029/U+0085 outside a fenced block.
  for (const [id, md] of Object.entries(outputs)) {
    if (/\r/.test(String(md))) (probs[id] = probs[id] || []).push("a CR in the note");
    const outside = String(md).replace(/^ {0,3}(`{3,})[^\n]*\n[\s\S]*?\n {0,3}\1`*[ \t]*$/gm, "");
    if (/[\u0085\u2028\u2029]/.test(outside)) (probs[id] = probs[id] || []).push("a U+2028/2029/0085 line break outside a fence");
  }
  for (const [id, p] of Object.entries(probs)) {
    fail++;
    console.log(`FAIL ${id}: ${p.slice(0, 3).join(" | ")}`);
  }
  // A control must READ the same: escaping may add a "\" before punctuation, write
  // "<" "&" as entities or put a zero-width space in code (how arcus#24 was judged),
  // and nothing else may change. Byte-level changes are listed, not failed.
  const golden = JSON.parse(fs.readFileSync(GOLDEN, "utf8"));
  const reads = (s) => String(s).replace(/\\([!-/:-@[-`{-~])/g, "$1").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&amp;/g, "&").replace(/​/g, "");
  for (const [id, want] of Object.entries(golden)) {
    const g = GUARD(control[id]);
    if (g.fellBack || g.text !== control[id]) {
      fail++;
      console.log(`FAIL control ${id}: the Node-side guard (#251) rejected ordinary output: ${JSON.stringify(g.problems).slice(0, 200)}`);
    }
    if (reads(control[id]) !== reads(want)) {
      fail++;
      console.log(`FAIL control ${id} changed:\n--- golden\n${want}\n--- now\n${control[id]}`);
    } else if (control[id] !== want) {
      const a = want.split("\n"), b = control[id].split("\n");
      const diff = b.filter((l, i) => l !== a[i]);
      console.log(`note control ${id}: reads the same; ${diff.length} line(s) differ in escaping only, e.g. ${JSON.stringify(diff[0])}`);
    }
  }
  const n = Object.keys(outputs).length;
  console.log(fail ? `walker-injection: FAIL ${fail} of ${n + Object.keys(golden).length}` :
    `walker-injection: PASS ${n} hostile cases inert, ${Object.keys(golden).length} controls unchanged`);
  if (fail) process.exitCode = 1;
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
