"use strict";
// kb add's chat line for a failed synthesis shows the provider's reason.
// Gryphon 2.13.1 (#55): Codex refuses when its sandbox can't run, and a
// bare "provider-error … retry" would hide the one thing to change.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { synthesisFailureLine } = require("../src/athena/synthesis-message");

const SANDBOX = "Gryphon won't start Codex here: Codex's 'read-only' sandbox needs Linux 5.13 or newer " +
  "(landlock), and this computer runs Linux 5.10.0. Without it, Codex would run with full access " +
  "to your computer. Update to Linux 5.13 or newer, or, if you want Codex to have full access, " +
  "switch Gryphon's permission mode to YOLO.";

test("a provider error shows its reason, then the retry hint", () => {
  const line = synthesisFailureLine({ ok: false, reason: "provider-error", detail: SANDBOX }, "https://e.x/a");
  assert.match(line, /^\*Synthesis failed\* \(provider-error\): Gryphon won't start Codex here/);
  assert.match(line, /Linux 5\.13/);
  assert.match(line, /Run `kb regen https:\/\/e\.x\/a` to retry once that's fixed\.$/);
});

test("the reason is one line and capped", () => {
  const line = synthesisFailureLine({ ok: false, reason: "exception", detail: "a\n\nb\t" + "x".repeat(900) }, "u");
  assert.doesNotMatch(line, /\n/);
  assert.ok(line.length < 400, String(line.length));
});

test("stderr is the fallback reason; nothing at all keeps the old line", () => {
  assert.match(synthesisFailureLine({ ok: false, reason: "provider-error", stderr: "boom" }, "u"), /: boom Run/);
  assert.equal(synthesisFailureLine({ ok: false, reason: "provider-error" }, "u"),
    "*Synthesis failed* (provider-error). Run `kb regen u` to retry.");
});

test("no-provider and success are unchanged", () => {
  assert.match(synthesisFailureLine({ ok: false, reason: "no-provider" }, "u"), /^\*Synthesis skipped:\* no LLM provider/);
  assert.equal(synthesisFailureLine({ ok: true }, "u"), null);
  assert.equal(synthesisFailureLine(null, "u"), null);
});

test("plugin.js uses it for kb add's result", () => {
  const src = fs.readFileSync(path.join(__dirname, "..", "src", "athena", "plugin.js"), "utf8");
  assert.match(src, /synthesisFailureLine\(result\.synthesis, url\)/);
  assert.doesNotMatch(src, /\*Synthesis failed\* \(\$\{result\.synthesis\.reason\}\)\. Run/);
});

test("a provider that can't be held to reading: skipped, with the way on", () => {
  const { summaryRefusal } = require("../src/athena/tool-access");
  const line = synthesisFailureLine({ ok: false, reason: "no-read-only-mode", detail: summaryRefusal("antigravity-cli") }, "https://e.com/a");
  assert.match(line, /^\*Synthesis skipped:\* Page summaries don't run with Antigravity/);
  assert.match(line, /kb regen https:\/\/e\.com\/a/);
  assert.doesNotMatch(line, /failed|Protected Mode/);
});

test("a bulk regen stops at a reason that every page would fail with", () => {
  const { everyPageFails } = require("../src/athena/synthesis-message");
  for (const reason of ["no-provider", "no-read-only-mode", "program-too-old", "program-no-answer"]) assert.ok(everyPageFails({ reason }), reason);
  for (const reason of ["provider-error", "parse-fail", "io-error", "toString"]) assert.equal(everyPageFails({ reason }), undefined, reason);
  const src = (f) => fs.readFileSync(path.join(__dirname, "..", "src", "athena", f), "utf8");
  assert.equal(src("plugin.js").match(/if \(everyPageFails\(r\)\)/g).length, 2, "one page, and every page");
  assert.match(src("synthesis.js"), /if \(program\.problem\) return \{ ok: false, reason: program\.reason, detail: program\.problem \}/);
  assert.match(synthesisFailureLine({ ok: false, reason: "program-too-old", detail: "Found claude v2.1.100. Update it, then try again." }, "u"), /Update it, then try again\. Run/);
});

test("a bulk regen stops at a model the provider refuses, and names the reason of every page that failed", () => {
  const { everyPageFails, failureItem } = require("../src/athena/synthesis-message");
  const REFUSED = `{"detail":"The 'gpt-5.6-terra' model is not supported when using Codex with a ChatGPT account."}`;
  assert.equal(everyPageFails({ reason: "provider-error", detail: REFUSED }), "Model refused");
  assert.equal(everyPageFails({ reason: "provider-error", stderr: "The model `x` does not exist or you do not have access to it." }), "Model refused");
  for (const detail of ["rate limit reached, try again in 20 s", "Codex CLI exited unexpectedly (exit code 1).", "the page is not supported", "model overloaded\nthis file was not found"]) {
    assert.equal(everyPageFails({ reason: "provider-error", detail }), undefined, detail);
  }
  assert.equal(everyPageFails({ reason: "parse-fail", detail: REFUSED }), undefined, "only what the provider itself said");
  assert.match(failureItem("A page", { reason: "provider-error", detail: "rate\nlimit" }), /^- \[\[A page\]\]: provider-error, rate limit$/);
  assert.equal(failureItem("A page", { reason: "provider-error" }), "- [[A page]]: provider-error");
  assert.match(fs.readFileSync(path.join(__dirname, "../src/athena/plugin.js"), "utf8"), /failures\.push\(failureItem\(/);
});
