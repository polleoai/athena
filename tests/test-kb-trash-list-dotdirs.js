/**
 * test-kb-trash-list-dotdirs.js — node --test
 *
 * athena-29: kb undo now keeps the batch it restored from, under
 * .kb-trash/.undone/. The plugin's own `kb trash` listing read every directory
 * in .kb-trash, so .undone showed up as a bundle (with every undone batch's
 * files counted, and flagged purge-eligible). It must list real batches only.
 * The method is lifted from plugin.js by brace-matching, as
 * tests/test-kb-trash-delegation.js does.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");

const REPO = path.resolve(__dirname, "..");
const src = fs.readFileSync(process.env.ATHENA_PLUGIN_SRC || path.join(REPO, "src/athena/plugin.js"), "utf8");

function liftMethod(signature) {
  const at = src.indexOf(`\n  ${signature} {`);
  if (at < 0) throw new Error(`no method ${signature}`);
  let i = src.indexOf("{", at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === "{") depth++;
    else if (src[j] === "}" && --depth === 0) return src.slice(at + 1, j + 1);
  }
  throw new Error(`unbalanced braces in ${signature}`);
}

test("kb trash lists real batches, never the .undone folder", async () => {
  const vault = fs.mkdtempSync(path.join(os.tmpdir(), "athena-29-trashlist-"));
  try {
    const t = path.join(vault, ".kb-trash");
    fs.mkdirSync(path.join(t, "20261203_220040_165_lint-contents", "modified"), { recursive: true });
    fs.writeFileSync(path.join(t, "20261203_220040_165_lint-contents", "modified", "a.md"), "x");
    fs.mkdirSync(path.join(t, ".undone", "20261203_220142_460_lint-contents", "modified"), { recursive: true });
    fs.writeFileSync(path.join(t, ".undone", "20261203_220142_460_lint-contents", "modified", "b.md"), "y");
    const Klass = new Function("fs", "path", `return class { ${liftMethod("async _kbTrashList()")} }`)(fs, path);
    const k = new Klass();
    k.app = { vault: { adapter: { basePath: vault } } };
    const { message } = await k._kbTrashList();
    assert.ok(message.includes("20261203_220040_165_lint-contents"), message);
    assert.ok(!message.includes(".undone"), message);
    assert.ok(!message.includes("20261203_220142_460"), message);
  } finally {
    fs.rmSync(vault, { recursive: true, force: true });
  }
});
