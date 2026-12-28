// Director: the words each engine uses for its own settings, and small formatters for the headers.
import { agentIdentity } from "./director.js";

export function engineTint(key, t) {
  return agentIdentity(t, key).color;
}

// Settings reads a projection of the draft. Only an explicit choice writes back to it.
export function modelPicker(engine, draft, catalog, defaults, pinned) {
  const rows = new Map(catalog.models.map(m => [m.id, m]));
  const menuId = id => rows.get(id)?.id || id;
  const ids = new Set([...pinned, ...rows.keys(), draft.model].filter(Boolean).map(menuId));
  const current = menuId(draft.model);
  const selected = rows.get(draft.model || defaults.modelId);
  const levels = Array.isArray(selected?.efforts) ? selected.efforts : catalog.efforts;
  const level = draft.effort;
  let fallback = defaults.effort;
  if (defaults.effortSource !== "config" && defaults.effortSource !== "settings") {
    if (draft.model && draft.model !== defaults.modelId && defaults.effortSource === "last_session") fallback = "";
    fallback = selected?.default_effort || fallback;
  }
  if (selected && !levels.includes(fallback)) fallback = "";

  function chooseModel(value) {
    if (current === value) return;
    draft.model = value;
    const next = rows.get(value || defaults.modelId);
    const nextLevels = Array.isArray(next?.efforts) ? next.efforts : catalog.efforts;
    draft.effort = nextLevels.includes(level) ? level : "";
  }
  function chooseEffort(value) {
    draft.effort = value;
  }
  return { rows, ids, current, selected, levels, level, fallback, chooseModel, chooseEffort };
}

// Token counts: "950", "92k", "1.2M", "1M" (no trailing ".0").
export function tok(n) {
  if (n == null || !Number.isFinite(Number(n))) return "?";
  const v = Number(n);
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1).replace(/\.0$/, "")}M`;
  if (v >= 1e3) return `${Math.round(v / 1e3)}k`;
  return String(Math.round(v));
}

// "now", "5 min ago", "2 h ago", "3 d ago" (ms timestamps).
export function ago(ms, now = Date.now()) {
  if (ms == null || !Number.isFinite(Number(ms))) return null;
  const s = Math.max(0, Math.round((now - Number(ms)) / 1000));
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
