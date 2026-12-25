"use strict";
// One interpreter choice for every Python the plugin runs (#188).
//
// Candidates, best first: ATHENA_PYTHON (an explicit override), Athena's own
// venv (an absolute path, so the GUI app's short PATH doesn't matter), then
// versioned names, then python3. The first that runs Python >= 3.11 with
// pydantic wins. The probe is synchronous (callers need the path before they
// spawn), so the choice is cached; it is dropped when a run fails the way a
// broken interpreter fails (a brew upgrade under a running Obsidian leaves the
// venv's base python gone), or when the watchdog's async recheck says so.

const path = require("path");

const VALIDATE_ARGS = ["-c", "import sys; assert sys.version_info >= (3, 11); import pydantic"];

const FIX_HINT = "Athena's Python stopped working (an interpreter upgrade or a broken install). "
  + "Run `kb doctor --fix` in a terminal, or set ATHENA_PYTHON to a Python 3.11+ with Athena's packages.";

// How a broken interpreter fails, and nothing else: an ordinary kb error must
// keep the cached choice and its own message.
const BROKEN = [
  /ModuleNotFoundError: No module named '(pydantic|pydantic_core|arcus)\b/,
  /The installed pydantic-core version .* is incompatible/,
  /dyld(\[\d+\])?: Library not loaded: .*Python/,
  /Fatal Python error: init_fs_encoding/,
];

function defaultCandidates(env, home, platform) {
  const win = platform === "win32";
  const out = [];
  if (env.ATHENA_PYTHON) out.push(env.ATHENA_PYTHON);
  out.push(win ? path.win32.join(home, ".athena", "venv", "Scripts", "python.exe")
               : path.posix.join(home, ".athena", "venv", "bin", "python"));
  out.push(...(win ? ["python", "py"] : ["python3.13", "python3.12", "python3.11", "python3"]));
  return out;
}

// A bare name as the file it runs under `PATH` (first executable match), so
// the probe and every spawn run the same python whatever PATH each spawn
// passes; null when it isn't on PATH. Absolute paths stay as given; Windows
// (PATHEXT, the py launcher) is left to the OS.
function onPath(name, PATH, platform, isExec) {
  if (platform === "win32" || name.includes("/")) return name;
  for (const dir of String(PATH || "").split(":")) {
    if (!dir) continue;
    const p = path.posix.join(dir, name);
    if (isExec(p)) return p;
  }
  return null;
}

function looksBroken(failure) {
  if (!failure) return false;
  if (typeof failure === "object" && failure.code === "ENOENT") return true;
  const text = typeof failure === "string" ? failure : String(failure.message || failure);
  return BROKEN.some((re) => re.test(text));
}

function createResolver({ candidates, works, fallback }) {
  let cached = null;
  let validated = false;
  return {
    cmd() {
      if (cached) return cached;
      for (const c of candidates()) {
        if (works(c)) { cached = c; validated = true; return cached; }
      }
      // Nothing validated: the fallback, so the spawn's own error is actionable.
      validated = false;
      cached = fallback();
      return cached;
    },
    validated() { this.cmd(); return validated; },
    // A run failed. If it failed the way a broken interpreter does, forget the
    // choice (the next run re-probes) and return the fix hint; else null.
    reportFailure(failure) {
      if (!looksBroken(failure)) return null;
      cached = null;
      validated = false;
      return FIX_HINT;
    },
    // Async check of the cached choice (never blocks the UI). False when the
    // choice was dropped: a validated one stopped working, or the unvalidated
    // fallback can be replaced because a candidate works now (`kb doctor --fix`
    // ran after startup; a successful run never reports, so only this sees it).
    // Nothing cached: nothing to do.
    async recheck(worksAsync) {
      if (!cached) return true;
      const c = cached;
      if (validated) {
        if (await worksAsync(c)) return true;
      } else {
        let any = false;
        for (const k of candidates()) { if (await worksAsync(k)) { any = true; break; } }
        if (!any) return true;
      }
      if (cached === c) { cached = null; validated = false; }
      return false;
    },
  };
}

module.exports = { VALIDATE_ARGS, FIX_HINT, defaultCandidates, onPath, looksBroken, createResolver };
