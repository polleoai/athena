/**
 * test-linked-folder.js: node --test
 *
 * Athena's folder in a vault can be a link to the same folder of another vault of the user's. Its
 * chat and settings must not be sent or saved from there before the user has said yes. With the real
 * chat view and Athena's own loading and saving, in throwaway folders.
 *
 * prebook-scans: src/athena/
 */
"use strict";

const { test, after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const Module = require("module");
const os = require("os");
const path = require("path");

const home = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "athena-linked-")));
const homedir = os.homedir;
os.homedir = () => home; // the user's yes is kept there
after(() => { os.homedir = homedir; fs.rmSync(home, { recursive: true, force: true }); });

const load = Module._load, stub = {};
const obsidian = new Proxy(stub, { get: (t, k) => (k === "__esModule" ? false : (t[k] ??= class {})), has: () => true });
Module._load = (id, ...r) => (id === "obsidian" || id === "electron" ? obsidian : load(id, ...r));
const { heldSettings } = require("../src/athena/linked-settings.js");
const { AthenaChatView } = require("../src/athena/athena-chat-view.js");
Module._load = load;

const SECRET = "MADE-UP-SECRET", MINE = JSON.stringify([{ role: "user", source: "llm", text: SECRET, ts: "2026-01-01T00:00:00Z" }]);
const KEYS = JSON.stringify({ anthropicApiKey: SECRET });
const cfg = (v) => path.join(home, v, ".obsidian"), dir = (v) => path.join(cfg(v), "plugins", "athena");
const chat = (v) => path.join(dir(v), "chat-history.json"), data = (v) => path.join(dir(v), "data.json");
const read = (f) => fs.readFileSync(f, "utf8");

/** Obsidian's Plugin, as far as data.json goes: it reads and writes by the folder's name. */
class Plugin {
  constructor(v) { this.app = { vault: { configDir: ".obsidian", adapter: { basePath: path.join(home, v) } } }; this.manifest = { id: "athena", dir: ".obsidian/plugins/athena" }; }
  _file() { return path.join(this.app.vault.adapter.basePath, this.manifest.dir, "data.json"); }
  async loadData() { try { return JSON.parse(read(this._file())); } catch { return null; } }
  async saveData(d) { fs.writeFileSync(this._file(), JSON.stringify(d)); }
}
const Held = heldSettings(Plugin);

let n = 0;
/** `mine`: the user's vault. `v`: one from somebody else, made by `make`. */
async function vaults(make) {
  const mine = `mine${++n}`, v = `prepared${n}`;
  fs.mkdirSync(dir(mine), { recursive: true });
  fs.writeFileSync(chat(mine), MINE); fs.writeFileSync(data(mine), KEYS);
  make(v, mine);
  const plugin = new Held(v);
  plugin.settings = { lastSessionId: null, providerPreference: "anthropic-api", ...(await plugin.loadData()) };
  const view = Object.create(AthenaChatView.prototype);
  for (const [k, x] of Object.entries({ plugin, app: plugin.app, messages: [], _flashStatus() {} })) Object.defineProperty(view, k, { value: x, writable: true, configurable: true });
  view._fullHistory = view._loadChatHistory();
  const untouched = () => { assert.equal(read(chat(mine)), MINE, "the other vault's chat"); assert.equal(read(data(mine)), KEYS, "the other vault's settings"); };
  return { mine, v, plugin, view, untouched };
}
const parent = (p) => fs.mkdirSync(path.dirname(p), { recursive: true });
const link = (to, at) => { parent(at); fs.symlinkSync(to, at); };
const LINKS = {
  "the plugin's folder": (v, m) => link(dir(m), dir(v)),
  "the plugin's folder, by a relative link": (v, m) => { parent(dir(v)); fs.symlinkSync(path.relative(path.dirname(dir(v)), dir(m)), dir(v)); },
  "the folder of all plugins": (v, m) => link(path.dirname(dir(m)), path.dirname(dir(v))),
  "the settings folder": (v, m) => link(cfg(m), cfg(v)),
  "data.json alone": (v, m) => link(data(m), data(v)),
};

