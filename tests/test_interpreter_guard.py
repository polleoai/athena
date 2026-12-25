"""Tests for bin/lib/interpreter_guard.py — the kb self-healing interpreter
selection policy.

Covers the pure decision function `choose_reexec_target`: when kb is launched
under a broken global Python, it must re-exec into the controlled ~/.athena/venv;
when it's already on a trusted/healthy interpreter, it must NOT re-exec (and must
not pay the pydantic-import probe cost on the trusted fast path).

Run from vault root:  python3 -m pytest tests/test_interpreter_guard.py -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import interpreter_guard as ig  # noqa: E402

VENV = "/home/u/.athena/venv/bin/python"
GLOBAL = "/usr/bin/python3"  # the broken global interpreter
OTHER = "/opt/homebrew/bin/python3.13"


def _raises_if_called():
    def _fn():
        raise AssertionError("current_healthy must not be probed on trusted exe")
    return _fn


class ChooseReexecTarget(unittest.TestCase):
    def test_frozen_binary_never_reexecs(self):
        self.assertIsNone(ig.choose_reexec_target(
            GLOBAL, _raises_if_called(), env={}, venv_py=VENV,
            venv_healthy=lambda: True, frozen=True))

    def test_reexec_flag_prevents_loop(self):
        self.assertIsNone(ig.choose_reexec_target(
            GLOBAL, _raises_if_called(), env={ig.REEXEC_FLAG: "1"},
            venv_py=VENV, venv_healthy=lambda: True, frozen=False))

    def test_already_on_venv_is_trusted_without_probe(self):
        # cur == venv: return None and DO NOT call current_healthy (fast path).
        self.assertIsNone(ig.choose_reexec_target(
            VENV, _raises_if_called(), env={}, venv_py=VENV,
            venv_healthy=lambda: True, frozen=False))

    def test_already_on_athena_python_override_is_trusted(self):
        self.assertIsNone(ig.choose_reexec_target(
            OTHER, _raises_if_called(), env={"ATHENA_PYTHON": OTHER},
            venv_py=VENV, venv_healthy=lambda: True, frozen=False))

    def test_untrusted_but_healthy_interpreter_is_left_alone(self):
        # A non-venv interpreter that CAN import pydantic should keep running.
        self.assertIsNone(ig.choose_reexec_target(
            OTHER, lambda: True, env={}, venv_py=VENV,
            venv_healthy=lambda: True, frozen=False))

    def test_broken_global_reexecs_into_healthy_venv(self):
        self.assertEqual(VENV, ig.choose_reexec_target(
            GLOBAL, lambda: False, env={}, venv_py=VENV,
            venv_healthy=lambda: True, frozen=False))

    def test_broken_global_with_unhealthy_venv_stays_put(self):
        # Nothing healthy to jump to — return None so the actionable pydantic
        # error surfaces ("run kb doctor --fix") instead of a re-exec loop.
        self.assertIsNone(ig.choose_reexec_target(
            GLOBAL, lambda: False, env={}, venv_py=VENV,
            venv_healthy=lambda: False, frozen=False))

    def test_explicit_override_wins_over_venv_without_probe(self):
        # ATHENA_PYTHON set to a non-current interpreter: honor it directly,
        # never probing the venv health.
        def _venv_healthy():
            raise AssertionError("venv_healthy must not be probed when override set")
        self.assertEqual(OTHER, ig.choose_reexec_target(
            GLOBAL, lambda: False, env={"ATHENA_PYTHON": OTHER},
            venv_py=VENV, venv_healthy=_venv_healthy, frozen=False))

    def test_no_self_reexec_when_override_equals_current(self):
        # ATHENA_PYTHON points at the (broken) current interpreter and the venv
        # is unavailable: don't re-exec into ourselves.
        self.assertIsNone(ig.choose_reexec_target(
            GLOBAL, lambda: False, env={"ATHENA_PYTHON": GLOBAL},
            venv_py=None, venv_healthy=lambda: False, frozen=False))



class _Exec(Exception):
    pass


class MaybeReexec(unittest.TestCase):
    """maybe_reexec end to end, with execv stubbed (#188 S4): an interpreter
    below the 3.11 floor is not healthy even when pydantic imports, and the
    re-exec hands ATHENA_PYTHON to the children."""

    def run_guard(self, version, venv_ok=True):
        import os
        from unittest import mock
        import supported
        calls = []

        def execv(path, argv):
            calls.append((path, argv, os.environ.get("ATHENA_PYTHON"), os.environ.get(ig.REEXEC_FLAG)))
            raise _Exec()

        env = {k: v for k, v in os.environ.items() if k not in ("ATHENA_PYTHON", ig.REEXEC_FLAG)}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ig.sys, "executable", GLOBAL), \
                mock.patch.object(ig.sys, "version_info", version), \
                mock.patch.object(ig, "_is_frozen", lambda: False), \
                mock.patch.object(supported, "venv_python", lambda *a: Path(VENV)), \
                mock.patch.object(supported, "venv_is_healthy", lambda *a: venv_ok), \
                mock.patch.object(ig.os, "execv", execv):
            try:
                ig.maybe_reexec()
            except _Exec:
                pass
        return calls

    def test_below_the_floor_reexecs_into_the_venv_even_if_pydantic_imports(self):
        calls = self.run_guard((3, 10, 14, "final", 0))
        self.assertEqual(len(calls), 1)
        path, argv, athena_py, flag = calls[0]
        self.assertEqual(path, VENV)
        self.assertEqual(argv[0], VENV)
        self.assertEqual(athena_py, VENV, "children inherit the chosen interpreter")
        self.assertEqual(flag, "1", "the re-exec'd kb never re-execs again")

    def test_at_the_floor_with_pydantic_stays_put(self):
        self.assertEqual(self.run_guard((3, 11, 0, "final", 0)), [])

    def test_below_the_floor_with_no_healthy_venv_stays_put(self):
        self.assertEqual(self.run_guard((3, 10, 14, "final", 0), venv_ok=False), [])


if __name__ == "__main__":
    unittest.main()
