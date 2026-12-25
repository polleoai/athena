"use strict";
// #254: Athena's LLM steps run through one model runner with two backends,
// the claude CLI (today's behaviour, the default) and a local
// OpenAI-compatible endpoint (llama-server and the like) on loopback only.
// One per-vault config, .athena/config.json `llm`, chooses the backend;
// `profile: "untrusted-content"` forces the local backend and never spawns
// claude. The local backend sends plain chat completions: no tools, no
// functions, no key.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");
const { loopbackUrl, readLlmConfig, createRunner, pageModelLabel, chatRefusal } = require("../src/athena/model-runner");
const { processWithSchema } = require("../src/athena/process-content");

const GOOD = { title: "X — agents", summary: "Two sentences. Really.", tags: ["llm"], related: [], body: "## Body" };
const quiet = { warn: () => {} };

function vault(config) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "athena-runner-"));
  if (config !== undefined) {
    fs.mkdirSync(path.join(root, ".athena"));
    fs.writeFileSync(path.join(root, ".athena", "config.json"),
      typeof config === "string" ? config : JSON.stringify(config));
  }
  return root;
}

// A loopback stand-in for llama-server: records each request, answers with `reply(body)`.
function stub(reply) {
  return new Promise((resolve) => {
    const seen = [];
    const srv = http.createServer((req, res) => {
      let data = "";
      req.on("data", (c) => { data += c; });
      req.on("end", () => {
        let body = null;
        try { body = JSON.parse(data); } catch {}
        seen.push({ method: req.method, url: req.url, headers: req.headers, body });
        const r = reply(body);
        if (r === "hang") return; // never answers
        res.writeHead(r.status || 200, { "Content-Type": "application/json" });
        res.end(typeof r.json === "string" ? r.json : JSON.stringify(r.json));
      });
    });
    srv.listen(0, "127.0.0.1", () => resolve({ srv, seen, base: `http://127.0.0.1:${srv.address().port}/v1` }));
  });
}
const chat = (content) => ({ json: { choices: [{ message: { role: "assistant", content } }] } });

function claudeSpy(reply = JSON.stringify(GOOD)) {
  const calls = [];
  return { calls, spawnClaude: async (prompt) => { calls.push(prompt); return reply; } };
}

// ── loopback check ────────────────────────────────────────────────────────

test("loopback base URLs are accepted, and localhost connects to 127.0.0.1 without a lookup", () => {
  for (const [u, host] of [
    ["http://127.0.0.1:11540/v1", "127.0.0.1"],
    ["http://127.8.9.10:80/v1", "127.8.9.10"],
    ["http://[::1]:8080/v1", "::1"],
    ["http://localhost:11540/v1", "127.0.0.1"],
    ["https://127.0.0.1/v1", "127.0.0.1"],
  ]) {
    const r = loopbackUrl(u);
    assert.equal(r.ok, true, `${u}: ${r.reason}`);
    assert.equal(r.host, host, u);
  }
});

test("anything that isn't plainly loopback is refused, with a reason", () => {
  for (const u of [
    "http://10.0.0.5:11540/v1", "http://192.168.1.2/v1", "http://0.0.0.0:11540/v1",
    "http://example.com/v1", "http://127.0.0.1.nip.io/v1", "http://localhost.evil.test/v1",
    "http://[::ffff:7f00:1]/v1", "http://user:pw@127.0.0.1/v1", "file:///etc/passwd",
    "http://\u0661\u0662\u0667.0.0.1/v1",
    "ftp://127.0.0.1/", "", "not a url", "http://[::2]/v1", null, 42,
  ]) {
    const r = loopbackUrl(u);
    assert.equal(r.ok, false, String(u));
    assert.ok(r.reason && r.reason.length > 5, String(u));
  }
});

// ── config ────────────────────────────────────────────────────────────────

test("no config file, or one without llm, means the claude CLI (today's behaviour)", () => {
  assert.deepEqual(readLlmConfig(vault()), { backend: "claude-cli", baseUrl: null, model: null, profile: null, error: null });
  assert.equal(readLlmConfig(vault({ clippings: { enabled: true } })).backend, "claude-cli");
});

test("a local backend is read with its base URL and model", () => {
  const c = readLlmConfig(vault({ llm: { backend: "local", base_url: "http://127.0.0.1:11540/v1", model: "qwen" } }));
  assert.deepEqual(c, { backend: "local", baseUrl: "http://127.0.0.1:11540/v1", model: "qwen", profile: null, error: null });
});

