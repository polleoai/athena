"""Tests for bin/lib/supported.py — the declared support matrix + functional check.

Run from vault root:  python3 -m pytest tests/test_supported.py -v
"""
from __future__ import annotations

import re
import sys
import unittest
import unittest.mock as mock
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import supported  # noqa: E402

# Fence (12-09 incident): a repair test whose mocks missed a new call reached the
# real ~/.athena/venv and rebuilt it. For this whole module VENV_DIR is a temp
# dir, and any subprocess that would build a venv, run pip or install a python
# fails the test instead of running, whatever the per-test mocks miss.
import shutil as _shutil  # noqa: E402
import tempfile as _tempfile  # noqa: E402

_REAL_VENV = str(Path.home() / ".athena" / "venv")
_REAL_RUN = supported.subprocess.run
_patches = []


class Unfenced(BaseException):
    """BaseException, so the code's own `except Exception` can't swallow it."""


def _fenced_run(cmd, *a, **k):
    words = [str(c) for c in (cmd if isinstance(cmd, (list, tuple)) else [cmd])]
    line = " ".join(words)
    if (_REAL_VENV in line or "pip" in words or ("-m" in words and "venv" in words)
            or ("python" in words and "install" in words)):
        raise Unfenced(f"unmocked subprocess.run reached a real install: {line}")
    return _REAL_RUN(cmd, *a, **k)


def setUpModule():
    tmp = _tempfile.mkdtemp(prefix="athena-supported-venv-")
    for p in (mock.patch.object(supported, "VENV_DIR", Path(tmp) / "venv"),
              mock.patch.object(supported.subprocess, "run", _fenced_run)):
        p.start()
        _patches.append(p)
    _patches.append(tmp)


def tearDownModule():
    tmp = _patches.pop()
    while _patches:
        _patches.pop().stop()
    _shutil.rmtree(tmp, ignore_errors=True)


class SupportMatrix(unittest.TestCase):
    def test_no_upper_python_cap(self):
        # Policy: latest Python is supported — only a minimum is declared.
        self.assertEqual(supported.MIN_PYTHON, (3, 11))
        self.assertFalse(hasattr(supported, "MAX_PYTHON"))

    def test_repair_command_pulls_consistent_deps(self):
        self.assertIn("arcus-provider-runtime", supported.REPAIR_CMD)
        self.assertIn("force-reinstall", supported.REPAIR_CMD)

    def test_check_environment_shape(self):
        result = supported.check_environment()
        self.assertIn("ok", result)
        self.assertIn("repair", result)
        names = [c[0] for c in result["checks"]]
        self.assertTrue(any("Python" in n for n in names))
        self.assertTrue(any("pydantic" in n for n in names))

    def test_python_below_minimum_is_rejected_by_version(self):
        Fake = type("V", (), {"major": 3, "minor": 9, "micro": 0})
        with mock.patch.object(supported.sys, "version_info", Fake):
            ok, detail = supported._check_python()
        self.assertFalse(ok)
        self.assertIn("below the minimum", detail)

    def test_latest_python_is_not_rejected_for_being_new(self):
        # A future Python (e.g. 3.99) must pass the VERSION gate — the deps
        # check, not the version number, decides whether it actually works.
        Fake = type("V", (), {"major": 3, "minor": 99, "micro": 0})
        with mock.patch.object(supported.sys, "version_info", Fake):
            ok, _ = supported._check_python()
        self.assertTrue(ok)

    def test_broken_dep_import_is_caught_functionally(self):
        # A version check would miss a shadowed/corrupt install; the functional
        # import does not. Simulate `import pydantic` raising.
        real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) \
            else __builtins__.__import__

        def boom(name, *a, **k):
            if name == "pydantic":
                raise SystemError("pydantic-core mismatch")
            return real_import(name, *a, **k)

        with mock.patch("builtins.__import__", side_effect=boom):
            ok, detail = supported._check_deps()
        self.assertFalse(ok)
        self.assertIn("pydantic", detail)


