"""ingest_wait.py's 2 h alert names HEAD and branch exactly once (athena-20
follow-up to athena-19: on 11-30 the live alert read "HEAD 813712c2 on
athena-19-gated-sync (HEAD 813712c2 on athena-19-gated-sync not gated)")."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "lib" / "ingest_wait.py"
SHA = "813712c21256223bed9150f73b9ee77a55340891"


class AlertWording(unittest.TestCase):
    def alert(self, why: str) -> str:
        vault = Path(tempfile.mkdtemp(prefix="athena-iw-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(vault)])
        out = ""
        for t in (1_000_000, 1_000_000 + 7200):
            p = subprocess.run([sys.executable, str(SCRIPT), "skipped", str(vault), "br", SHA, why],
                               capture_output=True, text=True, env={**os.environ, "ATHENA_NOW": str(t)})
            self.assertEqual(p.returncode, 0, p.stderr)
            out += p.stdout
        lines = [l for l in out.splitlines() if l.startswith("ALERT ")]
        self.assertEqual(len(lines), 1, out)
        return lines[0]

    def test_a_gate_reason_is_used_as_is(self):
        a = self.alert("HEAD 813712c2 on br not gated")
        self.assertEqual(a, "ALERT athena ingest skipped for 2h00m: HEAD 813712c2 on br not gated; "
                            "oldest waiting capture: none")

    def test_any_other_reason_gets_head_and_branch_once(self):
        a = self.alert("queue unreadable")
        self.assertIn("2h00m: HEAD 813712c2 on br: queue unreadable;", a)
        self.assertEqual(a.count("813712c2"), 1)


if __name__ == "__main__":
    unittest.main()
