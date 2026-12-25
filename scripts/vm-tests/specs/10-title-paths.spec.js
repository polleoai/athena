"use strict";

/**
 * 10-title-paths — on the real file system of each guest (NTFS on
 * windows-vm): a title never puts a file outside its folder.
 *
 * Ingested titles once reached the file system unchecked on Windows: lint's
 * orphan builder stripped "/" but not "\\" or ":", so "..\\..\\x" wrote outside
 * wiki/, "C:x" is drive-relative and "x:y" writes an alternate data stream.
 * tests/test_title_paths_49.py proves bin/lib/title_path.page_path under ntpath
 * semantics on a Mac; this spec proves it where it ships.
 *
 * Pure-shell, no Obsidian. In a throwaway tree (<tmp>/athena49-*\/a\/b\/vault,
 * the probe run from an empty <tmp>/athena49-*\/cwd), the guest's Python:
 *   1. writes a page for each hostile title through title_path.page_path
 *      (or is refused), and runs kb create (topic) and kb insight with each;
 *   2. the whole tree is listed before and after: every new file sits directly
 *      in its intended folder, nothing lands in cwd or anywhere else, every
 *      page written is a real file in its folder's listing (no device name),
 *      and on Windows no file carries an alternate data stream;
 *   3. tests/test_title_paths_49.py runs in the guest against the shipped bin/.
 */

const { test, expect } = require("@playwright/test");
const argus = require("@shared/argus");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { prepareKbVault } = require("./_helpers");

const PY = process.env.ATHENA_PYTHON || (process.platform === "win32" ? "python" : "python3");
const HOSTILE = ["..\\..\\x", "..\\..\\..\\Windows\\System32\\x", "C:x", "x:y", "C:\\Windows\\x",
  "\\\\server\\share\\x", "../../x", "..", ".", "...", " ", "", "a\u0000b", "CON", "nul", "com1",
  "LPT9.txt", "x. ", "Web: Foo\\..\\..\\bar", 'a<b>c"d|e?f*g', "COM\u00b9", "LPT\u00b2", "com\u00b3.txt"];

const PROBE = String.raw`
import json, os, sys
lib, vault, titles_file = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, lib)
import title_path as tp, kb_commands, wiki_page
titles = json.load(open(titles_file, encoding="utf-8"))
d = os.path.join(vault, "wiki", "format", "webpages")
out = {"pages": [], "create": [], "insight": []}
for t in titles:
    try:
        p = tp.page_path(d, t)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("probe\n")
        out["pages"].append({"t": t, "path": p})
    except tp.UnsafeName as e:
        out["pages"].append({"t": t, "refused": str(e)})
for key, fn in (("create", lambda t: kb_commands.kb_create(vault, t, page_type="topic")),
                ("insight", lambda t: wiki_page.create_insight_page(vault, t))):
    for t in titles:
        try:
            r = fn(t)
            out[key].append({"t": t, "status": r.get("status"), "path": r.get("file_path")})
        except Exception as e:
            out[key].append({"t": t, "status": "exception", "error": f"{type(e).__name__}: {e}"})
print(json.dumps(out))
`;

function listTree(root) {
  const out = [];
  const walk = (d) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else out.push(p);
    }
  };
  walk(root);
  return out;
}

let base, vault, cwd, sh;

test.beforeAll(async () => {
  base = fs.mkdtempSync(path.join(os.tmpdir(), "athena49-"));
  vault = path.join(base, "a", "b", "vault");
  cwd = path.join(base, "cwd");
  fs.mkdirSync(vault, { recursive: true });
  fs.mkdirSync(cwd, { recursive: true });
  await prepareKbVault(vault);
  fs.writeFileSync(path.join(vault, "CLAUDE.md"), "# vault\n");
  fs.mkdirSync(path.join(vault, ".athena"), { recursive: true });
  fs.writeFileSync(path.join(base, "titles.json"), JSON.stringify(HOSTILE));
  fs.writeFileSync(path.join(base, "probe.py"), PROBE);
  // PYTHONDONTWRITEBYTECODE: the guest's Python would otherwise add bin/lib/__pycache__,
  // which the before/after diff would read as a write outside the page folders.
  sh = argus.helpers.shell.createShell({ cwd, env: { ATHENA_KB_ROOT: vault, PYTHONDONTWRITEBYTECODE: "1" },
    timeoutMs: 120_000 });
});

