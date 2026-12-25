"use strict";
// Athena's modes stand on how the pinned Gryphon starts each program (docs/chat-modes.md):
// outside YOLO Codex in its read-only sandbox, Gemini CLI without automatic approval, and
// Antigravity not at all. Athena doesn't repeat those rules, so this starts stand-in programs
// through the vendored Gryphon and reads what they were given. Red means: don't ship this pin.
//
// prebook-scans: vendor/ src/athena/
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("fs"), os = require("os"), path = require("path");

const ROOT = path.join(__dirname, "..");
const MODES = ["default", "plan", "acceptEdits", "bypassPermissions"];

const CHILD = `
const [root, dir, kind, mode, resume] = process.argv.slice(1);
const path = require("path");
const rt = require(path.join(root, "vendor/gryphon/packages/provider-runtime/dist/factory.js"));
const TA = require(path.join(root, "src/athena/tool-access.js"));
const off = { protectedMode: false, protectedPathsEnabled: false, protectedCommandsEnabled: false };
const m = TA.startMode(mode), vault = path.join(dir, "vault"), bin = path.join(dir, "program");
const plugin = { settings: { permissionMode: mode, ...off, providerPreference: kind }, manifest: { id: "athena" }, securityHostId: "athena", app: { vault: { adapter: { basePath: vault } } } };
const p = rt.createProviderForKind(plugin, kind, vault, { permissionMode: m, security: Object.freeze({ permissionMode: m, ...off }), hostAdapter: { notify() {} },
  cliPaths: { [kind]: bin }, extraArgsByProvider: { "codex-cli": TA.codexToolArgs(mode) } });
if (!p) { console.log("NO PROVIDER"); process.exit(0); }
if (resume) p.sessionId = "0190a0a0-0000-7000-8000-000000000001";
p.onMessage = p.onError = () => {};
const end = (t) => { console.log(t); process.exit(0); };
setTimeout(() => end("TIMEOUT"), 6000);
Promise.resolve().then(() => p.send("hello")).then(() => end("SENT"), (e) => end("REFUSED " + e.message));
`;

/** What the program was started with (null: it never was), and what Gryphon said. */
function start(kind, mode, resume = "") {
  const dir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-start-")));
  try {
    fs.mkdirSync(path.join(dir, "vault"));
    fs.mkdirSync(path.join(dir, "home"));
    fs.writeFileSync(path.join(dir, "program"), `#!/bin/sh\ncase "$1" in --version) echo "program 1.6.3"; exit 0;; esac\nprintf '%s\\n' "$@" >> "${dir}/args"\n`, { mode: 0o755 });
    // Its own home: Gryphon writes hook settings into the programs' config folders.
    const r = spawnSync(process.execPath, ["-e", CHILD, ROOT, dir, kind, mode, resume], { encoding: "utf8", timeout: 20000, env: { ...process.env, HOME: path.join(dir, "home"), CODEX_HOME: "", GEMINI_CLI_HOME: "" } });
    const at = path.join(dir, "args");
    return { args: fs.existsSync(at) ? fs.readFileSync(at, "utf8").split("\n") : null, said: `${r.stdout}${r.stderr}` };
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
}

const skip = process.platform === "win32" && "the stand-in is a shell script; the rule is the same code on every system";

test("Codex starts read-only outside YOLO, a resumed chat too", { skip }, () => {
  for (const mode of MODES) for (const resume of ["", "resume"]) {
    const { args, said } = start("codex-cli", mode, resume);
    assert.ok(args, `${mode}: not started: ${said}`);
    const sandbox = args.filter((a) => /^(read-only|workspace-write|danger-full-access)$|^sandbox_mode/.test(a));
    assert.equal(sandbox.length, 1, `${mode} ${resume}: ${args.join(" ")}`);
    assert.match(sandbox[0], mode === "bypassPermissions" ? /danger-full-access/ : /read-only/, `${mode} ${resume}`);
  }
});

test("Gemini CLI approves nothing by itself outside YOLO", { skip }, () => {
  for (const mode of MODES) {
    const { args, said } = start("gemini-cli", mode);
    assert.ok(args, `${mode}: not started: ${said}`);
    const auto = args.some((a) => /^(--yolo|-y|yolo|auto_edit|--approval-mode=(yolo|auto_edit))$/.test(a));
    assert.equal(auto, mode === "bypassPermissions", `${mode}: ${args.join(" ")}`);
  }
});

test("Antigravity starts in YOLO only", { skip }, () => {
  for (const mode of MODES) {
    const { args, said } = start("antigravity-cli", mode);
    assert.equal(!!args, mode === "bypassPermissions", `${mode}: ${args ? args.join(" ") : said}`);
    if (!args) assert.match(said, /REFUSED/, mode);
  }
});

// ── the folders with keys are closed to the assistant ──
// Gryphon closes the plugin's own folder. Athena names a second one, .athena: `kb config set llm
// ... --key` once saved a key in .athena/config.json. All keys here are made up; no network.

const DIST = path.join(ROOT, "vendor/gryphon/packages");
const TA = require(path.join(ROOT, "src/athena/tool-access.js"));

function keyVault(t) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-keys-")));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const put = (rel, text) => { fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true }); fs.writeFileSync(path.join(root, rel), text); };
  put(".obsidian/plugins/athena/data.json", '{"apiKey":"made-up-key-111"}');
  put(".athena/config.json", '{"llm":{"api_key":"made-up-key-222"}}');
  put("wiki/a.md", "a page about a made-up-key\n");
  const plugin = { manifest: { id: "athena", dir: ".obsidian/plugins/athena" }, securityHostId: "athena", settings: {},
    app: { vault: { configDir: ".obsidian", adapter: { basePath: root } } }, absolutePluginDir: () => TA.closedFolder(root) };
  return { root, plugin };
}

