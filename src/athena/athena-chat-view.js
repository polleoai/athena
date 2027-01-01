// athena-chat-view.js — Athena's branded chat surface.
//
// Subclass of Gryphon's GryphonChatView that owns Athena's brand text
// while delegating all functional behavior (provider cards, dismiss,
// chat lifecycle, etc.) to the bundled Gryphon view. Composition is
// preserved in spirit — Gryphon owns mechanics, Athena owns presentation.
//
// Architectural note: GryphonChatView's `displayText` option controls
// the workspace tab label only. The welcome panel hardcodes its own
// brand string. Rather than push that override into Gryphon (the
// dependency direction would invert — Gryphon would carry consumer-
// specific complexity), Athena overrides the welcome render here.

const { Modal, Setting } = require("obsidian");
const { GryphonChatView } = require("../../vendor/gryphon/src/chat-view");
const { mcpApprovals } = require("../../vendor/gryphon/packages/protect/dist/index.js");
const { claudeToolArgs, codexToolArgs, startMode, modeNote, WELCOME_SECURITY } = require("./tool-access");

class AthenaChatView extends GryphonChatView {
  // Gryphon reads this at every start of a provider process, and starts a new one when the
  // permission mode changes, so Claude Code and Codex always get the tools of the current
  // mode. Each under its own name: no other provider takes these flags, a failover included.
  get extraProcessArgsByProvider() {
    let mode = "default";
    try { mode = this._effectiveSecurity().permissionMode; } catch { /* not built yet: the least access */ }
    const own = this._extraArgsByProvider || {};
    const claude = own["claude-code"] || [];
    const at = claude.indexOf("--append-system-prompt");
    const args = at < 0 ? claude : claude.map((a, i) => (i === at + 1 ? [a, modeNote(mode)].filter(Boolean).join("\n\n") : a));
    return { ...own, "claude-code": [...args, ...claudeToolArgs(mode)], "codex-cli": [...(own["codex-cli"] || []), ...codexToolArgs(mode)] };
  }

  set extraProcessArgsByProvider(value) {
    this._extraArgsByProvider = value;
  }

  // Gryphon starts a provider with these. The menu keeps saying Safe; it starts as in Prompt
  // (tool-access.js startMode), whichever provider answers, a failover included.
  _securitySpawnOptions(security) {
    const options = super._securitySpawnOptions(security);
    const mode = startMode(options.permissionMode);
    if (mode === options.permissionMode) return options;
    return { ...options, permissionMode: mode, security: Object.freeze({ ...options.security, permissionMode: mode }) };
  }

  // Gryphon says once per chat that a program can't ask. Its line for Gemini CLI is about its own
  // Safe, where Gemini edits; in Athena's Safe it only reads.
  _sayIfItCantAsk(kind, security) {
    if (kind !== "gemini-cli") return super._sayIfItCantAsk(kind, security);
    const mode = startMode(security.permissionMode);
    if (mode === "plan") return;
    const text = mode === "bypassPermissions"
      ? "Gemini CLI can't ask you here. In YOLO it edits files without asking; it runs no commands."
      : "Gemini CLI can't ask you here, so it only reads. To change a page, type the kb command yourself.";
    if (!this.messages.some((m) => m.role === "system" && m.text === text)) this.addSystemMessage(text);
  }

  // Gryphon asks this before it sends or saves a chat when the folder is a link out of the vault
  // (linked-settings.js). Its own question names Gryphon's folder; here the link is Athena's.
  _askAboutLinkedFolder(real) {
    return new Promise((resolve) => {
      const modal = new Modal(this.app);
      modal.titleEl.setText("This vault uses Athena's folder from another place");
      const p = (text) => modal.contentEl.createEl("p", { text });
      p("Athena's folder in this vault, or a file in it, is a link to:");
      modal.contentEl.createEl("pre", { text: mcpApprovals.displaySafe(real) });
      p("The chats and settings there are used here. Your message goes to the assistant together with the chat you see, and this chat is saved over the one there.");
      p("Say yes only if you made this link yourself. If the vault came from somebody else, cancel, delete the link in the vault's plugins folder, and restart Obsidian.");
      let done = false;
      const finish = (yes) => { if (done) return; done = true; modal.close(); resolve(yes); };
      new Setting(modal.contentEl)
        .addButton((b) => b.setButtonText("Cancel").onClick(() => finish(false)))
        .addButton((b) => b.setButtonText("Yes, use that folder").setWarning().onClick(() => finish(true)));
      modal.onClose = () => finish(false);
      modal.open();
    });
  }