class RepairIntoVenv(unittest.TestCase):
    def test_healthy_venv_is_a_noop(self):
        with mock.patch.object(supported, "venv_is_healthy", return_value=True):
            ok, msg = supported.repair_into_venv(log=lambda *_: None)
        self.assertTrue(ok)
        self.assertIn("already healthy", msg)

    def test_no_bootstrap_python_guides_to_install(self):
        with mock.patch.object(supported, "venv_is_healthy", return_value=False), \
                mock.patch.object(supported, "find_uv_python", return_value=None), \
                mock.patch.object(supported, "find_bootstrap_python", return_value=None):
            ok, msg = supported.repair_into_venv(log=lambda *_: None)
        self.assertFalse(ok)
        self.assertIn("Install Python", msg)

    def test_the_fence_holds(self):
        # The module fence itself: the venv path is not the user's, and a
        # repair whose mocks miss a call fails here instead of installing.
        self.assertNotEqual(str(supported.VENV_DIR), _REAL_VENV)
        self.assertNotEqual(str(supported.venv_python()), _REAL_VENV + "/bin/python")
        with mock.patch.object(supported, "venv_is_healthy", return_value=False), \
                mock.patch.object(supported, "find_uv_python", return_value=None), \
                mock.patch.object(supported, "find_bootstrap_python", return_value="/usr/bin/python3"):
            with self.assertRaises(Unfenced):
                supported.repair_into_venv(log=lambda *_: None)

    def test_provisions_venv_when_broken(self):
        # venv broken at start, healthy after install; bootstrap python found.
        with mock.patch.object(supported, "venv_is_healthy", side_effect=[False, True]), \
                mock.patch.object(supported, "find_uv_python", return_value=None), \
                mock.patch.object(supported, "find_bootstrap_python", return_value="/usr/bin/python3"), \
                mock.patch.object(supported.subprocess, "run") as run:
            ok, msg = supported.repair_into_venv(log=lambda *_: None)
        self.assertTrue(ok)
        self.assertIn("Provisioned", msg)
        # venv creation + pip upgrade + dep install = 3 subprocess calls
        self.assertEqual(run.call_count, 3)
        # never the user's global — always into VENV_DIR
        venv_arg = str(supported.VENV_DIR)
        self.assertTrue(any(venv_arg in " ".join(map(str, c.args[0])) for c in run.call_args_list))

    def test_repair_targets_an_isolated_venv_not_global(self):
        # The pinned deps go into ~/.athena/venv, not a global site.
        self.assertTrue(str(supported.VENV_DIR).endswith(".athena/venv")
                        or "athena" in str(supported.VENV_DIR))
        self.assertIn("arcus-provider-runtime", supported.PINNED_DEPS[0])

    def test_repair_installs_all_that_the_health_check_imports(self):
        """arcus doesn't bring pydantic: a new venv without it was called broken, and `kb add` failed."""
        with mock.patch.object(supported.subprocess, "run") as run, \
                mock.patch.object(supported, "venv_python", return_value=Path(__file__)):
            self.assertTrue(supported.venv_is_healthy())
        asked = re.findall(r"import (\w+)", run.call_args.args[0][-1])
        self.assertEqual(sorted(asked), ["arcus", "pydantic"])
        with mock.patch.object(supported, "venv_is_healthy", side_effect=[False, True]), \
                mock.patch.object(supported, "find_uv_python", return_value=None), \
                mock.patch.object(supported, "find_bootstrap_python", return_value="/usr/bin/python3"), \
                mock.patch.object(supported.subprocess, "run") as run:
            supported.repair_into_venv(log=lambda *_: None)
        for name in asked:
            self.assertTrue(any(str(a).startswith(name) for a in run.call_args_list[-1].args[0]), f"{name} is not installed")
            self.assertIn(f'"{name}', supported.REPAIR_CMD, "the command to run by hand leaves it out")



