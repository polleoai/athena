"""#254, Python side: the model runner's twin for bin/lib (canonical_source's vision step).

Same contract as src/athena/model-runner.js:
  * .athena/config.json `llm` picks the backend: `claude-cli` (default, today's
    behaviour) or `local` (an OpenAI-compatible endpoint on loopback only);
  * `profile: "untrusted-content"` refuses the claude CLI and never spawns it;
  * the local backend posts plain chat completions: no tools, no key;
  * an unreadable config refuses; it never falls back to claude.
Vision: the claude CLI as today (same argv), a local vision model only when
`llm.vision_model` is set with the local backend, and off in the profile.

Run from vault root:
    python3 -m pytest tests/test_model_runner.py -v
"""
from __future__ import annotations

import base64
import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import canonical_source  # noqa: E402
import model_runner  # noqa: E402


def _vault(config=None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="athena-runner-py-"))
    if config is not None:
        (root / ".athena").mkdir()
        (root / ".athena" / "config.json").write_text(config if isinstance(config, str) else json.dumps(config))
    return root


class _Stub:
    """A loopback stand-in for llama-server."""

    def __init__(self, reply):
        self.seen = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = None
                outer.seen.append({"path": self.path, "headers": dict(self.headers), "body": body})
                status, payload = reply(body)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload.encode() if isinstance(payload, str) else json.dumps(payload).encode())

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _chat(content):
    return 200, {"choices": [{"message": {"role": "assistant", "content": content}}]}


class ClaudeSpy:
    def __init__(self, reply="none"):
        self.calls, self.reply = [], reply

    def __call__(self, argv, stdin=None):
        self.calls.append(argv)
        self.stdin = stdin
        if stdin is None:
            return self.reply
        return json.dumps({"type": "system"}) + "\n" + json.dumps({"type": "result", "is_error": False, "result": self.reply}) + "\n"


class LoopbackUrl(unittest.TestCase):
    def test_loopback_is_accepted_and_localhost_means_127_0_0_1(self):
        for url, host in [("http://127.0.0.1:11540/v1", "127.0.0.1"), ("http://127.8.9.10/v1", "127.8.9.10"),
                          ("http://[::1]:8080/v1", "::1"), ("http://localhost:11540/v1", "127.0.0.1"),
                          ("https://127.0.0.1/v1", "127.0.0.1")]:
            r = model_runner.loopback_url(url)
            self.assertTrue(r["ok"], f"{url}: {r['reason']}")
            self.assertEqual(r["host"], host, url)

    def test_anything_else_is_refused_with_a_reason(self):
        for url in ["http://10.0.0.5/v1", "http://192.168.1.2/v1", "http://0.0.0.0/v1", "http://example.com/v1",
                    "http://127.0.0.1.nip.io/v1", "http://localhost.evil.test/v1", "http://[::ffff:7f00:1]/v1",
                    "http://user:pw@127.0.0.1/v1", "file:///etc/passwd", "ftp://127.0.0.1/", "", "not a url",
                    "http://[::2]/v1", "http://\u0661\u0662\u0667.0.0.1/v1", "http://\uff11\uff12\uff17.0.0.1/v1",
                    None, 42]:
            r = model_runner.loopback_url(url)
            self.assertFalse(r["ok"], repr(url))
            self.assertGreater(len(r["reason"]), 5, repr(url))


class Config(unittest.TestCase):
    def test_default_is_the_claude_cli(self):
        self.assertEqual(model_runner.read_llm_config(_vault()),
                         {"backend": "claude-cli", "base_url": None, "model": None, "vision_model": None,
                          "profile": None, "error": None})
        self.assertEqual(model_runner.read_llm_config(_vault({"llm": {"provider": "ollama"}}))["backend"], "claude-cli")

    def test_local_backend(self):
        c = model_runner.read_llm_config(_vault({"llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1",
                                                         "model": "q", "vision_model": "qv"}}))
        self.assertEqual((c["backend"], c["base_url"], c["model"], c["vision_model"]),
                         ("local", "http://127.0.0.1:1/v1", "q", "qv"))

    def test_errors(self):
        for cfg in ("{nope", "[]", {"llm": {"backend": "openai"}}, {"llm": "x"}, {"profile": "untrusted_content"},
                    {"profile": "Untrusted-Content"}, {"profile": ""}):
            c = model_runner.read_llm_config(_vault(cfg))
            self.assertTrue(c["error"], cfg)
            self.assertEqual(model_runner.create_runner(c, spawn_claude=ClaudeSpy()).backend, "refused", cfg)

    def test_claude_cli_allowed_only_for_a_plain_claude_vault(self):
        self.assertTrue(model_runner.claude_cli_allowed(_vault())[0])
        self.assertTrue(model_runner.claude_cli_allowed(_vault({"llm": {"backend": "claude-cli"}}))[0])
        for cfg in ({"profile": "untrusted-content"}, "{nope",
                    {"llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1", "model": "q"}}):
            ok, why = model_runner.claude_cli_allowed(_vault(cfg))
            self.assertFalse(ok, cfg)
            self.assertGreater(len(why), 10, cfg)


