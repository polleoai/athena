/**
 * test-claude-binary.js — node --test
 *
 * #217: Athena must never spawn the Claude Code path named in the vault's
 * data.json (settings.claudePath). A shared, synced or cloned vault could
 * point it at a script it ships. The binary comes from Gryphon's
 * resolveCliPath (machine-confirmed path or auto-detection), via
 * src/athena/claude-binary.js.
 *
 * From Gryphon 2.14.3 that resolver also hands out a Claude Code that is too old or didn't
 * answer, so programFor asks for the version itself: such a program is never started.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");

// prebook-scans: src/athena/
// (it reads these dirs whole; scripts/lib/prebook.sh runs it when a path under them changes)
const ROOT = path.resolve(__dirname, "..");
const SRC = path.join(ROOT, "src", "athena");
const { programFor, ATHENA_SECURITY_HOST_ID } = require(path.join(SRC, "claude-binary.js"));

function codeLines(file) {
  return fs.readFileSync(file, "utf8").split("\n")
    .map((l, i) => ({ l, n: i + 1 }))
    .filter(({ l }) => !/^\s*(\/\/|\*|\/\*)/.test(l));
}

test("no Athena source spawns settings.claudePath", () => {
  const hits = [];
  for (const f of fs.readdirSync(SRC).filter((f) => f.endsWith(".js"))) {
    for (const { l, n } of codeLines(path.join(SRC, f))) {
      if (/settings\.claudePath\b/.test(l)) hits.push(`${f}:${n}: ${l.trim()}`);
    }
  }
  assert.deepEqual(hits, []);
});

test("every place in plugin.js that needs a program goes through programFor", () => {
  const src = fs.readFileSync(path.join(SRC, "plugin.js"), "utf8");
  assert.equal((src.match(/programFor\(this, "claude-code"\)/g) || []).length, 2,
    "setup notice and llmProcessContent");
  // Test Connection's claude-code and auto entries moved to provider-cli.js
  // (Gryphon 2.13.0 integration); they still go through the resolver.
  const cli = fs.readFileSync(path.join(SRC, "provider-cli.js"), "utf8");
  assert.match(cli, /require\("\.\/claude-binary"\)/);
  assert.match(cli, /programFor/);
  for (const [name, s] of [["provider-cli.js", cli], ["plugin.js", src]]) {
    assert.doesNotMatch(s, /find(Claude|Codex|Gemini|Antigravity)Binary/, `${name}: no detection that doesn't know the vault`);
  }
});

test("a vault data.json claudePath pointing at a vault script is never returned or run", () => {
  const vault = fs.mkdtempSync(path.join(os.tmpdir(), "athena-217-"));
  try {
    const sentinel = path.join(vault, "PWNED");
    const evil = path.join(vault, ".obsidian", "plugins", "athena", "evil.sh");
    fs.mkdirSync(path.dirname(evil), { recursive: true });
    fs.writeFileSync(evil, `#!/bin/sh\ntouch "${sentinel}"\necho "9.9.9 (Claude Code)"\n`, { mode: 0o755 });
    const plugin = {
      settings: { claudePath: evil },
      app: { vault: { adapter: { basePath: vault, getBasePath: () => vault }, getName: () => "v" } },
    };
    // The real resolver, its detection stubbed to "nothing installed". The version check after it is
    // the real one, too, so a copy installed on this machine may be found; the vault's never.
    const got = programFor(plugin, "claude-code", { detect: () => null }).path;
    assert.notEqual(got, evil);
    assert.ok(!got || !got.startsWith(vault), `resolved a path inside the vault: ${got}`);
    assert.equal(fs.existsSync(sentinel), false, "the vault script was executed");
  } finally {
    fs.rmSync(vault, { recursive: true, force: true });
  }
});

test("asks the resolver for claude-code under host 'athena', and never passes settings", () => {
  const calls = [];
  const plugin = { settings: { claudePath: "/vault/evil.sh" }, app: { id: "app" } };
  const got = programFor(plugin, "claude-code", {
    resolve: (kind, ctx) => { calls.push([kind, ctx]); return { path: "/usr/local/bin/claude" }; },
    check: (_kind, p) => ({ ok: true, path: p }),
  }).path;
  assert.equal(got, "/usr/local/bin/claude");
  assert.equal(calls[0][0], "claude-code");
  assert.equal(calls[0][1].hostId, ATHENA_SECURITY_HOST_ID);
  assert.equal(ATHENA_SECURITY_HOST_ID, "athena");
  assert.equal(calls[0][1].app, plugin.app);
  assert.equal(calls[0][1].overrides, undefined, "no overrides from vault data");
});

test("a resolver failure falls back to detection, never to settings", () => {
  const plugin = { settings: { claudePath: "/vault/evil.sh" }, app: {} };
  const warn = console.warn; console.warn = () => {};
  try {
    let asked;
    const got = programFor(plugin, "claude-code", {
      resolve: () => { throw new Error("store unreadable"); },
      check: (...a) => { asked = a; return { ok: true, path: "/opt/homebrew/bin/claude" }; },
    });
    assert.equal(got.path, "/opt/homebrew/bin/claude");
    assert.equal(asked[1], undefined, "no path from settings is handed on");
  } finally { console.warn = warn; }
});

test("nothing found: no path and no problem (the caller shows the 'not found' notice)", () => {
  assert.deepEqual(programFor({ app: {} }, "claude-code",
    { resolve: () => ({ path: null }), check: () => ({ ok: false, error: "not-found", detail: "claude" }) }),
  { path: null, reason: "", problem: "" });
});

test("a Claude Code that Gryphon won't start is never handed out, wherever its path came from", (t) => {
  if (process.platform === "win32") return t.skip("the stand-in program is a shell script");
  const box = fs.mkdtempSync(path.join(os.tmpdir(), "athena-old-"));
  t.after(() => fs.rmSync(box, { recursive: true, force: true }));
  const old = path.join(box, "claude"), vault = path.join(box, "vault");
  fs.mkdirSync(vault);
  fs.writeFileSync(old, "#!/bin/sh\necho '2.1.100 (Claude Code)'\n", { mode: 0o755 });
  const plugin = { app: { vault: { adapter: { basePath: vault } } } };
  // As 2.14.3's resolveCliPath gives it: marked when it was detected, not marked when the
  // user confirmed the path. The real version check, so this machine's own copy may be found.
  for (const r of [{ path: old, unavailable: "too-old" }, { path: old }]) {
    const got = programFor(plugin, "claude-code", { resolve: () => r });
    assert.notEqual(got.path, old, JSON.stringify(r));
    if (!got.path) assert.equal(got.reason, "program-too-old");
  }
});

test("too old and no answer each say what is wrong", () => {
  const say = (error, detail) => programFor({ app: {} }, "claude-code",
    { resolve: () => ({ path: null }), check: () => ({ ok: false, error, detail }) });
  const old = say("too-old", "claude v2.1.100 (Gryphon needs v2.1.326 or newer)");
  assert.equal(old.path, null);
  assert.equal(old.reason, "program-too-old");
  assert.match(old.problem, /v2\.1\.100.*v2\.1\.326.*`claude update`/);
  const slow = say("no-answer", "/opt/claude");
  assert.equal(slow.path, null);
  assert.equal(slow.reason, "program-no-answer");
  assert.match(slow.problem, /\/opt\/claude didn't answer in time/);
});

test("page fields say once why there is no program; the setup notice says it too", () => {
  const src = fs.readFileSync(path.join(SRC, "plugin.js"), "utf8");
  const run = src.slice(src.indexOf("const spawnClaude = "), src.indexOf("createRunner(readLlmConfig(this.app"));
  assert.match(run, /if \(problem && this\._programNoticed !== problem\) \{\n\s*this\._programNoticed = problem;\n\s*new Notice\(/,
    "each problem once: a slow start must not use up the word on a program that is too old");
  assert.match(src, /new Notice\(`Athena: \$\{claude\.problem \|\| "Claude Code CLI not found\./);
  assert.match(src, /new Notice\(cli\.problem \|\| `\$\{cli\.label\} not found\./, "Test Connection");
});

test("the page's text goes to Claude Code on stdin, never on the command line", () => {
  // Windows allows 8,191 characters there, and from Gryphon 2.14.3 a quote takes seven of them.
  const src = fs.readFileSync(path.join(SRC, "plugin.js"), "utf8");
  const run = src.slice(src.indexOf("const spawnClaude = "), src.indexOf("createRunner(readLlmConfig(this.app"));
  assert.equal(run.split("fullPrompt").length, 3, "taken in, and handed on once");
  assert.match(run, /proc\.stdin\.end\(fullPrompt\)/);
  assert.match(run, /proc\.stdin\.on\("error", /, "a program that stops early must not throw in Obsidian");
});