test("an unreadable config, an unknown backend or an unknown profile is an error, so the runner refuses", () => {
  for (const cfg of ["{not json", "[]", { llm: { backend: "openai" } }, { llm: "x" },
    { profile: "untrusted_content" }, { profile: "Untrusted-Content" }, { profile: "" }]) {
    const c = readLlmConfig(vault(cfg));
    assert.ok(c.error, JSON.stringify(cfg));
    const spy = claudeSpy();
    assert.equal(createRunner(c, spy).backend, "refused", JSON.stringify(cfg));
  }
  const c = readLlmConfig(vault({ profile: "untrusted-content", llm: { backend: "claude-cli" } }));
  assert.equal(c.profile, "untrusted-content");
  assert.equal(c.error, null);
  assert.equal(createRunner(c, claudeSpy()).backend, "refused");
});

test("the old provider-only config (kb config set llm claude|ollama) still means the claude CLI", () => {
  assert.equal(readLlmConfig(vault({ llm: { provider: "ollama" } })).backend, "claude-cli");
  assert.equal(readLlmConfig(vault({ llm: { provider: "claude", api_key: "x" } })).backend, "claude-cli");
});

// ── the runner ────────────────────────────────────────────────────────────

test("the default runner spawns the claude CLI with the prompt, unchanged", async () => {
  const spy = claudeSpy("REPLY");
  const r = createRunner(readLlmConfig(vault()), spy);
  assert.equal(r.backend, "claude-cli");
  assert.equal(await r.runOnce("P"), "REPLY");
  assert.deepEqual(spy.calls, ["P"]);
});

test("the local runner posts plain chat completions to the loopback endpoint: no tools, no key", async () => {
  const s = await stub(() => chat(JSON.stringify(GOOD)));
  try {
    const spy = claudeSpy();
    const r = createRunner(readLlmConfig(vault({ llm: { backend: "local", base_url: s.base, model: "qwen4" } })), spy);
    assert.equal(r.backend, "local");
    assert.equal(await r.runOnce("THE PROMPT"), JSON.stringify(GOOD));
    assert.equal(spy.calls.length, 0, "claude is never spawned");
    assert.equal(s.seen.length, 1);
    const { method, url, headers, body } = s.seen[0];
    assert.equal(method, "POST");
    assert.equal(url, "/v1/chat/completions");
    assert.equal(headers.authorization, undefined, "no key is sent");
    assert.equal(body.model, "qwen4");
    assert.deepEqual(body.messages, [{ role: "user", content: "THE PROMPT" }]);
    assert.equal(body.stream, false);
    for (const k of ["tools", "tool_choice", "functions", "function_call"]) assert.equal(k in body, false, k);
  } finally { s.srv.close(); }
});

test("a local failure is logged with its reason, never silent", async () => {
  for (const [reply, want] of [[{ status: 500, json: { error: "x" } }, /HTTP 500/], [{ json: "{nope" }, /reply/],
    ["hang", /timed out/]]) {
    const s = await stub(() => reply);
    try {
      const warns = [];
      const r = createRunner({ backend: "local", baseUrl: s.base, model: "m", profile: null, error: null },
        { ...claudeSpy(), timeoutMs: 300, log: { warn: (...a) => warns.push(a.join(" ")) } });
      assert.equal(await r.runOnce("P"), null);
      assert.equal(warns.length, 1, JSON.stringify(warns));
      assert.match(warns[0], /local model/);
      assert.match(warns[0], want);
    } finally { s.srv.close(); }
  }
});

test("a local reply that fails, is malformed, or never comes is null, not an exception", async () => {
  for (const reply of [{ status: 500, json: { error: "x" } }, { json: "{nope" }, { json: { choices: [] } },
    { json: { choices: [{ message: { content: 7 } }] } }]) {
    const s = await stub(() => reply);
    try {
      const r = createRunner({ backend: "local", baseUrl: s.base, model: "m", profile: null, error: null },
        { ...claudeSpy(), timeoutMs: 2000, log: quiet });
      assert.equal(await r.runOnce("P"), null, JSON.stringify(reply));
    } finally { s.srv.close(); }
  }
  const s = await stub(() => "hang");
  try {
    const r = createRunner({ backend: "local", baseUrl: s.base, model: "m", profile: null, error: null },
      { ...claudeSpy(), timeoutMs: 300, log: quiet });
    const t0 = Date.now();
    assert.equal(await r.runOnce("P"), null);
    assert.ok(Date.now() - t0 < 3000, "the timeout holds");
  } finally { s.srv.close(); }
});

