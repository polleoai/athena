/**
 * test-launchd-gate-install.js: athena-21's scripts/install-launchd-gate.sh,
 * which installs the launchd entry and its gate outside the checkout
 * (~/.athena/launchd/). Only from main or a gated sha; the first install from
 * main only; a partial copy is broken; the copy swaps as a whole under a lock.
 * Shared scratch world: tests/launchd-world.js.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, built, ingested } = require("./launchd-world");

test("the first install comes from main only: a gated branch's own gate can't install itself", () => {
  const w = world();
  // a gated sha whose own deploy-gate.sh is OPEN_GATE, with today's installer and entry
  w.gated(w.oldBranch("gated-open-gate"));
  const r = w.installGate();
  assert.equal(r.status, 1, r.out);
  assert.match(r.out, /install-launchd-gate: refused, no copy installed yet: the first install comes from main/);
  assert.ok(!fs.existsSync(w.installed), "nothing installed");
});

test("a partly installed copy is broken, not absent: the installer stops and changes nothing", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  fs.rmSync(path.join(w.installed, "gate_reader.py"));
  const before = fs.readdirSync(w.installed).sort();
  const r = w.installGate();
  assert.equal(r.status, 2, r.out);
  assert.match(r.out, /install-launchd-gate: .*incomplete \(gate_reader\.py missing\)/);
  assert.deepEqual(fs.readdirSync(w.installed).sort(), before);
});

test("an install swaps the whole copy at once and leaves no staging behind; a concurrent install waits its turn", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  const parent = path.dirname(w.installed);
  assert.deepEqual(fs.readdirSync(parent).filter((f) => f !== "launchd" && f !== "state"), [], fs.readdirSync(parent).join(" "));
  fs.mkdirSync(path.join(parent, "launchd.lock"));
  const r = w.installGate();
  assert.equal(r.status, 2, r.out);
  assert.match(r.out, /install-launchd-gate: another install holds .*launchd\.lock/);
});

test("the installer refuses from an ungated checkout and leaves the installed copy as it was", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  const entry = path.join(w.installed, "athena-launchd.sh");
  const before = fs.readFileSync(entry, "utf8");
  const sha = w.oldBranch("athena-x");
  fs.writeFileSync(path.join(w.v, "scripts/launchd-entry.sh"), "#!/bin/bash\nnpm run sync\n");
  w.g("commit", "-qam", "open entry");
  const r = w.installGate();
  assert.notEqual(r.status, 0, r.out);
  assert.match(r.out, /install-launchd-gate: refused, HEAD [0-9a-f]{8} on athena-x not gated/);
  assert.equal(fs.readFileSync(entry, "utf8"), before);
  assert.ok(sha);
});

test("the installer installs from main, and from a gated sha, outside the checkout", () => {
  const w = world();
  const r = w.installGate();
  assert.equal(r.status, 0, r.out);
  for (const f of ["athena-launchd.sh", "deploy-gate.sh", "gate_reader.py", "ingest_wait.py"]) {
    assert.ok(fs.existsSync(path.join(w.installed, f)), f);
  }
  assert.ok(!path.relative(w.v, w.installed).match(/^[^.]/), "not inside the vault");
  assert.equal(fs.readFileSync(path.join(w.installed, "athena-launchd.sh"), "utf8"),
    fs.readFileSync(path.join(w.v, "scripts/launchd-entry.sh"), "utf8"));
  w.g("switch", "-qc", "gated-one");
  fs.appendFileSync(path.join(w.v, "scripts/launchd-entry.sh"), "# v2\n");
  w.g("commit", "-qam", "v2");
  w.gated(w.g("rev-parse", "HEAD"));
  assert.equal(w.installGate().status, 0);
  assert.match(fs.readFileSync(path.join(w.installed, "athena-launchd.sh"), "utf8"), /# v2\n$/);
});
