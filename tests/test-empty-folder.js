/**
 * test-empty-folder.js — node --test
 *
 * A model that reads captured text starts in a new, empty folder, not in the vault
 * (src/athena/empty-folder.js says why), and the folder is gone afterwards.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const SRC = path.join(__dirname, "..", "src", "athena");

test("the folder is new, empty, private, and removed", async () => {
  const { emptyFolder } = require(path.join(SRC, "empty-folder"));
  const a = emptyFolder(), b = emptyFolder();
  assert.notEqual(a.path, b.path);
  assert.ok(a.path.startsWith(os.tmpdir()));
  assert.deepEqual(fs.readdirSync(a.path), []);
  if (process.platform !== "win32") assert.equal(fs.statSync(a.path).mode & 0o077, 0);
  a.remove(); b.remove();
  for (let i = 0; i < 100 && (fs.existsSync(a.path) || fs.existsSync(b.path)); i++) await new Promise((ok) => setTimeout(ok, 20));
  assert.ok(!fs.existsSync(a.path) && !fs.existsSync(b.path));
});

test("page fields and summaries start there, and every way out removes it", () => {
  const plugin = fs.readFileSync(path.join(SRC, "plugin.js"), "utf8");
  const run = plugin.slice(plugin.indexOf("const spawnClaude = "), plugin.indexOf("createRunner(readLlmConfig(this.app"));
  assert.match(run, /cwd: folder\.path,/);
  assert.doesNotMatch(run, /cwd: (this\.app|vaultPath)/);
  assert.equal(run.split("folder.remove()").length, 3, "when it can't start, and when it is done");
  const synthesis = fs.readFileSync(path.join(SRC, "synthesis.js"), "utf8");
  assert.match(synthesis, /createProvider\(plugin, folder\.path, \{ \.\.\.summaryOptions\(.*\n\s*cliPaths: program\.cliPaths \}\)/);
  assert.equal(synthesis.split("folder.remove()").length, 3);
});

test("the Python side does the same, and both sides keep Windows from running programs that lie in the vault", () => {
  const read = (...p) => fs.readFileSync(path.join(__dirname, "..", ...p), "utf8");
  for (const f of [["bin", "lib", "model_runner.py"], ["scripts", "_athena_timeout.py"]]) {
    const src = read(...f);
    assert.match(src, /folder = tempfile\.mkdtemp\(prefix="athena-page-"\)/, f.join("/"));
    assert.match(src, /cwd=folder,/, f.join("/"));
    assert.match(src, /shutil\.rmtree\(folder, ignore_errors=True\)/, f.join("/"));
  }
  assert.match(read("bin", "lib", "program_search.py"), /os\.environ\["NoDefaultCurrentDirectoryInExePath"\] = "1"/);
  assert.match(read("src", "athena", "plugin.js"), /process\.env\.NoDefaultCurrentDirectoryInExePath = "1"/);
});

test("a program inside the vault is refused for summaries, though they start elsewhere", (t) => {
  if (process.platform === "win32") return t.skip("the stand-in programs are shell scripts");
  const { summaryProgram } = require(path.join(SRC, "claude-binary"));
  const box = fs.mkdtempSync(path.join(os.tmpdir(), "athena-cli-"));
  t.after(() => fs.rmSync(box, { recursive: true, force: true }));
  const program = (...p) => {
    const f = path.join(box, ...p);
    fs.mkdirSync(path.dirname(f), { recursive: true });
    fs.writeFileSync(f, "#!/bin/sh\necho '9.9.9 (Claude Code)'\n", { mode: 0o755 });
    return f;
  };
  const vault = path.join(box, "vault"), inside = program("vault", "bin", "claude"), outside = program("apps", "claude");
  const stored = (p) => ({ resolve: () => ({ path: p }) });
  const path1 = (...a) => summaryProgram({}, ...a).cliPaths["claude-code"];
  assert.equal(path1("claude-code", vault, stored(outside)), outside);
  assert.notEqual(path1("claude-code", vault, stored(inside)), inside);
  // The vault is what is checked against, not the folder the summary starts in.
  let asked;
  let none = summaryProgram({}, "codex-cli", vault, { resolve: () => ({ path: null }), check: (...a) => { asked = a; return { ok: false, error: "not-found" }; } });
  assert.deepEqual(asked[3], { vaultRoot: vault });
  assert.deepEqual(none, { cliPaths: { "codex-cli": null }, reason: "", problem: "" });
  // Slow to answer: said too, not "no provider is set up".
  none = summaryProgram({}, "claude-code", vault, { ...stored(outside), check: () => ({ ok: false, error: "no-answer", detail: outside }) });
  assert.equal(none.reason, "program-no-answer");
  assert.match(none.problem, /didn't answer in time/);
  // Too old: said here. Handed on, Gryphon would look for a newer one without knowing the vault.
  const old = summaryProgram({}, "claude-code", vault, { ...stored(outside), check: () => ({ ok: false, error: "too-old", detail: "claude v2.1.100 (Gryphon needs v2.1.326 or newer)" }) });
  assert.equal(old.cliPaths["claude-code"], null);
  assert.equal(old.reason, "program-too-old");
  assert.match(old.problem, /v2\.1\.100.*`claude update`/);
  assert.deepEqual(summaryProgram({}, "anthropic-api", vault), { cliPaths: {}, reason: "", problem: "" });
});

test("a summary really gets the empty folder, and it is gone afterwards", async (t) => {
  const Module = require("node:module"), real = Module._load, seen = [];
  Module._load = function (request, ...rest) {
    if (/provider-runtime\/src\/index$/.test(request)) {
      return { getActiveProviderKind: () => "anthropic-api", explainUnavailable: () => "", createProvider: (_p, cwd) => {
        seen.push({ cwd, files: fs.readdirSync(cwd) });
        return { send: async () => ({ text: "{}" }), abort() {} };
      } };
    }
    return real.call(this, request, ...rest);
  };
  const vault = fs.mkdtempSync(path.join(os.tmpdir(), "athena-vault-"));
  t.after(() => { Module._load = real; fs.rmSync(vault, { recursive: true, force: true }); });
  delete require.cache[require.resolve(path.join(SRC, "synthesis"))];
  const { callProvider } = require(path.join(SRC, "synthesis"));
  assert.equal((await callProvider({ app: { vault: { adapter: { basePath: vault } } }, settings: {} }, "P")).ok, true);
  assert.equal(seen.length, 1);
  assert.deepEqual(seen[0].files, []);
  assert.ok(!seen[0].cwd.startsWith(vault));
  for (let i = 0; i < 100 && fs.existsSync(seen[0].cwd); i++) await new Promise((ok) => setTimeout(ok, 20));
  assert.ok(!fs.existsSync(seen[0].cwd));
});
