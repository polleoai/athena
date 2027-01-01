/**
 * test-tool-access.js — node --test
 *
 * What a model may do follows the permission mode, and a model that reads captured text
 * gets no tool (src/athena/tool-access.js). Athena can't show a question, so a mode that
 * says "ask" must not run the thing instead.
 *
 * prebook-scans: src/athena/ scripts/ bin/lib/
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const Module = require("module");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const read = (f) => fs.readFileSync(path.join(ROOT, f), "utf8");
const T = require(path.join(ROOT, "src/athena/tool-access.js"));
const MODES = ["default", "plan", "acceptEdits", "bypassPermissions"];

/** { "--flag": [values] } */
function flags(args) {
  const out = {};
  let at = null;
  for (const a of args) { if (a.startsWith("--")) out[(at = a)] = []; else out[at].push(a); }
  return out;
}

/** AthenaChatView on a stand-in for Gryphon's view and its provider lookup. */
function chatView() {
  class Base {
    constructor(plugin, options) { this.plugin = plugin; this.mode = plugin.mode; this.extraProcessArgsByProvider = options.extraProcessArgsByProvider || {}; Object.keys(this.extraProcessArgsByProvider); this.ready = true; }
    _effectiveSecurity() { if (!this.ready) throw new Error("not built yet"); return { permissionMode: this.mode }; }
    _securitySpawnOptions(security) { return { permissionMode: security.permissionMode, security }; }
    _renderWelcomePanelIfNeeded() {}
    _sayIfItCantAsk(kind) { this.addSystemMessage(`Gryphon on ${kind}`); }
  }
  const load = Module._load, file = require.resolve(path.join(ROOT, "src/athena/athena-chat-view.js"));
  delete require.cache[file];
  Module._load = (id, ...r) => {
    if (/vendor\/gryphon\/src\/chat-view$/.test(id)) return { GryphonChatView: Base };
    if (id === "obsidian") return {}; // the question about a linked folder: test-linked-folder.js
    return load(id, ...r);
  };
  try { return { AthenaChatView: require(file).AthenaChatView }; } finally { Module._load = load; }
}

test("outside YOLO Claude Code reads and searches, whatever the mode is called", () => {
  for (const mode of ["default", "plan", "acceptEdits", undefined, "something new"]) {
    const args = T.claudeToolArgs(mode), f = flags(args);
    assert.deepEqual(f["--tools"][0].split(","), ["Read", "Glob", "Grep", "WebSearch"], String(mode));
    assert.deepEqual(f["--allowedTools"], ["WebSearch", ...T.KB_READ], String(mode));
    assert.deepEqual(f["--disallowedTools"], T.KB_YOLO, String(mode));
    for (const n of ["Bash", "WebFetch", "NotebookEdit", "Write", "Edit"]) assert.ok(!args.join(" ").includes(n), `${mode}: ${n}`);
    // Listed as allowed, these would reach any file on the computer.
    for (const n of ["Read", "Glob", "Grep"]) assert.ok(!f["--allowedTools"].includes(n), `${mode}: ${n}`);
  }
  assert.ok(!("--tools" in flags(T.claudeToolArgs("bypassPermissions"))));
});

test("Safe starts every provider as Prompt does", () => {
  // As acceptEdits an API provider wrote bin/kb without asking, and the plugin runs bin/kb.
  const { AthenaChatView } = chatView();
  for (const mode of ["default", "plan", "acceptEdits", "bypassPermissions"]) {
    const o = new AthenaChatView({ mode }, {})._securitySpawnOptions(Object.freeze({ permissionMode: mode, protectedMode: false }));
    const want = mode === "acceptEdits" ? "default" : mode;
    assert.deepEqual([o.permissionMode, o.security.permissionMode, o.security.protectedMode], [want, want, false], mode);
  }
  for (const kind of ["anthropic-api", "openai-api", "google-api"]) assert.match(T.describeMode("acceptEdits", kind), /^Asks before each edit and command/, kind);
});