  // Runs after Gryphon decides whether to show the welcome panel and
  // (if so) builds it. We let super do all the work — early-return on
  // provider/history, provider detection, card rendering, dismiss
  // handler — then rewrite just the brand-bearing text nodes.
  //
  // The selector-driven swap is robust against Gryphon refactors:
  // missing nodes fall through silently rather than crashing, so an
  // upstream rename produces fallback-to-Gryphon-text rather than a
  // broken welcome panel. The trade-off is silent staleness when
  // Gryphon adds new text — caught by visual review on each vendor bump.
  _renderWelcomePanelIfNeeded() {
    super._renderWelcomePanelIfNeeded();
    const panel = this._welcomePanelEl;
    if (!panel) return;  // super decided not to render — nothing to swap

    const h2 = panel.querySelector("h2");
    if (h2) h2.setText("Welcome to Athena — your Second Brain");

    // The intro paragraph is super's first <p>; the security line and
    // manual hint use distinct classes so we don't risk hitting them
    // with a naive first-paragraph selector.
    const intro = panel.querySelector("p:not(.gryphon-welcome-security):not(.gryphon-welcome-manual)");
    if (intro) {
      intro.setText(
        "Athena is your Second Brain in Obsidian — ingest URLs, papers, " +
        "repos, and videos into a structured knowledge base, then chat " +
        "with what you've read. Pick a provider to begin."
      );
    }

    // Gryphon's line promises questions that Athena, which runs no approval service, can't ask.
    const secLine = panel.querySelector(".gryphon-welcome-security");
    if (secLine) {
      secLine.empty();
      secLine.createSpan({
        text: WELCOME_SECURITY,
      });
    }

    // Manual hint points at Athena's in-vault manual rather than Gryphon's.
    // The link target follows the same convention Athena uses elsewhere
    // (vault-root `Athena/MANUAL.md`).
    const manualHint = panel.querySelector(".gryphon-welcome-manual");
    if (manualHint) {
      manualHint.empty();
      manualHint.createSpan({ text: "New here? See the user manual at " });
      const link = manualHint.createEl("a", {
        text: "Athena/MANUAL.md",
        href: "#",
      });
      link.addEventListener("click", (e) => {
        e.preventDefault();
        this.app.workspace.openLinkText("Athena/MANUAL", "");
      });
      manualHint.createSpan({
        text: " in your vault for ingest commands, search, and synthesis.",
      });
    }
  }

  // Override Gryphon's prompt-history walk so up-arrow recalls `kb add`
  // and other mechanical-source messages. Gryphon's default filter
  // (chat-view.js:3143) drops any message with `source !== "llm"` on
  // the assumption that "domain-specific commands a consuming plugin
  // logs aren't user prompts users want to re-navigate to" — true for
  // tool-use traces, but false for Athena's kb commands, which ARE
  // user prompts.
  //
  // Implementation: shallow-relabel "mechanical"-source messages as
  // "llm" just for the super call. The underlying message objects in
  // this.messages and _fullHistory are untouched (the relabeling is on
  // throwaway clones), so other Gryphon filters that check
  // `source === "llm"` (context inclusion, retention policy, etc.)
  // still see the real "mechanical" tag and route correctly. The cache
  // super writes (`_cachedPromptHistory`) holds the relabel-inclusive
  // result, which is what we want; super's _invalidatePromptHistoryCache
  // still clears it on new sends.
  _getPromptHistory() {
    const relabel = (arr) => (arr || []).map(m =>
      m && m.source === "mechanical" ? Object.assign({}, m, { source: "llm" }) : m
    );
    const savedMessages = this.messages;
    const savedFullHistory = this._fullHistory;
    this.messages = relabel(savedMessages);
    this._fullHistory = relabel(savedFullHistory);
    this._cachedPromptHistory = null;  // force recompute against relabeled inputs
    try {
      return super._getPromptHistory();
    } finally {
      this.messages = savedMessages;
      this._fullHistory = savedFullHistory;
    }
  }
}

module.exports = { AthenaChatView };
