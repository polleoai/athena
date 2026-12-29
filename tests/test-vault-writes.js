/**
 * test-vault-writes.js — node --test
 *
 * The plugin and capture-deep never write outside the vault (security review of 1.10.0,
 * S3; the Python side is tests/test_vault_writes.py), and every Chromium launch keeps
 * the browser's sandbox (Security Rule 12): Playwright adds --no-sandbox unless told not to.
 *
 * prebook-scans: src/ scripts/
 */
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const safe = require(path.join(ROOT, "scripts", "lib", "safe-write.js"));
const { SANDBOX, sandboxHelp } = require(path.join(ROOT, "scripts", "lib", "browser-sandbox.js"));

function world(t) {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-writes-")));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const kb = path.join(base, "vault"), out = path.join(base, "outside");
  fs.mkdirSync(path.join(kb, "wiki"), { recursive: true });
  fs.mkdirSync(path.join(out, "folder"), { recursive: true });
  const victim = path.join(out, "victim.txt");
  fs.writeFileSync(victim, "untouched");
  return { base, kb, out, victim, a: path.join(kb, "wiki", "A.md") };
}
const ls = (d) => fs.readdirSync(d, { recursive: true }).sort().join("\n");
const refused = (fn) => assert.throws(fn, (e) => e.unsafePath === true && e.code === "EPERM");

test("a target that is a link out is refused, there or not", (t) => {
  const w = world(t);
  for (const to of [w.victim, path.join(w.out, "new.txt")]) {
    fs.rmSync(w.a, { force: true });
    fs.symlinkSync(to, w.a);
    refused(() => safe.writeText(w.kb, w.a, "x"));
  }
  assert.equal(fs.readFileSync(w.victim, "utf8"), "untouched");
  assert.equal(ls(w.out), "folder\nvictim.txt");
});

test("a folder that is a link out is refused", (t) => {
  const w = world(t);
  const sub = path.join(w.kb, "wiki", "sub");
  fs.symlinkSync(path.join(w.out, "folder"), sub);
  refused(() => safe.writeText(w.kb, path.join(sub, "A.md"), "x"));
  refused(() => safe.mkdir(w.kb, path.join(sub, "deeper")));
  fs.writeFileSync(w.a, "a");
  refused(() => safe.rename(w.kb, w.a, path.join(sub, "A.md")));
  refused(() => safe.rename(w.kb, w.victim, path.join(w.kb, "wiki", "V.md"))); // a move deletes the file where it was
  refused(() => safe.writeText(w.kb, path.join(w.kb, "..", "outside", "x.md"), "x"));
  refused(() => safe.writeText(w.kb, path.join(w.base, "vault-2", "x.md"), "x"));
  assert.equal(ls(w.out), "folder\nvictim.txt");
});

test("a hard link is replaced; a link inside the vault is followed; a rename replaces a link", (t) => {
  const w = world(t);
  fs.linkSync(w.victim, w.a);
  safe.writeText(w.kb, w.a, "new");
  assert.equal(fs.readFileSync(w.a, "utf8"), "new");
  const real = path.join(w.kb, "real.md"), link = path.join(w.kb, "wiki", "L.md");
  fs.writeFileSync(real, "old");
  fs.symlinkSync(real, link);
  safe.writeText(w.kb, link, "via");
  assert.equal(fs.readFileSync(real, "utf8"), "via");
  const d = path.join(w.kb, "wiki", "D.md");
  fs.symlinkSync(w.victim, d);
  safe.rename(w.kb, w.a, d);
  assert.equal(fs.lstatSync(d).isSymbolicLink(), false);
  safe.mkdir(w.kb, path.join(w.kb, "raw", "x", "y"));
  assert.ok(fs.existsSync(path.join(w.kb, "raw", "x", "y")));
  assert.equal(fs.readFileSync(w.victim, "utf8"), "untouched");
});

