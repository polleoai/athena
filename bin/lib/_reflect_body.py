from vault_env import code_path  # code comes from the code root; the vault root is data only
import sys, os

KB = sys.argv[1]
args = sys.argv[2:]

# ── Parse arguments ──────────────────────────────────
days = 7
deep = False
focus = None
project = None
i = 0
while i < len(args):
    if args[i] in ('--help', '-h'):
        # NOTE: kept byte-identical to bin/kb-legacy's reflect help so
        # test_reflect_help parity holds. --project is intentionally NOT
        # documented here (the frozen oracle has no such flag).
        print("""Usage: kb reflect [--focus "topic"] [--days N] [--deep]

Gather journal entries, session logs, and related pages for pattern analysis.

Options:
  --focus "text"  Guide analysis toward a specific topic or question
  --days N        Look back N days (default: 7)
  --deep          Also search the index for related pages (slower)
  -h, --help      Show this help

The --focus flag directs the AI to analyze through a specific lens.
It also auto-searches the KB for pages related to the focus topic.

In an AI session, the AI analyzes the gathered data and proposes insights.
From the terminal, this outputs the raw report for review.

Examples:
  kb reflect                                                # Undirected, last 7 days
  kb reflect --focus "how do ML courses explain gradient descent differently"
  kb reflect --focus "security gaps" --days 14              # Focused + 14 days
  kb reflect --deep                                         # Include search discovery
""")
        sys.exit(0)
    elif args[i] == '--days' and i + 1 < len(args):
        days = int(args[i + 1]); i += 2
    elif args[i] == '--focus' and i + 1 < len(args):
        focus = args[i + 1]; i += 2
    elif args[i] == '--deep':
        deep = True; i += 1
    elif args[i] in ('--project', '-p') and i + 1 < len(args):
        project = args[i + 1]; i += 2
    elif not args[i].startswith('--') and focus is None:
        # Bare argument treated as focus
        focus = args[i]; i += 1
    else:
        i += 1

# Add lib dir to path
lib_dir = code_path('bin', 'lib')  # never argv[0]: it is "-" here, which meant the cwd
if lib_dir not in sys.path:
    sys.path.insert(0, lib_dir)

from reflect import build_reflect_report, format_report_text

report = build_reflect_report(KB, days=days, deep=deep, focus=focus, project=project)
print(format_report_text(report))