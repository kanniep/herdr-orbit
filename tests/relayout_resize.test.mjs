import test from "node:test";
import { orbitHost } from "./orbit-host.js";
import { stripLauncher } from "./launcher.js";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const source = stripLauncher(readFileSync(new URL("../mods/orbit/main.js", import.meta.url), "utf8")
  .replace(/^import .*$/gm, "").replace("export default class", "class"));

// A restored tab. Herdr reports visibility, GPUI measures the entire window,
// and the root size callback only knows the size of the bar pane.
function host({ files = true, team = true } = {}) {
  const win = { visible: true }, viewport = { width: 1280, height: 820 };
  const tab = { id: "tab", active: true };
  const mod = (pane, name) => ({ tab: tab.id, pane, name, mod: "orbit" });
  const panes = [mod("bar"), mod("a", "Tech lead"),
    ...(team ? [mod("b", "Dev team")] : []),
    { tab: tab.id, pane: "lead", terminal: "l" }];
  if (files) panes.push(mod("files", "Orbit files"));
  const terms = [{ address: "l", state: "live", created_ms: 1, argv: ["l"] }];
  const storage = {
    "orbit.layout": "orbit-10", "orbit.files": JSON.stringify({ "/p": files }),
    "orbit.feed": JSON.stringify({ "/p": team }),
    "orbit.panes": JSON.stringify({ lead: { marker: "l", tab: tab.id } }),
  };
  let now = 10000, onSize;
  const timers = [], calls = [], tasks = [], measured = [];
  const cx = {
    notify() {}, spawn() {}, async sleep() {},
    timer: { every(ms, fn) {
      const t = { ms, fn, cancel() { this.done = true; }, is_done() { return this.done; } };
      timers.push(t);
      return t;
    } },
  };
  function element() {
    const el = new Proxy({}, { get: (_, method) => (...args) => {
      if (method === "on_size_change") onSize = args[0];
      return el;
    } });
    return el;
  }
  const Orbit = vm.runInNewContext(source + "\nOrbit", {
    View: class {}, checking: () => false, props: () => ({ space: "s", folder: "/p" }),
    rawSpaces: () => [{ id: "s", active: true, tabs: [tab] }], focused: () => ({ pane: "lead" }),
    window: () => win, globalThis: { window: { viewport_size: () => viewport } },
    rawPanes: () => panes, rawTerminals: () => terms, Date: { now: () => now },
    ...orbitHost(element), settings: () => ({ zoom: win.zoom }), div: element, h_flex: element, v_flex: element, image: element, Popover: { new: element },
    shared() {}, setShared() {}, localStorage: { getItem: (k) => storage[k], setItem(k, v) { storage[k] = v; } },
    openOverlay(spec) { calls.push(spec); },
    run(cmd, args) { calls.push([cmd, args.pane, args.direction, args.px]); },
    async exec(cmd, args) {
      measured.push([cmd, ...args]);
      const cols = measured.length === 1 ? 40 : 50;
      return { stdout: JSON.stringify({ cols }) };
    },
  });
  const view = new Orbit();
  view.init({}, cx);
  Object.assign(view, { ready: true, devSet: new Set() });
  cx.spawn = (fn) => tasks.push(fn(cx));
  function bar(width = 1000, height = 60) {
    onSize = null;
    view.render(cx);
    onSize({ width, height }, cx);
  }
  bar();
  function sample(ms = 200) {
    now += ms;
    timers.find((t) => t.ms === 200).fn(cx);
  }
  async function step() {
    now += 40;
    timers.filter((t) => t.ms === 40 && !t.done).at(-1).fn(cx);
    await Promise.all(tasks.splice(0));
  }
  async function finish() {
    assert.ok(view.building);
    for (let i = 0; i < 100 && view.building; i++) await step();
    assert.ok(!view.building);
  }
  return { view, viewport, win, tab, panes, calls, measured, bar, sample, step, finish, cx,
    layout() { view.ensure(true, cx); } };
}

test("a move between screens debounces and quietly sizes existing panes without subprocess balance", async () => {
  const h = host();
  h.viewport.width = 1450;
  h.bar(1170);
  h.sample(100);
  Object.assign(h.viewport, { width: 1491, height: 1080 });
  h.bar(1211);
  h.sample(100);
  assert.ok(!h.view.building);
  h.sample();
  assert.equal(h.view.building?.quiet, true);
  await h.finish();
  assert.deepEqual(h.calls, [
    ["bar", "up", 3000], ["bar", "down", 44], ["lead", "up", 3000], ["lead", "down", 50],
    ["files", "right", 3000], ["files", "left", 300],
  ].map((args) => ["pane.resize", ...args]));
  assert.deepEqual(h.measured, []);
  h.bar(1211, 90);
  h.sample(2000);
  assert.ok(!h.view.building);
});

