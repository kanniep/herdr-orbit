// Orbit tokens. Keep this module independent of the host so contrast and identity can be tested locally.
import { actionColor, dark, defaultAccent, light, mix, parseAccent } from "./accent.js";
export { dark, light };

export const type = Object.freeze({
  ui: "Helvetica Neue,Helvetica,Arial,sans-serif", data: "Menlo,Consolas,monospace",
  title: 20, section: 16, body: 14, control: 12.5, code: 12,
});
export const buttonSize = Object.freeze({ height: 26, small: 22, padding: 7, smallPadding: 5, gap: 4, icon: 14 });
export const paneHeader = Object.freeze({ height: 40, title: 18, metrics: 16, gap: 2, inset: 8 });
export const spacing = Object.freeze([4, 8, 12, 16, 24, 32]);
export const radius = Object.freeze({ action: 6, card: 10, panel: 12, dialog: 16 });
export const motionMs = Object.freeze({ hover: 120, view: 160, drawer: 220, move: 260, confirm: 320, activityCycle: 1650 });
export const easing = Object.freeze([0.2, 0.8, 0.2, 1]);

// Herdr rebuilds its list objects on every call, and one timer turn asks for the same
// list many times. Read each source once per turn; the cache clears on the next
// microtask, so a later turn always sees fresh state. Keyed by the reader function,
// so modules sharing a herdr export share one read.
const seen = new Map();
export const forget = () => seen.clear();
export function once(read) {
  if (!seen.size) Promise.resolve().then(forget);
  if (!seen.has(read)) seen.set(read, read());
  return seen.get(read);
}

function tokens(c, reducedMotion, swatch = defaultAccent) {
  const isLight = c === light, custom = swatch !== defaultAccent;
  const action = custom ? actionColor(swatch, c) : c.action;
  const primary = custom ? action : defaultAccent;
  const ink = custom && isLight ? light.panel : dark.backdrop;
  const hover = custom ? mix(c.panel, action, 0.08) : isLight ? "#E3E8EF" : c.divider;
  const selected = custom ? mix(c.panel, action, 0.14) : isLight ? "#DDE4ED" : c.stroke;
  // The dense surfaces still use the old role names. Keep the mapping here during their migration.
  return Object.freeze({
    ...c, type, reducedMotion, appearance: isLight ? "light" : "dark",
    swatch, action, primary, ink, hover, selected, mark: custom ? action : null, scrim: dark.backdrop + "B0",
    primaryHover: custom ? mix(primary, isLight ? "#000000" : "#FFFFFF", 0.24) : "#FF997A",
    background: c.backdrop, foreground: c.text, chrome: c.panel, popover: c.panel,
    border: c.stroke, input: c.stroke, dim: c.muted, accent: action, accent_foreground: custom ? ink : c.backdrop,
    ansi1: c.danger, ansi2: c.working, ansi3: c.attention, ansi4: c.doing, ansi5: c.review,
    ansi6: c.doing, ansi9: c.danger,
  });
}
let customSwatch;
const variants = new Map();
const palettes = {
  light: [tokens(light, false), tokens(light, true)],
  dark: [tokens(dark, false), tokens(dark, true)],
};

// GPUI's theme has an appearance. Older hosts expose just Herdr's terminal background.
export function palette(appearance, reducedMotion = false, accent) {
  const bg = appearance?.background;
  let mode = appearance?.appearance ?? appearance;
  if (mode !== "light" && mode !== "dark" && /^#[\da-f]{6}/i.test(bg)) {
    const [r, g, b] = [1, 3, 5].map(i => parseInt(bg.slice(i, i + 2), 16));
    mode = 0.299 * r + 0.587 * g + 0.114 * b >= 150 ? "light" : "dark";
  }
  const key = mode === "light" ? "light" : "dark", index = reducedMotion ? 1 : 0;
  const swatch = parseAccent(accent);
  if (!swatch || swatch === defaultAccent) return palettes[key][index];
  // Retain at most the four appearance/motion variants of the last custom color.
  if (customSwatch !== swatch) { variants.clear(); customSwatch = swatch; }
  const id = key + index;
  if (!variants.has(id)) variants.set(id, tokens(key === "light" ? light : dark, Boolean(index), swatch));
  return variants.get(id);
}

export const validDevSlug = slug => typeof slug === "string" && /^[a-z0-9_](?:[a-z0-9_-]{0,27}[a-z0-9_])?$/.test(slug);
// The prefix is part of the terminal name. A slug beginning with dr- keeps all its characters.
export const devTerminalName = slug => `dr-${slug}`;
// A role default describes future launches. It cannot identify a running or past dev.
export const devEngine = (dev, status) => status?.engine || dev.labels?.["orbit.engine"];

export function agentIdentity(t, engine) {
  if (engine === "pi-bolt") return { symbol: "sparkle", color: t.action, name: "Pi-Bolt" };
  return { symbol: "grid", color: t.review, name: engine || "Unknown engine" };
}

// font_family accepts one installed family. Use Herdr's configured fonts for the generic fallbacks.
export function resolveType(installed, settings = {}) {
  const available = new Set(installed);
  const pick = (stack, fallback) => stack.split(",").find(name => available.has(name)) || fallback;
  return Object.freeze({ ...type, ui: pick(type.ui, settings.ui_font_family || settings.ui_font || "Geist"), data: pick(type.data, settings.font_family || settings.font || "JetBrains Mono") });
}
