"""ingest_wait.py's 2 h alert names HEAD and branch exactly once (athena-20
follow-up to athena-19: on 11-30 the live alert read "HEAD 813712c2 on
athena-19-gated-sync (HEAD 813712c2 on athena-19-gated-sync not gated)")."""
from __future__ import annotations

import os
import stat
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


class WriteTwoWriters(unittest.TestCase):
    """Same root cause as another state file's save: the
    state file was written through a fixed `ingest-wait.json.tmp`, so two gate
    runs at once (the hourly sync and a manual one, or an orphaned writer)
    shared it and could publish each other's half-written file."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ingest_wait_under_test", SCRIPT)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.dir = Path(tempfile.mkdtemp(prefix="athena-iw2-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.dir)])
        self.state = self.dir / ".athena" / "state" / "ingest-wait.json"

    def test_a_second_writer_between_write_and_publish_leaves_both_writes_whole(self):
        from unittest import mock
        real_replace, temps = os.replace, []

        def b_steps_in(src, dst):
            temps.append(str(src))
            if len(temps) == 1:  # writer A wrote its temp file; B writes in full first
                self.mod._write(self.state, {"who": "b"})
            real_replace(src, dst)

        with mock.patch.object(self.mod.os, "replace", b_steps_in):
            self.mod._write(self.state, {"who": "a"})  # must not raise
        self.assertEqual(len(temps), 2)
        self.assertNotEqual(temps[0], temps[1], "each writer has its own temp file")
        for t in temps:
            self.assertEqual(Path(t).parent, self.state.parent, "temp file beside the state file")
        self.assertEqual(self.state.read_text(encoding="utf-8"), '{\n  "who": "a"\n}\n')
        self.assertEqual(sorted(os.listdir(self.state.parent)), ["ingest-wait.json"], "no temp file left")

    def test_a_write_that_fails_to_publish_leaves_no_temp_file(self):
        from unittest import mock
        self.mod._write(self.state, {"who": "old"})
        with mock.patch.object(self.mod.os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.mod._write(self.state, {"who": "a"})
        self.assertEqual(self.state.read_text(encoding="utf-8"), '{\n  "who": "old"\n}\n')
        self.assertEqual(sorted(os.listdir(self.state.parent)), ["ingest-wait.json"], "no temp file left")

    def test_the_new_file_gets_the_mode_write_text_gave_it(self):
        old = os.umask(0o002)
        try:
            self.mod._write(self.state, {"who": "a"})
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o664, "0666 under the umask, as before")

    def test_a_write_that_fails_before_writing_closes_its_fd_and_leaves_no_temp_file(self):
        from unittest import mock
        fds, real_mkstemp = [], tempfile.mkstemp

        def mkstemp(*a, **k):
            fd, name = real_mkstemp(*a, **k)
            fds.append(fd)
            return fd, name

        self.state.parent.mkdir(parents=True)
        with mock.patch.object(self.mod.tempfile, "mkstemp", mkstemp), \
                mock.patch.object(self.mod.os, "fdopen", side_effect=OSError("EMFILE")):
            with self.assertRaises(OSError):
                self.mod._write(self.state, {"who": "a"})
        self.assertEqual(len(fds), 1)
        with self.assertRaises(OSError, msg="the temp file's fd is closed"):
            os.fstat(fds[0])
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.state))), [], "no temp file left")


if __name__ == "__main__":
    unittest.main()
