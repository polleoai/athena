/**
 * test-launchd-gate-queue.js: athena-21's launchd entry with no Pro queue
 * (only main deploys) and with no installed copy (the job fails, runs nothing).
 * Shared scratch world: tests/launchd-world.js (see test-launchd-gate.js).
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, built, ingested } = require("./launchd-world");

test("installed without a Pro queue, a gated branch is refused (only main deploys), and main runs", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  const sha = w.oldBranch();
  w.gated(sha);
  const r = w.fire("com.athena.sync", null);
  assert.equal(r.status, 0, r.out);
  assert.deepEqual(r.calls, []);
  assert.match(r.stdout, new RegExp(`^launchd sync: skipped, HEAD ${sha.slice(0, 8)} on pre-athena-19 not gated ` +
    `\\(no Pro queue set: only main deploys\\)$`, "m"));
  w.g("switch", "-q", "main");
  const m = w.fire("com.athena.sync", null);
  assert.ok(built(m) && ingested(m), m.calls.join("\n"));
});

test("with no installed copy the job fails and runs nothing", () => {
  const w = world();
  const r = w.fire("com.athena.sync");
  assert.notEqual(r.status, 0, r.out);
  assert.deepEqual(r.calls, []);
});