class Runner(unittest.TestCase):
    def test_local_posts_plain_chat_completions_no_tools_no_key(self):
        s = _Stub(lambda body: _chat("REPLY"))
        try:
            spy = ClaudeSpy()
            r = model_runner.create_runner({"backend": "local", "base_url": s.base, "model": "qwen4",
                                            "vision_model": None, "profile": None, "error": None}, spawn_claude=spy)
            self.assertEqual(r.backend, "local")
            self.assertEqual(r.run_once("THE PROMPT"), "REPLY")
            self.assertEqual(spy.calls, [])
            seen = s.seen[0]
            self.assertEqual(seen["path"], "/v1/chat/completions")
            self.assertNotIn("Authorization", seen["headers"])
            self.assertEqual(seen["body"]["model"], "qwen4")
            self.assertEqual(seen["body"]["messages"], [{"role": "user", "content": "THE PROMPT"}])
            self.assertIs(seen["body"]["stream"], False)
            for k in ("tools", "tool_choice", "functions", "function_call"):
                self.assertNotIn(k, seen["body"])
        finally:
            s.close()

    def test_bad_local_replies_are_none(self):
        for status, payload in [(500, {"error": "x"}), (200, "{nope"), (200, {"choices": []}),
                                (200, {"choices": [{"message": {"content": 7}}]})]:
            s = _Stub(lambda body, st=status, p=payload: (st, p))
            try:
                r = model_runner.create_runner({"backend": "local", "base_url": s.base, "model": "m",
                                                "vision_model": None, "profile": None, "error": None},
                                               spawn_claude=ClaudeSpy(), timeout=3)
                self.assertIsNone(r.run_once("P"), repr(payload))
            finally:
                s.close()

    def test_a_local_failure_is_logged_never_silent(self):
        import contextlib, io
        s = _Stub(lambda body: (500, {"error": "x"}))
        try:
            r = model_runner.create_runner({"backend": "local", "base_url": s.base, "model": "m",
                                            "vision_model": None, "profile": None, "error": None},
                                           spawn_claude=ClaudeSpy(), timeout=3)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(r.run_once("P"))
            self.assertIn("local model", err.getvalue())
            self.assertIn("500", err.getvalue())
        finally:
            s.close()

    def test_non_loopback_is_refused_before_connecting(self):
        spy = ClaudeSpy()
        r = model_runner.create_runner({"backend": "local", "base_url": "http://10.1.2.3/v1", "model": "m",
                                        "vision_model": None, "profile": None, "error": None}, spawn_claude=spy)
        self.assertEqual(r.backend, "refused")
        self.assertIn("loopback", r.reason)
        self.assertIsNone(r.run_once("P"))
        self.assertEqual(spy.calls, [])

    def test_untrusted_content_refuses_claude(self):
        for llm in (None, {"backend": "claude-cli"}, {"provider": "claude"}):
            cfg = model_runner.read_llm_config(_vault({"profile": "untrusted-content", **({"llm": llm} if llm else {})}))
            spy = ClaudeSpy()
            r = model_runner.create_runner(cfg, spawn_claude=spy)
            self.assertEqual(r.backend, "refused", llm)
            self.assertIn("untrusted-content", r.reason)
            self.assertIsNone(r.run_once("P"))
            self.assertEqual(spy.calls, [])

    def test_unreadable_config_refuses(self):
        spy = ClaudeSpy()
        r = model_runner.create_runner(model_runner.read_llm_config(_vault("{nope")), spawn_claude=spy)
        self.assertEqual(r.backend, "refused")
        self.assertIsNone(r.run_once("P"))
        self.assertEqual(spy.calls, [])


