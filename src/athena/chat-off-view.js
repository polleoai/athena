"use strict";

/**
 * chat-off-view.js: what the Athena chat pane shows when the chat may not open
 * in this vault (model-runner.js chatRefusal, #254): an untrusted-content vault, or
 * an unreadable .athena/config.json. No provider is started.
 */
const { ItemView } = require("obsidian");

class ChatOffView extends ItemView {
  constructor(leaf, viewType, reason) {
    super(leaf);
    this._viewType = viewType;
    this._reason = reason;
  }

  getViewType() { return this._viewType; }

  getDisplayText() { return "Athena (chat off)"; }

  async onOpen() {
    const el = this.containerEl.children[1];
    el.empty();
    el.createEl("h4", { text: "Athena chat is off in this vault" });
    el.createEl("p", { text: this._reason });
  }
}

module.exports = { ChatOffView };
