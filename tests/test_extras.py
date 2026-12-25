"""No install command names a package that isn't ours or a known one.

Athena's Python package (server/pyproject.toml) isn't published, so an install command
with its name would fetch whatever someone else put there. bin/lib/extras.py holds the
real packages of every add-on; `athena init` and all messages use it.

Run from the repository root: python3 -m pytest tests/test_extras.py -v
"""
# prebook-scans: bin/ server/ scripts/ src/ README.md CLAUDE
from __future__ import annotations

import io
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bin" / "lib"), str(ROOT / "server")]
OWN = re.search(r'^name = "([^"]+)"', (ROOT / "server" / "pyproject.toml").read_text(), re.M).group(1)
SHIPPED = ["bin", "server", "scripts", "src", "assets", "README.md", "CLAUDE.md", "CLAUDE.public.md"]


def _texts():
    for top in SHIPPED:
        p = ROOT / top
        for f in ([p] if p.is_file() else p.rglob("*") if p.is_dir() else []):
            if f.is_file() and not {"node_modules", "__pycache__"} & set(f.parts):
                try:
                    yield f.relative_to(ROOT).as_posix(), f.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    pass


class Extras(unittest.TestCase):
    def test_our_own_name_is_in_no_shipped_text_but_its_metadata_and_the_uninstaller(self):
        found = {f: s.count(OWN) for f, s in _texts() if OWN in s}
        self.assertEqual(found, {"server/pyproject.toml": 1, "server/athena/__main__.py": 1})

    def test_every_add_on_a_message_names_comes_from_extras(self):
        """`pip install fastembed` in a message would be another version than the setup's."""
        import extras
        names = {re.split(r"[\[=]", p)[0] for p in extras.packages(*extras.EXTRAS)} - {"arcus-provider-runtime"}
        loose = [f"{f}: {m}" for f, s in _texts() for m in re.findall(r"pip3? install [^\n]*", s)
                 if (w := re.match(r"pip3? install \"?([A-Za-z0-9-]+)", m)) and w[1].lower() in names and "==" not in m]
        self.assertEqual(loose, [])

    def test_npx_runs_only_what_is_installed(self):
        """`npx argus` without --no would fetch another project's package of that name."""
        loose = [f for f, s in _texts() if re.search(r"\bnpx argus\b", s)]
        self.assertEqual(loose, [])

    def test_every_add_on_is_pinned_and_quoted(self):
        import extras
        for name, pkgs in extras.EXTRAS.items():
            self.assertTrue(pkgs, name)
            for p in pkgs:
                self.assertRegex(p, r"^[a-z0-9-]+(\[[a-z,]+\])?==[0-9][0-9.]*$", name)
        self.assertEqual(extras.pip_line("office", "pdf"),
                         'pip install "arcus-provider-runtime[html,pdf,office]==0.13.3" "pymupdf4llm==1.27.2.3"')

    @unittest.skipUnless((ROOT / "requirements-test.txt").exists(), "the public copy doesn't have it")
    def test_tested_versions_match_the_test_requirements(self):
        import extras
        pins = dict(re.findall(r"^([A-Za-z0-9-]+)==([0-9.]+)", (ROOT / "requirements-test.txt").read_text(), re.M))
        pins = {k.lower(): v for k, v in pins.items()}
        for p in extras.packages(*extras.EXTRAS):
            name, version = re.match(r"([a-z0-9-]+)(?:\[.*\])?==(.+)", p).groups()
            if name in pins:
                self.assertEqual(version, pins[name], name)

    def test_athena_init_hands_pip_the_real_packages(self):
        import athena.__main__ as m
        import extras
        ran = []

        def run(cmd, *a, **k):
            ran.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 1, "", "no network in this test")

        with tempfile.TemporaryDirectory() as d, mock.patch.object(subprocess, "run", run), \
                mock.patch.object(m, "_ask_yn", lambda *a, **k: True), \
                mock.patch.object(m, "_ask", lambda prompt, default="": default), \
                mock.patch.object(m, "_ask_page_model", lambda: ("", "")), redirect_stdout(io.StringIO()):
            m._init_interactive(str(Path(d) / "vault"))
        installs = [c for c in ran if "install" in c]
        self.assertTrue(installs, ran)
        asked = {p for c in installs for p in c[c.index("install") + 1:]}
        self.assertLessEqual(asked, set(extras.packages(*extras.EXTRAS)))
        self.assertIn("fastembed==0.8.0", asked)


if __name__ == "__main__":
    unittest.main()