test("a non-loopback local URL is refused before any connection, and claude is not used instead", async () => {
  const spy = claudeSpy();
  const r = createRunner({ backend: "local", baseUrl: "http://10.1.2.3:11540/v1", model: "m", profile: null, error: null }, spy);
  assert.equal(r.backend, "refused");
  assert.match(r.reason, /loopback/);
  assert.equal(await r.runOnce("P"), null);
  assert.equal(spy.calls.length, 0);
});

test("untrusted-content: the claude CLI is refused and never spawned, whatever the llm block says", async () => {
  for (const llm of [undefined, { backend: "claude-cli" }, { provider: "claude" }]) {
    const spy = claudeSpy();
    const cfg = readLlmConfig(vault({ profile: "untrusted-content", ...(llm ? { llm } : {}) }));
    const r = createRunner(cfg, spy);
    assert.equal(r.backend, "refused", JSON.stringify(llm));
    assert.match(r.reason, /untrusted-content/);
    assert.equal(await r.runOnce("P"), null);
    assert.equal(spy.calls.length, 0);
  }
});

test("untrusted-content with a loopback local backend runs locally", async () => {
  const s = await stub(() => chat("ok"));
  try {
    const spy = claudeSpy();
    const r = createRunner(readLlmConfig(vault({ profile: "untrusted-content", llm: { backend: "local", base_url: s.base, model: "m" } })), spy);
    assert.equal(r.backend, "local");
    assert.equal(await r.runOnce("P"), "ok");
    assert.equal(spy.calls.length, 0);
  } finally { s.srv.close(); }
});

test("an unreadable config refuses: it never falls back to claude", async () => {
  const spy = claudeSpy();
  const r = createRunner(readLlmConfig(vault("{not json")), spy);
  assert.equal(r.backend, "refused");
  assert.equal(await r.runOnce("P"), null);
  assert.equal(spy.calls.length, 0);
});

// ── schema validation and retries apply to the local backend too ───────────

test("processWithSchema retries a bad local reply, then takes the valid one", async () => {
  const replies = ['{"title": "t",}', JSON.stringify(GOOD)];
  const s = await stub(() => chat(replies.shift()));
  try {
    const r = createRunner({ backend: "local", baseUrl: s.base, model: "m", profile: null, error: null }, claudeSpy());
    const out = await processWithSchema(r.runOnce, "BASE", quiet);
    assert.equal(out.via, "structured");
    assert.equal(out.attempts, 2);
    assert.deepEqual(out.fields, GOOD);
    assert.match(s.seen[0].body.messages[0].content, /wiki_page_fields/, "the schema hint reaches the local model");
  } finally { s.srv.close(); }
});

// ── the settings tab names the page-processing model ──────────────────────

test("pageModelLabel names what processes pages, for each backend", () => {
  assert.match(pageModelLabel({ backend: "claude-cli", profile: null, error: null }, "claude-opus-5-5"),
    /Claude Code.*claude-opus-5-5/);
  assert.match(pageModelLabel({ backend: "local", baseUrl: "http://127.0.0.1:11540/v1", model: "qwen4", profile: null, error: null }),
    /local model qwen4 at http:\/\/127\.0\.0\.1:11540\/v1/);
  assert.match(pageModelLabel({ backend: "claude-cli", profile: "untrusted-content", error: null }), /untrusted-content.*off|refused/i);
  assert.match(pageModelLabel({ backend: "local", baseUrl: "http://10.0.0.1/v1", model: "m", profile: null, error: null }),
    /refused|not loopback/i);
  assert.match(pageModelLabel({ backend: "claude-cli", profile: null, error: "bad json" }), /bad json/);
});

test("the settings tab shows pageModelLabel under the provider settings, so the chat picker can't imply it", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "src", "athena", "plugin.js"), "utf8");
  const heading = src.indexOf('el.createEl("h3", { text: "AI provider & model" })');
  assert.notEqual(heading, -1);
  const label = src.indexOf("pageModelLabel(", heading);
  const test = src.indexOf('el.createEl("h3", { text: "Test" })', heading);
  assert.ok(label !== -1 && label < test, "pageModelLabel is rendered in the provider section");
  assert.match(src.slice(heading, test), /Page processing/);
});

