"""#254: `kb config set llm` sets what actually runs, and stores no keys.

Before: `kb config set llm ollama|claude|openai|gemini [--key KEY]` wrote a
provider and a plain-text api_key to .athena/config.json that nothing read.
Now:
  * `kb config set llm local --base-url URL --model NAME` writes the local
    backend the model runner reads; a non-loopback URL is refused;
  * `kb config set llm claude` resets to the default (the claude CLI);
  * openai, gemini, ollama and `--key` refuse with a message saying what
    replaced them, and leave the config unchanged;
  * no key is ever written;
  * the profile can't be set, changed or removed through kb config.

Run from vault root:
    python3 -m pytest tests/test_kb_config_llm.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BODY = ROOT / "bin" / "lib" / "_config_body.py"


def _vault(config=None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="athena-kbconfig-"))
    if config is not None:
        (root / ".athena").mkdir()
        (root / ".athena" / "config.json").write_text(json.dumps(config))
    return root


def _kb(root: Path, *args):
    return subprocess.run([sys.executable, str(BODY), str(root), *args], capture_output=True, text=True, timeout=30)


def _cfg(root: Path):
    p = root / ".athena" / "config.json"
    return json.loads(p.read_text()) if p.exists() else None


class SetLlm(unittest.TestCase):
    def test_local_backend_is_written(self):
        v = _vault({"clippings": {"enabled": True}})
        r = _kb(v, "set", "llm", "local", "--base-url", "http://127.0.0.1:11540/v1", "--model", "qwen4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(_cfg(v), {"clippings": {"enabled": True},
                                   "llm": {"backend": "local", "base_url": "http://127.0.0.1:11540/v1", "model": "qwen4"}})

    def test_local_needs_both_flags_and_a_loopback_url(self):
        for args in (["--model", "q"], ["--base-url", "http://127.0.0.1:1/v1"],
                     ["--base-url", "http://10.0.0.2:11540/v1", "--model", "q"],
                     ["--base-url", "http://example.com/v1", "--model", "q"]):
            v = _vault({"llm": {"backend": "claude-cli"}})
            r = _kb(v, "set", "llm", "local", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertEqual(_cfg(v), {"llm": {"backend": "claude-cli"}}, args)
        r = _kb(_vault(), "set", "llm", "local", "--base-url", "http://10.0.0.2/v1", "--model", "q")
        self.assertIn("loopback", r.stdout + r.stderr)

    def test_claude_resets_to_the_default(self):
        v = _vault({"llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1", "model": "q"}})
        r = _kb(v, "set", "llm", "claude")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(_cfg(v), {"llm": {"backend": "claude-cli"}})

    def test_removed_options_refuse_and_say_what_replaced_them(self):
        for args in (["openai", "--key", "sk-test"], ["gemini", "--key", "g"], ["ollama"], ["claude", "--key", "k"]):
            v = _vault({"llm": {"backend": "claude-cli"}})
            r = _kb(v, "set", "llm", *args)
            out = r.stdout + r.stderr
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("kb config set llm local --base-url", out, args)
            self.assertIn("no longer", out, args)
            self.assertEqual(_cfg(v), {"llm": {"backend": "claude-cli"}}, args)
            self.assertNotIn("sk-test", (v / ".athena" / "config.json").read_text())

    def test_no_key_is_ever_written(self):
        v = _vault()
        _kb(v, "set", "llm", "local", "--base-url", "http://127.0.0.1:1/v1", "--model", "q", "--key", "SECRET")
        p = v / ".athena" / "config.json"
        self.assertFalse(p.exists() and "SECRET" in p.read_text())


class Profile(unittest.TestCase):
    def test_kb_config_cannot_touch_the_profile(self):
        for args in (["set", "profile", "untrusted-content"], ["set", "profile", "none"], ["unset", "profile"]):
            v = _vault({"profile": "untrusted-content", "llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1",
                                                             "model": "q"}})
            before = (v / ".athena" / "config.json").read_text()
            r = _kb(v, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("profile", r.stdout + r.stderr)
            self.assertEqual((v / ".athena" / "config.json").read_text(), before, args)

    def test_set_llm_claude_is_refused_in_untrusted_content(self):
        v = _vault({"profile": "untrusted-content", "llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1",
                                                         "model": "q"}})
        before = (v / ".athena" / "config.json").read_text()
        r = _kb(v, "set", "llm", "claude")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("untrusted-content", r.stdout + r.stderr)
        self.assertEqual((v / ".athena" / "config.json").read_text(), before)


class CorruptConfig(unittest.TestCase):
    def test_a_corrupt_config_is_never_overwritten(self):
        for bad in ('{"profile": "untrusted-content", "llm": ', "[1, 2]", "not json"):
            for args in (["set", "llm", "claude"], ["set", "llm", "local", "--base-url", "http://127.0.0.1:1/v1",
                                                     "--model", "q"], ["set", "clippings", "enabled"],
                         ["unset", "llm"]):
                v = _vault()
                (v / ".athena").mkdir()
                (v / ".athena" / "config.json").write_text(bad)
                r = _kb(v, *args)
                self.assertNotEqual(r.returncode, 0, (bad, args))
                self.assertIn("config.json", r.stdout + r.stderr)
                self.assertEqual((v / ".athena" / "config.json").read_text(), bad, (bad, args))


class Show(unittest.TestCase):
    def test_show_never_prints_a_leftover_key_and_says_how_to_delete_it(self):
        v = _vault({"llm": {"provider": "openai", "api_key": "sk-abcdefghijklmnop"}})
        r = _kb(v)
        out = r.stdout + r.stderr
        self.assertNotIn("abcdefgh", out)
        self.assertIn("kb config unset llm", out)


class InitStep(unittest.TestCase):
    """athena init's model question (server/athena/__main__.py _ask_page_model)."""

    def _run(self, answers):
        sys.path.insert(0, str(ROOT / "server"))
        from unittest import mock
        import athena.__main__ as init  # noqa: E402
        prompts = []

        def ask(prompt, default=""):
            prompts.append(prompt)
            return answers.pop(0) if answers else ""
        with mock.patch.object(init, "_ask", ask):
            return init._ask_page_model(), prompts

    def test_enter_keeps_the_claude_cli_and_no_key_is_asked(self):
        out, prompts = self._run([""])
        self.assertEqual(out, ("", ""))
        self.assertFalse(any("key" in p.lower() for p in prompts), prompts)

    def test_a_loopback_url_and_model(self):
        out, prompts = self._run(["http://127.0.0.1:11540/v1", "qwen4"])
        self.assertEqual(out, ("http://127.0.0.1:11540/v1", "qwen4"))
        self.assertFalse(any("key" in p.lower() for p in prompts), prompts)

    def test_a_non_loopback_url_is_refused(self):
        out, prompts = self._run(["http://10.0.0.2:11540/v1", "qwen4"])
        self.assertEqual(out, ("", ""))
        self.assertEqual(len(prompts), 1, "no model is asked for after a refusal")

    def test_init_writes_no_api_key(self):
        src = (ROOT / "server" / "athena" / "__main__.py").read_text(encoding="utf-8")
        self.assertNotIn("api_key", src)


if __name__ == "__main__":
    unittest.main()