class LeftoverKey(unittest.TestCase):
    def test_a_stored_key_is_reported_and_nothing_else_is(self):
        self.assertTrue(model_runner.leftover_api_key(_vault({"llm": {"provider": "openai", "api_key": "sk-x"}})))
        for cfg in (None, {"llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1", "model": "q"}},
                    {"llm": {"provider": "ollama"}}, "{nope", {"api_key": "top-level is not llm"}):
            self.assertFalse(model_runner.leftover_api_key(_vault(cfg)), cfg)

    def test_lint_reports_it_with_the_delete_command_and_only_when_it_fired(self):
        src = (LIB / "_lint_body.py").read_text(encoding="utf-8")
        at = src.index("leftover_api_key as _leftover_api_key")
        block = src[at:at + 500]
        self.assertIn("if _leftover_api_key(KB):", block, "gated: check() runs only when it fired (#239)")
        self.assertIn("kb config unset llm", block)
        self.assertLess(at, src.rindex("# SUMMARY"))


class Vision(unittest.TestCase):
    def setUp(self):
        self.img = Path(tempfile.mkdtemp()) / "page.png"
        self.img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    def test_default_vision_gives_the_claude_cli_the_image_and_no_tools(self):
        spy = ClaudeSpy("arXiv:2401.01234")
        urls = canonical_source.extract_via_vision([self.img], vault_root=_vault(), spawn_claude=spy)
        self.assertEqual(len(spy.calls), 1)
        argv = spy.calls[0]
        self.assertEqual(argv[:5], ["claude", "-p", "--tools", "", "--strict-mcp-config"])
        self.assertNotIn(str(self.img), " ".join(argv) + spy.stdin, "no path for it to open")
        image, text = json.loads(spy.stdin)["message"]["content"]
        self.assertEqual((image["source"]["media_type"], base64.b64decode(image["source"]["data"])), ("image/png", self.img.read_bytes()))
        self.assertEqual(text["text"], canonical_source._VISION_PROMPT)
        self.assertTrue(any("2401.01234" in u for u in urls), urls)

    def test_vision_sends_only_an_image(self):
        """A 'picture' that is another file, or a link to one, stays on this computer."""
        for data in (b"SECRET=1", b"%PDF-1.7", b"<svg/>", b""):
            self.img.write_bytes(data)
            spy = ClaudeSpy("arXiv:2401.01234")
            self.assertEqual(canonical_source.extract_via_vision([self.img], vault_root=_vault(), spawn_claude=spy), [])
            self.assertEqual(spy.calls, [], data)

    def test_a_failed_vision_run_gives_nothing(self):
        for out in (None, "", "not json", json.dumps({"type": "result", "is_error": True, "result": "arXiv:2401.01234"}), json.dumps({"type": "result"})):
            self.assertEqual(canonical_source.extract_via_vision([self.img], vault_root=_vault(), spawn_claude=lambda a, s: out), [], out)

    def test_untrusted_content_vision_is_off(self):
        # A live local vision model that would answer: in the profile, nothing reaches it either.
        s = _Stub(lambda body: _chat("arXiv:2401.01234"))
        try:
            for llm in ({"backend": "local", "base_url": s.base, "model": "m", "vision_model": "qv"},
                        {"backend": "claude-cli"}, None):
                spy = ClaudeSpy("arXiv:2401.01234")
                v = _vault({"profile": "untrusted-content", **({"llm": llm} if llm else {})})
                self.assertEqual(canonical_source.extract_via_vision([self.img], vault_root=v, spawn_claude=spy), [], llm)
                self.assertEqual(spy.calls, [], llm)
            self.assertEqual(s.seen, [], "the local vision model got the image")
        finally:
            s.close()

    def test_local_vision_model_gets_the_image_as_a_data_url(self):
        s = _Stub(lambda body: _chat("10.1234/abcd.5678"))
        try:
            spy = ClaudeSpy()
            v = _vault({"llm": {"backend": "local", "base_url": s.base, "model": "m", "vision_model": "qv"}})
            urls = canonical_source.extract_via_vision([self.img], vault_root=v, spawn_claude=spy)
            self.assertEqual(spy.calls, [])
            body = s.seen[0]["body"]
            self.assertEqual(body["model"], "qv")
            parts = body["messages"][0]["content"]
            self.assertEqual(parts[0], {"type": "text", "text": canonical_source._VISION_PROMPT})
            want = "data:image/png;base64," + base64.b64encode(self.img.read_bytes()).decode()
            self.assertEqual(parts[1], {"type": "image_url", "image_url": {"url": want}})
            self.assertTrue(any("10.1234/abcd.5678" in u for u in urls), urls)
        finally:
            s.close()

    def test_a_refused_vision_step_says_why(self):
        import contextlib, io
        for cfg in ("{nope", {"llm": {"backend": "local", "base_url": "http://10.0.0.2/v1", "model": "m",
                                      "vision_model": "qv"}}):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(canonical_source.extract_via_vision([self.img], vault_root=_vault(cfg),
                                                                     spawn_claude=ClaudeSpy()), [])
            self.assertIn("vision", err.getvalue(), cfg)

    def test_no_vault_means_no_vision(self):
        spy = ClaudeSpy("arXiv:2401.01234")
        self.assertEqual(canonical_source.extract_via_vision([self.img], spawn_claude=spy), [])
        self.assertEqual(spy.calls, [])

    def test_the_real_entry_point_passes_the_vault_and_the_profile_holds(self):
        from unittest import mock
        calls = []
        with mock.patch.object(model_runner, "_default_spawn_claude", lambda argv, stdin=None: calls.append(argv) or json.dumps({"type": "result", "result": "arXiv:2401.01234"})), \
                mock.patch.object(canonical_source, "_claude_on_path", lambda: True), \
                mock.patch.object(canonical_source, "extract_via_ocr", lambda paths: [], create=True):
            v = _vault({"profile": "untrusted-content"})
            urls, tier = canonical_source.discover_canonical_sources("no ids here", [self.img], use_ocr=False,
                                                                    use_vision=True, vault_root=v)
            self.assertEqual(calls, [])
            self.assertEqual(urls, [])
            urls, tier = canonical_source.discover_canonical_sources("no ids here", [self.img], use_ocr=False,
                                                                    use_vision=True, vault_root=_vault())
            self.assertEqual((len(calls), tier), (1, "vision"), "a plain vault still uses the claude CLI")

    def test_local_backend_without_a_vision_model_keeps_vision_on_claude(self):
        spy = ClaudeSpy("none")
        v = _vault({"llm": {"backend": "local", "base_url": "http://127.0.0.1:9/v1", "model": "m"}})
        canonical_source.extract_via_vision([self.img], vault_root=v, spawn_claude=spy)
        self.assertEqual(len(spy.calls), 1)
        self.assertEqual(spy.calls[0][:2], ["claude", "-p"])


