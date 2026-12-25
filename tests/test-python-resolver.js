/**
 * test-python-resolver.js — node --test
 *
 * #188: a routine Python upgrade must not break captures. The plugin picks one
 * interpreter for every Python it runs (src/athena/python-resolver.js):
 * ATHENA_PYTHON, then ~/.athena/venv, then python3.13/.12/.11/python3, the
 * first that runs Python >= 3.11 with pydantic. The choice is cached, so it
 * must be dropped when it stops working mid-session (a brew upgrade under a
 * running Obsidian), and a kb run that failed for that reason must say how to
 * fix it instead of showing a bare traceback.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const r = require("../src/athena/python-resolver");

const ROOT = path.join(__dirname, "..");
const PLUGIN = fs.readFileSync(path.join(ROOT, "src", "athena", "plugin.js"), "utf8");

function resolver(working, cands = ["/v/python", "python3.12", "python3"]) {
  const probes = [];
  const res = r.createResolver({
    candidates: () => cands,
    works: (c) => { probes.push(c); return working.has(c); },
    fallback: () => "python3",
  });
  return { res, probes };
}

test("the first working candidate is chosen and cached", () => {
  const { res, probes } = resolver(new Set(["python3.12", "python3"]));
  assert.equal(res.cmd(), "python3.12");
  assert.equal(res.validated(), true);
  assert.equal(res.cmd(), "python3.12");
  assert.deepEqual(probes, ["/v/python", "python3.12"], "probed once, in order");
});

test("nothing works: the fallback, not validated", () => {
  const { res } = resolver(new Set());
  assert.equal(res.cmd(), "python3");
  assert.equal(res.validated(), false);
});

test("the probe checks the 3.11 floor and pydantic, the same as the shell resolver's", () => {
  const code = r.VALIDATE_ARGS[r.VALIDATE_ARGS.indexOf("-c") + 1];
  assert.match(code, /sys\.version_info >= \(3, 11\)/);
  assert.match(code, /import pydantic/);
  const sh = fs.readFileSync(path.join(ROOT, "scripts", "lib", "athena-python.sh"), "utf8");
  assert.ok(sh.includes(code), "athena-python.sh probes with the same code");
});

test("candidates: ATHENA_PYTHON, the venv, then versioned names (POSIX and Windows)", () => {
  assert.deepEqual(r.defaultCandidates({ ATHENA_PYTHON: "/x/py" }, "/h", "darwin"),
    ["/x/py", "/h/.athena/venv/bin/python", "python3.13", "python3.12", "python3.11", "python3"]);
  assert.deepEqual(r.defaultCandidates({}, "/h", "darwin")[0], "/h/.athena/venv/bin/python");
  const win = r.defaultCandidates({}, "C:\\h", "win32");
  assert.match(win[0], /\.athena[\\/]venv[\\/]Scripts[\\/]python\.exe$/);
  assert.deepEqual(win.slice(1), ["python", "py"]);
});

for (const [why, failure] of [
  ["the interpreter is gone (ENOENT)", Object.assign(new Error("spawn /v/python ENOENT"), { code: "ENOENT" })],
  ["pydantic is missing", "Traceback (most recent call last):\nModuleNotFoundError: No module named 'pydantic'"],
  ["pydantic-core no longer matches", "SystemError: The installed pydantic-core version (2.46.4) is incompatible with the current pydantic version, which requires 2.41.5."],
  ["arcus is missing", "ModuleNotFoundError: No module named 'arcus'"],
  ["the venv's base python was upgraded away", "dyld[123]: Library not loaded: /opt/homebrew/Cellar/python@3.12/3.12.9/Frameworks/Python.framework/Versions/3.12/Python"],
  ["the base python's stdlib is gone", "Fatal Python error: init_fs_encoding: failed to get the Python codec of the filesystem encoding"],
]) {
  test(`a failed run drops the cached choice and gets the fix hint: ${why}`, () => {
    const working = new Set(["/v/python", "python3.12"]);
    const { res, probes } = resolver(working);
    assert.equal(res.cmd(), "/v/python");
    working.delete("/v/python");
    const hint = res.reportFailure(failure);
    assert.match(hint, /kb doctor --fix/);
    assert.match(hint, /ATHENA_PYTHON/);
    assert.equal(res.cmd(), "python3.12", "re-probed: the next working candidate");
    assert.deepEqual(probes, ["/v/python", "/v/python", "python3.12"]);
  });
}

test("an ordinary kb failure keeps the choice and adds no hint", () => {
  const { res, probes } = resolver(new Set(["/v/python"]));
  res.cmd();
  for (const f of ["error: no page named 'Foo'", "ModuleNotFoundError: No module named 'foo_helper'",
                   Object.assign(new Error("spawn EACCES"), { code: "EACCES" })]) {
    assert.equal(res.reportFailure(f), null, String(f));
  }
  res.cmd();
  assert.deepEqual(probes, ["/v/python"]);
});

test("recheck drops a cached interpreter that stopped working, and keeps one that works", async () => {
  const working = new Set(["/v/python", "python3.12"]);
  const { res } = resolver(working);
  res.cmd();
  assert.equal(await res.recheck(async (c) => working.has(c)), true, "still fine");
  assert.equal(res.cmd(), "/v/python");
  working.delete("/v/python");
  assert.equal(await res.recheck(async (c) => working.has(c)), false, "broken now");
  assert.equal(res.cmd(), "python3.12");
});

test("recheck before any choice probes nothing", async () => {
  const { res, probes } = resolver(new Set(["/v/python"]));
  let asked = 0;
  assert.equal(await res.recheck(async () => { asked++; return true; }), true);
  assert.equal(asked, 0);
  assert.deepEqual(probes, []);
});

// ── plugin.js uses it everywhere ─────────────────────────────────────────────

test("plugin.js takes its interpreter from the resolver, with no list of its own", () => {
  assert.match(PLUGIN, /require\("\.\/python-resolver"\)/);
  assert.doesNotMatch(PLUGIN, /function _pythonCandidates\(/);
  assert.doesNotMatch(PLUGIN, /"python3\.13", "python3\.12"/);
});

test("every run of bin/kb goes through pythonCmd(), never the shebang (runSearch #188)", () => {
  const kbPaths = [...PLUGIN.matchAll(/const (\w+) = path\.join\([^)]*"bin", "kb"\)/g)].map((m) => m[1]);
  assert.ok(kbPaths.length >= 2, kbPaths.join(","));
  const code = PLUGIN.split("\n").filter((l) => !/^\s*(\/\/|\*)/.test(l)).join("\n");  // not comments
  for (const v of new Set(kbPaths)) {
    assert.doesNotMatch(code, new RegExp(`(execFile|spawn|execFileSync)\\(${v}\\b`), `${v} run directly`);
  }
  const i = PLUGIN.indexOf("runSearch() {");
  assert.ok(i > 0);
  assert.match(PLUGIN.slice(i, i + 900), /execFile\(pythonCmd\(\), \[kbPath, "search"/);
});

test("a failed kb run reports to the resolver, and its hint leads the error", () => {
  const i = PLUGIN.indexOf("runMechanical(command, args");
  const body = PLUGIN.slice(i, PLUGIN.indexOf("// ── Content Pre-processor", i));
  assert.match(body, /_python\.reportFailure\(/);
  const s = PLUGIN.indexOf("runSearch() {");
  assert.match(PLUGIN.slice(s, s + 1500), /_python\.reportFailure\(/);
});

test("the watchdog rechecks the cached interpreter and warns again when it broke", () => {
  const i = PLUGIN.indexOf("async _watchdogCheck() {");
  assert.ok(i > 0);
  assert.match(PLUGIN.slice(i, i + 3000), /_recheckPython\(\)/);
  const j = PLUGIN.indexOf("async _recheckPython()");
  assert.ok(j > 0, "_recheckPython exists");
  const body = PLUGIN.slice(j, j + 1500);
  assert.match(body, /_python\.recheck\(/);
  assert.match(body, /_pythonWarned = false/);
});

// ── review r1 (12-12) ────────────────────────────────────────────────────────

test("recheck re-probes an unvalidated fallback, and drops it once a candidate works (r1 #1)", async () => {
  const working = new Set();
  const { res } = resolver(working);
  assert.equal(res.cmd(), "python3", "nothing worked: the fallback");
  assert.equal(res.validated(), false);
  assert.equal(await res.recheck(async (c) => working.has(c)), true, "still nothing works: keep it");
  working.add("/v/python");  // kb doctor --fix repaired the venv
  assert.equal(await res.recheck(async (c) => working.has(c)), false, "a candidate works now");
  assert.equal(res.cmd(), "/v/python");
  assert.equal(res.validated(), true);
});

test("an assertion that merely mentions version_info is not a broken interpreter (r1 nit)", () => {
  assert.equal(r.looksBroken("AssertionError: bad page\nsomething about version_info"), false);
});

test("every pythonCmd() run in plugin.js reports its failure to the resolver (r1 #2)", () => {
  const code = PLUGIN.split("\n").map((l) => (/^\s*(\/\/|\*)/.test(l) ? "" : l)).join("\n");
  const at = [...code.matchAll(/pythonCmd\(\)/g)].map((m) => m.index)
    .filter((i) => !/function\s+$/.test(code.slice(Math.max(0, i - 12), i)));
  assert.ok(at.length >= 9, `found ${at.length} runs`);
  for (const [k, i] of at.entries()) {
    const end = Math.min(at[k + 1] ?? code.length, i + 3000);
    const seg = code.slice(i, end);
    const line = code.slice(0, i).split("\n").length;
    assert.match(seg, /_pythonFailed\(|_python\.reportFailure\(/, `plugin.js:${line} runs Python without reporting a failure`);
  }
});

test("bare names resolve to the absolute file under the given PATH, so probe and spawn run the same python (r1 #4)", () => {
  const isExec = (p) => ["/a/python3", "/b/python3", "/b/python3.12"].includes(p);
  assert.equal(r.onPath("python3", "/a:/b", "darwin", isExec), "/a/python3", "first on PATH");
  assert.equal(r.onPath("python3.12", "/a:/b", "darwin", isExec), "/b/python3.12");
  assert.equal(r.onPath("python3.13", "/a:/b", "darwin", isExec), null, "not on PATH: no candidate");
  assert.equal(r.onPath("/v/bin/python", "/a", "darwin", isExec), "/v/bin/python", "absolute: as given");
  assert.equal(r.onPath("py", "C:\\x", "win32", isExec), "py", "Windows: left to the OS");
});

test("plugin.js probes and spawns the PATH-resolved candidates (r1 #4)", () => {
  const i = PLUGIN.indexOf("pyResolver.createResolver({");
  const block = PLUGIN.slice(i, PLUGIN.indexOf("\n});", i));
  assert.match(block, /candidates: \(\) => _resolvedPythons\(\)/);
  const k = PLUGIN.indexOf("function _resolvedPythons(");
  assert.ok(k > 0);
  const helper = PLUGIN.slice(k, PLUGIN.indexOf("\n}\n", k));
  assert.match(helper, /buildEnhancedPath\(\)/);
  assert.match(helper, /pyResolver\.onPath\(/);
  const j = PLUGIN.indexOf("async _anyValidatedPythonAsync()");
  assert.match(PLUGIN.slice(j, j + 400), /_resolvedPythons\(\)/);
});

test("athena-python.sh probes like the plugin: no -I, and a broken ATHENA_PYTHON is skipped (r1 #3)", () => {
  const os = require("os");
  const { execFileSync } = require("child_process");
  const lib = path.join(ROOT, "scripts", "lib", "athena-python.sh");
  assert.doesNotMatch(fs.readFileSync(lib, "utf8"), /"\$1" -I /);
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "athena-pyprobe-"));
  try {
    const stub = (name, rc) => { const p = path.join(tmp, name); fs.writeFileSync(p, `#!/bin/sh\nexit ${rc}\n`); fs.chmodSync(p, 0o755); return p; };
    const bad = stub("broken-python", 1);
    stub("python3.13", 0);
    const run = (env) => execFileSync("/bin/bash", ["-c", `. "${lib}"; athena_python`],
      { env: { HOME: tmp, PATH: `${tmp}:/usr/bin:/bin`, ...env }, encoding: "utf8" }).trim();
    assert.equal(run({ ATHENA_PYTHON: bad }), "python3.13", "a broken override is probed and skipped");
    const good = stub("good-python", 0);
    assert.equal(run({ ATHENA_PYTHON: good }), good, "a working override wins");
  } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
});

test("each spawned Python run reports from both its error and its close handler (r1 #2, mutation)", () => {
  const code = PLUGIN.split("\n").map((l) => (/^\s*(\/\/|\*)/.test(l) ? "" : l)).join("\n");
  const spawns = [...code.matchAll(/spawn\(pythonCmd\(\)/g)].map((m) => m.index);
  assert.ok(spawns.length >= 3, `found ${spawns.length} spawns`);
  for (const i of spawns) {
    const seg = code.slice(i, code.indexOf("\n    });\n", i));
    const line = code.slice(0, i).split("\n").length;
    for (const ev of ["error", "close"]) {
      const h = seg.indexOf(`proc.on("${ev}"`);
      assert.ok(h >= 0, `plugin.js:${line} has a ${ev} handler`);
      const body = seg.slice(h, h + 260);
      assert.match(body, /_pythonFailed\(|_python\.reportFailure\(/, `plugin.js:${line} ${ev} handler doesn't report`);
    }
  }
});
