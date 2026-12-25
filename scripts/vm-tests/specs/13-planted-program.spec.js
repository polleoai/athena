"use strict";

/**
 * 13-planted-program: on Windows, a program that lies in the vault must not run in place
 * of one on PATH. Windows looks for a bare name in the current folder first, and Athena
 * starts programs with the vault as that folder. The plugin sets
 * NoDefaultCurrentDirectoryInExePath for everything it starts (plugin.js, bin/lib/program_search.py).
 *
 * The planted program is a copy of Windows' own where.exe under a name nothing else has.
 * Elsewhere the current folder is never searched; the spec checks that too.
 */

const { test, expect } = require("./_helpers");

test("a program in the vault is not found by its bare name", async ({ obsidian }, testInfo) => {
  const got = await obsidian.page.evaluate(async () => {
    const fs = window.require("fs"), path = window.require("path"), cp = window.require("child_process");
    const win = window.process.platform === "win32";
    const vault = window.app.vault.adapter.basePath, name = "athena-planted-program";
    const file = path.join(vault, win ? `${name}.exe` : name);
    if (win) fs.copyFileSync(path.join(window.process.env.SystemRoot, "System32", "where.exe"), file);
    else fs.writeFileSync(file, "#!/bin/sh\necho planted\n", { mode: 0o755 });
    const run = (cmd, env) => { const r = cp.spawnSync(cmd, ["/?"], { cwd: vault, env, encoding: "utf8", timeout: 15000 }); return r.error ? r.error.code : "ran"; };
    const open = { ...window.process.env };
    delete open.NoDefaultCurrentDirectoryInExePath;
    try {
      return { win, set: window.process.env.NoDefaultCurrentDirectoryInExePath || "", byPath: run(file, window.process.env),
        byName: run(name, window.process.env), withoutTheSetting: run(name, open) };
    } finally { fs.rmSync(file, { force: true }); }
  });
  await testInfo.attach("planted.json", { body: JSON.stringify(got, null, 2), contentType: "application/json" });
  expect(got.byPath, "the planted program itself works").toBe("ran");
  expect(got.byName).toBe("ENOENT");
  if (got.win) expect(got.set).toBe("1");
});