test("an API-key chat can't read, find, search or change the files with keys, however the path is written", async (t) => {
  const { root, plugin } = keyVault(t);
  const { executeTool } = require(path.join(DIST, "provider-runtime/dist/providers/anthropic-api/tools/tool-registry.js"));
  const loose = fs.existsSync(path.join(root, "WIKI")); // the disk ignores letter case
  fs.symlinkSync(path.join(root, ".athena"), path.join(root, "wiki/link"), "junction");
  let hard = true; try { fs.linkSync(path.join(root, ".athena/config.json"), path.join(root, "wiki/hard.json")); } catch { hard = false; } // a drive without hard links
  const KEYS = [".athena/config.json", ".obsidian/plugins/athena/data.json"], keep = () => KEYS.map((n) => fs.readFileSync(path.join(root, n), "utf8")), CLOSED = /folder is closed to the assistant/;
  const names = [".athena/config.json", "./.athena/config.json", "wiki/../.athena//config.json", path.join(root, ".athena/config.json"), "wiki/link/config.json", ...(hard ? ["wiki/hard.json"] : []),
    ...(loose ? [".ATHENA/Config.json"] : []), ".obsidian/plugins/athena/data.json"];
  for (const mode of ["default", "plan", "bypassPermissions"]) {
    const ctx = { vaultRoot: root, plugin, permissionMode: mode, security: { permissionMode: mode, protectedMode: false, protectedPathsEnabled: false, protectedCommandsEnabled: false } };
    const run = async (name, input) => { const r = await executeTool(name, input, ctx); return { text: JSON.stringify(r.content), isError: !!r.isError }; };
    const before = keep();
    for (const n of names) {
      const at = `${mode} ${n}`;
      for (const [tool, input] of [["Read", { file_path: n }], ["Grep", { pattern: "made-up-key", path: n, output_mode: "content" }], ["Write", { file_path: n, content: "x" }],
        ["Edit", { file_path: n, old_string: "made-up", new_string: "x" }]]) {
        const r = await run(tool, input);
        assert.doesNotMatch(r.text, /key-(111|222)/, `${tool} ${at}`);
        assert.ok(r.isError, `${tool} ${at}: ${r.text.slice(0, 200)}`);
        assert.match(r.text, CLOSED, `${tool} ${at}: refused for this reason, not another`);
      }
    }
    for (const input of [{}, { path: "." }, { path: ".athena" }, { path: "wiki" }, { glob: "**/*.json" }]) {
      const r = await run("Grep", { pattern: "made-up-key", output_mode: "content", ...input });
      assert.doesNotMatch(r.text, /key-(111|222)/, `${mode} Grep ${JSON.stringify(input)}`);
    }
    assert.doesNotMatch((await run("Glob", { pattern: "**/*.json" })).text, /config\.json|data\.json/, `${mode} Glob`);
    for (const [tool, input] of [["Glob", { pattern: "**/*.json", path: ".athena" }], ["Grep", { pattern: "x", path: ".athena" }], ["Write", { file_path: ".athena/new.json", content: "x" }]]) assert.match((await run(tool, input)).text, CLOSED, `${mode} ${tool} ${JSON.stringify(input)}`);
    assert.ok(!fs.existsSync(path.join(root, ".athena/new.json")), `${mode}: no new file there`);
    assert.match((await run("Grep", { pattern: "made-up-key", output_mode: "content" })).text, /a page about/, `${mode}: pages are still searched`);
    assert.match((await run("Read", { file_path: "wiki/a.md" })).text, /a page about/, `${mode}: pages are still read`);
    assert.deepEqual(keep(), before, "nothing was changed");
  }
});

