import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { palette } from "../mods/orbit/orbit.js";
import {
  budgetPercent,
  buildRsiCommand,
  formatDelta,
  formatRsiSummary,
  parseTsvRows,
  statusTone,
} from "../mods/orbit/rsi_logic.js";

test("budgetPercent clamps safely between 0 and 100", () => {
  assert.equal(budgetPercent(0, 5), 0);
  assert.equal(budgetPercent(2.5, 5), 50);
  assert.equal(budgetPercent(7.5, 5), 100);
  assert.equal(budgetPercent(1, 0), 0);
});

test("formatDelta formats higher-is-better and lower-is-better improvements", () => {
  assert.equal(formatDelta(10, 25, true), "+15.0 (+150.0%)");
  assert.equal(formatDelta(10, 8, true), "-2.0 (-20.0%)");
  assert.equal(formatDelta(100, 80, false), "-20.0 (20.0% better)");
  assert.equal(formatDelta(null, 25, true), "—");
});

test("statusTone classifies accepted, rejected, gate_failed, and killed statuses", () => {
  assert.equal(statusTone("accepted"), "good");
  assert.equal(statusTone("rejected_cycle"), "warn");
  assert.equal(statusTone("rejected_policy"), "bad");
  assert.equal(statusTone("killed_iter_cost_cap"), "bad");
  assert.equal(statusTone("gate_failed"), "warn");
});

test("buildRsiCommand constructs safe argv arrays without shell interpolation", () => {
  assert.deepEqual(
    buildRsiCommand("/opt/orbit/bin/orbit-rsi", "run", "/tmp/my repo", { bg: true, budget: 4.5 }),
    ["/opt/orbit/bin/orbit-rsi", "run", "--root", "/tmp/my repo", "--bg", "--budget", "4.5"],
  );
  assert.deepEqual(
    buildRsiCommand("/opt/orbit/bin/orbit-rsi", "promote", "/tmp/repo", { runId: "r1", eliteId: "e003" }),
    ["/opt/orbit/bin/orbit-rsi", "promote", "--root", "/tmp/repo", "r1", "e003", "--json"],
  );
  assert.deepEqual(
    buildRsiCommand("/opt/orbit/bin/orbit-rsi", "dashboard", "/tmp/repo"),
    ["/opt/orbit/bin/orbit-rsi", "dashboard", "--root", "/tmp/repo", "--json"],
  );
});

test("formatRsiSummary summarizes unconfigured, running, and completed runs", () => {
  assert.equal(formatRsiSummary(null).badge, "Off");
  assert.equal(formatRsiSummary({ configured: false }).badge, "Setup");
  const running = formatRsiSummary({
    configured: true,
    higher_is_better: true,
    latest_run: {
      state: {
        status: "running",
        iterations: 7,
        total_cost_usd: 1.25,
        max_cost_usd: 5.0,
        baseline_primary: 10,
        best_primary: 18,
      },
    },
  });
  assert.equal(running.badge, "Running");
  assert.match(running.headline, /10 → 18/);
  assert.match(running.spend, /\$1\.25 \/ \$5\.00/);
});

test("parseTsvRows parses results.tsv lines into structured rows", () => {
  const rows = parseTsvRows([
    "iter\tparent\tmodel\teffort\tcost_usd\tprimary\tstatus\tdetail",
    "1\tbase\tdemo/strong\thigh\t0.1000\t25.0\taccepted\tnew_cell",
    "2\te001\tdemo/fast\tmedium\t0.0500\t\trejected_cycle\tduplicate_diff",
  ].join("\n"));
  assert.equal(rows.length, 2);
  assert.equal(rows[0].iter, "1");
  assert.equal(rows[0].status, "accepted");
  assert.equal(rows[1].status, "rejected_cycle");
});

test("main.js integrates RSI tab and RsiPart cleanly", () => {
  const mainSrc = readFileSync(resolve("mods/orbit/main.js"), "utf8");
  assert.match(mainSrc, /import \{ RsiPart \} from "\.\/rsi\.js"/);
  assert.match(mainSrc, /orbit-rsi/);
  assert.match(mainSrc, /this\.part === "rsi"/);
});

test("rsi.js uses only valid Orbit palette tokens", () => {
  const rsiSrc = readFileSync(resolve("mods/orbit/rsi.js"), "utf8");
  const valid = new Set(Object.keys(palette("dark")));
  const used = [...new Set([...rsiSrc.matchAll(/\bt\.([A-Za-z0-9_]+)\b/g)].map((m) => m[1]))];
  const missing = used.filter((k) => !valid.has(k));
  assert.deepEqual(missing, [], "undefined theme tokens in rsi.js: " + missing.join(", "));
});