test("a layout pass in Brief mode collapses the lead terminal to a title strip without touching terminals", async () => {
  const h = host();
  h.view.live.brief = { root: "/p" };
  h.layout();
  await h.finish();
  const sizes = h.calls.filter(([, pane, direction]) => pane === "lead" && ["up", "down"].includes(direction));
  assert.deepEqual(sizes, [["pane.resize", "lead", "down", 3000], ["pane.resize", "lead", "up", 12]]);
  assert.ok(!h.calls.some(([cmd, pane]) => pane === "lead" && cmd.startsWith("terminal.")));
});

test("zoom alone resizes the single-row bar without rebuilding the terminal panes", async () => {
  const h = host();
  h.win.zoom = 0.56;
  h.sample();
  h.sample(200);
  await h.finish();
  assert.ok(h.calls.every(([cmd]) => cmd === "pane.resize"));
  assert.deepEqual(h.calls[1], ["pane.resize", "bar", "down", 44]);
  h.sample(1000);
  assert.ok(!h.view.building);
});

test("pane and sidebar drags, small changes and a drag back below threshold leave the layout alone", () => {
  const h = host();
  h.bar(700, 400);
  h.sample(1000);
  h.viewport.width += 79;
  h.viewport.height -= 79;
  h.bar();
  h.sample(1000);
  h.viewport.width += 100;
  h.bar();
  h.sample(100);
  h.viewport.width -= 100;
  h.sample(100);
  h.sample(1000);
  assert.ok(!h.view.building);
  assert.deepEqual(h.calls, []);
});

test("height alone triggers sizing with Files hidden", async () => {
  const h = host({ files: false });
  h.viewport.height -= 120;
  h.sample();
  h.sample(600);
  await h.finish();
  assert.ok(h.calls.every(([cmd, pane]) => cmd === "pane.resize" && pane !== "files"));
  assert.deepEqual(h.measured, []);
});

test("wait for a visible, active and unzoomed tab, including during sizing", async () => {
  const h = host();
  h.viewport.width -= 200;
  h.bar();
  h.win.visible = false;
  h.sample(1000);
  assert.ok(!h.view.building);
  h.tab.active = false;
  h.win.visible = true;
  h.sample();
  assert.ok(!h.view.building);
  h.tab.active = true;
  h.panes[0].zoomed = true;
  h.sample();
  assert.ok(!h.view.building);
  h.panes[0].zoomed = false;
  h.sample();
  assert.ok(h.view.building);
  h.win.visible = false;
  for (let i = 0; i < 15; i++) await h.step();
  assert.deepEqual(h.calls, []);
  h.win.visible = true;
  await h.finish();
});

test("switching tabs mid-resize pauses sizing until the tab returns", async () => {
  const h = host();
  h.viewport.width += 200;
  h.bar();
  h.sample(600);
  await h.step();
  const count = h.calls.length;
  assert.ok(count >= 1);
  h.tab.active = false;
  for (let i = 0; i < 5; i++) await h.step();
  assert.equal(h.calls.length, count);
  h.tab.active = true;
  await h.finish();
  assert.deepEqual(h.calls.at(-1), ["pane.resize", "files", "left", 300]);
});

test("Layout absorbs an early change and a later one waits until the build ends", async () => {
  const h = host();
  h.layout();
  const build = h.view.building;
  h.viewport.width += 200;
  h.bar();
  h.sample(800);
  assert.equal(h.view.building, build);
  for (let i = 0; i < 15 && !h.calls.length; i++) await h.step();
  assert.ok(h.calls.length);
  h.viewport.width -= 200;
  h.bar();
  h.sample(800);
  assert.equal(h.view.building, build);
  await h.finish();
  h.sample();
  await h.finish();
  h.sample(1000);
  assert.ok(!h.view.building);
  assert.equal(h.calls.filter(([, pane, dir]) => pane === "bar" && dir === "up").length, 2);
});

test("a resize never repairs missing panes or undoes a manual Files close", () => {
  for (const id of ["lead", "a", "files"]) {
    const h = host();
    h.panes.splice(h.panes.findIndex((p) => p.pane === id), 1);
    h.viewport.width += 200;
    h.bar();
    h.sample(1000);
    assert.ok(!h.view.building);
    assert.deepEqual(h.calls, []);
  }
});

test("Settings keeps the narrow window margin and caps a wide dialog at 1100px", () => {
  const h = host();
  for (const [width, expected] of [[1000, 0.9], [2560, 1100]]) {
    h.viewport.width = width;
    h.view.openSettings();
    assert.equal(h.calls.at(-1).width, expected);
  }
});