class Siblings(unittest.TestCase):
    """Other code that hands captured text to the claude CLI refuses where it may not run."""

    def _load(self, name):
        import importlib.util
        spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_bulk_regen_scripts_refuse_without_running_claude(self):
        import contextlib, io
        from unittest import mock
        for name in ("bulk-llm-regen-summaries", "bulk-llm-regen-tags"):
            for cfg in ({"profile": "untrusted-content"}, "{nope",
                        {"llm": {"backend": "local", "base_url": "http://127.0.0.1:1/v1", "model": "q"}}):
                mod = self._load(name)
                mod.VAULT = _vault(cfg)
                out = io.StringIO()
                with mock.patch("subprocess.run", side_effect=AssertionError("claude spawned")), \
                        mock.patch("sys.argv", [name, "--dry-run"]), contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(out):
                    rc = mod.main()
                self.assertEqual(rc, 0, (name, cfg, out.getvalue()))
                self.assertIn("skipped", out.getvalue(), (name, cfg))


class McpServer(unittest.TestCase):
    """Every way to start the MCP server refuses an untrusted-content vault: `athena serve`,
    the bare-path form, and `python -m athena.server <vault>`, which athena init
    writes into the MCP client config. The gate lives in create_server."""

    def test_every_entry_point_refuses_a_untrusted_content_vault(self):
        import subprocess
        for cfg in ({"profile": "untrusted-content"}, "{nope"):
            v = str(_vault(cfg))
            for argv in (["-m", "athena", "serve", v], ["-m", "athena", v], ["-m", "athena.server", v]):
                r = subprocess.run([sys.executable, *argv], cwd=str(ROOT / "server"), capture_output=True,
                                   text=True, timeout=30, stdin=subprocess.DEVNULL)
                self.assertNotEqual(r.returncode, 0, (cfg, argv))
                self.assertRegex(r.stderr, "untrusted-content|config", (cfg, argv))

    def test_create_server_itself_refuses(self):
        sys.path.insert(0, str(ROOT / "server"))
        from athena import server  # noqa: E402
        with self.assertRaises(SystemExit):
            server.create_server(str(_vault({"profile": "untrusted-content"})))


if __name__ == "__main__":
    unittest.main()
