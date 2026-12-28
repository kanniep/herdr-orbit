// Pure RSI formatting, TSV parsing, and safe CLI argv builders (no GPUI/Herdr imports).

export function budgetPercent(spent, cap) {
  const s = Number(spent), c = Number(cap);
  if (!Number.isFinite(s) || !Number.isFinite(c) || c <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((s / c) * 100)));
}

export function formatDelta(baseline, best, higherIsBetter = true) {
  const b0 = Number(baseline), b1 = Number(best);
  if (baseline == null || best == null || !Number.isFinite(b0) || !Number.isFinite(b1)) return "—";
  const diff = b1 - b0;
  const sign = diff > 0 ? "+" : "";
  const fmtNum = (n) => Number.isInteger(n) ? (n + ".0") : n.toFixed(2).replace(/0+$/, "").replace(/\.$/, ".0");
  if (Math.abs(b0) < 1e-12) return sign + fmtNum(diff);
  const pct = (diff / Math.abs(b0)) * 100;
  if (!higherIsBetter) {
    const improvePct = ((b0 - b1) / Math.abs(b0)) * 100;
    const label = improvePct >= 0 ? (improvePct.toFixed(1) + "% better") : (Math.abs(improvePct).toFixed(1) + "% worse");
    return sign + fmtNum(diff) + " (" + label + ")";
  }
  const pctSign = pct > 0 ? "+" : "";
  return sign + fmtNum(diff) + " (" + pctSign + pct.toFixed(1) + "%)";
}

export function statusTone(status) {
  const s = String(status || "").toLowerCase();
  if (s === "accepted" || s === "done" || s === "promoted") return "good";
  if (s.startsWith("killed_") || s === "rejected_policy" || s === "infra_error" || s === "failed") return "bad";
  if (s === "running") return "info";
  return "warn";
}

export function buildRsiCommand(binPath, action, root, opts = {}) {
  const base = [binPath, action];
  if (action === "harness") {
    base.push(opts.sub || "list");
    if (root) base.push("--root", root);
    if (opts.version) base.push(String(opts.version));
    if (opts.json !== false) base.push("--json");
    return base;
  }
  if (root) base.push("--root", root);
  if (action === "run") {
    if (opts.bg) base.push("--bg");
    if (opts.headless) base.push("--headless");
    if (opts.budget != null) base.push("--budget", String(opts.budget));
    if (opts.hours != null) base.push("--hours", String(opts.hours));
    if (opts.iters != null) base.push("--iters", String(opts.iters));
    return base;
  }
  if (action === "promote") {
    base.push(String(opts.runId), String(opts.eliteId));
    if (opts.branch) base.push("--branch", String(opts.branch));
    base.push("--json");
    return base;
  }
  if (["dashboard", "init", "lint", "preflight", "status"].includes(action)) {
    if (opts.run) base.push("--run", String(opts.run));
    base.push("--json");
  } else if (opts.run) {
    base.push("--run", String(opts.run));
  }
  return base;
}

export function parseTsvRows(tsvText) {
  if (!tsvText || typeof tsvText !== "string") return [];
  const lines = tsvText.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length <= 1) return [];
  const headers = lines[0].split("\t");
  return lines.slice(1).map((line) => {
    const cols = line.split("\t");
    const row = {};
    headers.forEach((h, i) => { row[h] = cols[i] ?? ""; });
    return row;
  });
}

export function formatRsiSummary(dash) {
  if (!dash) return { badge: "Off", headline: "RSI unavailable", spend: "" };
  if (!dash.configured) return { badge: "Setup", headline: "No rsi.toml in this project yet", spend: "" };
  const st = dash.latest_run?.state;
  if (!st) return { badge: "Ready", headline: dash.goal || "Ready to run preflight", spend: "$0.00 / $" + Number(dash.max_cost_usd || 0).toFixed(2) };
  const status = String(st.status || "idle");
  const badge = status === "running" ? "Running" : status === "done" ? "Done" : status === "failed" ? "Failed" : "Idle";
  const b0 = st.baseline_primary ?? "—";
  const b1 = st.best_primary ?? "—";
  const delta = formatDelta(st.baseline_primary, st.best_primary, dash.higher_is_better !== false);
  const spend = "$" + Number(st.total_cost_usd || 0).toFixed(2) + " / $" + Number(st.max_cost_usd || dash.max_cost_usd || 0).toFixed(2);
  return {
    badge,
    headline: b0 + " → " + b1 + " (" + delta + ")",
    spend,
    iterations: st.iterations ?? 0,
    stopReason: st.stop_reason || null,
  };
}
