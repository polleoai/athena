/**
 * test-sync-gate.js — node --test
 *
 * athena-19 (PGM ruling, 2026-11-29). Two launchd jobs run code from the
 * Max's athena checkout against the real vault:
 *   com.athena.sync        hourly: scripts/sync.sh -> build:all (copies the
 *                          working tree's bin/lib and main.js into the vault's
 *                          plugin) and kb:auto-ingest
 *   com.athena.autoingest  on every raw/ or inbox change: kb:auto-ingest
 * Both ran whatever was checked out. On 11-29 the 18:48 sync built branch
 * athena-17-raw-snapshots into the plugin 36 min before its Pro gate passed.
 *
 * Now both build and ingest only when HEAD is main, or a sha with a Pro
 * release gate PASS row in the Pro queue (pro.tsv), and the tracked code
 * paths match HEAD. Otherwise each says so in one line and exits 0: a skip by
 * design, not a failure, and the deployed plugin is left as it was.
 *
 * Real git in a scratch repo; npm, bin/kb and the arcus health probe are
 * stubs that record their calls. ATHENA_PRO_QUEUE points at a scratch queue.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, row, passNote, built, ingested } = require("./sync-gate-world");

test("sync on an ungated branch builds nothing and ingests nothing; one line says why; exit 0", () => {
  const w = world();
  const sha = w.branch("feature-x");
  const r = w.run("scripts/sync.sh");
  assert.equal(r.status, 0, r.out);
  assert.ok(!built(r), `no build:all: ${r.calls}`);
  assert.ok(!ingested(r), `no kb:auto-ingest: ${r.calls}`);
  const lines = r.stdout.split("\n").filter((l) => /^sync: skipped build and ingest, /.test(l));
  assert.deepEqual(lines, [`sync: skipped build and ingest, HEAD ${sha.slice(0, 8)} on feature-x not gated`]);
  assert.match(r.stdout, /sync: all steps ok \(skipped: build launchd-gate ingest\)/);
});

test("sync on a branch whose HEAD has a Pro gate PASS row builds and ingests", () => {
  const w = world();
  const sha = w.branch("feature-y");
  w.gate(row(`athena-19-${sha.slice(0, 8)}-20261130090000`, `done py=1062/4skip js=202/202 at ${sha.slice(0, 8)}`,
    passNote(sha.slice(0, 8))));
  const r = w.run("scripts/sync.sh");
  assert.equal(r.status, 0, r.out);
  assert.ok(built(r) && ingested(r), r.calls.join("\n"));
  assert.doesNotMatch(r.stdout, /skipped build/);
});

test("rows that are not a release-gate PASS for this exact sha do not count", () => {
  const w = world();
  const sha = w.branch("feature-z"), s = sha.slice(0, 8);
  // another sha: differs in the 8th char whatever that char is (a fixed "0"
  // was this sha 1 run in 16: athena-18 gate b3bf4ca4, 11-30)
  const other = s.slice(0, 7) + (s[7] === "0" ? "1" : "0");
  w.gate(
    row(`athena-19-${s}-1`, "failed verdict=FAIL", passNote(s)),                                // failed
    row(`athena-19-${s}-2`, "running", passNote(s)),                                            // not done
    row(`athena-loop-arcus-3-354c3c65-1`, `done py=7/0skip at ${s} provider fix/issue-3 354c3c65a1b9; evidence x`,
      passNote(s)),                                                                              // provider verify
    row(`gauntlet-walker-${s}`, "done", passNote(s), "gauntlet"),                                // another project
    row(`athena-19-${other}-3`, "done", passNote(other)),                                        // another sha
  );
  const r = w.run("scripts/sync.sh");
  assert.ok(!built(r) && !ingested(r), r.calls.join("\n"));
  assert.match(r.stdout, new RegExp(`skipped build and ingest, HEAD ${s} on feature-z not gated`));
});

test("sync on main still pulls, builds and ingests", () => {
  const w = world();
  const r = w.run("scripts/sync.sh");
  assert.equal(r.status, 0, r.out);
  assert.match(r.stdout, /✓ pull/);
  assert.ok(built(r) && ingested(r), r.out + r.calls.join("\n"));
  assert.doesNotMatch(r.stdout, /skipped build/);
});
