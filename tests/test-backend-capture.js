/**
 * test-backend-capture.js — node --test
 *
 * Witnessed 2026-11-22: `kb add https://arxiv.org/pdf/2611.20218` in the
 * Obsidian chat said "No content captured." although the capture worked.
 * The plugin's browser capture can't read a PDF, so it fell back to the
 * Python `kb add`, which saved raw/papers/artifacts/arxiv-2611-20218.md AND
 * created the wiki page. The plugin then re-read the raw under the slug IT
 * had guessed from the URL, found nothing, and reported failure.
 *
 * The rules (src/athena/backend-capture.js):
 *   1. savedRawPath reads the raw path from the backend's own "Saved:" line
 *      (vault-relative, also when printed absolute), never a guess.
 *   2. wikiPageForRaw finds the wiki page that lists that raw, by raw_path
 *      or in raw_paths, and returns its name and summary; null if none.
 *   3. plugin.js uses them in the fallback: a page the backend made is
 *      reported as created, not re-built or called a failure.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");

const SRC = path.join(__dirname, "..", "src", "athena");
const { savedRawPath, wikiPageForRaw, samePath, relInside } = require(path.join(SRC, "backend-capture.js"));

const OUT = [
  "Capturing: https://arxiv.org/pdf/2611.20218",
  "  Detected: paper",
  "Saved: raw/papers/artifacts/arxiv-2611-20218.md",
  "── Creating wiki page: arxiv-2611-20218",
].join("\n");

test("savedRawPath reads the backend's Saved: line, indented or absolute", () => {
  assert.equal(savedRawPath(OUT, "/v"), "raw/papers/artifacts/arxiv-2611-20218.md");
  assert.equal(savedRawPath("  Saved: raw/webpages/artifacts/a.md\n", "/v"), "raw/webpages/artifacts/a.md");
  assert.equal(savedRawPath("Saved: /v/raw/repos/artifacts/b.md\n", "/v"), "raw/repos/artifacts/b.md");
  assert.equal(savedRawPath("Saved: raw/x/one.md\nSaved: raw/x/two.md\n", "/v"), "raw/x/two.md",
    "the last Saved: line is the source that was just written");
  assert.equal(savedRawPath("Error: nothing here\n", "/v"), null);
});

test("savedRawPath only accepts a .md inside the vault's raw/ (output can echo page text)", () => {
  for (const bad of [
    "Saved: ../../.ssh/id_rsa",
    "Saved: raw/../../etc/passwd.md",
    "Saved: /etc/hosts",
    "Saved: /v/../outside/raw/x.md",
    "Saved: wiki/format/papers/x.md",
    "Saved: raw/papers/artifacts/x.pdf",
  ]) {
    assert.equal(savedRawPath(bad + "\n", "/v"), null, bad);
  }
  assert.equal(savedRawPath("Saved: /v/raw/papers/artifacts/ok.md\n", "/v"), "raw/papers/artifacts/ok.md");
  assert.equal(savedRawPath("Saved: raw/papers/artifacts/ok.md\nSaved: ../../x.md\n", "/v"),
    "raw/papers/artifacts/ok.md", "an unsafe later line does not hide the real one");
});

test("savedRawPath: a sibling sharing the vault's prefix is outside", () => {
  assert.equal(savedRawPath("Saved: /v-old/raw/papers/artifacts/x.md\n", "/v"), null);
  assert.equal(savedRawPath("Saved: /v/raw-old/x.md\n", "/v"), null);
});

test("savedRawPath: a raw under the vault spelled in another letter case is inside (12-20)", (t) => {
  // The CLI prints the disk's spelling (~/projects/...); Obsidian may hold ~/Projects/...
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-bc-case-")));
  const lower = path.join(base, "projects", "v");
  fs.mkdirSync(path.join(lower, "raw/papers/artifacts"), { recursive: true });
  fs.writeFileSync(path.join(lower, "raw/papers/artifacts/ok.md"), "x");
  const upper = path.join(base, "Projects", "v");
  let same = false;
  try { same = fs.statSync(upper).ino === fs.statSync(lower).ino; } catch { same = false; }
  if (!same) { t.skip("case-sensitive filesystem"); return; }
  assert.equal(savedRawPath(`Saved: ${lower}/raw/papers/artifacts/ok.md\n`, upper), "raw/papers/artifacts/ok.md");
  assert.equal(savedRawPath(`Saved: ${upper}/raw/papers/artifacts/ok.md\n`, lower), "raw/papers/artifacts/ok.md");
  fs.rmSync(base, { recursive: true, force: true });
});

test("relInside / samePath: a prefix sibling is outside; the same place is the same", () => {
  assert.equal(relInside("/v-old/raw/x.md", "/v"), null);
  assert.equal(relInside("/v/raw/x.md", "/v"), "raw/x.md");
  assert.equal(relInside("/v/../w/x.md", "/v"), null);
  assert.equal(samePath("/v/raw/../raw", "/v/raw"), true);
  assert.equal(samePath("/v/raw", "/v/raw2"), false);
});

test("savedRawPath: a raw/ that is a link to another folder still counts (review 12-20)", () => {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-bc-rawlink-")));
  const v = path.join(base, "v"), store = path.join(base, "store");
  fs.mkdirSync(path.join(store, "papers"), { recursive: true });
  fs.mkdirSync(v);
  fs.writeFileSync(path.join(store, "papers", "ok.md"), "x");
  fs.symlinkSync(store, path.join(v, "raw"));
  assert.equal(savedRawPath("Saved: raw/papers/ok.md\n", v), "raw/papers/ok.md");
  fs.rmSync(base, { recursive: true, force: true });
});

function vault() {
  const v = fs.mkdtempSync(path.join(os.tmpdir(), "athena-bc-"));
  fs.mkdirSync(path.join(v, "wiki/format/papers"), { recursive: true });
  fs.mkdirSync(path.join(v, "wiki/format/webpages"), { recursive: true });
  return v;
}

test("wikiPageForRaw finds the page by raw_path and returns its summary", () => {
  const v = vault();
  fs.writeFileSync(path.join(v, "wiki/format/papers/arXiv: SWE-CoWork.md"),
    '---\ntitle: "arXiv: SWE-CoWork"\nraw_path: "raw/papers/artifacts/arxiv-2611-20218.md"\n' +
    'summary: "A benchmark for coding agents."\n---\nbody\n');
  fs.writeFileSync(path.join(v, "wiki/format/papers/Other.md"),
    '---\ntitle: "Other"\nraw_path: "raw/papers/artifacts/other.md"\nsummary: "no"\n---\n');
  assert.deepEqual(wikiPageForRaw(v, "raw/papers/artifacts/arxiv-2611-20218.md"),
    { pageName: "arXiv: SWE-CoWork", summary: "A benchmark for coding agents." });
});

test("wikiPageForRaw finds a merged page listing the raw in raw_paths", () => {
  const v = vault();
  fs.writeFileSync(path.join(v, "wiki/format/webpages/Merged.md"),
    '---\ntitle: "Merged"\nraw_paths:\n  - "raw/webpages/artifacts/a.md"\n  - "raw/webpages/artifacts/b.md"\n---\n');
  assert.equal(wikiPageForRaw(v, "raw/webpages/artifacts/b.md").pageName, "Merged");
});

test("wikiPageForRaw: no page for the raw is null, and a body mention does not count", () => {
  const v = vault();
  fs.writeFileSync(path.join(v, "wiki/format/webpages/Mentions.md"),
    '---\ntitle: "Mentions"\nraw_path: "raw/webpages/artifacts/z.md"\n---\nsee raw/webpages/artifacts/a.md\n');
  assert.equal(wikiPageForRaw(v, "raw/webpages/artifacts/a.md"), null);
  assert.equal(wikiPageForRaw(v, null), null);
});

test("plugin.js reports the backend's page instead of re-reading a guessed slug", () => {
  const src = fs.readFileSync(path.join(SRC, "plugin.js"), "utf8");
  assert.match(src, /require\("\.\/backend-capture"\)/);
  const i = src.indexOf("Browser capture failed, trying Python backend");
  assert.ok(i > 0, "the fallback branch is where it was");
  const branch = src.slice(i, i + 2500);
  assert.match(branch, /savedRawPath\(captureOutput, vaultPath\)/, "reads the real saved path");
  assert.match(branch, /wikiPageForRaw\(vaultPath, /, "looks for the page the backend made");
  assert.match(branch, /status: "created"/, "and reports it as created");
});
