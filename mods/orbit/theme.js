import { fonts, settings, shared, theme } from "herdr";
import { accentKey } from "./accent.js";
import { palette, resolveType } from "./orbit.js";

let nativeType;
const variants = new WeakMap();

// Resolve the available fonts once, but read appearance on every draw.
export function orbitTheme(cx, reducedMotion = false) {
  const colors = palette(cx?.theme?.()?.appearance ?? theme(), reducedMotion, shared(accentKey));
  if (!variants.has(colors)) {
    nativeType ??= resolveType(fonts(), settings());
    variants.set(colors, Object.freeze({ ...colors, type: nativeType }));
  }
  return variants.get(colors);
}