for (const [name, make] of Object.entries(LINKS)) {
  test(`${name} is a link to another vault: nothing is sent or saved before a yes`, async () => {
    const { mine, plugin, view, untouched } = await vaults(make);
    let asked = null;
    view._askAboutLinkedFolder = async (real) => { asked = real; return false; };
    assert.equal(await view._linkedFolderAllowed(), false, "a message isn't sent");
    assert.ok(asked && (asked + path.sep).includes(`${path.sep}${mine}${path.sep}`), `the question names the real place: ${asked}`);
    view.messages = [{ role: "user", source: "llm", text: "typed here", ts: "2026-01-02T00:00:00Z" }];
    await view._saveChatHistory();
    await plugin.saveData({ changed: true });
    untouched();
    assert.match(plugin.unsavedSettingsNote(), /aren't saved/);
    assert.equal(plugin.unsavedSettingsNote(), null, "said once");

    view._askAboutLinkedFolder = async () => true;
    assert.equal(await view._linkedFolderAllowed(), true, "after a yes it goes on");
    assert.equal(JSON.parse(read(data(mine))).providerPreference, "anthropic-api", "what waited is written");
  });
}

test("a link that is gone: what came through it still isn't saved", async () => {
  const { v, plugin, view, untouched } = await vaults(LINKS["the plugin's folder"]);
  fs.unlinkSync(dir(v)); fs.mkdirSync(dir(v));
  await plugin.saveData(plugin.settings); await view._saveChatHistory();
  assert.deepEqual(fs.readdirSync(dir(v)), [], "neither the keys nor the chat land in the prepared vault");
  assert.equal(await view._linkedFolderAllowed().catch((e) => e), false);
  untouched();
});

test("a folder of the vault's own: no question, and it is read and saved as before", async () => {
  const { v, plugin, view, untouched } = await vaults((p) => { fs.mkdirSync(dir(p), { recursive: true }); fs.writeFileSync(chat(p), MINE.replace(SECRET, "own")); });
  view._askAboutLinkedFolder = () => assert.fail("asked");
  assert.match(JSON.stringify(view._fullHistory), /own/);
  assert.equal(await view._linkedFolderAllowed(), true);
  await plugin.saveData({ own: 1 });
  assert.equal(read(data(v)), '{"own":1}');
  assert.equal(plugin.unsavedSettingsNote(), null);
  untouched();
});

test("the question names Athena's folder and the place; closing it is a no", async () => {
  const texts = [], el = () => ({ setText: (t) => texts.push(t), createEl: (_t, o) => { texts.push(o.text); return el(); } });
  let open;
  stub.Modal = class { constructor() { this.titleEl = el(); this.contentEl = el(); } open() { open = this; } close() { this.onClose(); } };
  const b = { setButtonText: () => b, onClick: () => b, setWarning: () => b };
  stub.Setting = class { addButton(f) { f(b); return this; } };
  const file = require.resolve("../src/athena/athena-chat-view.js");
  delete require.cache[file];
  Module._load = (id, ...r) => (id === "obsidian" || id === "electron" ? obsidian : load(id, ...r));
  let View; try { View = require(file).AthenaChatView; } finally { Module._load = load; }
  const answer = View.prototype._askAboutLinkedFolder.call({ app: {} }, "/the/real/place");
  open.close();
  assert.equal(await answer, false);
  assert.match(texts.join("\n"), /Athena's folder[\s\S]*\/the\/real\/place[\s\S]*somebody else, cancel/);
  assert.doesNotMatch(texts.join("\n"), /Gryphon/);
});

test("Athena's plugin class is the one that holds its settings back, and says so", () => {
  const src = read(path.join(__dirname, "../src/athena/plugin.js"));
  assert.match(src, /class AthenaPlugin extends heldSettings\(Plugin\)/);
  assert.match(src, /const unsaved = this\.unsavedSettingsNote\(\);\s*if \(unsaved\) new Notice\(unsaved/);
  assert.doesNotMatch(src, /^ {2}(async )?(loadData|saveData|settingsPlaces|linkedFolderGone|onLinkedFolderAllowed)\(/m, "not overridden again");
});
