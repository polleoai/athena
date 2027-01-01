"""The VM render check for arcus#28 reads a fixture; this keeps it honest.

athena-16: scripts/vm-tests/specs/08-arcus-28-render.spec.js opens
sanitize_markdown output in Obsidian's reading view and looks for the
line-leading backtick spans as <code> (and for the fence openers as no code
block). The VMs have no arcus, so the outputs come from a fixture,
scripts/vm-tests/specs/_arcus-28-render.json. Here the fixture must equal what
the pinned arcus's sanitize_markdown returns for each input today, so the VM
judges the output Athena actually gets, never a hand-written stand-in.

Regenerate after an arcus bump:
    python tests/test_arcus_28_render_fixture.py --write
"""
from __future__ import annotations

import json
import sys
import unittest
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "scripts" / "vm-tests" / "specs" / "_arcus-28-render.json"

# name -> (input, the span's text as <code>, or None;
#          a line that must sit in no code block, or None)
CASES = {
    "top": ("```a` b``` rest", "a` b", None),
    "list": ("- ```a` b``` item", "a` b", None),
    "quote": ("> ```a` b``` quote", "a` b", None),
    "four-ticks": ("````x`y```` tail", "x`y", None),
    # Could open a fence outside column 0: stays escaped, so the line after it
    # is no code block's content. (list-fence's column-0 closer still opens an
    # empty fence of its own: arcus keeps column-0 fences.)
    "list-fence": ("- ```js\ndv.paragraph(1)\n```", None, "dv.paragraph(1)"),
    "quote-fence": ("> ```\n[[Planted]]\n> ```", None, "Planted"),
    "indented-fence": ("  ```\nx\n  ```", None, "x"),
}


def sanitize(text: str) -> str:
    from arcus.provider_runtime.providers._shared.markdown_text import sanitize_markdown
    return sanitize_markdown(text)


def build(arcus_label: str) -> dict:
    return {
        "arcus": arcus_label,
        "cases": [
            {"name": n, "input": i, "output": sanitize(i), "code": c, "not_in_block": b}
            for n, (i, c, b) in CASES.items()
        ],
    }


class Arcus28RenderFixture(unittest.TestCase):
    def test_the_fixture_is_the_pinned_arcus_output(self):
        fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
        have = metadata.version("arcus-provider-runtime")
        self.assertEqual([c["name"] for c in fx["cases"]], list(CASES))
        for c in fx["cases"]:
            with self.subTest(case=c["name"]):
                self.assertEqual(c["input"], CASES[c["name"]][0])
                self.assertEqual(c["code"], CASES[c["name"]][1])
                self.assertEqual(c["not_in_block"], CASES[c["name"]][2])
                self.assertEqual(c["output"], sanitize(c["input"]))
        # Last: with another arcus the outputs above say whether anything really differs.
        self.assertEqual(fx["arcus"], have, "fixture made with another arcus: regenerate it (--write)")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--write"]:
        label = sys.argv[2] if len(sys.argv) > 2 else metadata.version("arcus-provider-runtime")
        FIXTURE.write_text(json.dumps(build(label), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {FIXTURE} (arcus {label})")
    else:
        unittest.main()
