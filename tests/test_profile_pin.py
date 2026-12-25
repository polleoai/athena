"""The launcher pins the untrusted-content profile (#260).

Until #260 the profile lived only in the vault's own .athena/config.json, so a vault
shipped without it, or a sync / checkout / conflict rename that dropped the file,
silently ran unrestricted. Now `make-vault-launcher.py --untrusted` bakes
ATHENA_PROFILE=untrusted-content into the launcher's cleared environment, and
restrict and model_runner read one helper (profile_pin): the pin wins, the file can
only add to it, and an unknown pin value fails closed.

Run from the repo root:
    python3 -m pytest tests/test_profile_pin.py -v
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
KB = ROOT / "bin" / "kb"
MAKE = ROOT / "scripts" / "make-vault-launcher.py"
BODY = LIB / "_config_body.py"
PIN = "ATHENA_PROFILE"
UNTRUSTED = "untrusted-content"
BAD_PINS = ("", "none", "off", "Untrusted-Content", "untrusted_content", "untrusted-content ")


def _vault(config=None, raw_config=None) -> Path:
    v = Path(tempfile.mkdtemp(prefix="athena-pin-")).resolve()
    for d in (".athena", "wiki/topics", "raw/webpages/artifacts", "inbox"):
        (v / d).mkdir(parents=True)
    (v / "CLAUDE.md").write_text("# a vault\n")
    if config is not None:
        (v / ".athena" / "config.json").write_text(json.dumps(config))
    if raw_config is not None:
        (v / ".athena" / "config.json").write_text(raw_config)
    return v


def _env(pin=None, **extra) -> dict:
    env = {k: val for k, val in os.environ.items() if k not in (PIN, "ATHENA_VAULT_ROOT", "KB_ROOT")}
    if pin is not None:
        env[PIN] = pin
    env.update(extra)
    return env


def _py(code: str, pin=None):
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(LIB)!r})\n" + code],
                       capture_output=True, text=True, timeout=60, env=_env(pin))
    assert r.returncode == 0, r.stderr
    return ast.literal_eval(r.stdout.strip().splitlines()[-1])


def _restricted(v: Path, pin=None):
    return _py(f"import restrict; print(repr(restrict.restricted({str(v)!r})))", pin)


def _llm(v: Path, pin=None):
    """read_llm_config, the runner it builds (claude never spawned), and claude_cli_allowed."""
    code = (f"import model_runner as m\n"
            f"c = m.read_llm_config({str(v)!r})\n"
            f"calls = []\n"
            f"r = m.create_runner(c, spawn_claude=lambda *a: calls.append(a) or 'x')\n"
            f"out = r.run_once('P')\n"
            f"print(repr((c, r.backend, r.reason, out, calls, m.claude_cli_allowed({str(v)!r}))))")
    return _py(code, pin)


class Restricted(unittest.TestCase):
    def test_a_pin_with_no_config_file_is_restricted(self):
        why = _restricted(_vault(), pin=UNTRUSTED)
        self.assertIsNotNone(why)
        self.assertIn(UNTRUSTED, why)

    def test_a_pin_with_a_null_or_missing_profile_is_restricted(self):
        for cfg in ({"profile": None}, {}, {"llm": {"backend": "claude-cli"}}):
            with self.subTest(cfg=cfg):
                self.assertIn(UNTRUSTED, _restricted(_vault(cfg), pin=UNTRUSTED) or "")

    def test_an_unknown_pin_value_fails_closed(self):
        for pin in BAD_PINS:
            with self.subTest(pin=pin):
                why = _restricted(_vault(), pin=pin)
                self.assertIsNotNone(why, "an unknown pin restricts")
                self.assertIn(PIN, why, "and says it was the pin")

    def test_without_a_pin_nothing_changes(self):
        self.assertIsNone(_restricted(_vault()))
        self.assertIn(UNTRUSTED, _restricted(_vault({"profile": UNTRUSTED})))


class ModelRunner(unittest.TestCase):
    def assertClaudeRefused(self, res, msg=""):
        cfg, backend, reason, out, calls, allowed = res
        self.assertEqual(backend, "refused", msg)
        self.assertIsNone(out, msg)
        self.assertEqual(calls, [], f"the claude CLI never ran {msg}")
        self.assertFalse(allowed[0], msg)
        return cfg, reason

    def test_a_pin_with_no_config_refuses_the_claude_cli(self):
        cfg, reason = self.assertClaudeRefused(_llm(_vault(), pin=UNTRUSTED))
        self.assertEqual(cfg["profile"], UNTRUSTED)
        self.assertIn(UNTRUSTED, reason)

    def test_a_pin_beats_a_null_profile_and_a_claude_backend(self):
        for cfg in ({"profile": None}, {"llm": {"backend": "claude-cli"}}, {"profile": None, "llm": {"provider": "claude"}}):
            with self.subTest(cfg=cfg):
                c, _ = self.assertClaudeRefused(_llm(_vault(cfg), pin=UNTRUSTED), cfg)
                self.assertEqual(c["profile"], UNTRUSTED)

    def test_an_unknown_pin_value_refuses(self):
        for pin in BAD_PINS:
            with self.subTest(pin=pin):
                c, _ = self.assertClaudeRefused(_llm(_vault(), pin=pin), pin)
                self.assertIn(PIN, c["error"] or "")

    def test_a_pinned_vault_still_runs_its_local_model(self):
        cfg, backend, reason, out, calls, allowed = _llm(
            _vault({"llm": {"backend": "local", "base_url": "http://127.0.0.1:9/v1", "model": "q"}}), pin=UNTRUSTED)
        self.assertEqual(backend, "local", reason)
        self.assertEqual(cfg["profile"], UNTRUSTED)
        self.assertEqual(calls, [])

    def test_without_a_pin_nothing_changes(self):
        cfg, backend, *_ = _llm(_vault())
        self.assertEqual((cfg["profile"], backend), (None, "claude-cli"))


class KbConfig(unittest.TestCase):
    def _kb(self, v, *args, pin=UNTRUSTED):
        return subprocess.run([sys.executable, str(BODY), str(v), *args], capture_output=True, text=True,
                              timeout=30, env=_env(pin))

    def test_set_llm_claude_is_refused_when_pinned_even_with_no_config(self):
        v = _vault()
        r = self._kb(v, "set", "llm", "claude")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(UNTRUSTED, r.stdout + r.stderr)
        self.assertFalse((v / ".athena" / "config.json").exists(), "nothing written")

    def test_the_profile_cannot_be_unset_when_pinned(self):
        v = _vault({"llm": {"backend": "local", "base_url": "http://127.0.0.1:9/v1", "model": "q"}})
        before = (v / ".athena" / "config.json").read_text()
        for args in (["unset", "profile"], ["set", "profile", "none"]):
            with self.subTest(args=args):
                r = self._kb(v, *args)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual((v / ".athena" / "config.json").read_text(), before)

    def test_show_says_the_profile_is_pinned(self):
        for v in (_vault(), _vault({"llm": {"backend": "local", "base_url": "http://127.0.0.1:9/v1", "model": "q"}})):
            with self.subTest(v=v):
                r = self._kb(v, "show")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(UNTRUSTED, r.stdout)
                self.assertIn("pinned", r.stdout)


class Launcher(unittest.TestCase):
    def _make(self, v, *flags):
        out = Path(tempfile.mkdtemp(prefix="athena-pin-launch-")).resolve() / "kb"
        r = subprocess.run([sys.executable, str(MAKE), "--vault", str(v), "--code", str(ROOT), "--out", str(out),
                            *flags], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return out

    def test_untrusted_bakes_the_pin_into_the_cleared_environment(self):
        body = self._make(_vault(), "--untrusted").read_text()
        line = next(ln for ln in body.splitlines() if "env -i" in ln)
        self.assertIn(f"{PIN}={UNTRUSTED}", line, "inside env -i, so the caller can't drop it")
        self.assertLess(line.index(f"{PIN}="), line.index(" -I "), "set before python starts")

    def test_without_untrusted_there_is_no_pin(self):
        self.assertNotIn(PIN, self._make(_vault()).read_text())

    def test_a_pinned_launcher_refuses_capture_with_the_config_deleted(self):
        # capture-deep with no URL never fetches: unpinned it prints its usage, pinned it is refused first.
        v = _vault({"profile": UNTRUSTED})
        out = self._make(v, "--untrusted")
        (v / ".athena" / "config.json").unlink()
        r = subprocess.run([str(out), "capture-deep"], capture_output=True, text=True, env=_env(), cwd=str(v),
                           timeout=120)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(UNTRUSTED, r.stderr)
        self.assertNotIn("Usage: kb capture-deep", r.stderr)

    def test_a_pinned_launcher_refuses_with_a_null_profile(self):
        v = _vault({"profile": None})
        out = self._make(v, "--untrusted")
        r = subprocess.run([str(out), "capture-deep"], capture_output=True, text=True, env=_env(), cwd=str(v),
                           timeout=120)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(UNTRUSTED, r.stderr)

    def test_rewriting_a_pinned_launcher_without_untrusted_is_refused(self):
        v = _vault()
        out = self._make(v, "--untrusted")
        before = out.read_text()
        r = subprocess.run([sys.executable, str(MAKE), "--vault", str(v), "--code", str(ROOT), "--out", str(out)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--untrusted", r.stderr)
        self.assertEqual(out.read_text(), before, "the pinned launcher is left as it was")

    def test_a_vault_whose_config_is_untrusted_or_unreadable_needs_untrusted(self):
        for v in (_vault({"profile": UNTRUSTED}), _vault(raw_config="{oops")):
            with self.subTest(v=v):
                out = Path(tempfile.mkdtemp(prefix="athena-pin-launch-")).resolve() / "kb"
                r = subprocess.run([sys.executable, str(MAKE), "--vault", str(v), "--code", str(ROOT), "--out",
                                    str(out)], capture_output=True, text=True, timeout=60, env=_env())
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("--untrusted", r.stderr)
                self.assertFalse(out.exists(), "no unpinned launcher is written")

    def test_a_caller_cannot_override_the_pin(self):
        v = _vault()
        out = self._make(v, "--untrusted")
        r = subprocess.run([str(out), "capture-deep"], capture_output=True, text=True, env=_env(pin="none"),
                           cwd=str(v), timeout=120)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(UNTRUSTED, r.stderr)


class Children(unittest.TestCase):
    def test_the_pin_survives_the_child_environment(self):
        # kb's restricted children get CHILD_ENV on top of their environment; it must not drop the pin.
        self.assertNotIn(PIN, _py("import restrict; print(repr(sorted(restrict.CHILD_ENV)))"))

    def test_a_child_of_a_pinned_command_sees_the_pin_and_the_fence(self):
        v = _vault()  # no config.json at all
        code = (f"import restrict, subprocess\n"
                f"assert restrict.enter('stats', {str(v)!r}) is None\n"
                f"r = subprocess.run([sys.executable, '-c', 'import os; print(repr((os.environ.get(\\'{PIN}\\'), "
                f"bool(os.environ.get(\\'ATHENA_NETWORK_RESTRICTED\\')))))'], capture_output=True, text=True)\n"
                f"print(r.stdout.strip())")
        self.assertEqual(_py(code, pin=UNTRUSTED), (UNTRUSTED, True))


class AllowedCommands(unittest.TestCase):
    def test_an_allowed_command_runs_under_the_guard_when_pinned_with_no_config(self):
        v = _vault()
        code = (f"import restrict, socket\n"
                f"assert restrict.enter('stats', {str(v)!r}) is None\n"
                f"s = socket.socket()\n"
                f"s.settimeout(3)  # its own bound: without the guard the attempt fails, never hangs\n"
                f"try:\n"
                f"    s.connect(('192.0.2.1', 80)); print(repr('connected'))\n"
                f"except restrict.RestrictedNetwork:\n"
                f"    print(repr('refused'))\n"
                f"except OSError as e:\n"
                f"    print(repr('oserror ' + type(e).__name__))\n"
                f"finally:\n"
                f"    s.close()")
        self.assertEqual(_py(code, pin=UNTRUSTED), "refused")

    def test_vision_is_off_when_pinned_with_no_config(self):
        v = _vault()
        img = v / "raw" / "x.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n")
        code = (f"import canonical_source\nfrom pathlib import Path\ncalls = []\n"
                f"out = canonical_source.extract_via_vision([Path({str(img)!r})], vault_root={str(v)!r}, "
                f"spawn_claude=lambda *a: calls.append(a) or 'x')\n"
                f"print(repr((out, calls)))")
        self.assertEqual(_py(code, pin=UNTRUSTED), ([], []))


if __name__ == "__main__":
    unittest.main()
