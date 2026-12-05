"""A vault where two pages share the name "Claude Code" (athena-26 tests)."""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def page(title: str, body: str) -> str:
    return f'---\ntitle: "{title}"\ntags: [topic]\nrelated: []\n---\n\n# {title}\n\n{body}\n'


class AmbiguousVault(unittest.TestCase):
    def setUp(self):
        self.kb = Path(tempfile.mkdtemp(prefix="athena-26-rename-"))
        self.addCleanup(shutil.rmtree, self.kb, ignore_errors=True)
        (self.kb / "CLAUDE.md").write_text("# vault\n")
        for d in ("inbox", ".athena", "wiki/topics", "wiki/keywords", "wiki/webpages"):
            (self.kb / d).mkdir(parents=True)
        shutil.copytree(ROOT / "bin", self.kb / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        w = self.kb / "wiki"
        (w / "topics" / "Claude Code.md").write_text(page("Claude Code", "The topic hub."), encoding="utf-8")
        (w / "keywords" / "Claude Code.md").write_text(page("Claude Code", "A keyword index."), encoding="utf-8")
        (w / "webpages" / "Web: Linker.md").write_text(page("Web: Linker", "See [[Claude Code]]."), encoding="utf-8")
        (w / "webpages" / "Web: Solo.md").write_text(page("Web: Solo", "Only one."), encoding="utf-8")
        (w / "webpages" / "Web: Points.md").write_text(page("Web: Points", "See [[Web: Solo]] and [[Web: Solo#Part|its part]] and [[Web: Solo#Part]]."), encoding="utf-8")
        (w / "webpages" / "Web: Labels.md").write_text(page("Web: Labels", "See [[Web: Solo|that one]]."),
                                                      encoding="utf-8")
        (w / "webpages" / "Web: ByPath.md").write_text(
            page("Web: ByPath", "Index: [[wiki/keywords/Claude Code|the index]]."), encoding="utf-8")

    def run_kb(self, *args):
        return subprocess.run([sys.executable, str(self.kb / "bin" / "kb"), *args], cwd=self.kb, capture_output=True,
                              text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(self.kb), "KB_ROOT": str(self.kb)})

    def files(self):
        out = {}
        for p in glob.glob(str(self.kb / "wiki" / "**" / "*.md"), recursive=True):
            out[os.path.relpath(p, self.kb)] = Path(p).read_bytes()
        return out

    def trash(self):
        t = self.kb / ".kb-trash"
        return sorted(str(p) for p in t.rglob("*")) if t.exists() else []
