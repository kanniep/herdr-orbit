// Terminal recovery and legacy feed cleanup. Real mod callbacks, a fake clock, no Herdr or hc process.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { once, paneHeader } from "../mods/orbit/orbit.js";
import { stripLauncher } from "./launcher.js";

const source = stripLauncher(readFileSync(new URL("../mods/orbit/main.js", import.meta.url), "utf8")
  .replace(/^import .*$/gm, "").replace("export default class", "class"));
const engine = { key: "pi-bolt", shell: false }, shell = { key: "shell", shell: true };
const space = { space: "s", folder: "/project" };
const data = "/app/data/orbit", script = "/tmp/orbit.0000000000/lead";
const session = { engine: "pi-bolt", session_id: "last-session" };

// The mod types text as no terminal: env -u HC_TERMINAL_ID -u HC_SCOPE hc <args>, never with Herdr's inherited id.
const anonHc = (args, hc) => {
  assert.equal(args.slice(0, 5).join(" "), "-u HC_TERMINAL_ID -u HC_SCOPE hc"); // the mod runs in another realm
  return hc(args.slice(5));
};

function host() {
  const timers = [], tasks = [], calls = [], keys = [], execs = [], storage = {}, shared = {};
  const files = { "/app/mods/orbit/lead/LEAD.md": "playbook",
    "/app/mods/orbit/lead/lead-prompt.md": "Start {{PROJECT}} {{LEAD_MD}}", "/app/mods/orbit/activity.py": "monitor" };
  const h = {
    now: 10000, calls, keys, execs, storage, timers, files, writes: [],
    spaces: [{ id: "s", active: true, folder: space.folder, tabs: [{ id: "tab", active: true }] }],
    panes: [{ pane: "bar", tab: "tab", mod: "orbit" }], terms: [],
    async drain() { while (tasks.length) await tasks.shift(); },
    tick(ms) { for (const t of timers.filter((t) => t.ms === ms && !t.done)) t.fn(cx); },
    add(slot, program, argv) {
      const pane = { pane: "p-" + slot, terminal: "t-" + slot, tab: "tab", program, name: slot === "feed" ? "Orbit" : undefined };
      const term = { address: pane.terminal, created_ms: h.now, state: "live", status: null, argv, labels: {},
        pid: 40, foreground: { pid: 40, argv: ["bash", "-c", "…"] } };
      h.panes.push(pane);
      h.terms.push(term);
      return { pane, term };
    },
    // A tab built by Orbit: lead carries the marker its split was given.
    async built() {
      const lead = h.add("lead", engine, ["bash", "-c", "launch", "orbit-lead-1"]);
      h.panes.push({ pane: "hl", tab: "tab", mod: "orbit", name: "Tech lead" },
        { pane: "hf", tab: "tab", mod: "orbit", name: "Dev team" },
        { pane: "files", tab: "tab", mod: "orbit", name: "Orbit files" });
      storage["orbit.layout"] = "orbit-10";
      storage["orbit.panes"] = JSON.stringify({
        lead: { tab: "tab", marker: "orbit-lead-1", pane: "p-lead", terminal: "t-lead", created: h.now },
      });
      const view = h.init(space);
      await h.drain();
      assert.equal(view.leadOf(view.inTab()), lead.pane);
      return { view, lead };
    },
    // What the core does on restart: same address, creation time and labels, a plain shell with a new pid.
    restartCore(...parts) {
      for (const { pane, term } of parts) {
        term.argv = ["/bin/bash"];
        term.pid += 100;
        term.foreground = { pid: term.pid, argv: ["/bin/bash"] };
        pane.program = shell;
      }
    },
    async reboot(beforeShutdown) {
      const { view: original, lead } = await h.built();
      h.tick(1500); // label lead before shutdown
      await h.drain();
      await beforeShutdown?.(original, lead);
      h.restartCore(lead);
      lead.term.labels["herdr.tab"] = "tab";
      lead.term.argv = lead.term.foreground.argv = ["/bin/bash", "-l"];
      for (const key of Object.keys(storage)) delete storage[key];
      const view = h.init({ folder: space.folder, space: space.space });
      await h.drain();
      return { view, lead };
    },
  };
  function register(ms, fn) {
    const t = { ms, fn, cancel() { this.done = true; } };
    timers.push(t);
    return t;
  }
  const cx = h.cx = {
    timer: { every: register, after(ms, fn) { const t = register(ms, (cx) => { t.cancel(); fn(cx); }); return t; } },
    notify() {},
    spawn(fn) { tasks.push(Promise.resolve().then(() => fn(cx))); },
    async sleep(ms) { h.now += ms; },
  };
  const { Orbit, FEED_ARGV } = vm.runInNewContext(source + "\n({ Orbit, FEED_ARGV })", {
    paneHeader, once, View: class {}, checking: () => false, props: () => h.props,
    rawSpaces: () => h.spaces, rawTerminals: () => h.terms, rawPanes: () => h.panes, focused: () => ({ pane: h.focus || "bar", tab: "tab" }),
    window: () => ({ visible: true }), Date: { now: () => h.now },
    home: () => "/home/test", appHome: () => "/app",
    shared: (k) => shared[k], setShared(k, v) { shared[k] = v; },
    localStorage: { getItem: (k) => storage[k] ?? null, setItem(k, v) { storage[k] = v; } },
    run(name, args) { calls.push([name, args]); h.run?.(name, args); },
    async hc(args) { keys.push(args); return { code: 0 }; },
    async exec(cmd, args) {
      if (cmd === "env" && args[4] === "hc") return anonHc(args, (a) => { keys.push(a); return { code: 0 }; });
      execs.push([cmd, ...args]);
      if (cmd === "env") return { code: 0, stdout: "/project/.git\n" };
      if (cmd === "python3" && args[0] === "-I") return { code: 0, stdout: JSON.stringify([["pi-bolt"], "", "bash"]) };
      if (cmd === "python3" && args[0].endsWith("/orbit-status") && args[1] === "t-lead")
        return { code: 0, stdout: JSON.stringify({ "t-lead": h.status }) };
      if (cmd === "test" && args[1] === "-ef") return { code: (h.alias || args[0]) === args[2] ? 0 : 1 };
      if (cmd === "mktemp") {
        delete files[script]; // each launch gets a new empty directory
        return { code: 0, stdout: "/tmp/orbit.0000000000" };
      }
      if (cmd === "hc" && args[0] === "label") {
        if (h.labelFails) return { code: 1 };
        const term = h.terms.find((t) => t.address === args[1]);
        const [k, v] = args[2].split("=");
        term.labels = { ...term.labels, [k]: v };
        return { code: 0, stdout: "{}" };
      }
      if (cmd === "hc" && args[0] === "get") {
        const term = h.terms.find((t) => t.address === args[1] && t.state === "live");
        return term ? { code: 0, stdout: JSON.stringify(term) } : { code: 1 };
      }
      return { code: 0, stdout: "{}" };
    },
    async readTextFile(path) { return files[path] ?? null; },
    async writeTextFile(path, text, expected) {
      if ((files[path] ?? null) !== expected) throw new Error("stale write");
      h.writes.push(path);
      files[path] = text;
    },
  });
  h.idle = FEED_ARGV;
  h.init = (props) => {
    for (const t of timers) t.done = true; // a reload replaces the previous copy
    h.props = props;
    const view = new Orbit();
    view.init(props, h.cx);
    return view;
  };
  return h;
}
const labels = (h) => h.execs.filter(([cmd, verb]) => cmd === "hc" && verb === "label");
const splits = (h) => h.calls.filter(([cmd]) => cmd === "pane.split");
const sends = (h) => h.keys.filter(([verb]) => verb === "send");

