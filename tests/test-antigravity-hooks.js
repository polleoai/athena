"use strict";
// src/athena/antigravity-hooks.js against the vendored Gryphon's own adapter, in a home of its own.
//
// prebook-scans: vendor/ src/athena/
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("fs"), os = require("os"), path = require("path");

const ROOT = path.join(__dirname, "..");
const RUN = `const { clearLeftover } = require(process.argv[1] + "/src/athena/antigravity-hooks.js");
const a = require(process.argv[1] + "/vendor/gryphon/packages/protect/dist/index.js").hookAdapters.getAdapter("antigravity-cli");
console.log(JSON.stringify([a.hooksFilePath(), clearLeftover(a)]));`;

function clear(hooks) {
  const home = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-agy-")));
  try {
    const file = path.join(home, ".gemini/config/hooks.json");
    fs.mkdirSync(path.dirname(file), { recursive: true });
    if (hooks !== null) fs.writeFileSync(file, typeof hooks === "string" ? hooks : JSON.stringify(hooks));
    const r = spawnSync(process.execPath, ["-e", RUN, ROOT], { encoding: "utf8", env: { ...process.env, HOME: home, USERPROFILE: home } });
    assert.equal(r.status, 0, r.stderr);
    const [at, did] = JSON.parse(r.stdout.trim().split("\n").pop());
    assert.equal(at, file, "not this home's file: the test would touch the real one");
    return [did, fs.existsSync(file) ? fs.readFileSync(file, "utf8") : null];
  } finally { fs.rmSync(home, { recursive: true, force: true }); }
}
const entry = { PreToolUse: [{ matcher: "*", hooks: [{ type: "command", command: "x" }] }] };

test("the leftover goes, the user's own hooks and another window's full check stay", () => {
  assert.deepEqual(clear({ "gryphon-store-guard": entry }), [true, null]);
  const [did, now] = clear({ "gryphon-store-guard": entry, mine: entry });
  assert.deepEqual([did, JSON.parse(now)], [true, { mine: entry }]);
  for (const kept of [{ gryphon: entry, "gryphon-store-guard": entry }, { mine: entry }, "not json", null]) {
    assert.deepEqual(clear(kept), [false, kept === null ? null : typeof kept === "string" ? kept : JSON.stringify(kept)]);
  }
});

test("Athena does it when it loads", () => {
  const src = fs.readFileSync(path.join(ROOT, "src/athena/plugin.js"), "utf8");
  assert.match(src.slice(src.indexOf("async onload()"), src.indexOf("async onunload()")), /clearLeftover\(hookAdapters\.getAdapter\("antigravity-cli"\)\)/);
});
