"use strict";

/**
 * Regression: the browser-capture walker keeps the line breaks a page shows.
 *
 * Owner report 2026-11-25: every X post's paragraphs ran into one in the raw.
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
const { BROWSER_EXTRACT_JS } = require(path.join(VAULT, "scripts", "lib", "browser-extract"));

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
];

async function main() {
  let chromium;
  try { chromium = require("playwright").chromium; } catch (e) {
    console.error(`walker-formatting: COULD_NOT_RUN: playwright: ${e.message}`); process.exit(3);
  }
  let browser;
  try { browser = await chromium.launch({ headless: true }); } catch (e) {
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
  console.log(fail ? `walker-formatting: FAIL ${fail} of ${CASES.length}` : `walker-formatting: PASS ${CASES.length} cases`);
  process.exitCode = fail ? 1 : 0;
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
