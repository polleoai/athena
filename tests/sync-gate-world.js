/**
 * sync-gate-world.js: the scratch repo, stubs and Pro queue shared by
 * test-sync-gate.js and test-sync-gate-wait.js (athena-19; split in athena-21
 * so each file fits the Max's 60 s light-run limit).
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
function row(job, status, note, project = "athena") {
  const r = HDR.map(() => "");
  r[0] = job; r[1] = project; r[12] = note; r[14] = status;
  return r.join("\t");
}
const passNote = (short) => `GATE: PASS Release tests PASSED on athena ${short} on the Pro (1062 passed, 4 skipped); suite.log sha256 de9b0a51e58d both ends`;

function world() {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), "tsyncgate-"));
  made.push(d);
  for (const f of ["scripts/sync.sh", "scripts/lib/tree-lock.sh", "scripts/lib/pro_row.py",
    "scripts/lib/deploy-gate.sh", "scripts/auto-ingest.sh", "scripts/lib/ingest_wait.py",
    "scripts/lib/gate_reader.py", "scripts/install-launchd-gate.sh", "scripts/launchd-entry.sh",
    "scripts/lib/athena-python.sh"]) {
    if (!fs.existsSync(path.join(ROOT, f))) continue;        // the red run: not written yet
    fs.mkdirSync(path.dirname(path.join(d, f)), { recursive: true });
    fs.copyFileSync(path.join(ROOT, f), path.join(d, f));
  }
  fs.mkdirSync(path.join(d, "bin/lib"), { recursive: true });
  fs.writeFileSync(path.join(d, "bin/lib/code.py"), "x = 1\n");
  const log = path.join(d, "..", path.basename(d) + ".calls");
  made.push(log);
  fs.writeFileSync(path.join(d, "bin/kb"), `#!/bin/bash\necho "kb $*" >> "${log}"\n`, { mode: 0o755 });
  const stubs = path.join(d, "..", path.basename(d) + ".stubs");
  made.push(stubs);
  fs.mkdirSync(stubs);
  fs.writeFileSync(path.join(stubs, "npm"), `#!/bin/bash\necho "npm $*" >> "${log}"\n`, { mode: 0o755 });
  // The queue reader is real; the health probe and the regen script are recorded only.
  fs.writeFileSync(path.join(stubs, "python3"), `#!/bin/bash
[ "$1" = "-c" ] && case "$2" in *"import pydantic"*) exit 0 ;; esac   # athena_python's probe (#188): answered, not recorded
case "$1" in (*gate_reader.py|*ingest_wait.py) exec "${REAL_PY}" "$@" ;; esac
echo "py $*" >> "${log}"\n`, { mode: 0o755 });
  fs.writeFileSync(path.join(d, ".gitignore"), ".athena/\n");
  const g = (...a) => {
    const r = spawnSync("/usr/bin/git", ["-C", d, "-c", "user.name=t", "-c", "user.email=t@t", ...a], { encoding: "utf8" });
    assert.equal(r.status, 0, `git ${a.join(" ")}: ${r.stderr}`);
    return r.stdout.trim();
  };
  g("init", "-q", "-b", "main"); g("add", "-A"); g("commit", "-qm", "base");
  const origin = path.join(d, "..", path.basename(d) + ".origin.git");   // so sync's pull on main succeeds
  made.push(origin);
  spawnSync("/usr/bin/git", ["init", "-q", "--bare", origin]);
  g("remote", "add", "origin", origin); g("push", "-q", "origin", "main");
  const queue = path.join(d, "..", path.basename(d) + ".pro.tsv");
  made.push(queue);
  fs.writeFileSync(queue, HDR.join("\t") + "\n");
  const env = { PATH: `${stubs}:/usr/bin:/bin`, HOME: d, ATHENA_PRO_QUEUE: queue };
  const run = (script, extra = {}) => {
    if (fs.existsSync(log)) fs.unlinkSync(log);
    const e = { ...env, ...extra };
    Object.keys(e).forEach((k) => e[k] === undefined && delete e[k]);   // undefined = unset
    const r = spawnSync("/bin/bash", [path.join(d, script)], { env: e, encoding: "utf8", timeout: 30000 });
    return { ...r, out: r.stdout + r.stderr,
      calls: fs.existsSync(log) ? fs.readFileSync(log, "utf8").trim().split("\n") : [] };
  };
  const branch = (name) => { g("switch", "-qc", name); fs.appendFileSync(path.join(d, "bin/lib/code.py"), "y = 2\n");
    g("commit", "-qam", name); return g("rev-parse", "HEAD"); };
  const gate = (...rows) => fs.appendFileSync(queue, rows.map((r) => r + "\n").join(""));
  return { d, g, run, branch, gate };
}

const built = (r) => r.calls.includes("npm run build:all");
const ingested = (r) => r.calls.includes("npm run kb:auto-ingest");

module.exports = { ROOT, world, row, passNote, built, ingested };
