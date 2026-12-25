"use strict";
// src/athena/url-tsv.js: one URL per url-resolved.tsv row (its third column),
// compared as bin/lib/url_status.norm_url compares them. The plugin's tracking
// fallback dropped every row CONTAINING the captured URL (2026-12-15: capturing
// github.com/Example-Org dropped the row of github.com/Example-Org/Widget).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { normUrl, replaceUrlRow, pageUrls } = require("../src/athena/url-tsv");

const P = "https://github.com/Example-Org";

test("normUrl mirrors url_status.norm_url", () => {
  assert.equal(normUrl(" https://X.com/a/status/1?s=12 "), "https://x.com/a/status/1");
  // Parameters first, then the slash (as cleanCaptureUrl and wiki_page do; review 1).
  assert.equal(normUrl("https://example.com/p/?utm_source=x&ref=y"), "https://example.com/p");
  assert.equal(normUrl("https://X.com/a/status/1?S=12"), "https://x.com/a/status/1");
  assert.equal(normUrl(P + "//"), P.toLowerCase());
});

test("replaceUrlRow replaces only the same URL's rows", () => {
  const tsv = `captured\tWidget\t${P}/Widget\t1\nremoved\tOld\t${P}/\t2\ncaptured\tM\thttps://e.com/?q=${P}\t3\n`;
  const out = replaceUrlRow(tsv, P, `captured\tWeb: Example Org\t${P}\t4`);
  assert.equal(out, `captured\tWidget\t${P}/Widget\t1\ncaptured\tM\thttps://e.com/?q=${P}\t3\ncaptured\tWeb: Example Org\t${P}\t4\n`);
});

test("replaceUrlRow on an empty file or one without a final newline", () => {
  assert.equal(replaceUrlRow("", P, "captured\tA\t" + P + "\t1"), "captured\tA\t" + P + "\t1\n");
  assert.equal(replaceUrlRow("captured\tB\thttps://b.com\t1", P, "captured\tA\t" + P + "\t2"),
    "captured\tB\thttps://b.com\t1\ncaptured\tA\t" + P + "\t2\n");
});

test("pageUrls keeps an apostrophe in a quoted url", () => {
  const u = "https://en.wikipedia.org/wiki/Hilbert's_paradox";
  assert.deepEqual(pageUrls(`---\nurl: "${u}"\n---\n`), [u]);
});

test("rawNamesIn: the raw file names a page's text links or lists", () => {
  const { rawNamesIn } = require("../src/athena/url-tsv");
  const t = 'raw_path: "raw/webpages/artifacts/building-ai-agents.md"\n[[raw/repos/artifacts/a--b.md|Local Copy]]\nraw_paths:\n  - "raw/papers/artifacts/x.md"';
  assert.deepEqual([...rawNamesIn(t)].sort(), ["a--b.md", "building-ai-agents.md", "x.md"]);
  assert.equal(rawNamesIn(t).has("ai-agents.md"), false);
});

test("pageUrls reads the frontmatter url and a merged page's urls list", () => {
  assert.deepEqual(pageUrls(`---\ntitle: "x"\nurl: "${P}/Widget"\n---\n`), [`${P}/Widget`]);
  assert.deepEqual(pageUrls(`---\ntitle: "x"\nurls:\n  - "https://a.com/one"\n  - https://b.com/two/\nraw_paths:\n  - "raw/x.md"\n---\n`),
    ["https://a.com/one", "https://b.com/two/"]);
  assert.deepEqual(pageUrls(`---\ntitle: "x"\n---\nurl: ${P}\n`), [], "a body line is not the page's url");
  assert.deepEqual(pageUrls("no frontmatter"), []);
});

test("plugin.js wiring: the tracking fallback and findDuplicate use url-tsv", () => {
  const src = require("fs").readFileSync(require("path").join(__dirname, "..", "src", "athena", "plugin.js"), "utf8");
  assert.match(src, /require\("\.\/url-tsv"\)/);
  assert.match(src, /tsv = replaceUrlRow\(tsv, cleanUrl, /);
  assert.doesNotMatch(src, /contentLower\.includes\(cleanUrl\)/);
  // The orphan sweep: a raw is referenced by a page's own url or its Local Copy file name.
  assert.doesNotMatch(src, /wikiContentIndex\.includes\(rfUrl\)/);
  assert.doesNotMatch(src, /wikiContentIndex\.includes\(slug\)\)/);
  assert.match(src, /pageUrlSet\.has\(normUrl\(rfUrl\)\)/);
  // A raw is referenced by its exact file name: "ai-agents.md" is the tail of "building-ai-agents.md".
  assert.doesNotMatch(src, /wikiContentIndex\.includes\(slug \+ "\.md"\)/);
  assert.match(src, /rawNamesReferenced\.has\(rf\)/);
});
