"""model_runner: which model runs Athena's LLM steps (#254). Python twin of
src/athena/model-runner.js: same config, same rules, same loopback check.

Backends:
  claude-cli  the claude CLI (today's behaviour, the default);
  local       an OpenAI-compatible endpoint (llama.cpp's llama-server and the
              like) on loopback only: plain chat completions, no tools, no key.

Per vault, in .athena/config.json:
  {"llm": {"backend": "local", "base_url": "http://127.0.0.1:11540/v1",
           "model": "...", "vision_model": "..."},
   "profile": "untrusted-content"}
`profile: "untrusted-content"` refuses the claude CLI outright. An unreadable
config refuses too; it never falls back to claude.
"""
from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

import profile_pin

UNTRUSTED_CONTENT = "untrusted-content"
BACKENDS = ("claude-cli", "local")

# For every claude call that reads captured text: no built-in tool, no MCP server, and no
# settings file (the vault's could carry hooks), so text in a page can't make the model act (src/athena/tool-access.js has the plugin's copy).
# Put these before other flags: --tools takes every word up to the next flag.
NO_TOOLS = ("--tools", "", "--strict-mcp-config", "--setting-sources=")
_V4 = re.compile(r"^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$", re.ASCII)


def _refuse(reason: str) -> dict:
    return {"ok": False, "host": None, "reason": reason}


def loopback_url(value) -> dict:
    """{"ok", "host", "reason", ...}: host is an IP literal to connect to (never a
    name to resolve: localhost maps to 127.0.0.1 here)."""
    if not isinstance(value, str) or not value.strip():
        return _refuse("no base URL given")
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError:
        return _refuse(f"not a URL: {value[:80]}")
    if u.scheme not in ("http", "https"):
        return _refuse(f"only http(s) is allowed, not {u.scheme or 'no scheme'}")
    if u.username or u.password:
        return _refuse("a base URL may not carry credentials")
    raw = (u.hostname or "").lower()
    host = None
    if raw == "localhost":
        host = "127.0.0.1"
    elif raw == "::1":
        host = "::1"
    else:
        m = _V4.match(raw)
        if m and all(int(n) <= 255 for n in m.groups()) and int(m.group(1)) == 127:
            host = raw
    if not host:
        return _refuse(f"the local model must be on loopback (127.0.0.1, ::1 or localhost), not {raw or value[:80]}")
    return {"ok": True, "host": host, "reason": "", "scheme": u.scheme,
            "port": port or (443 if u.scheme == "https" else 80), "path": u.path.rstrip("/")}


def _empty(error=None) -> dict:
    return {"backend": "claude-cli", "base_url": None, "model": None, "vision_model": None,
            "profile": None, "error": error}


def read_llm_config(vault_root) -> dict:
    """The vault's model choice. Never raises; a problem is `error`. A launcher's pin
    (profile_pin) sets the profile whatever the file says; the file can't lift it (#260)."""
    out = _read_config_file(vault_root)
    pinned, problem = profile_pin.pin()
    if pinned:
        out["profile"] = pinned
        if problem and not out["error"]:
            out["error"] = problem
    return out


def _read_config_file(vault_root) -> dict:
    f = Path(vault_root) / ".athena" / "config.json"
    try:
        text = f.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty()
    except OSError as e:
        return _empty(f"can't read {f}: {e}")
    try:
        cfg = json.loads(text)
    except ValueError as e:
        return _empty(f"{f} is not valid JSON: {e}")
    if not isinstance(cfg, dict):
        return _empty(f"{f} is not a JSON object")
    out = _empty()
    out["profile"] = None if cfg.get("profile") is None else str(cfg["profile"])
    if out["profile"] is not None and out["profile"] != UNTRUSTED_CONTENT:
        out["error"] = f"unknown profile {out['profile'][:40]!r} in .athena/config.json (only {UNTRUSTED_CONTENT!r})"
        return out
    llm = cfg.get("llm")
    if llm is None:
        return out
    if not isinstance(llm, dict):
        out["error"] = "llm in .athena/config.json is not an object"
        return out
    if llm.get("backend") is None:
        return out  # the old provider-only block: it never did anything; claude as before
    if llm["backend"] not in BACKENDS:
        out["error"] = f"unknown llm backend {str(llm['backend'])[:40]!r} (claude-cli or local)"
        return out
    out["backend"] = llm["backend"]
    for k in ("base_url", "model", "vision_model"):
        out[k] = None if llm.get(k) is None else str(llm[k])
    return out


