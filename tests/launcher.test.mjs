// main.js's own command lines, run by the real Python. The other tests see them without the launcher (launcher.js).
import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { cpSync, mkdtempSync, mkdirSync, rmSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { stripLauncher } from "./launcher.js";

const source = readFileSync(new URL("../mods/orbit/main.js", import.meta.url), "utf8");
// The launcher (cached.py) is kept for the real-Python tests, dropped for the shared fake host.
const toolSource = launcher => {
  const slice = source.slice(source.indexOf("const modDir"), source.indexOf("const issueTool"));
  return launcher ? slice : stripLauncher(slice);
};

function installed(t) {
  const home = mkdtempSync(join(tmpdir(), "orbit-launcher-")), mod = join(home, "mods/orbit"), calls = [];
  t.after(() => rmSync(home, { recursive: true, force: true }));
  mkdirSync(join(mod, "bin"), { recursive: true });
  cpSync(new URL("../mods/orbit/cached.py", import.meta.url), join(mod, "cached.py"));
  for (const name of ["orbit-status", "orbit-watch", "orbit-dev", "orbit-ticket"])
    writeFileSync(join(mod, "bin", name), "import json, sys\nprint(json.dumps(sys.argv))\nsys.exit(2 if 'refuse' in sys.argv else 0)\n");
  const exec = (cmd, args) => new Promise(done => {
    calls.push(args);
    execFile(cmd, args, { env: { ...process.env, XDG_CACHE_HOME: join(home, "cache") } }, (error, stdout, stderr) => done({ code: error?.code ?? 0, stdout, stderr }));
  });
  const tool = Function("exec", "appHome", toolSource(true) + "\nreturn tool;")(exec, () => home);
  return { mod, calls, tool };
}

test("commands the window starts again and again go through the launcher, the others start directly", async t => {
  const { mod, calls, tool } = installed(t);
  for (const name of ["orbit-status", "orbit-watch", "orbit-dev", "orbit-ticket"]) {
    const path = join(mod, "bin", name), r = await tool(name, ["a", "--b"], 5000);
    assert.deepEqual([r.code, JSON.parse(r.stdout)], [0, [path, "a", "--b"]], r.stderr);
    assert.deepEqual(calls.splice(0), [[...(name === "orbit-ticket" ? [] : [join(mod, "cached.py")]), path, "a", "--b"]]);
  }
  assert.equal((await tool("orbit-status", ["refuse"], 5000)).code, 2);
  assert.equal(calls.length, 1, "a command that refuses its arguments is not started twice");
});

test("a status still comes while an update has not brought the launcher yet", async t => {
  const { mod, calls, tool } = installed(t);
  rmSync(join(mod, "cached.py"));
  const r = await tool("orbit-status", ["a"], 5000);
  assert.deepEqual([r.code, JSON.parse(r.stdout)], [0, [join(mod, "bin/orbit-status"), "a"]]);
  assert.equal(calls.length, 2);
});

test("the shared test host drops the launcher and nothing else", async () => {
  const calls = [], tool = Function("exec", "appHome", toolSource(false) + "\nreturn tool;")(async (...args) => { calls.push(args); return { code: 0 }; }, () => "/app");
  for (const name of ["orbit-status", "orbit-ticket"]) await tool(name, ["a"], 9);
  assert.deepEqual(calls, ["orbit-status", "orbit-ticket"].map(name => ["python3", [`/app/mods/orbit/bin/${name}`, "a"], { timeout: 9 }]));
});
