/**
 * test-recapture-snapshot.js — node --test
 *
 * athena-17 (2026-11-29). The plugin overwrote raws with no backup in three
 * places: the content-update branch of ingest (a longer copy of a page already
 * in the KB replaced its raw), the capture writes when the same source had
 * been captured before (the raw on disk was reused and rewritten), and the
 * stub clean-up, which unlinked any existing raw under 600 bytes. The user's
 * choice (11-29): a fresh capture may replace a raw, but only after the old
 * bytes are in .kb-trash, so `kb undo` brings them back.
 *
 * Now every such write goes through bin/lib/raw_guard.py (the helper the
 * Python writers use). plugin.js imports Obsidian, so the methods are lifted
 * by brace-matching, as tests/test-find-duplicate-dead-page.js does.
 * ATHENA_PLUGIN_SRC runs it against an older plugin.js to watch it fail.
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn, spawnSync } = require("child_process");

const REPO = path.resolve(__dirname, "..");
const SRC = process.env.ATHENA_PLUGIN_SRC || path.join(REPO, "src/athena/plugin.js");
const PY = process.env.ATHENA_PYTHON || "python3";

function liftMethod(src, signature) {
  const at = src.indexOf(`\n  ${signature} {`);
  if (at < 0) return null;
  let i = src.indexOf("{", at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === "{") depth++;
    else if (src[j] === "}" && --depth === 0) return src.slice(at + 1, j + 1);
  }
  throw new Error(`unbalanced braces in ${signature}`);
}

const note = require(path.join(__dirname, "..", "scripts/lib/note-safety"));

function buildPlugin(vault) {
  const src = fs.readFileSync(SRC, "utf8");
  const sigs = ["_recaptureRaw(rawRelPath, text, url)", "async _writeCaptureRaw(absPath, text, url, written)",
    "_rawGuard(req)"];
  const methods = sigs.map((s) => liftMethod(src, s));
  assert.ok(methods.every(Boolean), "plugin.js has _recaptureRaw, _writeCaptureRaw and _rawGuard");
  const Klass = new Function("safeWrite", "fs", "path", "spawn", "resolvePythonScript", "pythonCmd", "buildEnhancedPath",
    "defuse", "dataviewNames",  // the plugin's own rule for captured text
    "_pythonFailed",  // #188: a failed run reports to the resolver; nothing to drop here
    `return class { ${methods.join("\n")} }`)(
    require(path.join(__dirname, "..", "scripts/lib/safe-write")), fs, path, spawn, (_p, rel) => path.join(vault, rel), () => PY, () => process.env.PATH, note.defuse, note.dataviewNames, () => null);
  const plugin = new Klass();
  plugin.app = { vault: { adapter: { basePath: vault } } };
  return plugin;
}

function makeVault() {
  const v = fs.mkdtempSync(path.join(os.tmpdir(), "athena-recapture-"));
  fs.cpSync(path.join(REPO, "bin"), path.join(v, "bin"), { recursive: true,
    filter: (p) => !p.includes("__pycache__") });
  for (const d of ["raw/webpages/artifacts", "wiki/format/webpages", ".athena", "inbox"]) {
    fs.mkdirSync(path.join(v, d), { recursive: true });
  }
  fs.writeFileSync(path.join(v, "CLAUDE.md"), "# vault\n");
  fs.writeFileSync(path.join(v, "RULES.md"), "# RULES\n");
  return v;
}

const sha = (p) => crypto.createHash("sha256").update(fs.readFileSync(p)).digest("hex");
const batches = (v) => (fs.existsSync(path.join(v, ".kb-trash")) ? fs.readdirSync(path.join(v, ".kb-trash")) : []);
function undo(v) {
  const r = spawnSync(PY, [path.join(v, "bin/kb"), "undo", "--yes"], { cwd: v, encoding: "utf8",
    env: { ...process.env, HOME: v, KB_ROOT: v }, timeout: 120000 });
  assert.equal(r.status, 0, (r.stdout || "") + (r.stderr || ""));
}

const OLD = '---\ntitle: "Old"\nsource: "https://example.com/a"\n---\n\n# Old\n\nThe first capture, kept by the user.\n\n```dataviewjs\ndv.paragraph("old")\n```\n';
const NEW = '---\ntitle: "New"\nsource: "https://example.com/a"\n---\n\n# New\n\nA longer fresh capture of the same source, with more text.\n\n```dataviewjs\ndv.paragraph("new")\n```\n';
// What the plugin saves of NEW and OLD: Dataview runs nothing in it. An old raw itself is never rewritten.
const SAVED = note.defuse(NEW), SAVED_OLD = note.defuse(OLD);

test("the samples would run in Dataview, and what is saved wouldn't", () => {
  assert.match(NEW, /^```dataviewjs$/m);
  assert.doesNotMatch(SAVED, /^```dataviewjs$/m);
  assert.notEqual(SAVED_OLD, OLD);
});

test("a capture over a raw that was already on disk snapshots it first; kb undo brings the bytes back", async () => {
  const v = makeVault();
  try {
    const raw = path.join(v, "raw/webpages/artifacts/a.md");
    fs.writeFileSync(raw, OLD);
    const before = sha(raw);
    await buildPlugin(v)._writeCaptureRaw(raw, NEW, "https://example.com/a", new Set());
    assert.equal(fs.readFileSync(raw, "utf8"), SAVED);
    assert.ok(batches(v).some((b) => b.endsWith("recapture")), `a recapture batch: ${batches(v)}`);
    undo(v);
    assert.equal(sha(raw), before, "kb undo restored the old raw byte for byte");
  } finally { fs.rmSync(v, { recursive: true, force: true }); }
});

test("the content-update path (_recaptureRaw) snapshots before it writes", async () => {
  const v = makeVault();
  try {
    const raw = path.join(v, "raw/webpages/artifacts/a.md");
    fs.writeFileSync(raw, OLD);
    const before = sha(raw);
    const r = await buildPlugin(v)._recaptureRaw("raw/webpages/artifacts/a.md", NEW, "https://example.com/a");
    assert.equal(r && r.status, "written", JSON.stringify(r));
    assert.equal(fs.readFileSync(raw, "utf8"), SAVED, "this way in is defused too");
    undo(v);
    assert.equal(sha(raw), before);
  } finally { fs.rmSync(v, { recursive: true, force: true }); }
});

test("a new raw, or one this capture already wrote, is written with no batch", async () => {
  const v = makeVault();
  try {
    const plugin = buildPlugin(v), written = new Set();
    const raw = path.join(v, "raw/webpages/artifacts/fresh.md");
    await plugin._writeCaptureRaw(raw, OLD, "https://example.com/f", written);
    await plugin._writeCaptureRaw(raw, NEW, "https://example.com/f", written);
    assert.equal(fs.readFileSync(raw, "utf8"), SAVED);
    assert.deepEqual(batches(v), [], "no snapshot of the capture's own writes");
  } finally { fs.rmSync(v, { recursive: true, force: true }); }
});

test("when the backup can't be made nothing is overwritten, and the refusal is marked", async () => {
  const v = makeVault();
  try {
    const outside = path.join(v, "wiki/format/webpages/Not a raw.md");
    fs.writeFileSync(outside, OLD);
    await assert.rejects(buildPlugin(v)._writeCaptureRaw(outside, NEW, "u", new Set()),
      (e) => e.athenaRawGuard === true);
    assert.equal(fs.readFileSync(outside, "utf8"), OLD);
  } finally { fs.rmSync(v, { recursive: true, force: true }); }
});

test("a stub raw goes to .kb-trash, not unlink; kb undo brings it back", async () => {
  const v = makeVault();
  try {
    const raw = path.join(v, "raw/webpages/artifacts/stub.md");
    fs.writeFileSync(raw, "---\ntitle: \"Stub\"\n---\n\nx\n");
    const before = sha(raw);
    const r = await buildPlugin(v)._rawGuard({ deletes: ["raw/webpages/artifacts/stub.md"], operation: "recapture" });
    assert.equal(r && r.status, "written", JSON.stringify(r));
    assert.ok(!fs.existsSync(raw));
    undo(v);
    assert.equal(sha(raw), before);
  } finally { fs.rmSync(v, { recursive: true, force: true }); }
});

test("ingest writes no raw directly: every raw write and delete goes through the guard", () => {
  const src = fs.readFileSync(SRC, "utf8");
  const body = liftMethod(src, "async _ingestContent(opts)") || liftMethod(src, "async ingestContent(opts)");
  assert.ok(body, "the ingest method");
  assert.doesNotMatch(body, /fs\.writeFileSync\((rawFilePath|path\.join\(vaultPath, existingRawPath\))/);
  assert.doesNotMatch(body, /fs\.unlinkSync\(rawFilePath\)/);
});

test("a source the plugin saves is judged last, whatever its own step left", async (t) => {
  const v = makeVault(), real = note.settle;
  t.after(() => { note.settle = real; fs.rmSync(v, { recursive: true, force: true }); });
  note.settle = (text, was) => `${text}judged, was: ${was.length}`;
  const p = path.join(v, "raw/webpages/artifacts/new.md");
  await buildPlugin(v)._writeCaptureRaw(p, NEW, "https://example.com/a", new Set());
  assert.equal(fs.readFileSync(p, "utf8"), SAVED + "judged, was: 0");
});