async function recover(h, beforeShutdown) {
  const { view, lead } = await h.reboot(beforeShutdown);
  h.tick(40);
  h.tick(1500);
  // With the layout stamp gone too, let the real sizing steps finish.
  for (let i = 0; i < 100 && view.building; i++) {
    h.now += 40;
    h.tick(40);
    await h.drain();
  }
  assert.ok(!view.building);
  assert.equal(splits(h).length, 0);
  assert.equal(view.leadOf(view.inTab()), lead.pane);
  h.tick(1500);
  await h.drain();
  assert.equal(splits(h).length, 0);
  assert.deepEqual(sends(h).filter(a => a[1] === lead.term.address).map(a => a[1]), ["t-lead"]);
  assert.doesNotMatch(JSON.stringify(sends(h)), /last-session|first-session/);
  assert.match(h.files[script], /Start \/project/);
  return { lead };
}

test("after a reboot with empty storage the labelled lead login shell recovers in place once", async () => {
  const h = host(), { lead } = await recover(h);
  assert.doesNotMatch(h.files[script], /resume/);
  for (let i = 0; i < 2; i++) {
    h.tick(1500);
    await h.drain();
    const saved = JSON.parse(h.storage["orbit.panes"]);
    assert.deepEqual(saved.lead, { tab: "tab", pane: lead.pane.pane, terminal: lead.term.address, created: lead.term.created_ms,
      marker: lead.term.labels["orbit.marker"], recovered: lead.term.pid });
    assert.equal(sends(h).length, 1);
    assert.match(sends(h)[0][2], /^bash -c .*source .*\/lead/);
    h.init(space);
    await h.drain();
  }
  assert.equal(splits(h).length, 0);
});

