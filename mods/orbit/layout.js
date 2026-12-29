// Herdr 0.1.21 shares a JS realm across mods. Keep identity data in this window only.
// The two personal renderers call this hook solely at their picture lookups.
import { div, svg } from "gpui-kit";
import { accentKey, actionColor, dark, defaultAccent, parseAccent } from "./accent.js";
import { appHome, exec, notify, setShared, shared, terminals as rawTerminals } from "herdr";
import { once } from "./orbit.js";

const terminals = () => once(rawTerminals);

// Keep the original icon as fallback for personal renderers with different image builders.
// The tile has its own dark background even on light tabs and terminal-colored headers.
let lastColor, tint;
const mark = {
  icon: "mods/orbit/brand/Orbit-icon.svg", tint: false,
  orbitIcon() {
    const color = parseAccent(shared(accentKey));
    if (!color || color === defaultAccent) return null;
    if (lastColor !== color) {
      tint = actionColor(color, dark);
      lastColor = color;
    }
    return div().size(14).flex_none().rounded(3).bg(dark.backdrop).flex().items_center().justify_center()
      .child(svg("mods/orbit/brand/Orbit-mono.svg").size(11).text_color(tint));
  },
};
const registry = globalThis[Symbol.for("orbit.layout.owners.v1")] ??= { bars: new Map(), rows: [] };
const redraw = () => setShared("orbit.rev", (Number(shared("orbit.rev")) || 0) + 1);

export function registerBar(view) {
  const pins = owner => {
    const bar = view.live.bar;
    if (view.closed || bar?.tab !== owner.tab || bar.pane !== owner.pane) return [];
    return [view.owned.lead, view.owned.feed].filter(i => Number.isFinite(i?.created) &&
      (i.marker === null || (typeof i.marker === "string" && i.marker.length)));
  };
  registry.bars.set(view.spaceId, pins);
  view.releasePicture = () => {
    if (registry.bars.get(view.spaceId) === pins) registry.bars.delete(view.spaceId);
  };
  redraw();
}

export function picture(all, tab, pane) {
  if (pane?.mod === "orbit") return mark;
  const owner = registry.rows.find(r => r.tab === tab &&
    all.some(p => p.tab === tab && p.pane === r.pane && p.mod === "orbit"));
  if (!owner) return;
  if (!pane) return mark;
  if (owner.part !== "main" || pane.tab !== tab || !pane.terminal || pane.mod) return;
  const pins = registry.bars.get(owner.space)?.(owner);
  const id = pins?.find(i => i.tab === tab && i.pane === pane.pane && i.terminal === pane.terminal);
  if (!id || id.terminal.includes("/")) return;
  const term = terminals().find(t => t.address === id.terminal);
  if (term?.state !== "live" || term.machine || term.created_ms !== id.created) return;
  if (id.marker === null || term.labels?.["orbit.marker"] === id.marker ||
      (Array.isArray(term.argv) && term.argv.includes(id.marker))) return mark;
}

async function request(action, source) {
  const home = appHome();
  const args = [home + "/mods/orbit/layout.py", home, action];
  if (source) args.push(source);
  const r = await exec("python3", args, { timeout: 240000 });
  if (r.code !== 0) throw new Error(r.stderr?.trim() || "Could not verify the Orbit layout.");
  return JSON.parse(r.stdout);
}

// A tab can be visible in the strip long before Herdr mounts its content. Check props
// on changes to the set of Orbit panes, including unvisited tabs after a restart.
let stamp, warned, retryAt = 0;
export function syncTabs(cx, all) {
  globalThis[Symbol.for("orbit.picture")] = picture;
  const next = JSON.stringify(all.filter(p => p.mod === "orbit").map(p => [p.tab, p.pane]));
  if (stamp === next || Date.now() < retryAt) return;
  stamp = next;
  cx.spawn(async cx => {
    try {
      // A split can reach panes() just before the local core commits its document.
      await cx.sleep(300);
      if (stamp !== next) return;
      const rows = await request("owners");
      if (stamp !== next) return;
      registry.rows = rows.filter(r => all.some(p => p.tab === r.tab && p.pane === r.pane && p.mod === "orbit"));
      redraw();
    } catch {
      if (stamp === next) {
        registry.rows = [];
        stamp = null;
        retryAt = Date.now() + 5000;
        redraw();
      }
      return;
    }
    if (!warned) {
      warned = true;
      const state = await request("status").catch(() => null);
      if (state?.stale) notify({ title: "Orbit layout is out of date", level: "warning",
        body: "Open Orbit Settings to refresh it or turn it off." });
    }
  });
}

export function layoutAction(view, cx, action) {
  const previous = view.chrome;
  view.chrome = { busy: true };
  cx.notify();
  // layout.clone switches immediately and can dismiss its own dialog.
  cx.spawn(async cx => {
    try {
      view.chrome = await request(action, previous?.source);
    } catch (e) {
      view.chrome = { ...previous, confirm: false, message: e.message };
      if (action.startsWith("disable")) {
        const current = await request("status").catch(() => null);
        if (current?.missing) view.chrome = current;
      }
      if (action !== "status") notify({ title: "Orbit layout", body: e.message, level: "warning" });
    }
    if (!view.closed) cx.notify();
  }, { owner: null });
}