test("what the chat says of a program that can't ask is true of Athena's modes", () => {
  const { AthenaChatView } = chatView();
  const said = (kind, ...modes) => {
    const view = new AthenaChatView({ mode: "default" }, {});
    view.messages = [];
    view.addSystemMessage = (text) => view.messages.push({ role: "system", text });
    for (const m of modes) view._sayIfItCantAsk(kind, { permissionMode: m, protectedMode: false });
    return view.messages.map((m) => m.text);
  };
  assert.deepEqual(said("gemini-cli", "default", "acceptEdits", "default").length, 1, "once, and the same in Prompt and Safe");
  assert.match(said("gemini-cli", "acceptEdits")[0], /only reads/);
  assert.match(said("gemini-cli", "bypassPermissions")[0], /edits files without asking/);
  assert.deepEqual(said("gemini-cli", "plan"), []);
  assert.deepEqual(said("codex-cli", "default"), ["Gryphon on codex-cli"]);
  assert.match(read("vendor/gryphon/packages/plugin/src/chat-view.ts"), /\n  _sayIfItCantAsk\(kind: string, security: /, "Gryphon calls it by this name");
});

test("Codex gets nothing that acts outside its sandbox, and a summary gets none of its tools", () => {
  const off = (args) => args.filter((a) => a !== "-c");
  for (const mode of ["default", "plan", "acceptEdits", undefined]) {
    const got = off(T.codexToolArgs(mode));
    for (const n of ["apps", "plugins", "browser_use", "computer_use"]) assert.ok(got.includes(`features.${n}=false`), `${mode} ${n}`);
    assert.ok(!got.includes("features.shell_tool=false"), "the chat still reads the vault");
    assert.ok(got.includes("web_search=cached"), "no live page: it reads any file on the computer");
  }
  assert.deepEqual(T.codexToolArgs("bypassPermissions"), []);
  const none = off(T.summaryOptions("m", "codex-cli").extraArgsByProvider["codex-cli"]);
  for (const s of ["features.shell_tool=false", "features.unified_exec=false", "features.apps=false", "web_search=disabled"]) assert.ok(none.includes(s), s);
  // `--disable <name>` stops a Codex that doesn't know the name; hooks are Gryphon's guard.
  for (const a of [...T.codexToolArgs("default"), ...T.CODEX_NO_TOOLS_ARGS]) assert.doesNotMatch(a, /^--|hooks/);
});

test("the texts say that Codex reads outside the vault", () => {
  for (const mode of ["default", "plan", "acceptEdits"]) assert.match(T.describeMode(mode, "codex-cli"), /any file on your computer/);
  assert.match(T.WELCOME_SECURITY, /Codex can read any file on your computer/);
  assert.match(read("README.md"), /Codex can read any file on your computer/);
});

test("every kb tool the server has is placed in exactly one group", () => {
  const server = [...read("server/athena/server.py").matchAll(/^\s+name="(kb_\w+)"/gm)].map((m) => `mcp__athena__${m[1]}`).sort();
  assert.ok(server.length >= 22, `found ${server.length}`);
  assert.deepEqual([...T.KB_READ, ...T.KB_YOLO].sort(), server);
  assert.deepEqual([...T.KB_READ].map((n) => n.replace("mcp__athena__kb_", "")), ["search", "query", "list", "stats", "trash", "reflect"], "a tool that writes, adds or queues is for YOLO");
  const table = read("docs/chat-modes.md");
  for (const n of server) assert.ok(table.includes(`| \`${n.replace("mcp__athena__", "")}\` |`), `${n} is not in docs/chat-modes.md`);
});

test("a summary call is read-only in every mode, YOLO included", () => {
  for (const kind of ["codex-cli", "gemini-cli", "antigravity-cli", "openai-api", "anthropic-api", "google-api", null, undefined]) {
    const o = T.summaryOptions("m", kind);
    assert.equal(o.permissionMode, "plan", String(kind));
    // Antigravity has no read-only mode: it must meet Gryphon's refusal, never "Protected Mode is off".
    if (!kind || kind === "antigravity-cli") assert.ok(!("security" in o), String(kind));
    else assert.deepEqual([o.security.permissionMode, o.security.protectedMode], ["plan", false], kind);
    assert.deepEqual(o.extraArgsByProvider["claude-code"], ["--tools", "", "--strict-mcp-config", "--setting-sources="], "a wrong guess of the kind still gives Claude no tools");
  }
  const claude = T.summaryOptions("m", "claude-code");
  assert.deepEqual([claude.permissionMode, claude.extraArgsByProvider["claude-code"]], ["default", ["--tools", "", "--strict-mcp-config", "--setting-sources="]]);
  assert.match(read("src/athena/synthesis.js"), /createProvider\(plugin, folder\.path, \{ \.\.\.summaryOptions\(/);
});

test("a summary isn't made with a program that can't be held to reading", async () => {
  assert.match(T.summaryRefusal("antigravity-cli"), /no mode that only reads[\s\S]*another AI provider/);
  for (const k of ["claude-code", "codex-cli", "gemini-cli", "openai-api", null]) assert.equal(T.summaryRefusal(k), null, String(k));
  const src = read("src/athena/synthesis.js");
  assert.ok(src.indexOf("summaryRefusal(kind)") > 0 && src.indexOf("summaryRefusal(kind)") < src.indexOf("createProvider(plugin, folder.path, { ...summaryOptions("), "asked before a provider is made");
});

test("the mode menu says what each program does in each mode", () => {
  for (const kind of ["claude-code", "codex-cli", "gemini-cli", "antigravity-cli"]) {
    for (const mode of MODES) {
      const text = T.describeMode(mode, kind);
      assert.ok(text, `${kind} ${mode}`);
      assert.doesNotMatch(text, /\b(asks|ask) (you )?(before|first)\b(?<!Nothing asks first)/i, `${kind} ${mode}: ${text}`);
    }
    assert.match(T.describeMode("bypassPermissions", kind), kind === "gemini-cli" ? /Edits files without asking\. Runs no commands/ : /Nothing asks first, dangerous commands included/);
  }
  for (const kind of ["claude-code", "codex-cli", "gemini-cli"]) assert.match(T.describeMode("acceptEdits", kind), /^Reads (and searches )?only in this version/, kind);
  for (const k of ["anthropic-api", "openai-api", "google-api", null, "toString"]) assert.equal(T.describeMode("default", k), null, "Gryphon's own text");
  assert.equal(T.describeMode("new mode", "claude-code"), null);
  assert.match(read("src/athena/plugin.js"), /describePermissionMode: describeMode,/);
});

test("every claude call Athena makes itself goes without tools", () => {
  const files = [...["src/athena", "scripts", "scripts/lib", "bin", "bin/lib", "server/athena"].flatMap((d) =>
    fs.readdirSync(path.join(ROOT, d), { withFileTypes: true }).filter((e) => e.isFile() && !/legacy|\.(md|json|sh|txt)$/.test(e.name)).map((e) => `${d}/${e.name}`))];
  let calls = 0;
  for (const f of files) {
    const lines = read(f).split("\n");
    lines.forEach((l, i) => {
      if (/^\s*(#|\/\/|\*)/.test(l)) return;
      // `"-p"` / `'-p'` in an argument list next to a claude binary
      if (!/["']-p["'],/.test(l) || !/claude|spawn\(bin|spawnArgs|fullPrompt/i.test(lines.slice(Math.max(0, i - 2), i + 1).join("\n"))) return;
      const near = lines.slice(i, i + 4).join("\n");
      if (/add_argument|ps"/.test(near)) return;
      calls++;
      assert.match(near, /NO_TOOLS/, `${f}:${i + 1}: a claude call with its tools on`);
    });
  }
  // The model comparison tool isn't in the public copy. Not named by its path here: the export
  // takes a path in a shipped file for something that file needs.
  const dev = files.some((f) => /model-ab-run/.test(f));
  assert.ok(calls >= (dev ? 6 : 5), `found ${calls}`);
  assert.match(read("bin/lib/model_runner.py"), /NO_TOOLS = \("--tools", "", "--strict-mcp-config", "--setting-sources="\)/);
});

test("the chat asks for the tools of the mode it is in now, for Claude Code only", () => {
  const { AthenaChatView } = chatView();
  const view = new AthenaChatView({ mode: "bypassPermissions" }, { extraProcessArgsByProvider: { "claude-code": ["--disable-slash-commands", "--append-system-prompt", "RULES"] } });
  for (const mode of [...MODES].reverse()) {
    view.mode = mode;
    const got = view.extraProcessArgsByProvider;
    assert.deepEqual(Object.keys(got), ["claude-code", "codex-cli"]);
    assert.deepEqual(got["codex-cli"], T.codexToolArgs(mode), mode);
    const args = got["claude-code"];
    assert.deepEqual(args.slice(-T.claudeToolArgs(mode).length), T.claudeToolArgs(mode), mode);
    const told = args[args.indexOf("--append-system-prompt") + 1];
    assert.ok(told.startsWith("RULES"));
    assert.equal(told === "RULES", mode === "bypassPermissions", mode);
  }
  view._effectiveSecurity = () => { throw new Error("x"); };
  assert.deepEqual(view.extraProcessArgsByProvider["claude-code"].slice(-T.claudeToolArgs("default").length), T.claudeToolArgs("default"), "unknown mode: the least");
});

test("nothing Athena shows or tells the model promises a question it can't ask", () => {
  for (const mode of ["default", "plan", "acceptEdits"]) assert.match(T.modeNote(mode), /can't ask the user to approve/);
  for (const text of [T.WELCOME_SECURITY, ...MODES.map(T.modeNote)]) {
    if (/YOLO/.test(text)) assert.match(text, /nothing asks first, dangerous commands included/, "YOLO is never named without its cost");
    assert.doesNotMatch(text, /always (prompt|ask)/i);
  }
  for (const f of ["src/athena/athena-chat-view.js", "src/athena/plugin.js", "README.md", "docs/announcements/1.10.0.md"])
    assert.doesNotMatch(read(f), /even in YOLO|always (prompt|ask)/i, f);
  assert.match(read("src/athena/athena-chat-view.js"), /text: WELCOME_SECURITY/);
});