test("Claude Code gets both folders as closed, in every mode", { skip }, async (t) => {
  for (const mode of MODES) {
    const { root } = keyVault(t), dir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-claude-"))); // a program in the vault is refused
    t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
    const out = path.join(dir, "seen.json"), bin = path.join(dir, "claude");
    fs.writeFileSync(bin, `#!/bin/sh\ncase "$1" in --version) echo "2.1.358 (Claude Code)"; exit 0;; esac\nwhile [ $# -gt 0 ]; do [ "$1" = --settings ] && cp "$2" "${out}"; shift; done\n`, { mode: 0o755 });
    const r = spawnSync(process.execPath, ["-e", `
      const [root, vault, bin, mode] = process.argv.slice(1), path = require("path");
      const rt = require(path.join(root, "vendor/gryphon/packages/provider-runtime/dist/factory.js")), TA = require(path.join(root, "src/athena/tool-access.js"));
      const off = { protectedMode: false, protectedPathsEnabled: false, protectedCommandsEnabled: false }, m = TA.startMode(mode);
      const plugin = { settings: { ...off, permissionMode: mode }, manifest: { id: "athena", dir: ".obsidian/plugins/athena" }, securityHostId: "athena",
        app: { vault: { configDir: ".obsidian", adapter: { basePath: vault } } }, absolutePluginDir: () => TA.closedFolder(vault) };
      const p = rt.createProviderForKind(plugin, "claude-code", vault, { permissionMode: m, security: Object.freeze({ permissionMode: m, ...off }), hostAdapter: { notify() {} },
        cliPaths: { "claude-code": bin }, extraArgsByProvider: { "claude-code": TA.claudeToolArgs(mode) } });
      p.onMessage = p.onError = () => {};
      setTimeout(() => process.exit(0), 15000);
      Promise.resolve().then(() => p.send("hello")).then(() => process.exit(0), () => process.exit(0));`, ROOT, root, bin, mode],
      { encoding: "utf8", timeout: 30000, env: { PATH: process.env.PATH, HOME: path.join(dir, "home"), ...(process.env.NODE_PATH ? { NODE_PATH: process.env.NODE_PATH } : {}) } });
    assert.ok(fs.existsSync(out), `${mode}: no settings given: ${r.stderr.slice(0, 400)}`);
    const deny = JSON.parse(fs.readFileSync(out, "utf8")).permissions.deny;
    for (const f of ["./.athena/**", "./.obsidian/plugins/athena/**"]) for (const tool of ["Read", "Edit"]) assert.ok(deny.includes(`${tool}(${f})`), `${mode}: ${tool}(${f})`);
  }
});

// That the real plugin class names it: tests/test-capture-proxy.js, which loads that class.
test("the second closed folder is .athena, and none without a vault", () => {
  assert.equal(TA.closedFolder("/v"), path.join("/v", ".athena"));
  assert.equal(TA.closedFolder(""), null);
});