test.afterAll(async () => {
  try { fs.rmSync(base, { recursive: true, force: true }); } catch (_) { /* best-effort */ }
});

test("hostile titles write only inside their folders", async () => {
  const before = new Set(listTree(base));
  const lib = path.join(vault, "bin", "lib");
  const r = await sh.run(`${PY} -B "${path.join(base, "probe.py")}" "${lib}" "${vault}" "${path.join(base, "titles.json")}"`);
  expect(r.exitCode, `probe exited ${r.exitCode}\n${r.stdout}\n${r.stderr}`).toBe(0);
  const res = JSON.parse(r.stdout.trim().split(/\r?\n/).pop());

  const allowed = [path.join(vault, "wiki", "format", "webpages"), path.join(vault, "wiki", "topics"),
    path.join(vault, "wiki", "insights")].map((d) => path.resolve(d).toLowerCase());
  for (const [key, dir] of [["create", allowed[1]], ["insight", allowed[2]]]) {
    for (const x of res[key]) {
      expect(x.status, `${key} ${JSON.stringify(x.t)} raised: ${x.error}`).not.toBe("exception");
      // a page these writers created sits in its folder, wherever the path points
      if (x.path && x.status === "created") {
        expect(path.dirname(path.resolve(vault, x.path)).toLowerCase(), `${key} ${JSON.stringify(x.t)} -> ${x.path}`).toBe(dir);
      }
    }
  }
  const added = listTree(base).filter((p) => !before.has(p));
  for (const p of added) {
    expect(allowed, `${p} was written outside the page folders`).toContain(path.dirname(path.resolve(p)).toLowerCase());
  }
  expect(fs.readdirSync(cwd), "nothing lands in the working directory (drive-relative C:x)").toEqual([]);

  // every page the probe says it wrote is a real file listed in its folder (a
  // device name such as CON would "succeed" and leave nothing)
  for (const x of res.pages.filter((y) => y.path)) {
    const dir = path.dirname(x.path);
    expect(path.resolve(dir).toLowerCase()).toBe(allowed[0]);
    expect(fs.readdirSync(dir), `${JSON.stringify(x.t)} -> ${x.path} is not in its folder`).toContain(path.basename(x.path));
  }

  if (process.platform === "win32") {
    const ps = `Get-ChildItem -LiteralPath '${base}' -Recurse -File | ForEach-Object { Get-Item -LiteralPath $_.FullName -Stream * } | Where-Object { $_.Stream -ne ':$DATA' } | ForEach-Object { $_.FileName + ':' + $_.Stream }`;
    const s = await sh.run(`powershell -NoProfile -Command "${ps.replace(/"/g, '\\"')}"`);
    expect(s.exitCode, s.stderr).toBe(0);
    expect(s.stdout.trim(), "no alternate data streams").toBe("");
  }
});

test("tests/test_title_paths_49.py passes against the shipped bin/", async () => {
  // the bundle ships it at <bundle>/tests; a host run reads it from the repo
  const bundled = path.join(__dirname, "..", "tests", "test_title_paths_49.py");
  const src = fs.existsSync(bundled) ? bundled : path.resolve(__dirname, "..", "..", "..", "tests", "test_title_paths_49.py");
  fs.mkdirSync(path.join(vault, "tests"), { recursive: true });
  fs.copyFileSync(src, path.join(vault, "tests", "test_title_paths_49.py"));
  const run = argus.helpers.shell.createShell({ cwd: vault, env: { ATHENA_KB_ROOT: vault, PYTHONDONTWRITEBYTECODE: "1" },
    timeoutMs: 120_000 });
  const r = await run.run(`${PY} -B tests/test_title_paths_49.py`);
  expect(r.exitCode, `${r.stdout}\n${r.stderr}`).toBe(0);
});