def _default_spawn_claude(argv: list, stdin: Optional[str] = None) -> Optional[str]:
    given = {} if stdin is None else {"input": stdin}
    folder = tempfile.mkdtemp(prefix="athena-page-")  # not in the vault (see src/athena/empty-folder.js)
    try:
        r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=folder, **given)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(folder, ignore_errors=True)  # vault-write-ok: our own temp folder
    return r.stdout if r.returncode == 0 else None


def _warn(msg: str) -> None:
    print(f"[athena] local model: {msg}", file=sys.stderr)


def post_chat(target: dict, model: str, content, timeout: float) -> Optional[str]:
    """One chat completion on a loopback endpoint; None on any failure, with
    one stderr line saying why (a failure is never silent)."""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": content}], "stream": False})
    cls = http.client.HTTPSConnection if target["scheme"] == "https" else http.client.HTTPConnection
    conn = cls(target["host"], target["port"], timeout=timeout)  # an IP literal: no DNS lookup
    try:
        conn.request("POST", f"{target['path']}/chat/completions", body=body,
                     headers={"Content-Type": "application/json"})
        res = conn.getresponse()
        data = res.read()
        if res.status != 200:
            _warn(f"HTTP {res.status} from {target['host']}:{target['port']}")
            return None
        out = json.loads(data)["choices"][0]["message"]["content"]
        if not isinstance(out, str):
            _warn("the reply has no text content")
            return None
        return out
    except TimeoutError:
        _warn(f"timed out after {timeout:g} s")
        return None
    except (OSError, http.client.HTTPException) as e:
        _warn(f"could not reach {target['host']}:{target['port']}: {e}")
        return None
    except (ValueError, KeyError, IndexError, TypeError):
        _warn("the reply is not a chat completion")
        return None
    finally:
        conn.close()


class Runner:
    def __init__(self, backend: str, reason: str = "", run: Optional[Callable] = None):
        self.backend, self.reason, self._run = backend, reason, run

    def run_once(self, prompt) -> Optional[str]:
        return self._run(prompt) if self._run else None


def create_runner(cfg: dict, spawn_claude: Optional[Callable] = None, claude_argv: Optional[Callable] = None,
                  timeout: float = 120, model_key: str = "model") -> Runner:
    """claude_argv(prompt) builds the claude CLI's argv; spawn_claude(argv) runs it
    (a seam for tests). model_key picks `model` or `vision_model` for local."""
    if not cfg:
        return Runner("refused", "no model configuration")
    if cfg.get("error"):
        return Runner("refused", cfg["error"])
    if cfg.get("backend") == "local":
        target = loopback_url(cfg.get("base_url"))
        if not target["ok"]:
            return Runner("refused", target["reason"])
        model = cfg.get(model_key)
        if not model:
            return Runner("refused", f"the local backend needs {model_key} (kb config set llm local --model …)")
        return Runner("local", "", lambda content: post_chat(target, model, content, timeout))
    if cfg.get("profile") == UNTRUSTED_CONTENT:
        return Runner("refused", "this vault's profile (untrusted-content) doesn't allow the claude CLI to read captured text; "
                                 "configure the local backend (kb config set llm local --base-url … --model …)")
    spawn = spawn_claude or _default_spawn_claude
    build = claude_argv or (lambda prompt: ["claude", "-p", *NO_TOOLS, prompt])
    return Runner("claude-cli", "", lambda prompt: spawn(build(prompt)))


def leftover_api_key(vault_root) -> bool:
    """True when .athena/config.json still holds an llm api_key: the removed
    `kb config set llm … --key` stored one that nothing ever read (#254)."""
    try:
        cfg = json.loads((Path(vault_root) / ".athena" / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    llm = cfg.get("llm") if isinstance(cfg, dict) else None
    return isinstance(llm, dict) and "api_key" in llm


def claude_cli_allowed(vault_root) -> tuple:
    """(True, "") when code that spawns the claude CLI on captured text may run
    in this vault: the default claude-cli backend, a readable config, no
    untrusted-content profile. Otherwise (False, why). For callers that only know
    how to use the claude CLI (the bulk regen scripts): they skip rather than
    send captured text somewhere the vault didn't choose."""
    cfg = read_llm_config(vault_root)
    if cfg["error"]:
        return False, cfg["error"]
    if cfg["profile"] == UNTRUSTED_CONTENT:
        return False, "this vault's profile (untrusted-content) doesn't allow the claude CLI to read captured text"
    if cfg["backend"] != "claude-cli":
        return False, (f"this vault runs page processing on a local model ({cfg['model']}); "
                       "this step only knows the claude CLI, so it is skipped")
    return True, ""
