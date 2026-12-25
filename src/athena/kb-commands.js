/**
 * KB command detection and output metadata for Athena.
 *
 * Used by AthenaPlugin via the GryphonChatView onBeforeSend hook.
 *
 * Exports:
 *   KB_COMMANDS           — autocomplete list (cmd + description)
 *   DONE_STATUS_MAP       — status bar text to show after a mechanical run
 *   STATUS_MAP            — status bar text to show while running a command
 *   detectMechanicalCommand(text) — returns { command, args } or null
 */

const KB_COMMANDS = [
  { cmd: "kb add",                     desc: "Process all pending (inbox + clippings)" },
  { cmd: "kb add <url>",               desc: "Capture a single URL" },
  { cmd: "kb add <url1> <url2> ...",   desc: "Capture multiple URLs" },
  { cmd: "kb search <query>",          desc: "Search the knowledge base" },
  { cmd: "kb query <question>",        desc: "Answer a question with sources" },
  { cmd: "kb stats",                   desc: "Show KB counts" },
  { cmd: "kb lint",                    desc: "Health check + auto-fix" },
  { cmd: "kb index",                   desc: "Rebuild search index" },
  { cmd: "kb list",                    desc: "List all wiki pages" },
  { cmd: "kb list --insights",         desc: "List insight pages" },
  { cmd: "kb list --topics",           desc: "List topic pages" },
  { cmd: "kb list --entities",         desc: "List entity pages" },
  { cmd: "kb list --repos",            desc: "List repo pages" },
  { cmd: "kb list --papers",           desc: "List paper pages" },
  { cmd: "kb list --videos",           desc: "List video pages" },
  { cmd: "kb list --webpages",         desc: "List webpage pages" },
  { cmd: "kb list --images",           desc: "List image pages" },
  { cmd: "kb list --comparisons",      desc: "List comparison pages" },
  { cmd: "kb list --projects",         desc: "List project pages" },
  { cmd: "kb list --urls",              desc: "All tracked URLs and their status" },
  { cmd: "kb list --recent",           desc: "Last 20 additions" },
  { cmd: "kb list --journal",          desc: "List journal entries" },
  { cmd: "kb journal \"text\"",        desc: "Write a journal entry" },
  { cmd: "kb insight \"Title\"",       desc: "Save a polished finding" },
  { cmd: "kb reflect",                 desc: "AI proposes insights from journal" },
  { cmd: "kb rules",                   desc: "Show current processing rules" },
  { cmd: "kb rules add \"rule\"",      desc: "Add a new processing rule" },
  { cmd: "kb regen <url>",             desc: "Regenerate the wiki digest for a page" },
  { cmd: "kb regen --all-pending",     desc: "Fill in every \"Pending synthesis\" page" },
  { cmd: "kb rename <page> --to \"N\"",desc: "Rename page + update links" },
  { cmd: "kb remove <page>",           desc: "Soft-delete page + raw to trash" },
  { cmd: "kb create <name>",           desc: "Create a hub/group page" },
  { cmd: "kb move <p> --into \"Hub\"", desc: "Move pages into a hub" },
  { cmd: "kb merge <p1> <p2>",         desc: "Merge pages into one" },
  { cmd: "kb ungroup <hub>",           desc: "Dissolve a hub" },
  { cmd: "kb undo",                    desc: "Restore last trashed files" },
  { cmd: "kb trash",                   desc: "List items in trash" },
  { cmd: "kb purge",                   desc: "Permanently delete old trash" },
  { cmd: "kb audit tail [N]",          desc: "Last N destructive-operation log entries" },
  { cmd: "kb audit grep <text>",       desc: "Search the audit log" },
];

// Shown while a mechanical command is executing.
const STATUS_MAP = {
  stats: "Gathering stats...",
  lint: "Running health check...",
  index: "Building search index...",
  trash: "Checking trash...",
  undo: "Restoring from trash...",
  purge: "Cleaning up trash...",
  list: "Listing pages...",
  search: "Searching...",
  journal: "Writing journal entry...",
  insight: "Listing insights...",
  rules: "Loading rules...",
  regen: "Synthesizing wiki digest...",
  audit: "Reading the audit log...",
};

