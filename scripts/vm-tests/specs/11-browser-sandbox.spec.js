"use strict";

/**
 * 11-browser-sandbox: real Chromium starts with its sandbox on in each guest.
 * kb capture-deep and x-cookie-import launch with
 * scripts/lib/browser-sandbox.js and stop where the sandbox can't start, so a
 * system we test on must be one where it can. A failure here needs a
 * decision, it is not something to skip.
 *
 * On Linux the proof is the kernel's: a sandboxed renderer runs under a seccomp
 * filter (Seccomp: 2 in /proc/<pid>/status); one started with --no-sandbox has 0.
 *
 * Pure Playwright, no Obsidian. Installs the guest's Chromium if it isn't in
 * the shared ms-playwright cache yet (the bundle skips browser downloads).
 */

const { test, expect } = require("@playwright/test");
const { chromium } = require("playwright");
const { execFileSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const LIB = process.env.ATHENA_SCRIPTS_LIB_DIR || path.join(__dirname, "..", "..", "lib");
const { SANDBOX } = require(path.join(LIB, "browser-sandbox.js"));

/** Every process below this one: { pid, args, seccomp }. */
function children() {
  const all = [];
  for (const pid of fs.readdirSync("/proc").filter((n) => /^\d+$/.test(n))) {
    try {
      const status = fs.readFileSync(`/proc/${pid}/status`, "utf8");
      const field = (k) => Number((status.match(new RegExp(`^${k}:\\s*(\\d+)`, "m")) || [])[1]);
      all.push({ pid: Number(pid), ppid: field("PPid"), seccomp: field("Seccomp"),
        args: fs.readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0").join(" ") });
    } catch { /* it ended meanwhile */ }
  }
  const mine = new Set([process.pid]);
  for (let grew = true; grew;) {
    grew = false;
    for (const p of all) if (mine.has(p.ppid) && !mine.has(p.pid)) { mine.add(p.pid); grew = true; }
  }
  return all.filter((p) => mine.has(p.pid));
}

test("Chromium starts with its sandbox on", async ({}, testInfo) => {
  test.setTimeout(600_000);
  // Does nothing when this version is already in the cache.
  const env = { ...process.env };
  delete env.PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD;
  const cli = path.join(path.dirname(require.resolve("playwright/package.json")), "cli.js");
  execFileSync(process.execPath, [cli, "install", "chromium"], { env, stdio: "inherit", timeout: 480_000 });
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "athena-sandbox-"));
  let ctx;
  try {
    // As capture-deep launches it.
    ctx = await chromium.launchPersistentContext(profile, { ...SANDBOX, headless: true });
    const page = await ctx.newPage();
    await page.setContent("<h1>opened</h1>");
    expect(await page.textContent("h1")).toBe("opened");
    if (process.platform === "linux") {
      const browser = children().filter((p) => /chrom|headless_shell/i.test(p.args));
      await testInfo.attach("chromium-processes.json", { body: JSON.stringify(browser, null, 2), contentType: "application/json" });
      const renderers = browser.filter((p) => p.args.includes("--type=renderer"));
      expect(renderers.length, "no renderer found").toBeGreaterThan(0);
      expect(browser.filter((p) => p.args.includes("--no-sandbox"))).toEqual([]);
      expect(renderers.filter((p) => p.seccomp !== 2)).toEqual([]);
    }
  } finally {
    if (ctx) await ctx.close();
    fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
});
