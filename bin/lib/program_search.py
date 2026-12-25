"""program_search: on Windows, a program is never taken from the current folder.

Windows looks for a program given by name in the current folder before PATH, and for
Athena that is often the vault: a claude.exe or node.exe in a vault from someone else
would run instead of yours. Importing this switches that off, for this process and every
program it starts. safe_write and vault_env import it, so every entry point that starts
programs has it (tests/test_program_search.py). The plugin does the same (plugin.js);
scripts/vm-tests/specs/13-planted-program.spec.js tries it on Windows.
"""
import os

if os.name == "nt":
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
