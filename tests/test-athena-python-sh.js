/**
 * test-athena-python-sh.js — node --test
 *
 * #188: sync.sh and auto-ingest.sh run Python the way the plugin does
 * (scripts/lib/athena-python.sh): ATHENA_PYTHON as given, else the first of
 * ~/.athena/venv/bin/python, python3.13, python3.12, python3.11, python3 that
 * runs Python >= 3.11 with pydantic, else plain python3. Before, sync took the
 * venv whenever its file existed (a venv whose base python a brew upgrade
 * removed still "exists") and auto-ingest always ran bare python3.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.join(__dirname, "..");
const LIB = path.join(ROOT, "scripts", "lib", "athena-python.sh");

// A fake interpreter: answers the probe with `ok` (exit 0) or not (exit 1).
function fakePy(file, ok) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, `#!/bin/bash\n[ "$1" = "-c" ] && case "$2" in *"import pydantic"*) exit ${ok ? 0 : 1} ;; esac\nexit 0\n`, { mode: 0o755 });
}

function world() {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), "athena-pysh-"));
  const home = path.join(d, "home"), bin = path.join(d, "bin");
  fs.mkdirSync(home); fs.mkdirSync(bin);
  const pick = (extra = {}) => {
    const r = spawnSync("/bin/bash", ["-c", `. "${LIB}" && athena_python`],
      { env: { PATH: `${bin}:/bin`, HOME: home, ...extra }, encoding: "utf8" });
    assert.equal(r.status, 0, r.stderr);
    return r.stdout.trim();
  };
  return { d, home, bin, pick, venv: path.join(home, ".athena", "venv", "bin", "python") };
}

test("a working venv comes first", () => {
  const w = world();
  fakePy(w.venv, true); fakePy(path.join(w.bin, "python3.12"), true);
  assert.equal(w.pick(), w.venv);
});

test("ATHENA_PYTHON is probed like the plugin's: a working one wins, a broken one is skipped (#188 review r1)", () => {
  const w = world();
  fakePy(w.venv, true);
  const mine = path.join(w.d, "mine", "python");
  fakePy(mine, true);
  assert.equal(w.pick({ ATHENA_PYTHON: mine }), mine);
  fakePy(mine, false);
  assert.equal(w.pick({ ATHENA_PYTHON: mine }), w.venv);
});

test("nothing works: ATHENA_PYTHON if set, else python3, whose own error is then shown", () => {
  const w = world();
  assert.equal(w.pick({ ATHENA_PYTHON: "/opt/mine/python" }), "/opt/mine/python");
  assert.equal(w.pick(), "python3");
});

test("a venv whose base python is gone (dangling link) is skipped, as is a failing python3.13", () => {
  const w = world();
  fs.mkdirSync(path.dirname(w.venv), { recursive: true });
  fs.symlinkSync("/nonexistent/Cellar/python@3.12/bin/python3.12", w.venv);
  fakePy(path.join(w.bin, "python3.13"), false);
  fakePy(path.join(w.bin, "python3.12"), true);
  assert.equal(w.pick(), "python3.12");
});

test("a venv that exists but fails the probe is skipped", () => {
  const w = world();
  fakePy(w.venv, false); fakePy(path.join(w.bin, "python3"), true);
  assert.equal(w.pick(), "python3");
});

// A Python 3.10 with pydantic: it passes any probe except one that checks the floor.
function fakePy310(file) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, `#!/bin/bash
[ "$1" = "-c" ] || exit 0
case "$2" in (*"version_info >= (3, 11)"*) exit 1 ;; esac
case "$2" in (*"import pydantic"*) exit 0 ;; esac
exit 1\n`, { mode: 0o755 });
}

test("a venv on a python below 3.11 is skipped, even with pydantic (mutation: the probe's floor)", () => {
  const w = world();
  fakePy310(w.venv); fakePy(path.join(w.bin, "python3.12"), true);
  assert.equal(w.pick(), "python3.12");
});

test("nothing works: plain python3, so its own error is the one shown", () => {
  const w = world();
  fakePy(w.venv, false);
  assert.equal(w.pick(), "python3");
});

test("sync.sh and auto-ingest.sh take their python from it, with no bare python3 left", () => {
  const sync = fs.readFileSync(path.join(ROOT, "scripts", "sync.sh"), "utf8");
  const ingest = fs.readFileSync(path.join(ROOT, "scripts", "auto-ingest.sh"), "utf8");
  for (const [name, src] of [["sync.sh", sync], ["auto-ingest.sh", ingest]]) {
    assert.match(src, /\. scripts\/lib\/athena-python\.sh/, `${name} sources it`);
    assert.doesNotMatch(src, /^athena_python\(\)/m, `${name} has no copy of its own`);
  }
  assert.doesNotMatch(ingest, /(^|[\s;(&|])python3 /m, "auto-ingest runs no bare python3");
});

test("the resolver ships with sync.sh in the public export", () => {
  const list = path.join(ROOT, "scripts", "public-export.allow");
  if (!fs.existsSync(list)) {  // this IS the public copy: it has no list, so look for the file itself
    assert.ok(fs.existsSync(path.join(ROOT, "scripts", "lib", "athena-python.sh")));
    return;
  }
  const allow = fs.readFileSync(list, "utf8");
  assert.match(allow, /^\+ scripts\/lib\/athena-python\.sh$/m);
});