UV_PY = "/home/u/.local/share/uv/python/cpython-3.12.9-macos-aarch64-none/bin/python3.12"
CELLAR = "/opt/homebrew/bin/python3.13"


class RepairBase(unittest.TestCase):
    """#188: the venv's base must survive a Homebrew upgrade.
    A venv made from a Cellar python points into the Cellar, and a minor
    upgrade leaves it dangling. Repair uses a uv-managed python that already
    exists; failing that it warns about the Cellar base and asks before any
    `uv python install` (a download), answering no unless the user says yes."""

    def repair(self, *, uv_found=(None,), boot=CELLAR, cellar=True, uv="/x/uv", ask=None):
        logs, calls = [], []

        def run(cmd, *a, **k):
            calls.append([str(c) for c in cmd])
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(supported, "venv_is_healthy", side_effect=[False, True]), \
                mock.patch.object(supported, "find_uv_python", side_effect=list(uv_found)), \
                mock.patch.object(supported, "find_bootstrap_python", return_value=boot), \
                mock.patch.object(supported, "is_homebrew_cellar", lambda exe: cellar and exe == CELLAR), \
                mock.patch.object(supported.shutil, "which", lambda n: uv if n == "uv" else None), \
                mock.patch.object(supported.subprocess, "run", side_effect=run):
            ok, msg = supported.repair_into_venv(log=logs.append, ask=ask)
        return ok, msg, logs, calls

    @staticmethod
    def venv_base(calls):
        made = [c for c in calls if "-m" in c and "venv" in c]
        assert len(made) == 1, calls
        return made[0][0]

    def test_an_existing_uv_managed_python_is_the_base(self):
        asked = []
        ok, _, _, calls = self.repair(uv_found=(UV_PY,), ask=lambda q: asked.append(q) or True)
        self.assertTrue(ok)
        self.assertEqual(self.venv_base(calls), UV_PY)
        self.assertEqual(asked, [], "nothing to ask")
        self.assertFalse(any("install" in c and "python" in c and c[0] == "/x/uv" for c in calls))

    def test_a_cellar_base_warns_and_asks_and_no_means_no_download(self):
        asked = []
        ok, _, logs, calls = self.repair(ask=lambda q: asked.append(q) or False)
        self.assertTrue(ok)
        self.assertEqual(len(asked), 1)
        self.assertRegex(asked[0], r"(?i)download")
        self.assertRegex(asked[0], r"\[y/N\]")
        self.assertTrue(any("Homebrew" in l and "kb doctor --fix" in l for l in logs), logs)
        self.assertFalse(any(c[:3] == ["/x/uv", "python", "install"] for c in calls), calls)
        self.assertEqual(self.venv_base(calls), CELLAR, "built anyway, with the warning")

    def test_a_cellar_base_and_a_yes_installs_a_uv_python_and_uses_it(self):
        ok, _, _, calls = self.repair(uv_found=(None, UV_PY), ask=lambda q: True)
        self.assertTrue(ok)
        installs = [c for c in calls if c[:3] == ["/x/uv", "python", "install"]]
        self.assertEqual(len(installs), 1, calls)
        self.assertEqual(self.venv_base(calls), UV_PY)

    def test_no_one_to_ask_means_no(self):
        ok, _, logs, calls = self.repair(ask=None)
        self.assertTrue(ok)
        self.assertFalse(any(c[:3] == ["/x/uv", "python", "install"] for c in calls), calls)
        self.assertTrue(any("Homebrew" in l for l in logs), logs)

    def test_without_uv_a_cellar_base_only_warns(self):
        asked = []
        ok, _, logs, calls = self.repair(uv=None, ask=lambda q: asked.append(q) or True)
        self.assertTrue(ok)
        self.assertEqual(asked, [], "no uv: nothing to offer")
        self.assertTrue(any("Homebrew" in l for l in logs), logs)

    def test_a_base_outside_the_cellar_neither_warns_nor_asks(self):
        asked = []
        ok, _, logs, calls = self.repair(boot="/usr/local/bin/python3.12", cellar=False,
                                         ask=lambda q: asked.append(q) or True)
        self.assertTrue(ok)
        self.assertEqual(asked, [])
        self.assertFalse(any("Homebrew" in l for l in logs), logs)


