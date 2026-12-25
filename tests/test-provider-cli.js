"use strict";
// Settings → Athena → "Test Connection" finds each provider's CLI the way
// Gryphon does (provider-cli.js), Antigravity included.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { cliForProvider, CLI_KINDS } = require("../src/athena/provider-cli");

const found = { "claude-code": "/opt/claude", "codex-cli": "/home/u/.local/bin/codex", "antigravity-cli": "/home/u/.local/bin/agy" };
const deps = { programFor: (_plugin, kind) => ({ path: found[kind] || null, reason: "", problem: "" }) };

test("Antigravity is tested, found as Gryphon finds it", () => {
  assert.deepEqual(cliForProvider("antigravity-cli", {}, deps),
    { kind: "cli", label: "Antigravity CLI", bin: "/home/u/.local/bin/agy", problem: "" });
});

test("Codex resolves to a full path, not a bare name on PATH", () => {
  assert.equal(cliForProvider("codex-cli", {}, deps).bin, "/home/u/.local/bin/codex");
});

test("Claude and auto look for Claude Code", () => {
  for (const p of ["claude-code", "auto", "", undefined]) {
    assert.equal(cliForProvider(p, {}, deps).bin, "/opt/claude", String(p));
  }
});

test("not installed reads as bin null; a lookup that throws too", () => {
  assert.equal(cliForProvider("gemini-cli", {}, deps).bin, null);
  const orig = console.warn; console.warn = () => {};
  try {
    const r = cliForProvider("codex-cli", {}, { programFor: () => { throw new Error("x"); } });
    assert.equal(r.bin, null);
  } finally { console.warn = orig; }
});

test("a program the chat would refuse isn't called working: no bin, and the reason", () => {
  const r = cliForProvider("claude-code", {}, { programFor: () => ({ path: null, reason: "program-too-old", problem: "Found claude v2.1.100." }) });
  assert.equal(r.bin, null);
  assert.equal(r.problem, "Found claude v2.1.100.");
});

test("a codex that lies in the vault isn't run by Test Connection", (t) => {
  if (process.platform === "win32") return t.skip("the stand-in program is a shell script");
  const os = require("os");
  const vault = fs.mkdtempSync(path.join(os.tmpdir(), "athena-tc-"));
  const PATH = process.env.PATH;
  t.after(() => { process.env.PATH = PATH; fs.rmSync(vault, { recursive: true, force: true }); });
  const ran = path.join(vault, "RAN"), bin = path.join(vault, "bin");
  fs.mkdirSync(bin);
  fs.writeFileSync(path.join(bin, "codex"), `#!/bin/sh\ntouch "${ran}"\necho 9.9.9\n`, { mode: 0o755 });
  process.env.PATH = `${bin}${path.delimiter}${PATH}`;
  const r = cliForProvider("codex-cli", { app: { vault: { adapter: { basePath: vault } } } });
  assert.ok(!r.bin || !fs.realpathSync(r.bin).startsWith(fs.realpathSync(vault)), String(r.bin));
  assert.equal(fs.existsSync(ran), false, "it was run while looking");
  // Nor if Gryphon's lookup handed it on: programFor checks against the vault itself.
  const inside = path.join(bin, "codex"), { programFor } = require("../src/athena/claude-binary");
  const got = programFor({ app: { vault: { adapter: { basePath: vault } } } }, "codex-cli", { resolve: () => ({ path: inside }) });
  assert.notEqual(got.path, inside);
});

test("API and unknown providers are told apart", () => {
  assert.equal(cliForProvider("google-api", {}, deps).kind, "api");
  assert.deepEqual(cliForProvider("future-cli", {}, deps), { kind: "unknown", label: "future-cli" });
});

test("every CLI kind Gryphon can construct has an entry", () => {
  const factory = fs.readFileSync(path.join(__dirname, "..",
    "vendor/gryphon/packages/provider-runtime/src/factory.ts"), "utf8");
  const kinds = new Set([...factory.matchAll(/kind === "([a-z]+-cli|claude-code)"/g)].map((m) => m[1]));
  assert.ok(kinds.has("antigravity-cli"), [...kinds].join(","));
  for (const k of kinds) assert.ok(CLI_KINDS[k], `no Test Connection entry for ${k}`);
});

test("plugin.js has no hand-written bare-name CLI map left", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "src/athena/plugin.js"), "utf8");
  assert.doesNotMatch(src, /bin:\s*"(codex|gemini|agy)"/);
  assert.match(src, /cliForProvider\(provider, this\.plugin\)/);
});
