# What the assistant can do in each chat mode

Claude Code, Codex, Gemini CLI and Antigravity can't show a question inside Athena, so a mode is a
fixed set of abilities, set when the chat's process starts (`src/athena/tool-access.js`). With an API
key, Prompt and Safe both ask before each edit and command; this page is not about that.

## Programs

| Program | Prompt, Plan, Safe | YOLO |
|---|---|---|
| Claude Code | reads the vault, searches the web and the knowledge base | everything |
| Codex | reads, any file on the computer; web answers from its provider's index | everything |
| Gemini CLI | reads, by its own rules | edits files, no commands |
| Antigravity | doesn't start | everything |

**Safe reads only in this version.** Without a way to ask you, "may edit notes" kept turning into more than
that. Editing with a question before each step is planned for the next minor version. Until then, type the
`kb` command yourself, or use YOLO knowing that nothing asks.

`kb` commands you type in the chat don't go through the assistant. They work in every mode. Those
that remove, rename, move or merge a page ask you first; `kb lint`, `kb refresh-wiki` and `kb regen` don't.

## The knowledge-base tools (Claude Code)

"Sends" means: a request goes to an address, or text to a service, that the model chose.

| Tool | Reads | Writes | Takes away | Sends | Prompt, Plan, Safe | YOLO |
|---|---|---|---|---|---|---|
| `kb_search` | pages | the list of sources without a page (`.athena/`) | nothing | no | yes | yes |
| `kb_query` | pages | nothing | nothing | no | yes | yes |
| `kb_list` | pages | nothing | nothing | no | yes | yes |
| `kb_stats` | pages | the list of sources without a page (`.athena/`) | nothing | no | yes | yes |
| `kb_trash` | the trash list | nothing | nothing | no | yes | yes |
| `kb_reflect` | journal, insights, pages | nothing | nothing | no | yes | yes |
| `kb_add_content` | pages | a new source and page | nothing | later: links in the text can be captured | no | yes |
| `kb_create` | pages | a new hub page, or `projects/<name>/index.md`; refuses a name that exists | nothing | no | no | yes |
| `kb_insight` | pages | a new insight page; refuses a name that exists | nothing | no | no | yes |
| `kb_journal` | the journal | adds to today's journal page | nothing | no | no | yes |
| `kb_index` | pages | the search index | nothing | no | no | yes |
| `kb_move` | pages | links in the pages and hubs concerned | nothing; `kb undo` restores | no | no | yes |
| `kb_rename` | pages | the page's name and every link to it | the old name; `kb undo` restores | no | no | yes |
| `kb_add` | a web page | a new source and page | nothing | **yes**: opens the address | no | yes |
| `kb_export` | pages | a file in `wiki/exports/`, over an older one of that name | the older export | no | no | yes |
| `kb_rules` | `RULES.md` | a rule every later page is made by | nothing | no | no | yes |
| `kb_lint` | the vault | repairs in place | duplicates, empty and broken files; `kb undo` restores | no | no | yes |
| `kb_remove` | pages | links in other pages | page and source; `kb undo` restores | no | no | yes |
| `kb_merge` | pages | the merged page | the merged pages; `kb undo` restores | no | no | yes |
| `kb_ungroup` | a hub | its children | the hub; `kb undo` restores | no | no | yes |
| `kb_undo` | the trash | nothing: in this version it cancels itself. Type `kb undo` | nothing | no | no | yes |
| `kb_purge` | the trash | nothing | trash older than 30 days, **for good** | no | no | yes |

A tool that changes pages is followed by a `kb lint` that repairs links and lists. That lint, and the one
after a page is added from the chat or by Web Clipper, takes nothing out of the vault and merges nothing: it
lists what `kb lint`, typed by you, would move or rename. After a model's change it queues no address either.
Every file a lint changes is first copied as it was. `kb undo` gives back everything a typed lint changed. A lint that
ran by itself leaves its copies in `.kb-trash/.undone/` and prints the folder, so `kb undo` still means your last command.

## What this doesn't cover

- **Keys.** The plugin's own folder and `.athena` can hold API keys. In chats with an API key they are closed to the
  file tools. Claude Code gets the same as a rule, but an ordinary search can still bring a key up; Codex, Gemini CLI
  and Antigravity aren't held by it. With these programs, keep no API key in Athena.
- **Web addresses.** A misled assistant could send text it has read to a web address, Prompt mode included.
- **Web Clipper pages.** Starting the assistant also starts Athena's own check of your clippings folder. It adds
  new clips as pages and can open links in a clipped post. The assistant doesn't choose them, and no mode stops it.
- **Web search.** The search words go to the assistant's provider, as the chat itself does.
- **Codex** reads any file on the computer. Athena can't limit that.
- **A vault that brings its own `bin/`.** The plugin runs `bin/kb` from the vault. Don't open a vault you
  don't trust with the plugin on; use a launcher (`scripts/make-vault-launcher.py --untrusted`).
- **YOLO** has no limits, and Claude Code's own edits keep no copy: `kb undo` can't bring back what they replaced.
