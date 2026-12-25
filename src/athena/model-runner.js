"use strict";

/**
 * model-runner.js: the one place that decides which model runs Athena's LLM
 * steps (#254).
 *
 * Two backends:
 *   claude-cli  the claude CLI, spawned by the caller (today's behaviour, the
 *               default);
 *   local       an OpenAI-compatible endpoint (llama.cpp's llama-server and
 *               the like) on loopback only: plain chat completions, no tools,
 *               no functions, no key.
 *
 * The choice is per vault, in .athena/config.json:
 *   { "llm": { "backend": "local", "base_url": "http://127.0.0.1:11540/v1", "model": "…" },
 *     "profile": "untrusted-content" }
 * `profile: "untrusted-content"` refuses the claude CLI outright: in that vault,
 * captured text is hostile and only the tool-less local model may read it.
 * An unreadable config refuses too; it never falls back to claude.
 *
 * bin/lib/model_runner.py is the Python twin (same rules, same loopback check).
 */

const fs = require("fs");
const http = require("http");
const https = require("https");
const path = require("path");
const { realTarget } = require("../../scripts/lib/safe-write");

const UNTRUSTED_CONTENT = "untrusted-content";
const BACKENDS = new Set(["claude-cli", "local"]);

/** 127.0.0.0/8 as a dotted quad, nothing else. */
function _isLoopbackV4(host) {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  return !!m && m.slice(1).every((n) => Number(n) <= 255) && Number(m[1]) === 127;
}

/**
 * @returns {{ok: true, host: string, url: URL} | {ok: false, reason: string}}
 * `host` is what to connect to: an IP literal, never a name to resolve
 * (localhost is mapped to 127.0.0.1 here, so no lookup happens).
 */
function loopbackUrl(value) {
  if (typeof value !== "string" || !value.trim()) return { ok: false, reason: "no base URL given" };
  let u;
  try { u = new URL(value); } catch { return { ok: false, reason: `not a URL: ${String(value).slice(0, 80)}` }; }
  if (u.protocol !== "http:" && u.protocol !== "https:") {
    return { ok: false, reason: `only http(s) is allowed, not ${u.protocol}` };
  }
  if (u.username || u.password) return { ok: false, reason: "a base URL may not carry credentials" };
  const raw = u.hostname;
  let host = null;
  if (raw === "localhost") host = "127.0.0.1";
  else if (raw === "[::1]") host = "::1";
  else if (_isLoopbackV4(raw)) host = raw;
  if (!host) return { ok: false, reason: `the local model must be on loopback (127.0.0.1, ::1 or localhost), not ${raw}` };
  return { ok: true, host, url: u };
}

function _empty(error = null) {
  return { backend: "claude-cli", baseUrl: null, model: null, profile: null, error };
}

/** The vault's model choice. Never throws; a problem is `error`. */
function readLlmConfig(vaultRoot, fsImpl = fs) {
  const file = path.join(vaultRoot, ".athena", "config.json");
  let text;
  try {
    if (fsImpl === fs) {
      fs.lstatSync(file); // none: a plain vault
      realTarget(vaultRoot, file); // a link out counts as unreadable, and that refuses
    }
    text = fsImpl.readFileSync(file, "utf8"); // vault-read-ok: checked on the line above
  } catch (e) {
    if (e && e.code === "ENOENT") return _empty();
    return _empty(`can't read ${file}: ${e.message}`);
  }
  let cfg;
  try { cfg = JSON.parse(text); } catch (e) { return _empty(`${file} is not valid JSON: ${e.message}`); }
  if (!cfg || typeof cfg !== "object" || Array.isArray(cfg)) return _empty(`${file} is not a JSON object`);
  const profile = cfg.profile == null ? null : String(cfg.profile);
  if (profile !== null && profile !== UNTRUSTED_CONTENT) {
    return { ..._empty(`unknown profile "${profile.slice(0, 40)}" in .athena/config.json (only "${UNTRUSTED_CONTENT}")`), profile };
  }
  const out = { ..._empty(), profile };
  const llm = cfg.llm;
  if (llm == null) return out;
  if (typeof llm !== "object" || Array.isArray(llm)) return { ...out, error: "llm in .athena/config.json is not an object" };
  if (llm.backend == null) return out; // the old provider-only block: it never did anything; claude as before
  if (!BACKENDS.has(llm.backend)) {
    return { ...out, error: `unknown llm backend "${String(llm.backend).slice(0, 40)}" (claude-cli or local)` };
  }
  return {
    ...out,
    backend: llm.backend,
    baseUrl: llm.base_url == null ? null : String(llm.base_url),
    model: llm.model == null ? null : String(llm.model),
  };
}

