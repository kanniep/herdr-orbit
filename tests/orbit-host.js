// Feed GPUI recorders through the same component and theme code as the native views.
import { readFileSync } from "node:fs";
import * as accent from "../mods/orbit/accent.js";
import * as tokens from "../mods/orbit/orbit.js";

function load(name, result, imports) {
  const source = readFileSync(new URL("../mods/orbit/" + name + ".js", import.meta.url), "utf8")
    .replace(/^import .*$/gm, "").replace(/^export /gm, "");
  return Function(...Object.keys(imports), source + "\nreturn " + result)(...Object.values(imports));
}

export function orbitHost(element, shared = () => null, viewport = { height: 800, zoom: 1 }) {
  const orbitTheme = load("theme", "orbitTheme", {
    ...tokens, ...accent, shared, fonts: () => ["Helvetica Neue", "Menlo"], settings: () => ({}), theme: () => ({}),
  });
  const components = load("components", "({ initControls, releaseControls, hover, focusRing, transition, menuList, button, smallButton, navTab, paneBanner, paneIcon, panelHeader, data, badge, iconButton, activitySignal, statusPill, engineIcon, agentTile, effortSlider, progressBar, statusPillColor, countPill, card, emptyState, chip, orbitIcon, orbitMark, orbitMarkPath, popoverTrigger, sectionLabel, toggle, toast })",
    { ...tokens, window: { viewport_size: () => viewport }, settings: () => ({ zoom: viewport.zoom }),
      Switch: { new: element }, div: element, h_flex: element, v_flex: element, image: element, svg: element });
  return { ...tokens, ...accent, ...components, orbitTheme, svg: element };
}
