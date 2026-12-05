/**
 * test-sync-gate-wait.js: athena-19's 2 h alert. While the deploy gate skips
 * ingest, captures wait in the inbox, but not silently: after 2 h one ALERT
 * line names branch, sha and the oldest waiting capture. Shared scratch world:
 * tests/sync-gate-world.js (see test-sync-gate.js).
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { ROOT, world, row, passNote, built, ingested } = require("./sync-gate-world");

const waitState = (w) => JSON.parse(fs.readFileSync(path.join(w.d, ".athena/state/ingest-wait.json"), "utf8"));
const ALERT_RE = /^ALERT athena ingest skipped for /;

for (const script of ["scripts/sync.sh", "scripts/auto-ingest.sh"]) {
  test(`${script}: ingest skipped 2 h or more writes one alert naming branch, sha and the oldest waiting capture`, () => {
    const w = world();
    const sha = w.branch("long-branch"), s8 = sha.slice(0, 8);
    fs.mkdirSync(path.join(w.d, "inbox/clippings"), { recursive: true });
    const old = path.join(w.d, "inbox/clippings/Old clip.md"), newer = path.join(w.d, "inbox/url-new.txt");
    fs.writeFileSync(old, "clip\n"); fs.writeFileSync(newer, "https://example.com/n\n");
    const t0 = 1764500000;
    fs.utimesSync(old, t0 - 600, t0 - 600); fs.utimesSync(newer, t0 - 60, t0 - 60);

    let r = w.run(script, { ATHENA_NOW: String(t0) });
    assert.equal(r.status, 0, r.out);
    assert.ok(!r.stdout.split("\n").some((l) => ALERT_RE.test(l)), "no alert on the first skip");
    let st = waitState(w);
    assert.equal(st.skipping, true); assert.equal(st.branch, "long-branch"); assert.equal(st.sha, sha);
    assert.equal(st.alert, "");

    r = w.run(script, { ATHENA_NOW: String(t0 + 7199) });
    assert.ok(!r.stdout.split("\n").some((l) => ALERT_RE.test(l)), "no alert before 2 h");

    r = w.run(script, { ATHENA_NOW: String(t0 + 7200) });
    const alerts = r.stdout.split("\n").filter((l) => ALERT_RE.test(l));
    assert.equal(alerts.length, 1, r.stdout);
    assert.match(alerts[0], new RegExp(`for 2h00m: HEAD ${s8} on long-branch .*; oldest waiting capture: inbox/clippings/Old clip\\.md \\(`));
    assert.equal(alerts[0].split(`HEAD ${s8}`).length - 1, 1, "the alert names HEAD and branch once, not again inside the reason");
    st = waitState(w);
    assert.equal(st.alert, alerts[0]);
    assert.equal(st.oldest_waiting.path, "inbox/clippings/Old clip.md");

    r = w.run(script, { ATHENA_NOW: String(t0 + 10800) });
    assert.ok(!r.stdout.split("\n").some((l) => ALERT_RE.test(l)), "the alert line is written once per pause");
    assert.match(waitState(w).alert, /for 3h00m:/, "the state file keeps the current one");

    w.g("switch", "-q", "main");
    r = w.run("scripts/auto-ingest.sh", { ATHENA_NOW: String(t0 + 11000) });
    assert.ok(r.calls.includes("kb add"), r.out);
    st = waitState(w);
    assert.equal(st.skipping, false); assert.equal(st.alert, "");
  });
}

test("with nothing waiting the alert says so", () => {
  const w = world();
  w.branch("quiet");
  const t0 = 1764500000;
  w.run("scripts/auto-ingest.sh", { ATHENA_NOW: String(t0) });
  const r = w.run("scripts/auto-ingest.sh", { ATHENA_NOW: String(t0 + 7200) });
  assert.match(r.stdout, /oldest waiting capture: none/);
});