function _postChat(target, model, prompt, timeoutMs, log) {
  return new Promise((resolve) => {
    const body = JSON.stringify({ model, messages: [{ role: "user", content: prompt }], stream: false });
    const u = target.url;
    const base = u.pathname.replace(/\/+$/, "");
    const lib = u.protocol === "https:" ? https : http;
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    // One warning per call, then null: a timeout also fires "error" after destroy().
    const bad = (why) => { if (done) return; log.warn(`[athena] local model: ${why}`); finish(null); };
    let req;
    try {
      req = lib.request({
        host: target.host, // an IP literal: no DNS lookup
        port: u.port || (u.protocol === "https:" ? 443 : 80),
        path: `${base}/chat/completions`,
        method: "POST",
        headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) },
        timeout: timeoutMs,
      }, (res) => {
        let data = "";
        res.setEncoding("utf8");
        res.on("data", (c) => { data += c; });
        res.on("end", () => {
          if (res.statusCode !== 200) return bad(`HTTP ${res.statusCode} from ${target.host}:${u.port}`);
          let content;
          try { content = JSON.parse(data).choices[0].message.content; } catch {
            return bad("the reply is not a chat completion");
          }
          if (typeof content === "string") finish(content); else bad("the reply has no text content");
        });
        res.on("error", (e) => bad(`reading the reply failed: ${e.message}`));
      });
    } catch (e) { return bad(`could not send: ${e.message}`); }
    req.on("timeout", () => { req.destroy(); bad(`timed out after ${timeoutMs} ms`); });
    req.on("error", (e) => bad(`could not reach ${target.host}:${u.port}: ${e.message}`));
    req.end(body);
  });
}

/**
 * @param cfg   readLlmConfig's result
 * @param deps  { spawnClaude(prompt) -> Promise<string|null>, timeoutMs? }
 * @returns {{backend: "claude-cli"|"local"|"refused", reason: string|null,
 *            runOnce(prompt) -> Promise<string|null>}}
 */
function createRunner(cfg, deps = {}) {
  const refused = (reason) => ({ backend: "refused", reason, runOnce: async () => null });
  if (!cfg) return refused("no model configuration");
  if (cfg.error) return refused(cfg.error);
  if (cfg.backend === "local") {
    const target = loopbackUrl(cfg.baseUrl);
    if (!target.ok) return refused(target.reason);
    if (!cfg.model) return refused("the local backend needs a model name (kb config set llm local --model …)");
    const timeoutMs = deps.timeoutMs || 120000;
    const log = deps.log || console;
    return { backend: "local", reason: null, runOnce: (prompt) => _postChat(target, cfg.model, prompt, timeoutMs, log) };
  }
  if (cfg.profile === UNTRUSTED_CONTENT) {
    return refused("this vault's profile (untrusted-content) doesn't allow the claude CLI to read captured text; " +
      "configure the local backend (kb config set llm local --base-url … --model …)");
  }
  if (typeof deps.spawnClaude !== "function") return refused("no claude CLI runner was given");
  return { backend: "claude-cli", reason: null, runOnce: (prompt) => deps.spawnClaude(prompt) };
}

/**
 * Why the Athena chat (a tool-using Claude session) must not open in this
 * vault, or null when it may. Off in an untrusted-content vault (a tool-using
 * chat could read the captured text there), and off on an unreadable config
 * (it can't tell whether the vault is one).
 */
function chatRefusal(cfg) {
  if (!cfg) return "no model configuration";
  if (cfg.error) return `the vault's config can't be read (${cfg.error})`;
  if (cfg.profile === UNTRUSTED_CONTENT) {
    return "this vault's profile (untrusted-content) doesn't allow a tool-using chat to read captured text";
  }
  return null;
}

/** One line for the settings tab: what processes captured pages in this vault. */
function pageModelLabel(cfg, claudeModel) {
  if (!cfg) return "Page processing: no configuration";
  if (cfg.error) return `Page processing: off (${cfg.error})`;
  if (cfg.backend === "local") {
    const t = loopbackUrl(cfg.baseUrl);
    if (!t.ok) return `Page processing: refused, the local URL is not loopback (${t.reason})`;
    return `Page processing: local model ${cfg.model || "(no model set)"} at ${cfg.baseUrl}` +
      (cfg.profile === UNTRUSTED_CONTENT ? " (untrusted-content vault)" : "");
  }
  if (cfg.profile === UNTRUSTED_CONTENT) {
    return "Page processing: this vault's profile (untrusted-content) refuses the claude CLI, so it is off; set a local model";
  }
  return `Page processing: Claude Code (${claudeModel || "no Claude model set"}). ` +
    "The chat provider above does not change this; set a local model with kb config set llm local";
}

module.exports = { loopbackUrl, readLlmConfig, createRunner, pageModelLabel, chatRefusal, UNTRUSTED_CONTENT };
