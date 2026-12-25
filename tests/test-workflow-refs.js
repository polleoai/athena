/**
 * test-workflow-refs.js — node --test
 *
 * A workflow names a tag in full (refs/tags/1.2.3), because a bare 1.2.3 can also be a branch.
 * The release workflow then checks that it builds the commit its tag points to.
 */
// prebook-scans: .github/workflows/
"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFileSync, spawnSync } = require("node:child_process");

const DIR = path.join(__dirname, "..", ".github", "workflows");
const files = fs.readdirSync(DIR).filter((f) => /\.ya?ml$/.test(f)); // the public copy has release.yml only
// Without comments; a command split with a backslash is one line.
const lines = (f) => fs.readFileSync(path.join(DIR, f), "utf8").split("\n").map((l) => (/^\s*#/.test(l) ? "" : l)).join("\n")
  .replace(/\\\n\s*/g, " ").split("\n").filter(Boolean);

// What holds a tag's bare name here: the workflows' own variables, and GitHub's.
const TAG = "(?:\\$\\{?(?:TAG_NAME|RELEASE_TAG|TARGET_VERSION|INPUT_VERSION|VERSION|TAG|GITHUB_REF_NAME)\\b|\\$\\{\\{\\s*(?:github\\.ref_name|github\\.event\\.inputs\\.\\w+|inputs\\.\\w+|env\\.\\w*(?:TAG|VERSION)\\w*|steps\\.[\\w.]*version)\\b)";
const BARE = [
  new RegExp(`(?:[?&]ref=|/(?:commits|blob|tree)/)${TAG}`),
  new RegExp(`\\bgit (?:-C \\S+ )?(?:checkout|switch|rev-parse|rev-list|push|fetch|pull|clone|ls-remote|show|log|diff|archive|merge|reset|worktree)\\b[^|;&]*?(?<!refs/tags/)${TAG}`),
];
// What a checkout may be given: a full tag ref, GitHub's full ref or commit, or a branch written out.
const FULL_REF = /^(["']?)(?:refs\/tags\/\$\{\{ [\w.]+ \}\}|\$\{\{ github\.(?:ref|sha) \}\}|[a-z][\w/-]*)\1$/;

function bare(text) {
  const ref = text.match(/(?:^|[{,])\s*ref:\s*((["']).*?\2|(?:\$\{\{.*?\}\}|[^\s,}])+)/);
  return ref ? !FULL_REF.test(ref[1]) : BARE.some((re) => re.test(text));
}

test("the check itself tells a bare name from a full one", () => {
  for (const t of ["          ref: ${{ env.TAG_NAME }}", "ref: ${{ github.ref_name }}", 'ref: "${{ env.TAG_NAME }}"', "with: { ref: ${{ env.TAG_NAME }}, fetch-depth: 0 }",
    'x "repos/a/contents/b?ref=${TAG_NAME}"', "gh api x?ref=${{ github.ref_name }}", 'gh api "repos/a/commits/${TAG_NAME}"',
    'git checkout "$TARGET_VERSION"', 'git checkout "$GITHUB_REF_NAME"', 'git checkout "${{ github.ref_name }}"', 'git checkout "$INPUT_VERSION"',
    'if git rev-parse "$VERSION" >/dev/null', 'git push origin "$VERSION"', 'S=$(git rev-parse "${TARGET_VERSION}^{commit}")',
    'git ls-remote origin "$TAG_NAME"', 'git diff "$TAG_NAME" HEAD', 'git clone --branch "$TAG_NAME" x']) assert.ok(bare(t), t);
  for (const t of ["ref: refs/tags/${{ env.TAG_NAME }}", 'ref: "refs/tags/${{ env.TAG_NAME }}"', "ref: refs/tags/${{ env.TAG_NAME }}  # why", "ref: ${{ github.ref }}", "ref: main",
    'x "b?ref=refs/tags/${TAG_NAME}"', 'git push origin "refs/tags/$VERSION"', 'git rev-parse "refs/tags/${VERSION}^{commit}"', 'git tag -a "$VERSION" -m "$MSG"',
    'git checkout -b "$BRANCH"', "git fetch --tags origin", "TAG_NAME: ${{ github.event.inputs.tag || github.ref_name }}"]) assert.ok(!bare(t), t);
});

test("no workflow gives git or GitHub a bare tag name", () => {
  assert.ok(files.includes("release.yml"));
  assert.deepEqual(files.flatMap((f) => lines(f).filter(bare).map((l) => `${f}: ${l.trim()}`)), []);
});

test("the release build stops when it doesn't stand on the tag's commit", (t) => {
  const job = fs.readFileSync(path.join(DIR, "release.yml"), "utf8").split(/\n  npm-build:\n/)[0];
  const steps = job.split(/\n(?= {6}- )/).slice(1).map((x) => x.replace(/\n\s*#.*/g, ""));
  const at = (name) => { const i = steps.findIndex((x) => x.includes(`- name: ${name}\n`)); assert.ok(i >= 0, name); return i; };
  const first = at("Assert this is the tag's commit"), again = at("Assert the tag wasn't moved during the build");
  assert.equal(first, at("Checkout the tagged commit (with submodules)") + 1, "before anything of the checkout runs");
  assert.equal(again, at("Create or update the GitHub Release") - 1, "right before the release is written");
  for (const i of [first, again]) assert.doesNotMatch(steps[i], /continue-on-error|\n {8}if:|\|\| true/);
  assert.match(steps[first], /PUSHED_SHA: \$\{\{ github\.event_name == 'push' && github\.sha \|\| '' \}\}/);
  assert.match(job, /\nconcurrency:\n  group: release-\$\{\{ github\.event\.inputs\.tag \|\| github\.ref_name \}\}\n  cancel-in-progress: false\n/);
  const script = (i) => steps[i].slice(steps[i].indexOf("run: |\n") + 7);
  if (process.platform === "win32") return t.skip("the step runs in bash on Linux");

  const repo = fs.mkdtempSync(path.join(os.tmpdir(), "athena-wf-"));
  t.after(() => fs.rmSync(repo, { recursive: true, force: true }));
  const git = (...a) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", ...a],
    { cwd: repo, stdio: ["ignore", "pipe", "ignore"], encoding: "utf8" }).trim();
  const bash = (i, env) => spawnSync("bash", ["-eo", "pipefail", "-c", script(i)], { cwd: repo, encoding: "utf8", env: { ...process.env, ...env } }).status;
  const run = (tag, pushed = "") => bash(first, { TAG_NAME: tag, PUSHED_SHA: pushed });
  git("init", "-q");
  git("commit", "-q", "--allow-empty", "-m", "released");
  git("tag", "-a", "1.2.3", "-m", "annotated");
  git("tag", "1.2.4");
  git("commit", "-q", "--allow-empty", "-m", "other code");
  git("branch", "1.2.3");
  git("checkout", "-q", "refs/heads/1.2.3");
  assert.notEqual(run("1.2.3"), 0, "a branch of the tag's name");
  git("checkout", "-q", "refs/tags/1.2.3");
  assert.equal(run("1.2.3"), 0, "an annotated tag");
  assert.equal(run("1.2.4"), 0, "a plain tag");
  assert.notEqual(run("9.9.9"), 0, "no such tag");
  const built = git("rev-parse", "HEAD"), other = git("rev-parse", "refs/heads/1.2.3");
  assert.equal(run("1.2.3", built), 0, "pushed at this commit");
  assert.notEqual(run("1.2.3", other), 0, "moved between the push and the checkout");

  // GitHub's answer comes from a stand-in for gh.
  const bin = path.join(repo, "bin");
  fs.mkdirSync(bin);
  fs.writeFileSync(path.join(bin, "gh"), '#!/bin/sh\n[ "$2" = "repos/o/r/commits/refs/tags/1.2.3" ] || exit 3\n[ -n "$SAYS" ] || exit 1\necho "$SAYS"\n', { mode: 0o755 });
  const later = (says) => bash(again, { TAG_NAME: "1.2.3", GITHUB_REPOSITORY: "o/r", SAYS: says, PATH: `${bin}${path.delimiter}${process.env.PATH}` });
  assert.equal(later(built), 0, "still there");
  assert.notEqual(later(other), 0, "moved during the build");
  assert.notEqual(later(""), 0, "deleted during the build, or GitHub doesn't answer");
});