test("a reboot resumes the latest verified lead session with a fresh fallback in the same pane", async () => {
  const h = host();
  await recover(h, async (view, lead) => {
    lead.pane.program = { key: "pi-bolt", shell: false };
    h.files[data + "/state.json"] = JSON.stringify({ projects: { "/project": { lead: { engine: "pi-bolt" } } } });
    for (const id of ["first-session", "last-session", "last-session", null]) {
      h.status = { engine: "pi-bolt", session_id: id };
      view.poll(h.cx);
      await h.drain();
    }
    assert.equal(h.writes.length, 2);
    h.status = null;
  });
  assert.match(h.files[script], /'pi-bolt'.*'--session' 'last-session'.*\|\| \{ .*'pi-bolt'.*'--append-system-prompt'/s);
  assert.doesNotMatch(h.files[script], /first-session/);
});

test("a replacement terminal or unreadable session data starts fresh in place", async () => {
  for (const change of ["marker", "created", "corrupt"]) {
    const h = host();
    await recover(h, async (view, lead) => {
      h.status = session;
      view.poll(h.cx);
      await h.drain();
      assert.equal(h.writes.length, 1);
      if (change === "marker") lead.term.labels["orbit.marker"] = "orbit-lead-2";
      if (change === "created") lead.term.created_ms++;
      if (change === "corrupt") h.files[h.writes[0]] = "{";
    });
    assert.doesNotMatch(h.files[script], /resume|last-session/, change);
  }
});

test("label adoption waits for a complete snapshot and refuses two matches even on Layout", async () => {
  for (const slot of ["lead"]) {
    const h = host(), { view } = await h.reboot();
    const other = h.add("other", shell, ["/bin/bash", "-l"]);
    other.term.labels["orbit.marker"] = `orbit-${slot}-2`;
    h.terms.pop();
    view.ensure(false, h.cx);
    assert.equal(h.storage["orbit.panes"], undefined);
    h.terms.push(other.term);
    view.ensure(true, h.cx);
    assert.match(view.notice, new RegExp(`Ambiguous ${slot}`));
    assert.equal(view.owned[slot], undefined);
    assert.ok(!view.building);
    other.pane.tab = "elsewhere";
    assert.equal(view.ownedPane(view.inTab(), slot).terminal, "t-" + slot);
  }
});

test("the repair check copies each owned marker to a core label once, and retries a failed label", async () => {
  const h = host(), { lead } = await h.built();
  h.labelFails = true;
  h.tick(1500);
  await h.drain();
  assert.equal(labels(h).length, 1);
  assert.deepEqual(lead.term.labels, {});
  h.labelFails = false;
  h.tick(1500);
  await h.drain();
  assert.deepEqual(labels(h).slice(1).map((c) => c.slice(2)),
    [["t-lead", "orbit.marker=orbit-lead-1"]]);
  assert.equal(lead.term.labels["orbit.marker"], "orbit-lead-1");
  h.tick(1500);
  await h.drain();
  assert.equal(labels(h).length, 2);
});

test("after a core restart the labelled lead pane is still Orbit's: no Unverified notice, no new pane", async () => {
  const h = host(), { lead } = await h.built();
  h.tick(1500);
  await h.drain();
  h.restartCore(lead);
  const restored = h.init(space);
  await h.drain();
  assert.equal(restored.leadOf(restored.inTab()), lead.pane);
  restored.ensure(false, h.cx);
  h.tick(40);
  assert.equal(restored.notice ?? null, null);
  assert.equal(splits(h).length, 0);
  assert.ok(!h.calls.some(([cmd]) => cmd === "pane.close"));
});

test("an unlabelled shell, a reused address or a label alone cannot override a saved identity", async () => {
  // Restarted before the label was written: the old safety holds, nothing is adopted.
  const h = host(), { lead } = await h.built();
  h.restartCore(lead);
  const restored = h.init(space);
  await h.drain();
  assert.equal(restored.leadOf(restored.inTab()), undefined);
  restored.ensure(false, h.cx);
  assert.match(restored.notice, /Unverified/);
  assert.equal(splits(h).length, 0);

  // Same address and label, another terminal (another creation time), or the pane moved elsewhere.
  const reused = host(), built = await reused.built();
  reused.tick(1500);
  await reused.drain();
  reused.restartCore(built.lead);
  built.lead.term.created_ms++;
  const again = reused.init(space);
  await reused.drain();
  assert.equal(again.leadOf(again.inTab()), undefined);
  built.lead.term.created_ms--;
  built.lead.pane.tab = "other";
  assert.equal(again.leadOf(again.inTab()), undefined);

  // A label cannot claim a split still waiting for its pane: only the marker in argv does.
  const fresh = host();
  const user = fresh.add("user", shell, ["/bin/bash"]);
  user.term.labels = { "orbit.marker": "orbit-lead-9" };
  fresh.storage["orbit.panes"] = JSON.stringify({ lead: { tab: "tab", marker: "orbit-lead-9" } });
  const v = fresh.init(space);
  await fresh.drain();
  assert.equal(v.leadOf(v.inTab()), undefined);
  assert.equal(JSON.parse(fresh.storage["orbit.panes"]).lead.pane, undefined);
});

test("a restarted lead shell starts the lead once per relaunched shell, with the verified send", async () => {
  const h = host(), { lead } = await h.built();
  h.tick(1500);
  await h.drain();
  h.restartCore(lead);
  h.init(space);
  await h.drain();
  h.tick(1500);
  await h.drain();
  assert.equal(sends(h).length, 1);
  assert.equal(sends(h)[0][1], "t-lead");
  assert.match(sends(h)[0][2], /^bash -c '\[\[ -O \/tmp\/orbit\.0000000000 && ! -L \/tmp\/orbit\.0000000000 \]\] && source /);
  assert.equal(JSON.parse(h.storage["orbit.panes"]).lead.recovered, lead.term.pid);
  // The user quits the lead back to that same shell: no automatic start again, even after a reload.
  h.tick(1500);
  await h.drain();
  h.init(space);
  await h.drain();
  h.tick(1500);
  await h.drain();
  assert.equal(sends(h).length, 1);
  // Another core restart relaunches another shell: one more start.
  h.restartCore(lead);
  h.tick(1500);
  await h.drain();
  assert.equal(sends(h).length, 2);
});

test("no automatic start in the launcher's own shell, next to a running engine or in a shell running something", async () => {
  const h = host(), { view, lead } = await h.built();
  // The lead quit back to the shell its own launcher left: the marker is still in argv, Start lead is the user's.
  lead.pane.program = shell;
  h.tick(1500);
  await h.drain();
  assert.equal(sends(h).length, 0);
  // A restarted lead pane where the user already started the engine by hand.
  h.restartCore(lead);
  lead.pane.program = engine;
  h.tick(1500);
  await h.drain();
  assert.equal(sends(h).length, 0);
  // The shell is busy with a child program: hc get shows another foreground process, nothing is typed.
  lead.pane.program = shell;
  lead.term.foreground = { pid: lead.term.pid + 1, argv: ["vim"] };
  h.tick(1500);
  await h.drain();
  assert.equal(sends(h).length, 0);
  assert.match(view.notice, /Start lead/);
});

test("Start lead accepts a restarted shell but still refuses a bash -c wrapper", async () => {
  const h = host(), { view, lead } = await h.built();
  h.tick(1500);
  await h.drain();
  h.restartCore(lead);
  const target = view.owned.lead;
  assert.equal(await view.interactiveLeadShell(target), true);
  lead.term.foreground = { pid: lead.term.pid, argv: ["bash", "-c", "source lead"] };
  assert.equal(await view.interactiveLeadShell(target), false);
  lead.term.foreground = { pid: lead.term.pid, argv: ["bash", "wrapper.sh"] };
  assert.equal(await view.interactiveLeadShell(target), false);
  lead.term.foreground = { pid: lead.term.pid, argv: ["python3"] };
  assert.equal(await view.interactiveLeadShell(target), false);
});

test("only explicit Exit transfers a session to Start lead in a new tab in the same folder", async () => {
  for (const change of ["none", "ordinary", "folder"]) {
    const h = host();
    h.files[data + "/lead-sessions/s.json"] = JSON.stringify({ ...session,
      folder: change === "folder" ? "/elsewhere" : space.folder, reopen: change !== "ordinary",
      terminal: "old-lead", marker: "old-marker", created: 1 });
    h.files[data + "/state.json"] = JSON.stringify({ projects: { "/project": { lead: { engine: "pi-bolt" } } } });
    const view = h.init(space);
    await h.drain();
    h.tick(40);
    h.tick(40);
    const argv = splits(h)[0][1].argv;
    if (change === "ordinary" || change === "folder") {
      assert.match(argv[2], /--append-system-prompt/);
      continue;
    }
    assert.equal(argv[2], 'exec "${SHELL:-bash}" -i');
    const lead = h.add("lead", shell, argv);
    lead.term.foreground.argv = ["/bin/bash", "-i"];
    view.building = null;
    view.startLead(h.cx);
    await h.drain();
    assert.match(h.files[script], /'--session' 'last-session'/);
  }
});

test("upgrading from orbit-9 cleanly closes any legacy feed terminal pane and preserves Dev team", async () => {
  for (const kind of ["marker", "legacy"]) {
    const h = host(), { lead } = await h.built();
    const feed = h.add("feed", shell, kind === "legacy" ? h.idle : ["bash", "-c", "idle", "orbit-feed-1"]);
    h.storage["orbit.layout"] = "orbit-9";
    if (kind === "marker") {
      const saved = JSON.parse(h.storage["orbit.panes"]);
      saved.feed = { tab: "tab", marker: "orbit-feed-1", pane: feed.pane.pane, terminal: feed.term.address, created: h.now };
      h.storage["orbit.panes"] = JSON.stringify(saved);
    }
    h.run = (name, args) => {
      if (name === "pane.close") {
        const pane = h.panes.find(p => p.pane === args.pane);
        h.panes = h.panes.filter(p => p.pane !== args.pane);
        if (pane?.terminal) h.terms = h.terms.filter(t => t.address !== pane.terminal);
      }
    };
    const view = h.init(space);
    await h.drain();
    assert.equal(view.feedOf(view.inTab()), feed.pane);
    view.ensure(false, h.cx);
    for (let i = 0; i < 60 && view.building; i++) {
      h.now += 40;
      h.tick(40);
      await h.drain();
    }
    assert.ok(!view.building);
    assert.equal(h.storage["orbit.layout"], "orbit-10");
    assert.equal(view.feedOf(view.inTab()), undefined);
    assert.equal(view.leadOf(view.inTab()), lead.pane);
    assert.ok(view.headOf(view.inTab(), "feed"));
    assert.equal(JSON.parse(h.storage["orbit.panes"]).feed, undefined);
    assert.deepEqual(JSON.parse(JSON.stringify(h.calls.filter(([c]) => c === "pane.close"))), [["pane.close", { pane: feed.pane.pane }]]);
    assert.equal(splits(h).length, 0);
  }
});
