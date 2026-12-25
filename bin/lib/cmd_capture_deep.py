"""`kb capture-deep <url> [--headed] [--reauth]` -- Playwright-driven deep
capture (LinkedIn carousels etc.) via scripts/capture-deep.js.

Ports the `capture-deep)` arm of bin/kb-legacy. With no URL it prints usage to
STDERR and exits 2 (so stdout stays empty -- the parity gate compares stdout).
Otherwise it execs `node scripts/capture-deep.js "$@"` with KB_ROOT exported,
forwarding node's exit code. The node invocation is the network/browser path --
not parity-tested here (covered by host/VM); only the no-arg usage surface is.
"""
from __future__ import annotations

from url_safety import proxy_for
from vault_env import code_path  # code comes from the code root; the vault root is data only
import os
import subprocess
import sys
from typing import List


def handle(argv: List[str], root: str) -> int:
    if not argv:
        sys.stderr.write("Usage: kb capture-deep <url> [--headed] [--reauth]\n")
        sys.stderr.write("\n")
        sys.stderr.write("Auto-paginates LinkedIn carousels and writes a clip-shaped\n")
        sys.stderr.write("markdown file to clippings/. Autoingest then runs the same\n")
        sys.stderr.write("pipeline as a normal Web Clipper drop.\n")
        sys.stderr.write("\n")
        sys.stderr.write("First-time setup: opens browser, log into LinkedIn, close window.\n")
        sys.stderr.write("\n")
        sys.stderr.write("Flags:\n")
        sys.stderr.write("  --headed   force visible browser (debug or re-login)\n")
        sys.stderr.write("  --reauth   delete saved auth + open browser for fresh login\n")
        return 2

    # Its browser connects through Athena's own checking proxy, not through one of yours.
    url = next((a for a in argv if a.startswith(("http://", "https://"))), "")
    if url and "--cdp-attach" not in argv and proxy_for(url):
        sys.stderr.write("capture-deep: this computer uses a proxy for the web, and capture-deep's browser can't.\n"
                         "Save the page with the Obsidian Web Clipper, or use --cdp-attach with your own Chrome.\n")
        return 1

    env = dict(os.environ)
    env["KB_ROOT"] = root
    script = code_path("scripts", "capture-deep.js")
    # stdout is only the clip's path: print it through Python, so the compiled
    # kb (which runs this in-process under redirect_stdout) can read it too.
    # stderr (progress, login help) stays on the terminal.
    proc = subprocess.run(["node", script, *argv], cwd=root, env=env,
                          stdout=subprocess.PIPE, text=True)
    if proc.stdout:
        sys.stdout.write(proc.stdout)
        sys.stdout.flush()
    return proc.returncode
