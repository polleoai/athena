"use strict";

/**
 * linked-settings.js: Athena's folder in the vault can be a link that leads out of it.
 *
 * Developers do that on purpose. A vault from somebody else can do it to reach the chat and the
 * settings of another vault of the user's. Only the user knows which it is, so Gryphon's chat asks
 * once per vault and place before it sends or saves a chat (packages/protect/src/linked-folder.ts).
 * It asks its host where the settings lie (settingsPlaces) and doesn't hold back the host's own
 * reading and writing: that is done here, the way GryphonPlugin does it for itself.
 */

const path = require("path");
const { linkedFolder } = require("../../vendor/gryphon/packages/protect/dist/index.js");

const NOT_SAVED_YET = "Athena's folder in this vault, or a file in it, is a link to another place, so your settings " +
  "aren't saved yet. Send a message in the chat, and Athena asks you about it.";
const RESTART = "The settings you see were loaded through a link to another place, so they aren't saved in this vault. " +
  "Restart Obsidian to load this vault's own.";

/** An Obsidian Plugin class whose data.json is only written where the user has it. */
function heldSettings(Base) {
  return class extends Base {
    _vaultBase() { return (this.app && this.app.vault && this.app.vault.adapter && this.app.vault.adapter.basePath) || null; }

    /** Athena's folder and its settings file: by the plugin's id, as the chat names the folder, and as Obsidian does. */
    settingsPlaces() {
      const base = this._vaultBase();
      if (!base) return [];
      const m = this.manifest || {}, id = typeof m.id === "string" && m.id ? m.id : "athena";
      const dirs = [path.join(base, this.app.vault.configDir || ".obsidian", "plugins", id)];
      if (typeof m.dir === "string" && m.dir) dirs.push(path.resolve(base, m.dir));
      return [...new Set(dirs)].flatMap((d) => [d, path.join(d, "data.json")]);
    }

    /** The real place of the folder or its settings when it lies outside this vault and the user hasn't said yes to it. */
    linkedFolderWaiting() {
      const base = this._vaultBase();
      return base ? linkedFolder.waiting(base, this.settingsPlaces()) : null;
    }

    /** Where the settings in use were loaded from without a yes, also after the link is gone. The chat asks for this. */
    linkedFolderGone() {
      const base = this._vaultBase();
      return base ? linkedFolder.loadedWithoutYes(base, this._settingsLoadedFrom) : null;
    }

    async loadData() {
      const base = this._vaultBase();
      this._settingsLoadedFrom = base ? linkedFolder.outsideOf(base, this.settingsPlaces()) : [];
      return super.loadData();
    }

    /** Every write of data.json. It may be another vault's file, or its settings: not before the user's yes. */
    async saveData(data) {
      if (this.linkedFolderWaiting() || this.linkedFolderGone()) return;
      await super.saveData(data);
    }

    /** The user said yes in the chat: what waited is written now. */
    async onLinkedFolderAllowed() { await this.saveData(this.settings); }

    /** Once per session, for settings that weren't saved: what to tell the user, or null. */
    unsavedSettingsNote() {
      if (this._linkedFolderTold) return null;
      const note = this.linkedFolderWaiting() ? NOT_SAVED_YET : this.linkedFolderGone() ? RESTART : null;
      if (note) this._linkedFolderTold = true;
      return note;
    }
  };
}

module.exports = { heldSettings };
