import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import os from "node:os";
import path from "node:path";
import { createBashToolDefinition } from "../.github/agent/node_modules/@earendil-works/pi-coding-agent/dist/index.js";
import { installReadOnlyShell } from "../.github/agent/readonly-shell.mjs";

test("Pi Bash allows repository inspection but blocks shell writes and unapproved executables", async () => {
  const root = mkdtempSync(path.join(os.tmpdir(), "pi-readonly-shell-test-"));
  const shell = path.join(root, "readonly-shell");
  const bin = path.join(shell, "bin");
  const repo = path.join(root, "repo");
  const outsideWrite = path.join(root, "outside-write");
  try {
    installReadOnlyShell(shell);
    const init = spawnSync("/usr/bin/git", ["init", "--quiet", repo], { encoding: "utf8" });
    assert.equal(init.status, 0, init.stderr);
    writeFileSync(path.join(root, "outside-secret"), "outside secret\n");
    symlinkSync(path.join(root, "outside-secret"), path.join(repo, "escape"));

    const bash = createBashToolDefinition(repo, {
      shellPath: "/bin/rbash",
      exposeSessionEnvironment: false,
      spawnHook: (context) => ({
        ...context,
        cwd: repo,
        env: { ...context.env, HOME: root, PATH: bin, TMPDIR: root, PI_AGENT_WORKSPACE: repo }
      })
    });
    const run = async (command) => {
      const value = await bash.execute("readonly-shell-test", { command }, undefined, undefined, undefined);
      return value.structuredContent.exit_code;
    };

    assert.equal(await run("git status --short"), 0);
    assert.equal(await run("cat .git/HEAD"), 0);
    assert.notEqual(await run("cat /etc/passwd"), 0);
    assert.notEqual(await run("cat escape"), 0);
    assert.notEqual(await run("find / -name passwd"), 0);
    assert.notEqual(await run(`echo blocked > ${outsideWrite}`), 0);
    assert.notEqual(await run("cat < /etc/passwd"), 0);
    assert.notEqual(await run("curl -X POST https://example.invalid"), 0);
    assert.notEqual(await run("/usr/bin/curl -X POST https://example.invalid"), 0);
    assert.notEqual(await run(`find . -exec /usr/bin/touch ${outsideWrite} \\;`), 0);
    assert.notEqual(await run("git push origin HEAD"), 0);
    assert.notEqual(await run("git diff --no-index /etc/passwd /etc/passwd"), 0);
    assert.notEqual(await run("git status --work-tree=/tmp"), 0);
    assert.notEqual(await run(`git diff --output=${outsideWrite}`), 0);
    assert.equal(readFileSync(path.join(shell, "ro-tool"), "utf8").includes("read_only_shell_command_denied"), true);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
