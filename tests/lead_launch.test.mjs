// node --test tests/lead_launch.test.mjs. Only fake Pi-Bolt, tools and hc in temporary projects.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";
import { test } from "node:test";
import { once } from "../mods/orbit/orbit.js";
import { stripLauncher } from "./launcher.js";

const devTool = fileURLToPath(new URL("../mods/orbit/bin/orbit-dev", import.meta.url));
const source = stripLauncher(readFileSync(new URL("../mods/orbit/main.js", import.meta.url), "utf8")
  .replace(/^import {.*$/gm, "").replace("export default class", "class")) + "\nreturn { Orbit, live, engineIn };";
const TRUE = ["/usr/bin/true", "/bin/true"].find(existsSync);

// The mod types text as no terminal: env -u HC_TERMINAL_ID -u HC_SCOPE hc <args>, never with Herdr's inherited id.
const anonHc = (args, hc) => {
  assert.equal(args.slice(0, 5).join(" "), "-u HC_TERMINAL_ID -u HC_SCOPE hc");
  return hc(args.slice(5));
};

function fixture(t) {
  const home = mkdtempSync(realpathSync(tmpdir()) + "/lead-");
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const root = home + "/main repo", folder = home + "/other's tree/sub";
  const app = home + "/app's home", data = app + "/data/orbit", mod = app + "/mods/orbit", bin = mod + "/bin";
  const state = data + "/state.json", config = data + "/config.json", log = home + "/log";
  for (const dir of [root, bin, data + "/lead", mod + "/lead"]) mkdirSync(dir, { recursive: true });
  const env = { HOME: home, SHELL: TRUE, PATH: home + ":/usr/bin:/bin", HERDR_APP_HOME: app,
    GIT_CONFIG_NOSYSTEM: "1", LOG: log };
  const sandbox = (s) => s.replaceAll("/tmp/orbit.", home + "/orbit.");
  const exec = (command, args) => {
    assert.notEqual(command, "hc");
    const result = spawnSync(command, args.map(sandbox), { env, cwd: home, encoding: "utf8" });
    if (result.error) throw result.error;
    return { code: result.status, stdout: result.stdout, stderr: result.stderr };
  };
  const ok = (command, ...args) => {
    const r = exec(command, args);
    assert.equal(r.code, 0, r.stderr);
    return r.stdout;
  };
  ok("git", "init", "-q", root);
  ok("git", "-C", root, "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-qm", "base", "--allow-empty");
  ok("git", "-C", root, "worktree", "add", "-q", "--detach", folder.slice(0, -4));
  mkdirSync(folder);
  writeFileSync(mod + "/lead/lead-prompt.md", "Start {{PROJECT}} {{LEAD_MD}}");
  writeFileSync(mod + "/lead/LEAD.md", "playbook");
  writeFileSync(home + "/pi-bolt", `#!/usr/bin/python3
import json, os, sys, subprocess
tools = [subprocess.check_output([name], text=True).strip() for name in
         ["orbit-dev", "orbit-ticket", "orbit-restart-lead", "orbit-issue"]]
with open(os.environ["LOG"], "a") as log:
    print(json.dumps(dict(args=sys.argv[1:], cwd=os.getcwd(), tools=tools, env=dict(os.environ))), file=log)
sys.exit(1 if "--session" in sys.argv else 0)
`, { mode: 0o700 });
  writeFileSync(bin + "/orbit-dev", `import runpy
if __name__ == "__main__":
    print("dev")
else:
    globals().update(runpy.run_path(${JSON.stringify(devTool)}))
`);
  for (const name of ["ticket", "restart-lead", "issue"])
    writeFileSync(bin + "/orbit-" + name, 'print("' + name + '")');
  writeFileSync(bin + "/orbit-status", `import json, sys
print(json.dumps({"args":sys.argv[1:], "t":{"engine":"pi-bolt","session_id":"test-session"}}))
`);
  const pane = { tab: "tab", pane: "p", terminal: "t", program: { shell: true } }, sent = [], pub = {};
  const term = { address: "t", state: "live", status: null, created_ms: 1, argv: ["lead-marker"],
    pid: 42, foreground: { pid: 42, argv: ["/bin/bash", "-i"] } };
  const probe = { calls: [], dirs: [], get: () => ({ ...term }) };
  let now = 10000;
  const hc = async (args) => {
    sent.push(args);
    if (args[0] === "keys") {
      pane.program = { shell: true };
      term.status = null;
      probe.afterKeys?.(term);
    } else {
      assert.match(args[2], /^bash -c '/);
      const dir = sandbox(args[2].match(/\/tmp\/orbit\.\w+/)[0]);
      if (pane.failSend) return { code: 1 };
      if (pane.dropSend) return { code: 0 };
      ok("/bin/sh", "-c", args[2]);
      assert.equal(existsSync(dir), false);
    }
    return { code: 0 };
  };
  const read = (file) => existsSync(file) ? readFileSync(file, "utf8") : null;
  const stubs = { once, View: class {}, hc: (args) => { assert.notEqual(args[0], "send"); return hc(args); }, home: () => home, appHome: () => app, readTextFile: async (file) => read(file),
    async exec(cmd, args, options) {
      if (cmd === "env" && args[4] === "hc") return anonHc(args, hc);
      if (cmd === "hc") {
        probe.calls.push({ args, options, now, dirs: probe.dirs.length });
        return { code: 0, stdout: JSON.stringify(probe.get(probe.calls.length)) };
      }
      const r = exec(cmd, args);
      if (cmd === "mktemp") {
        probe.dirs.push(r.stdout.trim());
        r.stdout = r.stdout.replace(home + "/", "/tmp/");
      }
      return r;
    },
    writeTextFile: async (file, text, expected) => {
      file = sandbox(file);
      if (read(file) !== expected) throw new Error("stale");
      writeFileSync(file, sandbox(text));
    },
    shared: (key) => pub[key], setShared: (key, val) => { pub[key] = val; }, Date: { now: () => now },
    rawPanes: () => [pane], rawTerminals: () => [term], rawSpaces: () => [{ id: "s", active: true, folder, tabs: [{ id: "tab", active: true }] }], localStorage: { setItem() {} }, run() {} };
  const { Orbit, live, engineIn } = Function(...Object.keys(stubs), source)(...Object.values(stubs));
  const view = (part = "main") => {
    const data = { bar: { tab: "tab" } };
    if (part === "main") live.set("s", data);
    return Object.assign(new Orbit(), { part, ready: true, folder: () => folder, live: data, spaceId: "s",
      owned: { lead: { tab: "tab", pane: "p", terminal: "t", created: 1, marker: "lead-marker" } },
      inTab: () => [pane], onScreen: () => true, space: () => ({ id: "s" }), config: {}, stateFile: {} });
  };
  const cx = { spawn(fn) { this.task = fn(cx); }, notify() {}, get now() { return now; },
    async sleep(ms) { now += ms; probe.onSleep?.(now, term); } };
  const restart = async (v) => {
    term.status = "idle";
    assert.ok(v.restartLead(cx, "test"));
    for (let i = 0; i < 4; i++) { now += 500; v.checkRestart(cx); }
    await cx.task;
  };
  const save = (roles) => writeFileSync(state, JSON.stringify({ projects: { [root]: roles } }));
  const records = () => read(log)?.trim().split("\n").map((line) => JSON.parse(line)) || [];
  return { root, folder, mod, app, data, config, state, env, pane, term, pub, sent, view, cx, ok, save, records, restart, probe, engineIn };
}

const flagValue = (args, flag) => args[args.indexOf(flag) + 1];


test("Pi-Bolt initial lead launch loads missing env vars and PATH from login shell", async (t) => {
  const f = fixture(t), v = f.view();
  const fakeShell = f.env.HOME + "/fake-zsh";
  writeFileSync(fakeShell, `#!/usr/bin/env bash
echo "noisy oh-my-zsh banner"
export HWC_API_KEY="lead-secret"
export OVERRIDE_ME="from-shell"
export ORBIT_BLOCKED="from-shell"
export PATH="/opt/homebrew/bin:/Users/test/.local/bin:/usr/bin:/bin"
eval "$2"
echo "trailing noise"
`, { mode: 0o755 });
  f.env.SHELL = fakeShell;
  f.env.OVERRIDE_ME = "caller-wins";
  f.env.PATH = f.env.HOME + ":/usr/bin:/bin";
  f.save({ lead: {} });
  assert.ok(await v.loadSettings(), v.settingsError);
  await v.loadPrompts();
  f.ok(...v.leadArgv());
  const rec = f.records().at(-1);
  assert.equal(rec.env.HWC_API_KEY, "lead-secret");
  assert.equal(rec.env.OVERRIDE_ME, "caller-wins");
  assert.equal(rec.env.ORBIT_BLOCKED, undefined);
  const parts = rec.env.PATH.split(":");
  const binIdx = parts.indexOf(f.mod + "/bin");
  assert.ok(binIdx === 0 || binIdx === 1, "orbit bin must stay ahead of user/system PATH");
  assert.ok(parts.indexOf(f.env.HOME) < parts.indexOf("/opt/homebrew/bin"));
  assert.ok(parts.indexOf("/opt/homebrew/bin") < parts.indexOf("/usr/bin"));
  assert.ok(parts.includes("/Users/test/.local/bin"));
});

test("Pi-Bolt lead launch carries flags, model, thinking and the minimal prompt", async (t) => {
  const f = fixture(t), v = f.view();
  f.save({ lead: { model: "some-model", effort: "high" } });
  assert.ok(await v.loadSettings(), v.settingsError);
  await v.loadPrompts();
  assert.equal(v.project, f.root);
  const argv = v.leadArgv();
  f.ok(...argv);
  const rec = f.records().at(-1);
  assert.equal(rec.cwd, f.folder);
  assert.deepEqual(rec.tools, ["dev", "ticket", "restart-lead", "issue"]);
  assert.equal(rec.env.HERDR_APP_HOME, f.app);
  assert.ok(rec.env.PATH.includes(f.mod + "/bin:"));
  assert.ok(rec.args.includes("--herdr-pi"));
  for (const flag of ["--tui-mode", "--no-mcp", "--no-skills", "--no-approve"]) assert.ok(!rec.args.includes(flag), flag);
  assert.equal(flagValue(rec.args, "--model"), "some-model");
  assert.equal(flagValue(rec.args, "--thinking"), "high");
  assert.match(flagValue(rec.args, "--session-id"), /^[0-9a-f-]{36}$/);
  assert.equal(flagValue(rec.args, "--append-system-prompt"), `Start ${f.folder} ${f.mod}/lead/LEAD.md`);
  assert.ok(!rec.args.includes("--session"));
});

test("Pi-Bolt lead resume uses --session and falls back to a fresh session in place", async (t) => {
  const f = fixture(t), v = f.view();
  f.save({ lead: {} });
  assert.ok(await v.loadSettings(), v.settingsError);
  await v.loadPrompts();
  f.ok(...v.leadArgv("last-session"));
  const launches = f.records();
  assert.equal(launches.length, 2);
  assert.equal(flagValue(launches[0].args, "--session"), "last-session");
  assert.ok(!launches[0].args.includes("--session-id"));
  assert.match(flagValue(launches[1].args, "--session-id"), /^[0-9a-f-]{36}$/);
  assert.ok(!launches[1].args.includes("--session"));
  for (const { args } of launches)
    assert.equal(flagValue(args, "--append-system-prompt"), `Start ${f.folder} ${f.mod}/lead/LEAD.md`);
  // Start lead via the interactive shell sends only a one-use script path, never the prompt.
  f.sent.length = 0;
  v.startLead(f.cx);
  await f.cx.task;
  assert.deepEqual(f.sent.map(a => a[0]), ["send"]);
  assert.doesNotMatch(JSON.stringify(f.sent), /playbook|lead-prompt|Start /);
});

test("Pi-Bolt base command follows env, project, longest rule and config precedence", async (t) => {
  const f = fixture(t), v = f.view();
  f.save({ lead: {} });
  writeFileSync(f.config, JSON.stringify({ "pi-bolt": "pi-bolt --config",
    rules: [{ prefix: "~", "pi-bolt": "pi-bolt --rule-short" }, { prefix: f.root, "pi-bolt": "pi-bolt --rule-long" }],
    projects: { [f.root]: { "pi-bolt": "pi-bolt --project" } } }));
  assert.ok(await v.loadSettings(), v.settingsError);
  assert.deepEqual(v.leadBase.argv, ["pi-bolt", "--project"]);
  delete JSON.parse(readFileSync(f.config)).projects;
  writeFileSync(f.config, JSON.stringify({ "pi-bolt": "pi-bolt --config",
    rules: [{ prefix: "~", "pi-bolt": "pi-bolt --rule-short" }, { prefix: f.root, "pi-bolt": "pi-bolt --rule-long" }] }));
  assert.ok(await v.loadSettings(), v.settingsError);
  assert.deepEqual(v.leadBase.argv, ["pi-bolt", "--rule-long"]);
  writeFileSync(f.config, JSON.stringify({ "pi-bolt": "pi-bolt --config" }));
  assert.ok(await v.loadSettings(), v.settingsError);
  assert.deepEqual(v.leadBase.argv, ["pi-bolt", "--config"]);
  f.env.ORBIT_PI_BOLT = "pi-bolt --from-env";
  assert.ok(await v.loadSettings(), v.settingsError);
  assert.deepEqual(v.leadBase.argv, ["pi-bolt", "--from-env"]);
  f.env.ORBIT_PI_BOLT = "";
  assert.ok(await v.loadSettings(), v.settingsError);
  assert.deepEqual(v.leadBase.argv, ["pi-bolt", "--config"]);
});

test("configured Pi-Bolt base options are normalized while preserving user flags", async (t) => {
  const f = fixture(t), v = f.view();
  f.save({ lead: { model: "new", effort: "xhigh" } });
  writeFileSync(f.config, JSON.stringify({ "pi-bolt": "pi-bolt --herdr-pi --tui-mode fullscreen --session old --session-id old --append-system-prompt old --model old --thinking low --no-mcp" }));
  assert.ok(await v.loadSettings(), v.settingsError);
  await v.loadPrompts();
  f.ok(...v.leadArgv());
  const { args } = f.records().at(-1);
  assert.equal(args.filter(a => a === "--herdr-pi").length, 1);
  assert.equal(args.filter(a => a === "--tui-mode").length, 1);
  assert.equal(flagValue(args, "--tui-mode"), "fullscreen");
  assert.equal(args.filter(a => a === "--model").length, 1);
  assert.equal(flagValue(args, "--model"), "new");
  assert.equal(args.filter(a => a === "--thinking").length, 1);
  assert.equal(flagValue(args, "--thinking"), "xhigh");
  assert.equal(args.filter(a => a === "--session-id").length, 1);
  assert.ok(!args.includes("old"));
  assert.equal(args.filter(a => a === "--no-mcp").length, 1);
  assert.equal(args.filter(a => a === "--append-system-prompt").length, 1);
});

test("settings reject malformed files, coerce legacy engines to pi-bolt, and merge only edited fields", async (t) => {
  const f = fixture(t), v = f.view();
  assert.ok(await v.loadSettings());
  for (const file of [f.state, f.config]) {
    for (const text of ["{", "null", "[]", '{"projects":[]}', null]) {
      if (text === null) { rmSync(file); mkdirSync(file); } else writeFileSync(file, text);
      assert.equal(await v.loadSettings(), false);
      assert.match(v.settingsError, /\.json/);
    }
    rmSync(file, { recursive: true });
  }
  // Invalid non-string engine still fails closed.
  f.save({ lead: { engine: 123 } });
  assert.equal(await v.loadSettings(), false);
  // Legacy v0.1.71 engine entries load cleanly as pi-bolt, clearing old engine model/effort while keeping policies.
  writeFileSync(f.config, JSON.stringify({ roles: { lead: "claude", dev: "codex" } }));
  f.save({
    lead: { engine: "claude", model: "claude-opus-4-6", effort: "high", mode: "safe", integration: "push" },
    dev: { engine: "codex", model: "gpt-5.4", effort: "high", max_concurrent: 3, engines: ["claude", "codex"],
      agents: { claude: { model: "claude-opus-4-6" }, codex: { model: "gpt-5.4" } } },
  });
  assert.ok(await v.loadSettings(), v.settingsError);
  const coerced = v.roles();
  assert.equal(coerced.lead.engine, "pi-bolt");
  assert.equal(coerced.lead.model, "");
  assert.equal(coerced.lead.effort, "");
  assert.equal(coerced.lead.integration, "push");
  assert.equal(coerced.dev.engine, "pi-bolt");
  assert.equal(coerced.dev.model, "");
  assert.equal(coerced.dev.effort, "");
  assert.equal(coerced.dev.max_concurrent, 3);
  // Saving Settings after coercing cleans up legacy engine/model/effort fields.
  const mig = f.view("settings");
  assert.ok(await mig.loadSettings(), mig.settingsError);
  mig.draftBase = mig.roles();
  const migEdit = mig.roles();
  migEdit.lead.model = "google/gemini-4-neon";
  await mig.saveRoles(migEdit);
  const savedMig = JSON.parse(readFileSync(f.state)).projects[f.root];
  assert.equal(savedMig.lead.engine, "pi-bolt");
  assert.equal(savedMig.lead.model, "google/gemini-4-neon");
  assert.equal(savedMig.lead.effort, undefined);
  assert.equal(savedMig.dev.engine, "pi-bolt");
  assert.equal(savedMig.dev.model, undefined);
  assert.deepEqual(savedMig.dev.engines, ["pi-bolt"]);
  rmSync(f.config);

  const s = f.view("settings");
  f.save({ lead: { model: "old" }, dev: { max_concurrent: 3 }, custom: 1 });
  assert.ok(await s.loadSettings(), s.settingsError);
  s.draftBase = s.roles();
  const edit = s.roles();
  edit.lead.model = "new";
  edit.lead.integration = "push";
  f.save({ lead: { model: "changed elsewhere" }, dev: { max_concurrent: 3 }, custom: 1 });
  await assert.rejects(s.saveRoles(edit), /lead\.model/);
  f.save({ lead: { model: "old" }, dev: { max_concurrent: 3 }, custom: 1 });
  await s.saveRoles(edit);
  const project = JSON.parse(readFileSync(f.state)).projects[f.root];
  assert.equal(project.lead.model, "new");
  assert.equal(project.lead.integration, "push");
  assert.equal(project.dev.max_concurrent, 3);
  assert.equal(project.custom, 1);
});

test("Start lead fails closed on missing, stale or non-interactive foreground data", async (t) => {
  const f = fixture(t), v = f.view(), { probe } = f;
  assert.ok(await v.loadSettings(), v.settingsError);
  const term = probe.get();
  for (const change of [
    { status: "idle" }, { status: { state: "working" } }, { status: undefined },
    { foreground: null }, { foreground: { pid: 42 } }, { foreground: { pid: 43, argv: ["bash", "-i"] } },
    { foreground: { pid: 42, argv: ["bash", "-c", "source lead"] } },
    { foreground: { pid: 42, argv: ["bash", "-lc", "-i"] } },
    { foreground: { pid: 42, argv: ["bash", "-ic", "source lead"] } },
    { foreground: { pid: 42, argv: ["bash", "wrapper.sh", "-i"] } },
    { foreground: { pid: 42, argv: ["bash", "-i", "wrapper.sh"] } },
    { foreground: { pid: 42, argv: ["python", "-i"] } },
    { pid: 0, foreground: { pid: 0, argv: ["bash", "-i"] } }, { created_ms: 2 },
    { state: "finished" }, { address: "another" }, { machine: "remote" }, null,
  ]) {
    v.notice = null;
    probe.get = () => {
      if (!change) throw Error("timeout");
      return { ...term, ...change };
    };
    v.startLead(f.cx);
    await f.cx.task;
    assert.deepEqual(f.sent, []);
    assert.match(v.notice, /Start lead/);
    assert.equal(existsSync(probe.dirs.at(-1)), false);
  }
});

test("Start lead accepts the login shell a core restart relaunches a lost lead terminal with", async (t) => {
  for (const flag of ["-l", "--login"]) {
    const f = fixture(t), v = f.view(), { probe } = f;
    assert.ok(await v.loadSettings(), v.settingsError);
    const term = probe.get();
    probe.get = () => ({ ...term, foreground: { pid: 42, argv: ["/bin/bash", flag] } });
    v.startLead(f.cx);
    await f.cx.task;
    assert.deepEqual(f.sent.map((a) => a[0]), ["send"]);
    assert.ok(!v.notice);
  }
});

test("Start lead allows a slow configured shell to consume the launch after four seconds", async (t) => {
  const f = fixture(t), v = f.view(), { probe } = f;
  f.env.SHELL = "/bin/zsh";
  assert.ok(await v.loadSettings(), v.settingsError);
  const term = probe.get();
  probe.get = () => ({ ...term, foreground: { pid: 42, argv: ["zsh", "-i"] } });
  f.pane.dropSend = true;
  probe.onSleep = (now) => {
    if (now - probe.calls[0].now >= 4000) f.ok("/bin/sh", "-c", f.sent[0][2]);
  };
  v.startLead(f.cx);
  await f.cx.task;
  assert.deepEqual(f.sent.map((a) => a[0]), ["send"]);
  assert.equal(f.records().length, 1);
  assert.ok(!v.notice);
  assert.equal(existsSync(probe.dirs[0]), false);
});

test("an unconsumed launch expires with a notice and is never sent twice", async (t) => {
  const f = fixture(t), v = f.view();
  assert.ok(await v.loadSettings(), v.settingsError);
  f.pane.program = { key: "pi-bolt" };
  f.pane.dropSend = true;
  await f.restart(v);
  for (let i = 0; i < 10; i++) v.checkRestart(f.cx);
  assert.deepEqual(f.sent.map((a) => a[0]), ["keys", "send"]);
  assert.equal(f.cx.now - f.probe.calls.at(-1).now, 5000);
  assert.match(v.notice, /did not start.*Start lead/);
  assert.equal(f.probe.dirs.length, 1);
  assert.equal(existsSync(f.probe.dirs[0]), false);
  assert.deepEqual(f.records(), []);
});

test("engineIn recognizes Herdr --herdr-pi app name and fresh launches never reuse --session-id", async (t) => {
  const f = fixture(t), v = f.view();
  assert.equal(f.engineIn({ app: "pi" }), "pi-bolt");
  assert.equal(f.engineIn({ app: "pi-bolt" }), "pi-bolt");
  assert.equal(f.engineIn({ program: { key: "pi" } }), "pi-bolt");
  assert.equal(f.engineIn({ program: { key: "pi-bolt", shell: true }, app: "pi" }), null);

  f.save({ lead: {} });
  assert.ok(await v.loadSettings(), v.settingsError);
  await v.loadPrompts();
  f.ok(...v.leadArgv());
  f.ok(...v.leadArgv());
  const [first, second] = f.records();
  assert.notEqual(flagValue(first.args, "--session-id"), flagValue(second.args, "--session-id"));

  // env VAR=val pi-bolt is not flagged as a wrapper.
  f.env.ORBIT_PI_BOLT = "FOO=1 pi-bolt";
  assert.ok(await v.loadSettings(), v.settingsError);
  assert.doesNotMatch(v.leadCommand(v.roles(), null, true), /--wrapper/);
});

test("modelPicker respects per-model efforts and clears effort for non-reasoning models", async () => {
  const { modelPicker } = await import("../mods/orbit/terms.js");
  const catalog = {
    models: [
      { id: "p/think", label: "Think", efforts: ["off", "low", "high"] },
      { id: "p/plain", label: "Plain", efforts: [] },
    ],
    efforts: ["off", "minimal", "low", "medium", "high", "xhigh", "max"],
  };
  const defaults = { modelId: "p/think", effort: "high", effortSource: "config" };
  const draft = { model: "p/think", effort: "high" };
  const p1 = modelPicker("pi-bolt", draft, catalog, defaults, []);
  assert.deepEqual(p1.levels, ["off", "low", "high"]);
  p1.chooseModel("p/plain");
  assert.equal(draft.model, "p/plain");
  assert.equal(draft.effort, "");
  const p2 = modelPicker("pi-bolt", draft, catalog, defaults, []);
  assert.deepEqual(p2.levels, []);
  assert.equal(p2.fallback, "");
});
