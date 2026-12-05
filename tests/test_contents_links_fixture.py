"""The VM check of athena-25's Contents links reads a fixture; this keeps it honest.

scripts/vm-tests/specs/09-contents-links.spec.js puts a raw with awkward
headings and its wiki page's `## Contents` block into Obsidian and asks
Obsidian's own resolver where each link goes. The fixture,
scripts/vm-tests/specs/_contents-links.json, must be exactly what
contents_list builds from that raw today, so the VM judges what Athena
writes, never a hand-written stand-in.

Regenerate after a change to bin/lib/contents_list.py:
    python tests/test_contents_links_fixture.py --write
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin" / "lib"))
FIXTURE = ROOT / "scripts" / "vm-tests" / "specs" / "_contents-links.json"

RAW_REL = "athena-25-fixture/raw.md"
PAGE = "athena-25-fixture/Contents fixture.md"
HEADINGS = [
    "## Plain heading",
    "## Heading: with a colon",
    "## **1. Bold introduction**",
    "### *Italic* and `code` in a heading",
    "## [Linked text](https://example.com) heading",
    "## Apostrophe's and “quotes”",
    "## A | pipe",
    "## Hash # inside",
    "## Caret ^ inside",
    "### Nested [[Wiki Link|alias]]",
    "## Emoji 🚀 heading",
    "## 中文标题",
    "## Trailing hashes ##",
    "## Brackets [x] here",
    "## Percent 100% sure",
]


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def build() -> dict:
    from contents_list import _target, contents_section, headings_as_written  # type: ignore
    raw = "---\ntitle: fixture\n---\n\n# Fixture\n\n" + "".join(f"{h}\n\nText.\n\n" for h in HEADINGS)
    section = contents_section(RAW_REL, raw)
    rows = headings_as_written(raw)
    return {
        "raw_rel": RAW_REL, "raw": raw, "page_path": PAGE,
        "page": f"[[{RAW_REL}|Local Copy]]\n\n{section}\n## Key Findings\n\n- x\n",
        # in list order: the heading each Contents link must land on, as written
        "expected": [text for _lvl, text, _label in rows],
        # forms to try per heading (as written), recorded by the VM run
        # 12-03 row: a heading with a markdown link resolved only as written, which
        # a [[...]] link can't carry; these two forms test the likely rule.
        "candidates": {text: {"as_written": text, "label": label, "target": _target(text),
                              "written_dropped": _squash(re.sub(r"[\[\]|#^]", "", text)),
                              "written_spaced": _squash(re.sub(r"[\[\]|#^]", " ", text))}
                       for _lvl, text, label in rows},
    }


class ContentsLinksFixture(unittest.TestCase):
    def test_the_fixture_is_what_contents_list_builds(self):
        self.assertEqual(json.loads(FIXTURE.read_text(encoding="utf-8")), build(),
                         "contents_list changed: regenerate the fixture (--write)")

    def test_every_heading_is_in_the_list(self):
        fx = build()
        self.assertEqual(len(fx["expected"]), len(HEADINGS))
        self.assertEqual(fx["page"].count(f"[[{RAW_REL}#"), len(HEADINGS))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--write"]:
        FIXTURE.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {FIXTURE}")
    else:
        unittest.main()
