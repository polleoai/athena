/**
 * test-sync-gate-queue.js: uncommitted code, no Pro queue (only main), dry runs, no default queue path.
 * athena-19's deploy gate in scripts/sync.sh and scripts/auto-ingest.sh; see
 * test-sync-gate.js. Shared scratch world: tests/sync-gate-world.js.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, row, passNote, built, ingested } = require("./sync-gate-world");

test("uncommitted code changes are not the gated tree: sync skips, on main too, naming the file", () => {
  for (const onMain of [true, false]) {
    const w = world();
    if (!onMain) {
      const sha = w.branch("gated");
      w.gate(row(`athena-19-${sha.slice(0, 8)}-1`, "done", passNote(sha.slice(0, 8))));
    }
    fs.appendFileSync(path.join(w.d, "bin/lib/code.py"), "z = 3  # not committed\n");
    const r = w.run("scripts/sync.sh");
    assert.equal(r.status, 0, r.out);
    assert.ok(!built(r) && !ingested(r), `${onMain ? "main" : "gated branch"}: ${r.calls}`);
    assert.match(r.stdout, /sync: skipped build and ingest, HEAD [0-9a-f]{8} on \S+ has uncommitted code changes \(bin\/lib\/code\.py\)/);
  }
});

test("with no Pro queue set only main deploys, and the line says so (athena-21: no private default)", () => {
  const w = world();
  const sha = w.branch("feature-q");
  w.gate(row(`athena-21-${sha.slice(0, 8)}`, `done py=1/0skip at ${sha.slice(0, 8)}`, passNote(sha.slice(0, 8))));
  for (const unset of [{ ATHENA_PRO_QUEUE: "" }, { ATHENA_PRO_QUEUE: undefined }]) {
    const r = w.run("scripts/sync.sh", unset);
    assert.equal(r.status, 0, r.out);
    assert.ok(!built(r) && !ingested(r), r.calls.join("\n"));
    assert.match(r.stdout, new RegExp(`^sync: skipped build and ingest, HEAD ${sha.slice(0, 8)} on feature-q not gated ` +
      `\\(no Pro queue set: only main deploys\\)$`, "m"));
  }
  w.g("switch", "-q", "main");
  const m = w.run("scripts/sync.sh", { ATHENA_PRO_QUEUE: undefined });
  assert.ok(built(m) && ingested(m), m.calls.join("\n"));
});

test("a dry run fails a step whose npm script doesn't exist (ATHENA_SYNC_DRY=1)", () => {
  const w = world();
  fs.writeFileSync(path.join(w.d, "package.json"), JSON.stringify({ scripts: { "kb:auto-ingest": "bash scripts/auto-ingest.sh" } }));
  fs.writeFileSync(path.join(w.d, "scripts/arcus-health.py"), "");   // the health step's file, so only build is missing
  w.g("add", "package.json", "scripts/arcus-health.py"); w.g("commit", "-qm", "pkg");
  let r = w.run("scripts/sync.sh", { ATHENA_SYNC_DRY: "1" });
  assert.equal(r.status, 1, r.out);
  assert.match(r.stdout, /dry run: package\.json has no "build:all" script/);
  assert.ok(!built(r) && !r.calls.some((c) => c.startsWith("kb ")), r.calls.join("\n"));
  fs.writeFileSync(path.join(w.d, "package.json"), JSON.stringify({ scripts: { "build:all": "x", "kb:auto-ingest": "y" } }));
  w.g("commit", "-qam", "pkg2");
  r = w.run("scripts/sync.sh", { ATHENA_SYNC_DRY: "1" });
  assert.equal(r.status, 0, r.out);
});

test("the gate has no default queue path: ATHENA_PRO_QUEUE or nothing", () => {
  // The export scan rejects private paths in shipped files; this keeps a
  // public-looking fallback (a guessed queue) out too.
  const src = fs.readFileSync(path.join(ROOT, "scripts/lib/deploy-gate.sh"), "utf8");
  assert.match(src, /\$\{ATHENA_PRO_QUEUE:-\}/);
  assert.doesNotMatch(src, /ATHENA_PRO_QUEUE:-[^}]/);
});
