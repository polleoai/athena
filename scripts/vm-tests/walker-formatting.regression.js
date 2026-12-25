"use strict";

/**
 * Regression: the browser-capture walker keeps the line breaks a page shows.
 *
 * Reported 2026-11-25: every X post's paragraphs ran into one in the raw.
 * X writes a post as white-space: pre-wrap text whose newlines ARE the line
 * breaks (no <br>, no <p>), and the walker collapsed every newline to a space
 * (the jpmorgan.com byline fix, 2026-07-10). Breaks the CSS shows are kept
 * now; source indentation in ordinary markup still collapses.
 *
 * Run (vault root): node scripts/vm-tests/walker-formatting.regression.js
 * Exit 0 pass, 1 fail, 3 could not run. Headless, own browser, no network.
 */

const path = require("path");
const VAULT = path.resolve(__dirname, "..", "..");
const { BROWSER_EXTRACT_JS, X_ARTICLE_EXTRACT_JS } = require(path.join(VAULT, "scripts", "lib", "browser-extract"));

const PRE_WRAP = 'style="white-space: pre-wrap"';
const CASES = [
  {
    id: "x-post-pre-wrap",
    html: `<article data-testid="tweet" role="article"><div data-testid="tweetText" ${PRE_WRAP}>` +
      "<span>holy f*ck, someone put an entire web reverse engineering degree on GitHub for free\n\n" +
      "7 repos, 470k+ stars\n\neach repo is the next layer of the one before\n\n1. mitmproxy -&gt; see every request\n" +
      "↳ </span><a href=\"https://t.co/Xwz\">github.com/mitmproxy/mitm…</a><span>\n\n2. webcrack -&gt; unpack the bundle\n" +
      "      indented line\n\nlast line</span></div></article>",
    want: "holy f*ck, someone put an entire web reverse engineering degree on GitHub for free\n\n" +
      "7 repos, 470k+ stars\n\neach repo is the next layer of the one before\n\n1. mitmproxy -> see every request\n" +
      "↳ [github.com/mitmproxy/mitm…](https://t.co/Xwz)\n\n2. webcrack -> unpack the bundle\nindented line\n\nlast line",
  },
  {
    id: "pre-line paragraph",
    html: '<article><p style="white-space: pre-line">first line\n   second line</p></article>',
    want: "first line\nsecond line",
  },
  {
    id: "indented byline (white-space normal) still collapses",
    html: "<article><div>\n          <p>\n            By John China\n          </p>\n        </div><p>Body text\n   wraps here.</p></article>",
    want: "By John China\n\nBody text wraps here.",
  },
  // Reported 2026-12-20: every code block of an X Article came out as one line of
  // inline code.
  // X puts the whole article in a timeline <li>, and the "code in a list item is
  // one line" rule looked past the walked article and found it. Only what the
  // walker renders (the root and below) counts.
  {
    id: "x-article-pre-in-timeline-li",
    html: '<ul><li><div><article role="article"><div><p>Intro</p><pre>ITEM         where it is\n' +
      "the ladder   the shed\nthe paint    second shelf, left</pre><p>After</p></div></article></div></li></ul>",
    want: "Intro\n\n```\nITEM         where it is\nthe ladder   the shed\nthe paint    second shelf, left\n```\n\nAfter",
  },
  {
    id: "pre-under-a-link-outside-the-root",
    html: '<a href="https://x.com/i/article/1"><article role="article"><pre>a  1\nb  2</pre></article></a>',
    want: "```\na  1\nb  2\n```",
  },
  {
    id: "pre in a list item inside the root is still one line",
    html: "<article><ul><li>run <pre>a\nb</pre></li></ul></article>",
    want: "- run ` a b `",
  },
  {
    id: "pullquote-under-a-blockquote-outside-the-root",
    html: '<blockquote><article role="article"><div class="pullquote">Said well.</div></article></blockquote>',
    want: "> Said well.",
  },
  // Same post: X writes bold as <b><strong>, and each tag added its own "**",
  // so "****Good to know:****" showed its asterisks.
  {
    id: "nested-bold-and-italic-mark-once",
    html: "<article><p><b><strong>Good to know:</strong></b> the shed <i><em>holds</em></i> two ladders</p></article>",
    want: "**Good to know:** the shed *holds* two ladders",
  },
  // Review r1 (12-20): a mark around blocks never renders in markdown, so the marks
  // inside those blocks are the only ones that show, and must stay.
  {
    id: "mark-around-blocks-keeps-inner-marks",
    html: "<article><b><p>a <strong>b</strong></p><p>c <i>d</i></p></b><em><p>Note on <i>Title</i></p></em></article>",
    want: "a **b**\n\nc *d*\n\nNote on *Title*",
  },
  {
    id: "mark-in-a-cell-of-a-bold-table",
    html: "<article><strong><table><tr><th>h</th></tr><tr><td><b>x</b></td></tr></table></strong></article>",
    wantIncludes: "| **x** |",
  },
  {
    id: "pullquote-classed-bold-keeps-inner-bold",
    html: '<article><b class="blockquote">x <b>y</b></b></article>',
    want: "> x **y**",
  },
  {
    id: "mark-check-stops-at-the-root",
    html: '<b><article role="article"><p>a <b>x</b></p></article></b>',
    want: "a **x**",
  },
  // Review r2: tags the walker writes inline (section, figure...) keep the outer mark,
  // a pullquote is a block, and a pullquote-classed root checks no ancestor.
  {
    id: "mark-around-an-inline-walked-section-marks-once",
    html: "<article><b><section><strong>x</strong></section></b></article>",
    want: "**x**",
  },
  {
    id: "pullquote-inside-a-bold-keeps-its-inner-bold",
    html: '<article><b><span class="pullquote">x <b>y</b></span></b></article>',
    want: "> x **y**",
  },
  {
    id: "pullquote-classed-root-under-a-blockquote-is-still-a-quote",
    html: '<blockquote><article role="article" class="testimonial">Said</article></blockquote>',
    want: "> Said",
  },
  {
    id: "mark-check-stops-at-a-tweet-root",
    html: '<b><article data-testid="tweet" role="article"><div data-testid="tweetText">see <strong>this</strong></div></article></b>',
    want: "see **this**",
  },
];

