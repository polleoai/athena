/**
 * test-launchd-gate.js — node --test
 *
 * athena-21. athena-19 put the deploy gate (main or a Pro-gated sha, no
 * uncommitted code) inside scripts/sync.sh and scripts/auto-ingest.sh. But
 * launchd ran those from the checkout: com.athena.sync was
 * `cd <vault> && npm run sync`, com.athena.autoingest `... npm run
 * kb:auto-ingest`. So the gate was only as good as the checked-out branch's
 * copy of it: a branch cut before athena-19 (or one that edits the gate)
 * carries a sync.sh that builds and ingests ungated code on the real vault.
 *
 * Now both plists run one small entry installed OUTSIDE the checkout,
 * ~/.athena/launchd/athena-launchd.sh, with its own copy of the gate. It
 * decides before any checkout code runs, and only then hands over to
 * `npm run sync` / `npm run kb:auto-ingest`. The copy is installed only by
 * scripts/install-launchd-gate.sh, which refuses unless the checkout running
 * it passes the gate itself; sync.sh runs it as a step on allowed runs, so
 * the copy follows main (or a gated sha) and nothing else.
 *
 * Real git and real plists (rendered by install-sync-launchd.sh --render-only)
 * in a scratch vault and home; npm, bin/kb and the arcus probe are stubs that
 * record their calls. The plists' absolute npm path is pointed at the stub:
 * that is the one substitution, and it is the npm launchd would run.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, built, ingested } = require("./launchd-world");

test("both plists run the gate copy outside the checkout, never the checkout's npm", () => {
  const w = world();
  w.render();
  const entry = path.join(w.home, ".athena", "launchd", "athena-launchd.sh");
  for (const [label, mode] of [["com.athena.sync", "sync"], ["com.athena.autoingest", "autoingest"]]) {
    const args = w.programArgs(label);
    assert.deepEqual(args, ["/bin/bash", entry, mode, w.v], `${label}: ${JSON.stringify(args)}`);
    assert.equal(w.plistEnv(label).ATHENA_PRO_QUEUE, w.queue, `${label}: the queue it was installed with`);
  }
  w.render(null);
  for (const label of ["com.athena.sync", "com.athena.autoingest"]) {
    assert.equal(w.plistEnv(label).ATHENA_PRO_QUEUE, "", `${label}: installed without a queue`);
  }
});

test("launchd fires sync on a checkout whose sync.sh lacks the gate: no build, no ingest, one line, exit 0", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);                    // installed from main
  const sha = w.oldBranch();
  const r = w.fire("com.athena.sync");
  assert.equal(r.status, 0, r.out);
  assert.ok(!built(r), `no build: ${r.calls}`);
  assert.ok(!ingested(r), `no ingest: ${r.calls}`);
  assert.deepEqual(r.calls, [], "no checkout code ran at all");
  const lines = r.stdout.split("\n").filter((l) => /^launchd sync: skipped/.test(l));
  assert.deepEqual(lines, [`launchd sync: skipped, HEAD ${sha.slice(0, 8)} on pre-athena-19 not gated`]);
});

test("launchd fires autoingest on that checkout: no ingest, one line, exit 0, the wait recorded", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  const sha = w.oldBranch();
  const r = w.fire("com.athena.autoingest");
  assert.equal(r.status, 0, r.out);
  assert.deepEqual(r.calls, [], "no checkout code ran at all");
  assert.match(r.stdout, new RegExp(`^launchd autoingest: skipped, HEAD ${sha.slice(0, 8)} on pre-athena-19 not gated$`, "m"));
  const wait = JSON.parse(fs.readFileSync(path.join(w.v, ".athena/state/ingest-wait.json"), "utf8"));
  assert.equal(wait.sha, sha, "the 2 h ingest alert sees the skip");
});
