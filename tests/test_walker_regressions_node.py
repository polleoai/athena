"""The Node Playwright walker regressions run in every suite,
and every *.regression.js under scripts/ is run here or excused with a reason.

scripts/vm-tests/walker-*.regression.js drive the in-page walkers
(scripts/lib/browser-extract.js) in headless Chromium through Node Playwright:
walker-formatting (line breaks a page shows) and walker-injection (#249/#251:
poisoned pages still give inert notes). Nothing ran them: no suite step called them, so a
change to the walkers (rewriting link addresses) went untested by
them. Each must exit 0 and print its PASS line here; exit 3 (could not run:
no Chromium for Node Playwright) is a failure, never a skip.

Node Playwright resolves its own Chromium build from its default cache. The
suite exports PLAYWRIGHT_BROWSERS_PATH for the Python Playwright venv, whose
build is a different revision, so it is removed for these runs only.
"""
from __future__ import annotations

# prebook-scans: scripts/
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
REGRESSIONS = ("walker-formatting", "walker-injection")
# Not run here, with a one-line reason; every other regression under scripts/ must be
# in REGRESSIONS (a regression no gate runs can stay broken for weeks, as
# walker-injection did from 11-28 to 12-14).
NOT_RUN = {
    # It reads the walker out of the built bundle (.obsidian/plugins/athena/main.js,
    # needs `npm run build`), not scripts/lib/browser-extract.js.
    "walker-thin-root": "tests the built bundle; not yet run once",
}


class WalkerRegressionsNode(unittest.TestCase):
    def test_every_regression_is_listed(self):
        found = [p for p in (ROOT / "scripts").rglob("*.regression.js") if "node_modules" not in p.parts]
        names = sorted(p.name.removesuffix(".regression.js") for p in found)
        self.assertEqual(len(names), len(set(names)), f"two regressions share a name: {sorted(map(str, found))}")
        self.assertEqual(names, sorted([*REGRESSIONS, *NOT_RUN]), "a regression is neither run nor excused here")
        for name in REGRESSIONS:
            self.assertTrue((ROOT / "scripts" / "vm-tests" / f"{name}.regression.js").is_file(),
                            f"{name} is not in scripts/vm-tests")

    def test_walker_regressions_pass(self):
        self.assertTrue(NODE, "node not on PATH: the regressions are Node scripts")
        env = {k: v for k, v in os.environ.items() if k != "PLAYWRIGHT_BROWSERS_PATH"}
        for name in REGRESSIONS:
            with self.subTest(regression=name):
                r = subprocess.run([NODE, f"scripts/vm-tests/{name}.regression.js"], cwd=ROOT, env=env,
                                   capture_output=True, text=True, timeout=300)
                out = (r.stdout + r.stderr).strip()
                tail = "\n".join(out.splitlines()[-15:])
                # The suite runs pytest without tracebacks: the evidence goes in the message.
                self.assertNotEqual(r.returncode, 3, f"{name} COULD NOT RUN: {tail}")
                self.assertEqual(r.returncode, 0, f"{name} exited {r.returncode}: {tail}")
                self.assertRegex(out, rf"(?m)^{name}: PASS\b", f"{name} printed no PASS line: {tail}")


if __name__ == "__main__":
    unittest.main()
