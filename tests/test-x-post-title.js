/**
 * test-x-post-title.js: node --test
 *
 * An X post's page <title> is `<author> on X: "<post text>" / X`, where the
 * post text can be several paragraphs, and X cuts a long one off without the
 * closing quote. The capture title is the post's first line (owner report
 * 2026-11-25: the title and H1 held the post's first four paragraphs).
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { xPostTitle } = require("../scripts/lib/browser-extract");

test("a multi-paragraph post, cut off without its closing quote: the first line", () => {
  const t = 'Kiro on X: "holy f*ck, someone put an entire web reverse engineering degree on GitHub for free\n\n' +
    "7 repos, 470k+ stars, and in the right order they take you from a single intercepted request\n\n1. mitmproxy";
  assert.equal(xPostTitle(t), "holy f*ck, someone put an entire web reverse engineering degree on GitHub for free");
});

test("a one-line post keeps its whole text, as before", () => {
  assert.equal(xPostTitle('elvis on X: "New research from Microsoft Research" / X'), "New research from Microsoft Research");
  assert.equal(xPostTitle("elvis on X: “Curly quoted” / X"), "Curly quoted");
});

test("a long first line is cut at a word, under 121 characters", () => {
  const long = "word ".repeat(60).trim();
  const got = xPostTitle(`A on X: "${long}" / X`);
  assert.ok(got.length <= 121, got.length);
  assert.ok(got.endsWith("…"));
  assert.ok(!/\s…$/.test(got));
});

test("not an X post title: unchanged", () => {
  assert.equal(xPostTitle("Building a release pipeline | Blog"), "Building a release pipeline | Blog");
  assert.equal(xPostTitle(""), "");
});

test("plugin.js titles X posts through xPostTitle", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "..", "src/athena/plugin.js"), "utf8");
  assert.match(src, /rawTitle = xPostTitle\(rawTitle\.replace\(/);
});
