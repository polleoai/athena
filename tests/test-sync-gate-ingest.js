/**
 * test-sync-gate-ingest.js: a detached HEAD, an unreadable queue, and auto-ingest's own gate.
 * athena-19's deploy gate in scripts/sync.sh and scripts/auto-ingest.sh; see
 * test-sync-gate.js. Shared scratch world: tests/sync-gate-world.js.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, row, passNote, built, ingested } = require("./sync-gate-world");

test("a detached HEAD that isn't gated is skipped and says so", () => {
  const w = world();
  const sha = w.branch("tmp");
  w.g("switch", "-q", "--detach", sha);
  const r = w.run("scripts/sync.sh");
  assert.ok(!built(r) && !ingested(r), r.calls.join("\n"));
  assert.match(r.stdout, new RegExp(`HEAD ${sha.slice(0, 8)} on detached HEAD not gated`));
});

test("an unreadable queue fails closed: skipped, and the line says the queue couldn't be read", () => {
  const w = world();
  w.branch("feature-q");
  fs.unlinkSync(path.join(w.d, "..", path.basename(w.d) + ".pro.tsv"));
  const r = w.run("scripts/sync.sh");
  assert.equal(r.status, 0, r.out);
  assert.ok(!built(r) && !ingested(r), r.calls.join("\n"));
  assert.match(r.stdout, /not gated \(queue unreadable: .*\.pro\.tsv\)/);
});

test("kb:auto-ingest (com.athena.autoingest's entry) runs bin/kb only from main or a gated sha", () => {
  const w = world();
  let r = w.run("scripts/auto-ingest.sh");
  assert.ok(r.calls.includes("kb add"), `main: ${r.out} ${r.calls}`);
  const sha = w.branch("feature-a");
  r = w.run("scripts/auto-ingest.sh");
  assert.equal(r.status, 0, r.out);
  assert.deepEqual(r.calls, [], "no kb add, no regen on an ungated branch");
  assert.equal(r.stdout.trim(), `auto-ingest: skipped, HEAD ${sha.slice(0, 8)} on feature-a not gated`);
  w.gate(row(`athena-19-${sha.slice(0, 8)}-1`, "done", passNote(sha.slice(0, 8))));
  r = w.run("scripts/auto-ingest.sh");
  assert.ok(r.calls.includes("kb add"), r.out);
});

test("package.json's kb:auto-ingest goes through the gated script", () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8"));
  assert.equal(pkg.scripts["kb:auto-ingest"], "bash scripts/auto-ingest.sh");
});

// PGM 11-29: captures may wait while ingest is skipped, but not silently. After
// 2 h of skipping, one alert line names the branch, the sha and the oldest
// waiting capture; it lands in .athena/state/ingest-wait.json (PGM's backstop
// reads it) and once in the run's log. ATHENA_NOW (epoch seconds) moves the clock.