test("llmProcessContent runs through the model runner: claude is spawned only inside the runner's spawnClaude", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "src", "athena", "plugin.js"), "utf8");
  const start = src.indexOf("async llmProcessContent(");
  const end = src.indexOf("\n  }\n", start);
  const body = src.slice(start, end);
  const closure = body.indexOf("const spawnClaude = (fullPrompt) =>");
  const runner = body.indexOf("const runner = createRunner(readLlmConfig(");
  assert.ok(closure !== -1 && runner > closure, "spawnClaude is defined, then handed to the runner");
  const spawns = [...body.matchAll(/\bspawn\(/g)].map((m) => m.index);
  assert.equal(spawns.length, 1, "one spawn site");
  assert.ok(spawns[0] > closure && spawns[0] < runner, "the only spawn is inside spawnClaude");
  for (const re of [/programFor\(this, "claude-code"\)/g, /modelForCli\(this/g]) {
    for (const m of body.matchAll(re)) assert.ok(m.index > closure && m.index < runner, String(re));
  }
  assert.match(body.slice(runner), /processWithSchema\(runner\.runOnce, prompt\)/);
  assert.doesNotMatch(body.slice(runner), /spawnClaude\(/);
});

test("a local model that doesn't answer gets a Notice once, from the page step", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "src", "athena", "plugin.js"), "utf8");
  const start = src.indexOf("async llmProcessContent(");
  const body = src.slice(start, src.indexOf("\n  }\n", start));
  const at = body.indexOf('if (!out && runner.backend === "local" && !this._localFailureNoticed) {');
  assert.notEqual(at, -1, "the Notice fires when the local model gave no fields, once");
  const block = body.slice(at, body.indexOf("\n    }\n", at));
  assert.match(block, /this\._localFailureNoticed = true;/);
  assert.match(block, /new Notice\(/);
});

// ── siblings: other code that hands captured text to a model ──────────────

test("synthesis refuses in an untrusted-content vault (or an unreadable config) before any provider is created", async () => {
  const Module = require("module");
  const created = [];
  const realLoad = Module._load;
  Module._load = function (request, parent, isMain) {
    if (/provider-runtime\/src\/index$/.test(request)) {
      return { createProvider: (...a) => { created.push(a); return null; }, explainUnavailable: () => "" };
    }
    return realLoad.apply(this, arguments);
  };
  try {
    delete require.cache[require.resolve("../src/athena/synthesis")];
    const { callProvider } = require("../src/athena/synthesis");
    for (const cfg of [{ profile: "untrusted-content" }, "{not json",
      { llm: { backend: "local", base_url: "http://127.0.0.1:1/v1", model: "q" } }]) {
      const root = vault(cfg);
      const out = await callProvider({ app: { vault: { adapter: { basePath: root } } }, settings: {} }, "P");
      assert.equal(out.ok, false, JSON.stringify(cfg));
      assert.match(out.reason, /untrusted-content|config|local-backend/);
    }
    assert.equal(created.length, 0, "no provider was created");
  } finally {
    Module._load = realLoad;
    delete require.cache[require.resolve("../src/athena/synthesis")];
  }
});

// ── the chat view: off in an untrusted-content vault ──

test("chatRefusal: the chat is off in an untrusted-content vault or with an unreadable config, on elsewhere", () => {
  assert.equal(chatRefusal(readLlmConfig(vault())), null);
  assert.equal(chatRefusal(readLlmConfig(vault({ llm: { backend: "local", base_url: "http://127.0.0.1:1/v1", model: "q" } }))), null);
  assert.match(chatRefusal(readLlmConfig(vault({ profile: "untrusted-content" }))), /untrusted-content/);
  assert.match(chatRefusal(readLlmConfig(vault("{not json"))), /config/);
});

test("the plugin opens a chat-off view instead of the chat when chatRefusal says so", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "src", "athena", "plugin.js"), "utf8");
  const reg = src.indexOf("this.registerView(VIEW_TYPE, (leaf) => {");
  const chat = src.indexOf("return new AthenaChatView(leaf, this, {", reg);
  const gate = src.indexOf("chatRefusal(readLlmConfig(this.app.vault.adapter.basePath))", reg);
  assert.ok(gate !== -1 && gate < chat, "the gate runs before the chat view is built");
  assert.match(src.slice(gate, chat), /return new ChatOffView\(leaf, VIEW_TYPE, /);
});
