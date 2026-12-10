#!/usr/bin/env node
// npx agent-quotient: AQ itself is Python, so this only finds python3 and hands over.
"use strict";
const { spawnSync } = require("child_process");
const path = require("path");

const script = path.join(__dirname, "..", "run_aq.py");
const candidates = process.platform === "win32"
  ? [["py", ["-3"]], ["python", []], ["python3", []]]
  : [["python3", []], ["python", []]];

for (const [cmd, pre] of candidates) {
  const run = spawnSync(cmd, [...pre, script, ...process.argv.slice(2)], {
    stdio: "inherit",
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
  });
  if (run.error && run.error.code === "ENOENT") continue;
  if (run.error) throw run.error;
  process.exit(run.status === null ? 1 : run.status);
}

console.error("AQ needs Python 3.9 or newer, and no python3 was found on your PATH.\n" +
  "On a Mac run `xcode-select --install`, or get Python from https://www.python.org/downloads/");
process.exit(1);
