"""Every shipped Python file can be read by the oldest Python Athena supports, 3.11.

Python 3.12 allows more inside an f-string's braces (the same quote again, a backslash, a
comment, a line break). A file that uses it doesn't load at all on 3.11, and the suite runs
on a newer Python: `kb reflect` was broken there until the Debian test VM showed it.

Run from the repository root: python3 -m pytest tests/test_python_floor.py -v
"""
# prebook-scans: bin/ server/ scripts/
from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def needs_312(src: str) -> list:
    """[(line, what)] of the f-strings in `src` that Python 3.11 can't read. Needs 3.12 to look."""
    def inside(line, text):
        if not outer:
            return
        # 3.11 ends the f-string at the first outer quote, wherever it stands, and takes no backslash.
        if any(o in text for o in outer):
            out.append((line, "the same quote again"))
        if "\\" in text:
            out.append((line, "a backslash"))
        if "\n" in text and any(len(o) == 1 for o in outer):
            out.append((line, "a line break"))

    out, outer = [], []
    for t in tokenize.generate_tokens(io.StringIO(src).readline):
        name = tokenize.tok_name[t.type]
        if name == "FSTRING_START":
            quote = t.string.lstrip("rRfF")
            inside(t.start[0], quote)
            outer.append(quote)
        elif name == "FSTRING_END":
            outer.pop()
        elif name == "FSTRING_MIDDLE":  # the text of an f-string: only what a nested one says is inside another
            last = outer.pop()
            inside(t.start[0], t.string)
            outer.append(last)
        elif outer and name == "STRING":
            inside(t.start[0], t.string)
        elif outer and name == "COMMENT":
            out.append((t.start[0], "a comment"))
        elif name == "NL" and any(len(o) == 1 for o in outer):
            out.append((t.start[0], "a line break"))
    return out


def _files():
    for top in ("bin", "server", "scripts"):
        for f in sorted((ROOT / top).rglob("*")):
            if not f.is_file() or {"node_modules", "__pycache__"} & set(f.parts):
                continue
            try:
                s = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if f.suffix == ".py" or (not f.suffix and re.match(r"#!.*python", s)):
                yield f.relative_to(ROOT).as_posix(), s


class PythonFloor(unittest.TestCase):
    def test_every_shipped_file_reads_on_311(self):
        bad, seen = [], 0
        for name, src in _files():
            seen += 1
            if sys.version_info >= (3, 12):
                bad += [f"{name}:{line}: {what} inside an f-string" for line, what in needs_312(src)]
                ast.parse(src, filename=name, feature_version=(3, 11))
            else:
                ast.parse(src, filename=name)
        self.assertGreater(seen, 80)
        self.assertEqual(bad, [])

    @unittest.skipUnless(sys.version_info >= (3, 12), "older Pythons refuse these by themselves")
    def test_the_check_sees_each_kind(self):
        for src in ('f"{", ".join(x)}"', 'f"{d["k"]}"', "f'{chr(10).join(chr(92) + x) + \'a\'}'", 'f"{x + chr(10) + f"{y}"}"',
                    'f"{\'\\n\'.join(x)}"', 'f"{\n x}"', 'f"{s.replace(\'"\', \'\')}"',
                    'f"{\'\'.join(f\'{a}\\n\' for a in x)}"', "f'{x + \"\"\"a\nb\"\"\"}'"):
            self.assertTrue(needs_312(src), src)
        for src in ('f"{\', \'.join(x)}"', "f\"{d['k']} {x!r:>{w}}\"", 'f"""{d["k"]}\n{x}"""', 'f"a{{b}}" "c"', '"\\n" + f"{x}\\n"'):
            self.assertEqual(needs_312(src), [], src)


if __name__ == "__main__":
    unittest.main()
