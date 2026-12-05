/**
 * test-launchd-gate-sync.js: athena-21's launchd entry and sync.sh together.
 * Allowed runs (main, a gated sha) still build and ingest through the entry;
 * sync's gated step refreshes the installed copy; sync fails a step while the
 * loaded plists don't run the entry. Shared scratch world: tests/launchd-world.js.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, built, ingested } = require("./launchd-world");

test("on main both jobs still run the checkout: sync builds and ingests, autoingest ingests", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  const s = w.fire("com.athena.sync");
  assert.equal(s.status, 0, s.out);
  assert.ok(built(s) && ingested(s), s.calls.join("\n"));
  const a = w.fire("com.athena.autoingest");
  assert.equal(a.status, 0, a.out);
  assert.ok(ingested(a) && !built(a), a.calls.join("\n"));
});

test("a branch whose HEAD has a Pro gate PASS row runs, even with an old sync.sh", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  w.gated(w.oldBranch());
  const r = w.fire("com.athena.sync");
  assert.equal(r.status, 0, r.out);
  assert.ok(built(r) && ingested(r), r.calls.join("\n"));
});

test("sync fails a step, saying so, while the loaded plists still run checkout code", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  const la = path.join(w.home, "Library", "LaunchAgents");
  fs.mkdirSync(la, { recursive: true });
  // what the Max has loaded before athena-21's plists are installed
  fs.writeFileSync(path.join(la, "com.athena.sync.plist"),
    `<plist><dict><key>ProgramArguments</key><array><string>/bin/zsh</string><string>-c</string>` +
    `<string>cd ${w.v} &amp;&amp; /opt/homebrew/bin/npm run sync</string></array></dict></plist>`);
  let r = w.sh(["/bin/bash", path.join(w.v, "scripts/sync.sh")]);
  assert.equal(r.status, 1, r.out);
  assert.match(r.out, /launchd-plists: com\.athena\.sync\.plist does not run .*athena-launchd\.sh: reinstall with scripts\/install-sync-launchd\.sh/);
  w.render();
  for (const l of ["com.athena.sync", "com.athena.autoingest"]) {
    fs.copyFileSync(path.join(path.dirname(w.installed), "..", "..", "rendered", `${l}.plist`), path.join(la, `${l}.plist`));
  }
  r = w.sh(["/bin/bash", path.join(w.v, "scripts/sync.sh")]);
  assert.equal(r.status, 0, r.out);
  fs.rmSync(la, { recursive: true });
  r = w.sh(["/bin/bash", path.join(w.v, "scripts/sync.sh")]);
  assert.equal(r.status, 0, "no launchd jobs installed: nothing to check");
});

test("sync's gated step refreshes the installed copy on main, and an ungated run does not", () => {
  const w = world();
  assert.equal(w.installGate().status, 0);
  fs.appendFileSync(path.join(w.v, "scripts/launchd-entry.sh"), "# newer\n");
  w.g("commit", "-qam", "newer entry"); w.g("push", "-q", "origin", "main");
  const r = w.fire("com.athena.sync");
  assert.equal(r.status, 0, r.out);
  assert.match(fs.readFileSync(path.join(w.installed, "athena-launchd.sh"), "utf8"), /# newer\n$/);
  w.g("switch", "-qc", "ungated");
  fs.appendFileSync(path.join(w.v, "scripts/launchd-entry.sh"), "# ungated\n");
  w.g("commit", "-qam", "ungated entry");
  const u = w.sh(["/bin/bash", path.join(w.v, "scripts/sync.sh")]);
  assert.equal(u.status, 0, u.out);
  assert.doesNotMatch(fs.readFileSync(path.join(w.installed, "athena-launchd.sh"), "utf8"), /# ungated/);
});
