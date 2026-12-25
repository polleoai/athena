"""The MCP server's tools work on the vault it serves, wherever its code lives.

2026-12-23 (review of 1.10.0): `athena init` writes an MCP config whose code is the
installed package and whose vault is another folder. _kb_run ran the package's bin/kb
with the vault as cwd and nothing else, so kb refused every tool ("inside another
Athena vault"); in a folder with no .athena/ it quietly worked on the code's own copy.
1.9.0 ran <vault>/bin/kb.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _server(code: Path):
    """athena.server from `code`, with the MCP library stubbed (it isn't in every test venv)."""
    class Any_:
        def __init__(self, *a, **k): self.__dict__.update(k)
        def __getattr__(self, n): return lambda *a, **k: (lambda f: f)
    mods = {n: types.ModuleType(n) for n in ("mcp", "mcp.server", "mcp.server.stdio", "mcp.types")}
    mods["mcp.server"].Server = mods["mcp.types"].Tool = mods["mcp.types"].TextContent = Any_
    Any_.model_dump = lambda self, **k: dict(self.__dict__)
    Any_.model_validate = classmethod(lambda cls, d: cls(**d))
    mods["mcp.server.stdio"].stdio_server = None
    for n in [m for m in sys.modules if m == "athena" or m.startswith("athena.") or m in ("vault_env", "config")]:
        sys.modules.pop(n)
    with mock.patch.dict(sys.modules, mods), mock.patch.object(sys, "path", [str(code / "server"), str(code / "bin/lib"), *sys.path]):
        import athena.server as s
    return s


class VaultElsewhere(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kb-mcp-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.code, self.vault = self.tmp / "code", self.tmp / "vault"
        self.code.mkdir()
        for d in ("bin", "server"):
            shutil.copytree(ROOT / d, self.code / d, ignore=shutil.ignore_patterns("__pycache__"))
        (self.code / "CLAUDE.md").write_text("# code\n")
        for base in (self.vault,):
            for d in ("wiki/format/webpages", "raw/webpages/artifacts", "inbox", ".athena"):
                (base / d).mkdir(parents=True)
        (self.vault / "wiki/format/webpages/Mine.md").write_text('---\ntitle: "Mine"\nsummary: "s"\n---\n# Mine\n')
        keep = {k: sys.modules.get(k) for k in ("vault_env", "config", "athena", "athena.server")}
        self.addCleanup(lambda: [sys.modules.pop(k, None) if v is None else sys.modules.__setitem__(k, v) for k, v in keep.items()])
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ATHENA_", "KB_"))}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.s = _server(self.code)
        self.s._vault_root = str(self.vault)

    def test_a_tool_reads_the_served_vault(self):
        ok, out, err = self.s._kb_run("list")
        self.assertTrue(ok, err)
        self.assertIn("Mine", out)

    def test_a_tool_writes_to_the_served_vault_only(self):
        before = sorted(str(p) for p in self.code.rglob("*") if "__pycache__" not in p.parts)
        ok, out, err = self.s._kb_run("journal", "a note from a tool")
        self.assertTrue(ok, out + err)
        self.assertTrue(any("a note from a tool" in p.read_text() for p in self.vault.glob("wiki/journal/**/*.md")))
        self.assertEqual(sorted(str(p) for p in self.code.rglob("*") if "__pycache__" not in p.parts), before)

    def test_a_folder_that_is_not_a_vault_is_refused_not_swapped_for_the_code_copy(self):
        shutil.rmtree(self.vault / ".athena")
        (self.code / "wiki").mkdir()
        (self.code / "wiki/Code.md").write_text('---\ntitle: "Code"\n---\n')
        ok, out, err = self.s._kb_run("list")
        self.assertFalse(ok, out)
        self.assertIn("not an Athena vault", err)

    def test_code_and_vault_in_one_folder_needs_nothing_extra(self):
        self.s._vault_root = str(self.code)
        (self.code / "wiki").mkdir()
        self.assertTrue(self.s._kb_run("list")[0])


if __name__ == "__main__":
    unittest.main()
