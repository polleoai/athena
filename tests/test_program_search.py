"""Every Python entry point that can start a program first switches off Windows' habit of
taking it from the current folder (bin/lib/program_search.py).

Run from the repository root: python3 -m pytest tests/test_program_search.py -v
"""
# prebook-scans: bin/ server/ scripts/
from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
STARTS = re.compile(r"\bsubprocess\.|\bos\.(system|popen|spawn|exec)")
# Dev tools: they run in a checkout of Athena, never in a vault. By file name, since the
# public copy doesn't have them.
DEV = {"export_public.py", "time_limit.py", "pro_row.py"}


def _python_files():
    for top in ("bin", "server", "scripts"):
        for f in (ROOT / top).rglob("*"):
            if not f.is_file() or {"vm-tests", "tests", "node_modules", "__pycache__"} & set(f.relative_to(ROOT).parts):
                continue
            try:
                s = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if f.suffix == ".py" or (not f.suffix and re.match(r"#!.*python", s)):
                yield f.relative_to(ROOT).as_posix(), s


def _imports(text: str) -> set:
    return set(re.findall(r"^\s*(?:from|import) (\w+)", text, re.M))


class ProgramSearch(unittest.TestCase):
    def test_every_entry_point_that_starts_programs_loads_it(self):
        lib = {p.stem: p.read_text(encoding="utf-8") for p in LIB.glob("*.py")}

        def reaches(names, seen=None):
            seen = set() if seen is None else seen
            for n in names:
                if n == "program_search":
                    return True
                if n in lib and n not in seen:
                    seen.add(n)
                    if reaches(_imports(lib[n]), seen):
                        return True
            return False

        missing = [f for f, s in _python_files()
                   if Path(f).name not in DEV and STARTS.search(s) and ("__main__" in s or not f.endswith(".py")) and not reaches(_imports(s))]
        self.assertEqual(missing, [])

    def test_importing_it_sets_it_on_windows_and_nothing_elsewhere(self):
        env = {k: v for k, v in os.environ.items() if k != "NoDefaultCurrentDirectoryInExePath"}
        for name, want in (("nt", "1"), ("posix", "None")):
            code = (f"import os, sys, importlib.util as u; os.name = {name!r}; "
                    f"s = u.spec_from_file_location('p', {str(LIB / 'program_search.py')!r}); m = u.module_from_spec(s); s.loader.exec_module(m); "
                    "print(os.environ.get('NoDefaultCurrentDirectoryInExePath'))")
            if name == "nt" and os.name != "nt":
                code = code.replace("os.name = 'nt'; ", "").replace("s.loader.exec_module(m)", "os.name = 'nt'; s.loader.exec_module(m)")
            r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), want, (name, r.stderr[-400:]))


if __name__ == "__main__":
    unittest.main()