// capture-deep's X Article serializer (the full-capture path, X session) on the same shapes.
const X_ARTICLE_CASES = [
  {
    id: "x-article-deep: nested bold/italic once, code block keeps its lines",
    html: '<div data-testid="longformRichTextComponent"><div data-contents="true">' +
      '<div class="longform-unstyled"><b><strong>Good to know:</strong></b> the shed <i><span><em>holds</em></span></i> two ladders</div>' +
      "<section><pre>ITEM         where it is\nthe ladder   the shed</pre></section></div></div>",
    want: "**Good to know:** the shed *holds* two ladders\n\n```\nITEM         where it is\nthe ladder   the shed\n```",
  },
];

async function main() {
  let chromium;
  try { chromium = require("playwright").chromium; } catch (e) {
    console.error(`walker-formatting: COULD_NOT_RUN: playwright: ${e.message}`); process.exit(3);
  }
  let browser;
  try { browser = await chromium.launch({ headless: true, chromiumSandbox: true }); } catch (e) {
    console.error(`walker-formatting: COULD_NOT_RUN: chromium: ${e.message}`); process.exit(3);
  }
  const pid = browser.process && browser.process() ? browser.process().pid : null;
  let fail = 0;
  try {
    const ctx = await browser.newContext({ serviceWorkers: "block" });
    await ctx.route("**/*", (r) => r.abort());
    const page = await ctx.newPage();
    for (const c of CASES) {
      await page.setContent(`<html><head><title>t</title></head><body>${c.html}</body></html>`);
      const got = (await page.evaluate(BROWSER_EXTRACT_JS)).text;
      if (c.wantIncludes ? !got.includes(c.wantIncludes) : got !== c.want) {
        fail++;
        console.log(`FAIL ${c.id}:\n--- want\n${c.want || "(includes) " + c.wantIncludes}\n--- got\n${got}`);
      }
    }
    for (const c of X_ARTICLE_CASES) {
      await page.setContent(`<html><body>${c.html}</body></html>`);
      const got = String(await page.evaluate(X_ARTICLE_EXTRACT_JS)).trim();
      if (got !== c.want) {
        fail++;
        console.log(`FAIL ${c.id}:\n--- want\n${c.want}\n--- got\n${got}`);
      }
    }
  } finally {
    await browser.close().catch(() => {});
    if (pid) {
      try { process.kill(pid, 0); try { process.kill(pid, "SIGKILL"); } catch { /* exited */ }
        console.error(`walker-formatting: FAIL: browser pid ${pid} outlived close()`); fail++;
      } catch { /* gone */ }
    }
  }
  console.log(fail ? `walker-formatting: FAIL ${fail} of ${CASES.length + X_ARTICLE_CASES.length}` : `walker-formatting: PASS ${CASES.length + X_ARTICLE_CASES.length} cases`);
  process.exitCode = fail ? 1 : 0;
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