class FindUvPython(unittest.TestCase):
    def test_asks_uv_for_a_managed_python_and_never_lets_it_download(self):
        seen = {}

        def run(cmd, *a, **k):
            seen["cmd"], seen["env"] = [str(c) for c in cmd], k.get("env") or {}
            return mock.Mock(returncode=0, stdout=UV_PY + "\n", stderr="")

        with mock.patch.object(supported.shutil, "which", lambda n: "/x/uv" if n == "uv" else None), \
                mock.patch.object(supported.subprocess, "run", side_effect=run), \
                mock.patch.object(supported.os.path, "isfile", lambda p: p == UV_PY):
            self.assertEqual(supported.find_uv_python(), UV_PY)
        self.assertEqual(seen["cmd"][:3], ["/x/uv", "python", "find"])
        self.assertEqual(seen["env"].get("UV_PYTHON_PREFERENCE"), "only-managed")
        self.assertEqual(seen["env"].get("UV_PYTHON_DOWNLOADS"), "never")

    def test_no_uv_or_nothing_found_is_none(self):
        with mock.patch.object(supported.shutil, "which", lambda n: None):
            self.assertIsNone(supported.find_uv_python())
        with mock.patch.object(supported.shutil, "which", lambda n: "/x/uv"), \
                mock.patch.object(supported.subprocess, "run",
                                  return_value=mock.Mock(returncode=2, stdout="", stderr="not found")):
            self.assertIsNone(supported.find_uv_python())

    def test_cellar_detection_follows_links(self):
        with mock.patch.object(supported.os.path, "realpath",
                               lambda p: "/opt/homebrew/Cellar/python@3.13/3.13.1/Frameworks/Python.framework/Versions/3.13/bin/python3.13"):
            self.assertTrue(supported.is_homebrew_cellar("/opt/homebrew/bin/python3.13"))
        with mock.patch.object(supported.os.path, "realpath", lambda p: UV_PY):
            self.assertFalse(supported.is_homebrew_cellar(UV_PY))


class DoctorAsks(unittest.TestCase):
    """kb doctor --fix asks only on a terminal; anywhere else the answer is no."""

    def ask(self, tty, answer):
        import cmd_doctor
        with mock.patch.object(cmd_doctor.sys.stdin, "isatty", return_value=tty), \
                mock.patch("builtins.input", return_value=answer) as inp:
            return cmd_doctor.ask_yes_no("Download? [y/N] "), inp.call_count

    def test_only_an_explicit_yes_on_a_terminal_is_yes(self):
        self.assertEqual(self.ask(True, "y"), (True, 1))
        self.assertEqual(self.ask(True, "yes"), (True, 1))
        self.assertEqual(self.ask(True, ""), (False, 1))
        self.assertEqual(self.ask(True, "n"), (False, 1))
        self.assertEqual(self.ask(False, "y"), (False, 0))

    def test_doctor_fix_passes_its_question_to_repair(self):
        import cmd_doctor
        with mock.patch.object(supported, "check_environment",
                               return_value={"ok": False, "checks": [], "repair": "r"}), \
                mock.patch.object(supported, "repair_into_venv", return_value=(True, "ok")) as rep:
            cmd_doctor.handle(["--fix"], ".")
        self.assertIs(rep.call_args.kwargs.get("ask"), cmd_doctor.ask_yes_no)


if __name__ == "__main__":
    unittest.main()
