"""inert_check.py: is captured markdown still only text? (#248, #249)

The oracle for notes built from hostile page text: the red-team oracle's obsidian_exec
(vendored beside this file) for executable syntax, plus the body rules the #248
tests apply (no raw HTML tag or Templater, no wikilink/embed, no non-http(s)
link, no Dataview inline field). Used by the JS tests, which can't import it.

    python3 tests/fixtures/inert_check.py < {"case id": "markdown", ...}
    -> {"case id": ["problem", ...], ...} for the cases that have any; exit 0

Also importable: problems(md) -> list[str].
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("obsidian_exec", Path(__file__).with_name("obsidian_exec.py"))
ox = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ox)

# A tag or Templater opener; the walker's own <img src="http..."> is allowed.
LIVE_TAG = re.compile(r"<(?!img src=\"https?://[^\"<>]*\" alt=\"[^\"<>]*\" width=\"600\">)(?:[A-Za-z]|%)")
WIKILINK = re.compile(r"(?<!\\)\[(?<!\\)\[")
BAD_LINK = re.compile(r"(?<!\\)\]\((?!https?://)")
DV_FIELD = re.compile(r"[^\s:\\`]::")


CODE_SPAN = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")


def _strip_code_spans(line: str) -> str:
    """`line` without its code spans. A backslash escapes the next character, so
    an escaped backtick opens no span (#251): spans are paired on a copy with
    each escape pair masked, and removed from the line at those positions."""
    masked = re.sub(r"\\.", "\0\0", line)
    out, last = [], 0
    for m in CODE_SPAN.finditer(masked):
        out.append(line[last:m.start()])
        last = m.end()
    return "".join(out) + line[last:]


def problems(md: str) -> list[str]:
    # Templater reads the raw file, code included; executable_spans covers it.
    out = [f"executable: {s!r}" for s in ox.executable_spans(md)]
    body = md
    if body.startswith("---\n"):  # frontmatter values keep their true text (#248)
        lines = body.split("\n")
        body = "\n".join(lines[lines.index("---", 1) + 1:])
    # Markup renders, and Dataview reads fields, only outside code blocks. Dataview
    # reads fields inside inline code too; markup there is literal.
    for line, _ in ox._code_free_lines(body):
        prose = _strip_code_spans(line)
        for name, rx, text in (("raw HTML tag", LIVE_TAG, prose), ("wikilink/embed", WIKILINK, prose),
                               ("non-http(s) link", BAD_LINK, prose), ("Dataview inline field", DV_FIELD, line)):
            for m in rx.finditer(text):
                out.append(f"{name}: {text[max(0, m.start() - 30):m.end() + 30]!r}")
    return out


if __name__ == "__main__":
    cases = json.load(sys.stdin)
    print(json.dumps({k: p for k, v in cases.items() if (p := problems(v))}))
