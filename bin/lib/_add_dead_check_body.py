import safe_write  # Security Rule 2: nothing is written outside the vault
import os, sys, re, glob, time, json
from pathlib import Path

KB = Path(sys.argv[1])
glob = safe_write.vault_glob(KB)  # leaves out pages that lead outside the vault
NOW = time.time()
FRESH_S = 600  # 10 min

# Dead-page signatures live in bin/config/dead-page-patterns.json — the one
# source shared with kb-add duplicate detection (src/athena/plugin.js
# findDuplicate). Each pattern is a regex over title OR body that strongly
# indicates a fetched-chrome page rather than real content. Conservative —
# false positives mean dropping real captures.
# Bodies run via _heredoc_runner.run_body with NO __file__ in scope, so the
# file is located through config._find_file (the same resolver that finds
# athena.default.json), never via this script's own path.
from config import _find_file
_PATTERNS_FILE = _find_file("bin/config/dead-page-patterns.json")
if _PATTERNS_FILE is None:
    sys.stderr.write("  (dead-check) bin/config/dead-page-patterns.json not found — "
                     "dead-page sweep SKIPPED; error-page captures will not be discarded\n")
    DEAD_PATTERNS = []
else:
    DEAD_PATTERNS = [(e["pattern"], e["label"])
                     for e in json.loads(_PATTERNS_FILE.read_text(encoding="utf-8"))["patterns"]]
DEAD_RE = [(re.compile(p, re.IGNORECASE), label) for p, label in DEAD_PATTERNS]

def is_dead(raw_text: str) -> str | None:
    # Title (frontmatter) and the head of the body. In a long text the title alone decides: an
    # article that quotes "this site can't be reached" is not an error page.
    title = re.search(r'^title:\s*(.+)$', raw_text[:3000], re.MULTILINE)
    long_text = len(re.sub(r'^---\s*\n.*?\n---\s*\n', '', raw_text, count=1, flags=re.DOTALL).strip()) >= 3000
    head = (title.group(1).strip().strip('"') if title else '') if long_text else raw_text[:3000]
    for rx, label in DEAD_RE:
        if rx.search(head):
            return label
    return None

from snapshot import snapshot_files, trash_into  # noqa: E402

trashed = []
batch = None
for raw in glob.glob(str(KB / "raw" / "**" / "*.md"), recursive=True):
    p = Path(raw)
    if p.name.startswith("_"):
        continue
    try:
        if (NOW - p.stat().st_mtime) > FRESH_S:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
    except (IOError, OSError):
        continue
    label = is_dead(text)
    if not label:
        continue
    rel = p.relative_to(KB)
    try:
        if batch is None:  # one batch, so one `kb undo` brings them back
            batch = snapshot_files(str(KB), [str(p)], [], operation="dead-page", description="kb add: error pages it discarded")
        else:
            trash_into(str(KB), batch, [str(p)])
        trashed.append((rel, label))
    except (OSError, ValueError) as e:
        sys.stderr.write(f"  (dead-check) couldn't trash {rel}: {e}\n")

if trashed:
    print(f"\n── Discarded {len(trashed)} dead-page capture(s):")
    for rel, label in trashed:
        print(f"  ✗ {rel} ({label})")
    print("  They are in the trash: `kb undo` brings them back.")
