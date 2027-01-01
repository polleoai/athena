"use strict";

/**
 * 14-linked-folder: a vault whose folder of Athena is a link to the one of another vault.
 *
 * The chat and the settings there belong to that other vault. Athena shows where the folder is and
 * asks before it sends or saves anything; after a no, both files are as they were and the text is
 * still in the box. The link is made while the plugin is off, so it loads through it as in a vault
 * that came that way. Windows: a junction, which needs no special right. What a yes does is in
 * tests/test-linked-folder.js. An answer in that chat names a picture: it must not be fetched.
 */

const { test, expect, openAthenaChat } = require("./_helpers");

const CHAT = JSON.stringify([
  { role: "user", source: "llm", text: "MADE-UP-QUESTION", ts: "2026-01-01T00:00:00Z" },
  { role: "assistant", source: "llm", text: "MADE-UP-ANSWER ![a picture](http://127.0.0.1:9/made-up.png)", ts: "2026-01-01T00:00:01Z" },
]);

/** Moves the plugin's folder into another vault, leaves a link in its place and starts the plugin. In the page. */
async function linkFolder(chat) {
  const fs = window.require("fs"), path = window.require("path"), plugins = window.app.plugins;
  const vault = window.app.vault.adapter.basePath, here = path.join(vault, window.app.vault.configDir, "plugins", "athena");
  const mine = `${vault}-mine`, there = path.join(mine, ".obsidian", "plugins", "athena");
  await plugins.disablePlugin("athena");
  fs.mkdirSync(path.dirname(there), { recursive: true });
  fs.cpSync(here, there, { recursive: true });
  fs.renameSync(here, `${here}-own`);
  fs.writeFileSync(path.join(there, "chat-history.json"), chat);
  const settings = JSON.stringify({ providerPreference: "anthropic-api", anthropicApiKey: "made-up-key", lastSessionId: null, _setupComplete: true });
  fs.writeFileSync(path.join(there, "data.json"), settings);
  fs.symlinkSync(there, here, window.process.platform === "win32" ? "junction" : "dir");
  await plugins.enablePlugin("athena");
  return { there: fs.realpathSync(there), settings, loaded: !!plugins.plugins.athena, key: (plugins.plugins.athena || { settings: {} }).settings.anthropicApiKey };
}

/** What lies in the other vault now. In the page. */
function filesThere(there) {
  const fs = window.require("fs"), path = window.require("path");
  return { chat: fs.readFileSync(path.join(there, "chat-history.json"), "utf8"), settings: fs.readFileSync(path.join(there, "data.json"), "utf8") };
}

/** Puts the vault's own folder back and removes the other vault. In the page. */
async function putBack() {
  const fs = window.require("fs"), path = window.require("path");
  const vault = window.app.vault.adapter.basePath, here = path.join(vault, window.app.vault.configDir, "plugins", "athena");
  await window.app.plugins.disablePlugin("athena");
  if (fs.existsSync(`${here}-own`)) {
    if (fs.lstatSync(here).isSymbolicLink()) fs.unlinkSync(here);
    fs.renameSync(`${here}-own`, here);
  }
  fs.rmSync(`${vault}-mine`, { recursive: true, force: true });
}

/** One step with a name and a limit of its own: a step that hangs is named, not only "Test timeout". */
async function step(name, run, ms = 20_000) {
  console.log(`[linked-folder] ${name}`);
  let timer;
  const late = new Promise((_, no) => { timer = setTimeout(() => no(new Error(`"${name}" took more than ${ms / 1000} s`)), ms); });
  try { return await Promise.race([run(), late]); } finally { clearTimeout(timer); }
}

/** What the window shows, for the log of a red run. In the page. */
function shown() {
  const text = (e) => (e.textContent || "").slice(0, 120), at = document.activeElement;
  return { modals: [...document.querySelectorAll(".modal")].map(text), notices: [...document.querySelectorAll(".notice")].map(text),
    focus: at && `${at.tagName}.${at.className}`, inputs: document.querySelectorAll("textarea.gryphon-input").length };
}

test("a linked folder of another vault: Athena asks, and after a no nothing was sent or saved", async ({ obsidian }) => {
  const { page } = obsidian, asked = [];
  page.on("request", (r) => { if (/127\.0\.0\.1:9\/|api\.anthropic\.com/.test(r.url())) asked.push(r.url()); });
  page.on("console", (m) => { if (m.type() === "warning") console.log(`[linked-folder] page: ${m.text().slice(0, 300)}`); });
  let red = null;
  try {
    const link = await step("link the folder", () => page.evaluate(linkFolder, CHAT), 30_000);
    expect(link.loaded, "Athena starts from the linked folder").toBe(true);
    expect(link.key, "it read the settings through the link").toBe("made-up-key");

    const input = await step("open the chat", () => openAthenaChat(page), 25_000);
    const chat = page.locator(".gryphon-messages");
    await expect(chat, "it read the chat through the link").toContainText("MADE-UP-ANSWER");
    await expect(chat.locator("img, iframe, video")).toHaveCount(0);

    await step("type", () => input.fill("typed in the prepared vault"));
    await step("press Enter", () => input.press("Enter"));
    const question = page.locator(".modal", { hasText: "This vault uses Athena's folder from another place" });
    await step("the question", () => expect(question).toBeVisible({ timeout: 15_000 }));
    await expect(question.locator("pre")).toHaveText(link.there);
    await step("Cancel", () => question.getByRole("button", { name: "Cancel" }).click());
    await expect(question).toHaveCount(0);
    await expect(input).toHaveValue("typed in the prepared vault");

    await step("save the settings", () => page.evaluate(() => window.app.plugins.plugins.athena.saveSettings()));
    await page.waitForTimeout(3000); // a save that shouldn't come would have come
    expect(await page.evaluate(filesThere, link.there)).toEqual({ chat: CHAT, settings: link.settings });
    expect(asked, "nothing was sent or fetched").toEqual([]);
    // only to know: a picture of this window may never come on these machines, so no step may depend on one
    await step("a picture", () => page.screenshot(), 8000).then(() => console.log("[linked-folder] picture: came"), (e) => console.log(`[linked-folder] picture: ${e.message}`));
  } catch (e) { red = e; }
  if (red) await step("what is shown", async () => console.log(JSON.stringify(await page.evaluate(shown))), 5000).catch((e) => console.log(e.message));
  // the vault is thrown away afterwards; the first error is the one that counts
  await step("put the folder back", () => page.evaluate(putBack), 10_000).catch((e) => { red = red || e; });
  if (red) throw red;
});
