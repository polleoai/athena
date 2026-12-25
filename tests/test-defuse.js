"use strict";
// scripts/lib/note-safety.js defuse gives what bin/lib/note_safety.py's gives: tests/dataview-cases.json.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs"), os = require("os"), path = require("path");
const { defuse, dataviewNames } = require("../scripts/lib/note-safety");
const { cases } = require("./dataview-cases.json");

test("what Dataview would run is plain, the rest is as it was", () => {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-defuse-")));
  try {
    fs.mkdirSync(path.join(root, ".obsidian/plugins/dataview"), { recursive: true });
    fs.writeFileSync(path.join(root, ".obsidian/plugins/dataview/data.json"), JSON.stringify({ dataviewJsKeyword: "MyJS", inlineJsQueryPrefix: "!!", inlineQueryPrefix: "??" }));
    const names = dataviewNames(root);
    for (const [from, to] of cases) { assert.equal(defuse(from, names), to, from); assert.equal(defuse(to, names), to, `twice: ${from}`); }
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
  assert.equal(defuse("`$= 1`", dataviewNames("/nowhere")), "`\u200B$= 1`");
});

test("a digest the plugin writes into a page is plain", () => {
  const { updateWikiDigest } = require("../src/athena/synthesis-wiki-update");
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-defuse-"))), page = path.join(root, "P.md");
  try {
    fs.writeFileSync(page, '---\ntitle: "P"\nsummary: "old"\n---\n[Source](https://example.com) \u00B7 [[raw/p.md|Local Copy]]\n\n## Key Findings\n\nold\n\n## Connections\n');
    updateWikiDigest(page, "new", "## Key Findings\n\nwords `$= run()`\n\n```dataviewjs\nrun()\n```", { vaultRoot: root });
    const now = fs.readFileSync(page, "utf8");
    assert.match(now, /words `\u200B\$= run\(\)`\n\n```text\nrun\(\)/);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test("a hostile page takes no longer than its length", () => {
  for (const x of ["`= a ".repeat(200000), "<code ".repeat(200000), '<code "'.repeat(20000), "`$= x`\n".repeat(100000), "`".repeat(900000), ("`" + " ".repeat(50)).repeat(20000), "`" + " ".repeat(900000), ("`\n" + ">".repeat(40)).repeat(20000), "```x".repeat(200000), "<b>`= x` ".repeat(100000)]) {
    const t = Date.now();
    defuse(x);
    assert.ok(Date.now() - t < 5000, `${x.slice(0, 12)}: ${Date.now() - t} ms`);
  }
});