test("the plugin's digest writer refuses a page that is a link out", (t) => {
  const w = world(t);
  const page = "---\ntitle: \"A\"\nsummary: \"old\"\n---\n# A\n\n**Source:** x\n\n**Local Copy:** y\n\nbody\n\n## Connections\n";
  const outPage = path.join(w.out, "folder", "A.md");
  fs.writeFileSync(outPage, page);
  fs.symlinkSync(outPage, w.a);
  const { updateWikiDigest } = require(path.join(ROOT, "src", "athena", "synthesis-wiki-update.js"));
  refused(() => updateWikiDigest(w.a, "new summary", "## Key Findings\n\nnew", { vaultRoot: w.kb }));
  assert.equal(fs.readFileSync(outPage, "utf8"), page);
});

// ── source tests ─────────────────────────────────────────────────────────────
const WRITE = /\bfs\w*\.(?:promises\.)?(?:write|append|copy|rename|symlink|link|mkdir|cp|truncate|createWriteStream)\w*\s*\(|\bvault\.(?:create|modify|append|process|createFolder|rename|copy)\w*\s*\(|\badapter\.(?:write|append|process|mkdir|rename|copy)\w*\s*\(/;
const files = fs.readdirSync(path.join(ROOT, "src", "athena")).filter((f) => f.endsWith(".js")).map((f) => `src/athena/${f}`)
  .concat(["scripts/capture-deep.js", "scripts/lib/deep-clip.js", "scripts/lib/browser-extract.js", "scripts/lib/note-safety.js", "scripts/lib/url-guard.js"]);

function unsafeWrites(src) {
  const lines = src.split("\n");
  return lines.flatMap((l, i) => (WRITE.test(l.replace(/^\s*(\/\/|\*).*/, "")) &&
    !/vault-write-ok: \S/.test(l) && !/^\s*\/\/ vault-write-ok: \S/.test(lines[i - 1] || "")) ? [i + 1] : []);
}

test("a note Obsidian writes for the plugin is checked first: a link out is refused", async (t) => {
  const w = world(t);
  const calls = [];
  const app = { vault: { adapter: { basePath: w.kb }, create: async (...a) => calls.push(["create", ...a]), modify: async (...a) => calls.push(["modify", ...a]) } };
  fs.mkdirSync(path.join(w.kb, "inbox"));
  fs.symlinkSync(w.victim, path.join(w.kb, "inbox", "Add URLs.md"));
  await assert.rejects(safe.vaultModify(app, { path: "inbox/Add URLs.md" }, "x"), /outside the vault/);
  fs.rmSync(path.join(w.kb, "inbox"), { recursive: true });
  fs.symlinkSync(path.join(w.out, "folder"), path.join(w.kb, "inbox"));
  await assert.rejects(safe.vaultCreate(app, "inbox/Add URLs.md", "x"), /outside the vault/);
  assert.deepEqual(calls, []);
  await safe.vaultCreate(app, "wiki/New.md", "x");
  await safe.vaultModify(app, { path: "wiki/New.md" }, "y");
  assert.deepEqual(calls.map((c) => c[0]), ["create", "modify"]);
});

test("a page's raw_path outside raw/ is never read into a prompt", (t) => {
  const w = world(t);
  const { getRawBody } = require(path.join(ROOT, "src/athena/synthesis-wiki-update.js"));
  fs.mkdirSync(path.join(w.kb, "raw"));
  fs.writeFileSync(path.join(w.kb, "raw", "ok.md"), "the saved source");
  fs.symlinkSync(w.victim, path.join(w.kb, "raw", "link.md"));
  const page = path.join(w.kb, "wiki", "P.md");
  fs.writeFileSync(page, "---\ntitle: P\n---\nthe page itself\n");
  assert.match(getRawBody(page, { raw_path: "raw/ok.md" }, w.kb), /the saved source/);
  for (const raw of ["../outside/victim.txt", "raw/../../outside/victim.txt", "raw/link.md", "wiki/P.md/../../../outside/victim.txt"])
    assert.doesNotMatch(String(getRawBody(page, { raw_path: raw }, w.kb)), /untouched/, raw);
});

test("the plugin reads the vault through one reader, which follows no link out", async (t) => {
  const w = world(t);
  fs.symlinkSync(w.victim, path.join(w.kb, "wiki", "Out.md"));
  fs.symlinkSync(w.out, path.join(w.kb, "linked"));
  fs.writeFileSync(w.a, "in the vault");
  assert.equal(safe.readText(w.kb, "wiki/A.md"), "in the vault");
  assert.equal(safe.readText(w.kb, w.a), "in the vault");
  for (const p of ["wiki/Out.md", "linked/victim.txt", "../outside/victim.txt", w.victim]) assert.throws(() => safe.readText(w.kb, p), /outside the vault/, p);

  const READ = /\bfs\w*\.(?:promises\.)?(?:readFile|createReadStream|openSync|open)\w*\s*\(|\)\.readFile\w*\(|\bvault\.(?:read|cachedRead|readBinary)\s*\(|\badapter\.read\w*\s*\(/;
  const direct = (src) => src.split("\n").flatMap((l, i) => (READ.test(l.replace(/^\s*(\/\/|\*).*/, "")) && !/vault-read-ok: \S/.test(l) ? [i + 1] : []));
  for (const l of ['fs.readFileSync(p, "utf8")', "require(\"fs\").readFileSync(p)", "await this.app.vault.read(file)", "vault.adapter.read(p)", "fsp.readFile(p)"]) assert.equal(direct(l).length, 1, l);
  const bad = fs.readdirSync(path.join(ROOT, "src/athena")).filter((f) => f.endsWith(".js")).flatMap((f) => direct(fs.readFileSync(path.join(ROOT, "src/athena", f), "utf8")).map((n) => `${f}:${n}`));
  assert.deepEqual(bad, []);

  // The callers: no page, no config and no prompt from outside.
  const { readLlmConfig } = require(path.join(ROOT, "src/athena/model-runner.js"));
  assert.equal(readLlmConfig(w.kb).error, null, "a vault without a config is a plain vault");
  fs.mkdirSync(path.join(w.kb, ".athena"));
  fs.writeFileSync(path.join(w.out, "c.json"), "{}");
  fs.symlinkSync(path.join(w.out, "c.json"), path.join(w.kb, ".athena", "config.json"));
  assert.match(readLlmConfig(w.kb).error, /outside the vault/, "it could hide the untrusted-content profile");
  const { getRawBody } = require(path.join(ROOT, "src/athena/synthesis-wiki-update.js"));
  assert.throws(() => getRawBody(path.join(w.kb, "wiki", "Out.md"), {}, w.kb), /outside the vault/);
});

test("every write in the plugin and capture-deep goes through safe-write.js", () => {
  assert.ok(files.length > 20);
  const bad = files.flatMap((f) => unsafeWrites(fs.readFileSync(path.join(ROOT, f), "utf8")).map((n) => `${f}:${n}`));
  assert.deepEqual(bad, []);
  for (const l of ["fs.writeFileSync(p, x)", "await fs.promises.writeFile(p, x)", "fs.renameSync(a, b)", "fs.mkdirSync(d)", "fsp.appendFile(p, x)", "await this.app.vault.modify(f, x)", "vault.adapter.write(p, x)"])
    assert.equal(unsafeWrites(l).length, 1, l);
  for (const l of ["// fs.writeFileSync(p, x)", "safeWrite.writeText(r, p, x)", "fs.writeFileSync(p, x) // vault-write-ok: temp"])
    assert.equal(unsafeWrites(l).length, 0, l);
});

test("every Chromium launch turns the sandbox on, and nothing passes --no-sandbox", () => {
  assert.deepEqual({ ...SANDBOX }, { chromiumSandbox: true });
  const dir = (d) => fs.readdirSync(path.join(ROOT, d), { withFileTypes: true }).filter((e) => e.isFile() && /\.(js|mjs|py)$/.test(e.name)).map((e) => `${d}/${e.name}`);
  let launches = 0;
  for (const f of [...dir("scripts"), ...dir("scripts/lib"), ...dir("src/athena"), ...dir("bin/lib"), ...dir("server/athena"), ...dir("tests"), ...dir("scripts/vm-tests"), ...dir("scripts/vm-tests/specs")]) {
    if (f === "tests/test-vault-writes.js") continue;
    const src = fs.readFileSync(path.join(ROOT, f), "utf8");
    for (const m of src.matchAll(/chromium\.(launch\w*)\(([\s\S]*?)\)/g)) {
      if (/^\s*(\/\/|\*)/.test(src.slice(src.lastIndexOf("\n", m.index) + 1, m.index))) continue;
      launches++;
      assert.match(m[2], /\.\.\.SANDBOX|chromiumSandbox: true|chromium_sandbox=True/, `${f}: ${m[0].slice(0, 80)}`);
    }
    // Tests and specs look for the switch; nothing else may hold it.
    if (!/^tests\/|\/specs\//.test(f)) assert.doesNotMatch(src.replace(/^\s*(\/\/|\*|#).*$/gm, "").replace(/Never pass \\?`--no-sandbox\\?`/g, "").replace(/without --no-sandbox/g, ""), /--no-sandbox/, f);
  }
  assert.ok(launches >= 3, `found ${launches}`);
});

// What Playwright 1.58 to 1.60 throws: it replaces Chromium's own message with this box.
const PW_SANDBOX_ERROR = [
  "browserType.launchPersistentContext: Target page, context or browser has been closed", "Browser logs:", "",
  "Chromium sandboxing failed!", "================================", "To avoid the sandboxing issue, do either of the following:",
  "  - (preferred): Configure your environment to support sandboxing",
  "  - (alternative): Launch Chromium without sandbox using 'chromiumSandbox: false' option", "================================", ""].join("\n");

test("a sandbox that can't start says what to do, and never to go without it", () => {
  const chromium = new Error("Failed to launch: [1:1:FATAL:zygote_host_impl_linux.cc(145)] No usable sandbox!");
  for (const err of [new Error(PW_SANDBOX_ERROR), chromium]) {
    assert.match(sandboxHelp(err, "linux", 1000), /was not opened[\s\S]*this one browser[\s\S]*documentation\.ubuntu\.com[\s\S]*Web Clipper/);
    assert.match(sandboxHelp(err, "linux", 0), /root[\s\S]*container/);
    assert.match(sandboxHelp(err, "darwin", 501), /was not opened/);
    for (const [p, uid] of [["linux", 1000], ["linux", 0], ["darwin", 501], ["win32", null]])
      assert.doesNotMatch(sandboxHelp(err, p, uid), /--no-sandbox|chromiumSandbox|sysctl|sudo|apparmor_restrict/i);
  }
  assert.equal(sandboxHelp(new Error("net::ERR_NAME_NOT_RESOLVED"), "linux", 1000), null);
});

test("a launch the sandbox stops: a non-zero exit, one attempt, the vault and the X session untouched", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sandbox-stop-"));
  try {
    const [home, vault, log, hook] = ["home", "vault", "launches.jsonl", "hook.js"].map((n) => path.join(dir, n));
    fs.mkdirSync(path.join(home, ".athena", "playwright-userdata"), { recursive: true });
    for (const d of ["wiki", "raw", "clippings", ".athena"]) fs.mkdirSync(path.join(vault, d), { recursive: true });
    fs.writeFileSync(path.join(vault, "index.md"), "# Index\n");
    // The real scripts, with only the browser library swapped: any launch fails as Playwright's does.
    fs.writeFileSync(hook, `
      const M = require("module"), fs = require("fs"), real = M._load;
      const fail = (how) => async (_d, o) => { fs.appendFileSync(${JSON.stringify(log)}, JSON.stringify({ how, options: how === "launch" ? _d : o }) + "\\n"); throw new Error(${JSON.stringify(PW_SANDBOX_ERROR)}); };
      const chromium = { use() {}, launch: fail("launch"), launchPersistentContext: fail("persistent"), connectOverCDP: fail("cdp") };
      M._load = (id, ...r) => id === "playwright" || id === "playwright-extra" ? { chromium } : id === "puppeteer-extra-plugin-stealth" ? () => ({}) : real(id, ...r);
      require("dns").promises.lookup = async (_h, o) => (o && o.all ? [{ address: "93.184.216.34", family: 4 }] : { address: "93.184.216.34", family: 4 });
    `);
    const tree = (d) => fs.readdirSync(d, { recursive: true }).sort().map((f) => [f, fs.statSync(path.join(d, f)).isFile() ? fs.readFileSync(path.join(d, f), "utf8") : null]);
    const run = (args, env = {}) => {
      fs.rmSync(log, { force: true });
      const r = spawnSync(process.execPath, ["-r", hook, ...args], { cwd: vault, encoding: "utf8", timeout: 20000,
        env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, KB_ROOT: vault, ...env } });
      return { ...r, launches: fs.existsSync(log) ? fs.readFileSync(log, "utf8").trim().split("\n").map((l) => JSON.parse(l)) : [] };
    };
    const marker = path.join(home, ".athena/playwright-userdata/.athena-x-auth-confirmed");
    const cases = [
      ["the X session import", ["scripts/x-cookie-import.js"], { X_AUTH_TOKEN: "made-up-token", X_CT0: "made-up-ct0" }, false],
      ["an X Article", ["scripts/capture-deep.js", "https://x.com/i/article/1"], {}, true],
      ["a LinkedIn post", ["scripts/capture-deep.js", "https://www.linkedin.com/posts/a_b-activity-1"], {}, false],
    ];
    for (const [name, [script, ...rest], env, session] of cases) {
      fs.rmSync(marker, { force: true });
      if (session) fs.writeFileSync(marker, "x");
      const before = tree(vault);
      const r = run([path.join(ROOT, script), ...rest], env);
      const out = r.stdout + r.stderr;
      assert.equal(r.status, 1, `${name}: ${out}`);
      assert.match(r.stderr, /sandbox can't start on this computer, so the page was not opened/, name);
      assert.doesNotMatch(out, /chromiumSandbox|--no-sandbox|made-up/, name);
      assert.equal(r.stdout, "", `${name}: no clip path`);
      assert.deepEqual(r.launches.map((l) => [l.how, l.options.chromiumSandbox]), [["persistent", true]], `${name}: one attempt, sandbox on`);
      assert.deepEqual(tree(vault), before, name);
      assert.equal(fs.existsSync(marker), session, `${name}: no X session is marked as imported`);
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("a note is judged as it is written, and so is a file that becomes a note", (t) => {
  const { kb, a } = world(t);
  const ZW = "\u200b", bad = "<%+ run7431() %> `$= run7431` <iframe src=run7431></iframe> ![[run7431]]", own = "`= this.mine` ![[Mine]]\n";
  const plain = (p) => { const s = fs.readFileSync(p, "utf8"); return s.replaceAll(ZW, "") === bad && !/<%|`\$=|<iframe|!\[\[/.test(s); };
  safe.writeText(kb, a, bad);
  assert.ok(plain(a), "a new note");
  fs.writeFileSync(a, own);
  safe.writeText(kb, a, own + bad);
  assert.ok(fs.readFileSync(a, "utf8").startsWith(own), "the user's own stays");
  assert.equal(fs.readFileSync(a, "utf8").replaceAll(ZW, ""), own + bad);
  fs.mkdirSync(path.join(kb, ".athena"));
  const hidden = path.join(kb, ".athena", "a.md"), b = path.join(kb, "wiki", "B.md");
  safe.writeText(kb, hidden, bad);
  assert.equal(fs.readFileSync(hidden, "utf8"), bad, "nobody sees a hidden folder");
  safe.rename(kb, hidden, b);
  assert.ok(plain(b) && !fs.existsSync(hidden), "out of a hidden folder");
  fs.writeFileSync(b, own);
  safe.rename(kb, b, hidden);
  assert.equal(fs.readFileSync(hidden, "utf8"), own, "into one: as it is");
});
