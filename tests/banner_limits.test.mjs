// Render the real lead, team and dev banners against a small GPUI tree recorder.
import test from "node:test";
import { directorHost } from "./director-host.js";
import { palette, paneHeader } from "../mods/director/director.js";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import * as terms from "../mods/director/terms.js";

const source = readFileSync(new URL("../mods/director/main.js", import.meta.url), "utf8")
  .replace(/^import .*$/gm, "").replace("export default class", "class");
const theme = palette("dark");
const lead = { engine: "pi-bolt", model: "openai/gpt-5", model_label: "GPT-5", effort: "high",
  cost_usd: 2, tokens: { input: 800, cached: 200, output: 434, total: 1234 }, context: { used: 84000, window: 200000, percent: 42 } };
const dev = { ...lead, model_label: "Qwen3", effort: "medium" };

function element(path) {
  const node = { path, kids: [], attrs: {} };
  const el = new Proxy(node, { get(target, key) {
    if (key in target) return target[key];
    return (...args) => {
      if (key === "when") { if (args[0]) args[1](el); }
      else if (key === "child") node.kids.push(args[0]);
      else if (key === "children") node.kids.push(...args[0]);
      else node.attrs[key] = args[0] ?? true;
      return el;
    };
  } });
  return el;
}

function tree(el) {
  return [el, ...el.kids.filter(child => typeof child !== "string").flatMap(tree)];
}

function render(slot, width, stacked, { theme: t = theme, zoom = 1, opened = false, status = lead, session = dev,
  state = "working", progress, created_ms, denseTeam, devRole = {}, devLabels = {} } = {}) {
  const h = { ...directorHost(element), ...terms, View: class {},
    TicketsPart: { devNumber: (n) => /^[1-9]\d*$/.test(String(n ?? "")) ? Number(n) : null },
    div: element, h_flex: element, v_flex: element, svg: element, image: element,
    props: () => ({ slot, space: "s", folder: "/repo" }), spaces: () => [{ id: "s" }], panes: () => [],
    settings: () => ({ zoom }),
    terminals: () => [{ address: "t2", state: "live", cwd: "/repo", name: "dr-task", status: state, created_ms,
      labels: { "director.role": "dev", "director.slug": "task", "director.task": "A long task title ".repeat(10), ...devLabels } }] };
  const { Director, live } = vm.runInNewContext(source + "\n({ Director, live })", h);
  live.set("s", { batch: { lead: "t1", status: { t1: status, t2: session } }, review: { cards: { progress: { task: progress } } } });
  const view = Object.assign(new Director(), { ready: true, spaceId: "s", denseTeam, shownDev: () => opened ? "t2" : null,
    roles: () => ({ lead: { engine: "pi-bolt" }, dev: { engine: "pi-bolt", ...devRole } }) });
  const header = tree(view.renderHead(t)).find(el => el.attrs.id === "director-head-" + slot);
  header.attrs.on_size_change({ width: width * zoom, height: (stacked ? 52 : 32) * zoom }, { notify() {} });
  const nodes = tree(view.renderHead(t));
  return Object.assign(id => tree(nodes.find(el => el.attrs.id === id)), { view });
}

const labels = nodes => nodes.flatMap(el => el.kids.filter(child => typeof child === "string"));

test("the launch warning names the command and shows the fix on compact and stacked banners", () => {
  for (const stacked of [true, false]) {
    const status = { ...lead, dropped_args: "mise run lead" };
    const header = render("lead", 380, stacked, { status })("director-head-lead");
    const session = { ...dev, dropped_args: "launch" };
    const card = render("feed", 320, stacked, { session })("director-dev-t2");
    for (const [nodes, command] of [[header, "mise run lead"], [card, "launch"]]) {
      const message = '⚠ ' + command + ' drops arguments. Forward "$@".';
      assert.equal(nodes.find(el => el.kids.includes(message)).attrs.tooltip, message);
    }
    assert.ok(header.some(el => el.attrs.id === "director-gear-lead"));
  }
});

test("narrow lead and team headings start with one fixed-size themed role icon", () => {
  for (const theme of [palette("dark"), palette("light", false, "#539BFF")]) {
    for (const [slot, name] of [["lead", "lead"], ["feed", "team"]]) {
      const header = render(slot, 300, true, { theme })("director-head-" + slot);
      const [icon, title] = header[0].kids[0].kids;
      assert.equal(icon.path, `mods/director/brand/${name}.svg`);
      assert.equal(icon.attrs.size, 18);
      assert.equal(icon.attrs.flex_none, true);
      assert.equal(icon.attrs.text_color, theme.secondary);
      assert.equal(title.kids[0], slot === "lead" ? "Tech lead" : "Dev team");
      assert.ok(!header.some(el => el.path?.includes("/Director")));
    }
  }
});

test("lead and team share the title row, chip row, insets and bottom border", () => {
  assert.equal(paneHeader.height, 52);
  for (const width of [320, 960]) for (const slot of ["lead", "feed"]) {
    const [header] = render(slot, width, true)("director-head-" + slot);
    assert.equal(header.attrs.h, paneHeader.height);
    assert.equal(header.attrs.px, paneHeader.inset);
    assert.equal(header.attrs.pt, paneHeader.gap);
    assert.equal(header.attrs.gap, paneHeader.gap);
    assert.equal(header.attrs.border_b_1, true);
    assert.equal(header.attrs.border_color, theme.stroke);
    assert.deepEqual(header.kids.map(row => row.attrs.h), [24, 20]);
  }
});

test("lead banner displays Pi-Bolt model, thinking, context, cost and token totals when room permits", () => {
  const wide = render("lead", 720, true)("director-head-lead");
  const text = labels(wide);
  assert.ok(text.includes("GPT-5 · high"));
  assert.ok(text.includes("42%"));
  assert.ok(text.includes("$2.00"));
  assert.ok(text.includes("1k tok"));
});

test("dev age stays visible beside progress and before the first report, even in dense cards", () => {
  for (const denseTeam of [true, false]) for (const opened of [true, false]) {
    for (const [minutes, expected, progress] of [[12, "12m"], [65, "1h 5m", { pct: 42 }]]) {
      const created_ms = Date.now() - minutes * 60000;
      const card = render("feed", 270, true, { denseTeam, opened, created_ms, progress })("director-dev-t2");
      const age = card.find(el => el.attrs.tooltip === "Time since start");
      assert.ok(age.kids.includes(expected));
      assert.equal(age.attrs.flex_none, true);
      assert.equal(age.attrs.text_color, theme.muted);
      const row = card.find(el => el.kids.includes(age));
      assert.equal(labels(tree(row)).includes("42%"), !!progress);
    }
  }
});

test("a live dev without agent status has a dim unknown state and no engine background", () => {
  for (const opened of [false, true]) {
    const card = render("feed", 640, true, { state: null, opened, session: { ...dev, state: "live" } })("director-dev-t2");
    assert.equal(card[0].attrs.bg, theme.tile);
    assert.ok(card.some(el => el.attrs.text_color === theme.muted && labels(tree(el)).includes("Unknown")));
    assert.ok(!labels(card).includes("Idle"));
    const idle = render("feed", 640, true, { state: "idle", opened })("director-dev-t2");
    assert.ok(labels(idle).includes("Idle"));
    assert.equal(idle[0].attrs.bg, theme.tile);
  }
});