// Shown after the command completes successfully. Each entry names what
// just finished — "Ready" was vague and duplicated the idle status.
const DONE_STATUS_MAP = {
  stats: "Stats loaded",
  lint: "Health check complete",
  index: "Index rebuilt",
  trash: "Trash listed",
  undo: "Restore complete",
  purge: "Purge complete",
  list: "Listing complete",
  search: "Search complete",
  journal: "Journal entry saved",
  insight: "Insights listed",
  rules: "Rules loaded",
  regen: "Synthesis complete",
  audit: "Audit log read",
};

function detectMechanicalCommand(text) {
  const t = (text || "").trim();
  const patterns = [
    { pattern: /^kb\s+stats$/i, command: "stats", args: [] },
    { pattern: /^kb\s+lint$/i, command: "lint", args: [] },
    { pattern: /^kb\s+index$/i, command: "index", args: [] },
    { pattern: /^kb\s+trash$/i, command: "trash", args: [] },
    { pattern: /^kb\s+undo$/i, command: "undo", args: [] },
    { pattern: /^kb\s+undo\s+--skip$/i, command: "undo", args: ["--skip"] },
    { pattern: /^kb\s+purge$/i, command: "purge", args: [] },
    { pattern: /^kb\s+list$/i, command: "list", args: [] },
    { pattern: /^kb\s+list\s+(--\w+)$/i, command: "list", argsMatch: 1 },
    { pattern: /^kb\s+search\s+(.+)$/i, command: "search", argsMatch: 1 },
    { pattern: /^kb\s+journal\s+"(.+)"$/i, command: "journal", argsMatch: 1 },
    { pattern: /^kb\s+journal\s+--recent$/i, command: "journal", args: ["--recent"] },
    { pattern: /^kb\s+insight\s+--list$/i, command: "insight", args: ["--list"] },
    { pattern: /^kb\s+rules$/i, command: "rules", args: [] },
    // #180: read the audit log. `kb audit record` is internal (the plugin's
    // own deny logging) and is never routed from typed chat.
    { pattern: /^kb\s+audit\s+tail$/i, command: "audit", args: ["tail"] },
    { pattern: /^kb\s+audit\s+tail\s+(\d+)$/i, command: "audit", argsMatchAll: ["tail", 1] },
    { pattern: /^kb\s+audit\s+grep\s+(.+)$/i, command: "audit", argsMatchAll: ["grep", 1] },
    { pattern: /^kb\s+add$/i, command: "add", args: [] },
    { pattern: /^kb\s+add\s+(https?:\/\/\S+)$/i, command: "add", argsMatch: 1 },
    // Several addresses: one capture each, in turn (plugin.js).
    { pattern: /^kb\s+add\s+(https?:\/\/\S+(?:\s+https?:\/\/\S+)+)$/i, command: "add", argsSplit: 1 },
    // These went to the model, which ran them with Bash; Prompt and Safe mode have none.
    { pattern: /^kb\s+bases$/i, command: "bases", args: [] },
    { pattern: /^kb\s+canvas\s+"?(.+?)"?$/i, command: "canvas", argsMatch: 1 },
    { pattern: /^kb\s+export\s+([\w-]+)\s+"?(.+?)"?$/i, command: "export", argsMatchAll: [1, 2] },
    { pattern: /^kb\s+attach\s+"?(.+?)"?\s+--to\s+"?(.+?)"?$/i, command: "attach", argsMatchAll: [1, "--to", 2] },
    { pattern: /^kb\s+detach\s+"?(.+?)"?\s+--from\s+"?(.+?)"?$/i, command: "detach", argsMatchAll: [1, "--from", 2] },
    // `kb refresh <url>` — regenerate the wiki page for an existing
    // captured URL. Bypasses dedup so a stale wiki page (e.g. one
    // created before a YAML/wikilink fix landed) can be rewritten with
    // the current code's output. Doesn't re-capture the raw — only
    // regenerates the wiki layer from the existing raw on disk.
    { pattern: /^kb\s+refresh\s+(https?:\/\/\S+)$/i, command: "refresh", argsMatch: 1 },
    // 1.1: kb regen — fill in or rewrite the wiki digest by re-running
    // synthesis against the raw source. Different from kb refresh, which
    // re-runs the wiki PAGE BUILDER (frontmatter, source line, structure)
    // but leaves the digest body alone. Regen targets only the digest.
    { pattern: /^kb\s+regen\s+(https?:\/\/\S+)$/i, command: "regen", argsMatch: 1 },
    { pattern: /^kb\s+regen\s+--all-pending$/i, command: "regen", args: ["--all-pending"] },
    // 1.0.17 consolidation: every kb verb from CLAUDE.md gets a
    // pattern so the LLM never sees the raw text (was the source of
    // the multi-turn exploration the user observed for `kb remove`).
    // Verbs with full JS handlers (remove, undo, rename) run inline;
    // verbs without yet route to runMechanical / bin/kb which works
    // on macOS/Linux and surfaces a clear "bash backend not on
    // Windows" message there.
    // `kb remove <page>` always removes the raw source alongside the
    // wiki page — there's no reason to keep an orphan raw whose wiki
    // companion is gone. (The previous `--with-raw` opt-in was a no-op
    // anyway; the JS handler always took both.)
    { pattern: /^kb\s+remove\s+(.+)$/i, command: "remove", argsMatch: 1 },
    { pattern: /^kb\s+rename\s+(.+?)\s+--to\s+"(.+)"$/i, command: "rename", argsMatchAll: [1, "--to", 2] },
    { pattern: /^kb\s+rename\s+(.+?)\s+--to\s+(.+)$/i, command: "rename", argsMatchAll: [1, "--to", 2] },
    { pattern: /^kb\s+merge\s+(.+?)\s+(.+?)\s+--into\s+"(.+)"$/i, command: "merge", argsMatchAll: [1, 2, "--into", 3] },
    { pattern: /^kb\s+merge\s+(.+?)\s+(.+)$/i, command: "merge", argsMatchAll: [1, 2] },
    { pattern: /^kb\s+move\s+(.+?)\s+--into\s+"(.+)"$/i, command: "move", argsMatchAll: [1, "--into", 2] },
    { pattern: /^kb\s+ungroup\s+(.+)$/i, command: "ungroup", argsMatch: 1 },
    { pattern: /^kb\s+create\s+(.+?)\s+(--\w+)$/i, command: "create", argsMatchAll: [1, 2] },
    { pattern: /^kb\s+create\s+(.+)$/i, command: "create", argsMatch: 1 },
    { pattern: /^kb\s+insight\s+"(.+)"$/i, command: "insight", argsMatch: 1 },
    { pattern: /^kb\s+reflect$/i, command: "reflect", args: [] },
    { pattern: /^kb\s+query\s+(.+)$/i, command: "query", argsMatch: 1 },
    { pattern: /^kb\s+refresh-wiki\s+(.+)$/i, command: "refresh-wiki", argsMatch: 1 },
    // --yes is dropped: chat asks first and adds it (kb-confirm).
    { pattern: /^kb\s+recapture\s+(.+?)(?:\s+--yes)?\s+--max-change\s+(\S+)(?:\s+--yes)?$/i, command: "recapture", argsMatchAll: [1, "--max-change", 2] },
    { pattern: /^kb\s+recapture\s+(.+?)(?:\s+--yes)?$/i, command: "recapture", argsMatch: 1 },
    { pattern: /^kb\s+config$/i, command: "config", args: [] },
    { pattern: /^kb\s+rules\s+add\s+"(.+)"$/i, command: "rules", argsMatchAll: ["add", 1] },
    { pattern: /^kb\s+report-bug\s+"(.+)"$/i, command: "report-bug", argsMatch: 1 },
    { pattern: /^kb\s+request-feature\s+"(.+)"$/i, command: "request-feature", argsMatch: 1 },
  ];
  for (const p of patterns) {
    const match = t.match(p.pattern);
    if (!match) continue;
    if (p.args) return { command: p.command, args: p.args };
    if (p.argsSplit !== undefined) return { command: p.command, args: match[p.argsSplit].split(/\s+/) };
    if (p.argsMatch !== undefined) return { command: p.command, args: [match[p.argsMatch]] };
    if (p.argsMatchAll) {
      // argsMatchAll: array of either capture-group indices (number) or
      // literal strings. Resolved in order — e.g. [1, "--to", 2] →
      // [match[1], "--to", match[2]]. Used for multi-arg verbs that
      // mix captured page names with literal flag markers.
      return {
        command: p.command,
        args: p.argsMatchAll.map(x => typeof x === "number" ? match[x] : x),
      };
    }
    return { command: p.command, args: [] };
  }
  return null;
}

module.exports = {
  KB_COMMANDS,
  STATUS_MAP,
  DONE_STATUS_MAP,
  detectMechanicalCommand,
};
