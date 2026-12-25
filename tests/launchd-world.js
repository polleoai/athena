/**
 * launchd-world.js: the scratch vault, home, stubs and plists shared by the
 * test-launchd-gate*.js files (athena-21; split so each file fits the Max's
 * 60 s light-run limit). See test-launchd-gate.js for what they test.
 */
"use strict";


const { after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const REAL_PY = spawnSync("/bin/sh", ["-c", "command -v python3"], { encoding: "utf8" }).stdout.trim();
const made = [];
after(() => made.forEach((d) => fs.rmSync(d, { recursive: true, force: true })));

const HDR = ["job", "project", "priority(P0-P3)", "peak_gb", "peak_kind(measured|estimated)", "model_stack",
  "wall_est", "deadline", "interruptible", "needs", "start", "eta", "evidence_path", "watch_id", "status",
  "kind", "brief", "model", "end"];
function gateRow(sha) {
  const r = HDR.map(() => "");
  const s = sha.slice(0, 8);
  r[0] = `athena-21-${s}`; r[1] = "athena"; r[14] = `done py=1/0skip js=1/1 at ${s}`;
  r[12] = `GATE: PASS Release tests PASSED on athena ${s} on the Pro (1 passed); suite.log sha256 ab both ends`;
  return r.join("\t");
}

const COPY = ["scripts/sync.sh", "scripts/auto-ingest.sh", "scripts/install-sync-launchd.sh",
  "scripts/install-launchd-gate.sh", "scripts/launchd-entry.sh",
  "scripts/com.athena.sync.plist", "scripts/com.athena.autoingest.plist",
  "scripts/lib/tree-lock.sh", "scripts/lib/deploy-gate.sh", "scripts/lib/gate_reader.py", "scripts/lib/ingest_wait.py",
  "scripts/arcus-health.py", "scripts/lib/athena-python.sh"];

// What a branch cut before athena-19 carries: no gate in either entry, and a
// "gate" that lets everything through, in case anything still sources it.
const OLD_SYNC = `#!/usr/bin/env bash
cd "$(dirname "$0")/.." || exit 2
npm run build:all
npm run kb:auto-ingest
`;
const OLD_INGEST = `#!/usr/bin/env bash
cd "$(dirname "$0")/.." || exit 2
bin/kb add
`;
const OPEN_GATE = `deploy_gate_check() { return 0; }
deploy_gate_ingest_note() { return 0; }
`;

function world() {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "tlaunchd-"));
  made.push(base);
  const v = path.join(base, "vault"), home = path.join(base, "home"), stubs = path.join(base, "stubs");
  const log = path.join(base, "calls"), queue = path.join(base, "pro.tsv");
  [v, home, stubs].forEach((d) => fs.mkdirSync(d));
  for (const f of COPY) {
    if (!fs.existsSync(path.join(ROOT, f))) continue;        // the red run: not written yet
    fs.mkdirSync(path.dirname(path.join(v, f)), { recursive: true });
    fs.copyFileSync(path.join(ROOT, f), path.join(v, f));
  }
  fs.mkdirSync(path.join(v, "bin/lib"), { recursive: true });
  fs.writeFileSync(path.join(v, "bin/lib/code.py"), "x = 1\n");
  fs.writeFileSync(path.join(v, "bin/kb"), `#!/bin/bash\necho "kb $*" >> "${log}"\n`, { mode: 0o755 });
  // npm runs the two package.json entries for real (that is the code under test) and records the rest.
  fs.writeFileSync(path.join(stubs, "npm"), `#!/bin/bash
echo "npm $*" >> "${log}"
case "$1 $2" in
  ("run sync") exec bash scripts/sync.sh ;;
  ("run kb:auto-ingest") exec bash scripts/auto-ingest.sh ;;
esac\n`, { mode: 0o755 });
  fs.writeFileSync(path.join(stubs, "python3"), `#!/bin/bash
[ "$1" = "-c" ] && case "$2" in *"import pydantic"*) exit 0 ;; esac   # athena_python's probe (#188): answered, not recorded
case "$1" in (*gate_reader.py|*ingest_wait.py) exec "${REAL_PY}" "$@" ;; esac
echo "py $*" >> "${log}"\n`, { mode: 0o755 });
  fs.writeFileSync(path.join(v, ".gitignore"), ".athena/\n");
  fs.writeFileSync(queue, HDR.join("\t") + "\n");
  const g = (...a) => {
    const r = spawnSync("/usr/bin/git", ["-C", v, "-c", "user.name=t", "-c", "user.email=t@t", ...a], { encoding: "utf8" });
    assert.equal(r.status, 0, `git ${a.join(" ")}: ${r.stderr}`);
    return r.stdout.trim();
  };
  g("init", "-q", "-b", "main"); g("add", "-A"); g("commit", "-qm", "base");
  const origin = path.join(base, "origin.git");                 // so sync's pull on main succeeds
  spawnSync("/usr/bin/git", ["init", "-q", "--bare", origin]);
  g("remote", "add", "origin", origin); g("push", "-q", "origin", "main");
  const env = { PATH: `${stubs}:/usr/bin:/bin`, HOME: home, ATHENA_PRO_QUEUE: queue };

  const sh = (args, extra = {}) => {
    if (fs.existsSync(log)) fs.unlinkSync(log);
    const r = spawnSync(args[0], args.slice(1), { cwd: home, env: { ...env, ...extra }, encoding: "utf8", timeout: 30000 });
    return { ...r, out: (r.stdout || "") + (r.stderr || ""),
      calls: fs.existsSync(log) ? fs.readFileSync(log, "utf8").trim().split("\n").filter(Boolean) : [] };
  };
  const out = path.join(base, "rendered");
  // The Max's installer is run with ATHENA_PRO_QUEUE set; a public install has none.
  const render = (q = queue) => {
    const r = sh(["/bin/bash", path.join(v, "scripts/install-sync-launchd.sh"), "--render-only", out],
      q ? { ATHENA_PRO_QUEUE: q } : { ATHENA_PRO_QUEUE: "" });
    assert.equal(r.status, 0, r.out);
  };
  const programArgs = (label) => {
    const xml = fs.readFileSync(path.join(out, `${label}.plist`), "utf8");
    const arr = xml.match(/<key>ProgramArguments<\/key>\s*<array>([\s\S]*?)<\/array>/);
    assert.ok(arr, `${label}: ProgramArguments`);
    return [...arr[1].matchAll(/<string>([\s\S]*?)<\/string>/g)].map((m) =>
      m[1].replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">"));
  };
  const plistEnv = (label) => {
    const xml = fs.readFileSync(path.join(out, `${label}.plist`), "utf8");
    const d = xml.match(/<key>EnvironmentVariables<\/key>\s*<dict>([\s\S]*?)<\/dict>/);
    assert.ok(d, `${label}: EnvironmentVariables`);
    const e = {};
    for (const m of d[1].matchAll(/<key>([^<]+)<\/key>\s*<string>([^<]*)<\/string>/g)) e[m[1]] = m[2];
    return e;
  };
  // What launchd does when the job fires: ProgramArguments with the plist's own
  // environment and nothing else, except PATH, which leads with the stubs.
  const fire = (label, q = queue) => {
    render(q);
    const args = programArgs(label).map((a) => a.split("/opt/homebrew/bin/npm").join(path.join(stubs, "npm")));
    if (fs.existsSync(log)) fs.unlinkSync(log);
    const pe = { ...plistEnv(label), PATH: `${stubs}:/usr/bin:/bin` };
    const r = spawnSync(args[0], args.slice(1), { cwd: "/", env: pe, encoding: "utf8", timeout: 30000 });
    return { ...r, out: (r.stdout || "") + (r.stderr || ""),
      calls: fs.existsSync(log) ? fs.readFileSync(log, "utf8").trim().split("\n").filter(Boolean) : [] };
  };
  const installGate = () => sh(["/bin/bash", path.join(v, "scripts/install-launchd-gate.sh")]);
  const oldBranch = (name = "pre-athena-19") => {
    g("switch", "-qc", name);
    fs.writeFileSync(path.join(v, "scripts/sync.sh"), OLD_SYNC);
    fs.writeFileSync(path.join(v, "scripts/auto-ingest.sh"), OLD_INGEST);
    fs.mkdirSync(path.join(v, "scripts/lib"), { recursive: true });
    fs.writeFileSync(path.join(v, "scripts/lib/deploy-gate.sh"), OPEN_GATE);
    fs.appendFileSync(path.join(v, "bin/lib/code.py"), "y = 2\n");
    g("add", "-A"); g("commit", "-qm", name);
    return g("rev-parse", "HEAD");
  };
  const gated = (sha) => fs.appendFileSync(queue, gateRow(sha) + "\n");
  const installed = path.join(home, ".athena", "launchd");
  return { v, home, g, fire, installGate, oldBranch, gated, installed, programArgs, plistEnv, render, sh, queue, stubs };
}

const built = (r) => r.calls.includes("npm run build:all");
const ingested = (r) => r.calls.includes("npm run kb:auto-ingest") || r.calls.some((c) => c.startsWith("kb "));


module.exports = { ROOT, world, built, ingested };
