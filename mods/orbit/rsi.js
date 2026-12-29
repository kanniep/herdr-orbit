// Full-tab RSI Workbench for Herdr Orbit.
// Mirrors TicketsPart: one instance per RSI tab, polls orbit-rsi dashboard --json.
import { div } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { exec, appHome } from "herdr";
import { radius, type } from "./orbit.js";
import {
  badge, button, card, data, orbitIcon, emptyState,
  progressBar, sectionLabel, smallButton, statusPill,
} from "./components.js";
import {
  budgetPercent, buildRsiCommand, formatRsiSummary, parseTsvRows, statusTone,
} from "./rsi_logic.js";

const POLL_MS = 2500;
const rsiBin = () => appHome() + "/mods/orbit/bin/orbit-rsi";
const toneColor = (t, tone) => tone === "good" ? t.working : tone === "bad" ? t.danger : tone === "info" ? t.action : t.attention;

export class RsiPart {
  constructor(root) {
    this.root = root;
    this.data = null;
    this.error = null;
    this.notice = null;
    this.busy = null;
    this.polling = false;
    this.lastPoll = 0;
    this.closed = false;
  }

  close() { this.closed = true; }

  poll(cx, force = false) {
    if (this.closed || this.polling || !this.root) return;
    const now = Date.now();
    if (!force && now - this.lastPoll < POLL_MS) return;
    this.polling = true;
    this.lastPoll = now;
    const root = this.root;
    cx.spawn(async (cx) => {
      const before = JSON.stringify([this.data, this.error]);
      try {
        const argv = buildRsiCommand(rsiBin(), "dashboard", root);
        const res = await exec(argv[0], argv.slice(1));
        if (this.closed || this.root !== root) return;
        if (res.code !== 0) {
          this.error = (res.stderr || res.stdout || "orbit-rsi dashboard failed").trim().slice(0, 240);
        } else {
          const parsed = JSON.parse(res.stdout);
          this.data = parsed;
          this.error = parsed?.config_error ? String(parsed.config_error).slice(0, 280) : null;
        }
      } catch (e) {
        if (!this.closed) this.error = String(e?.message ?? e).slice(0, 240);
      } finally {
        this.polling = false;
        // An unchanged dashboard needs no re-render.
        if (!this.closed && JSON.stringify([this.data, this.error]) !== before) cx.notify();
      }
    });
  }

  runAction(label, action, opts, cx) {
    if (this.busy || !this.root) return;
    this.busy = label;
    this.notice = null;
    cx.notify();
    const root = this.root;
    cx.spawn(async (cx) => {
      try {
        const argv = buildRsiCommand(rsiBin(), action, root, opts);
        const res = await exec(argv[0], argv.slice(1));
        if (this.closed) return;
        if (res.code !== 0) {
          this.error = (res.stderr || res.stdout || (label + " failed")).trim().slice(0, 280);
        } else {
          this.error = null;
          this.notice = label + " completed.";
          try {
            const parsed = JSON.parse(res.stdout);
            if (action === "preflight") {
              this.notice = parsed.ok
                ? ("Preflight OK · baseline=" + parsed.baseline?.primary)
                : ("Preflight failed: " + parsed.error);
            } else if (action === "promote" && parsed.branch) {
              this.notice = "Promoted to branch " + parsed.branch;
            } else if (action === "harness" && parsed.active) {
              this.notice = "Active harness set to " + parsed.active;
            }
          } catch {}
        }
      } catch (e) {
        if (!this.closed) this.error = String(e?.message ?? e).slice(0, 280);
      } finally {
        this.busy = null;
        this.poll(cx, true);
        if (!this.closed) cx.notify();
      }
    });
  }

  render(t, view) {
    const body = v_flex().id("rsi-scroll").size_full().min_h(0).overflow_y_scrollbar()
      .bg(t.backdrop).text_color(t.text).p(12).gap(10).text_size(type.control);

    if (this.error) {
      body.child(card(t).border_color(t.danger).child(div().text_color(t.danger).child(this.error)));
    }
    if (this.notice) {
      body.child(card(t).border_color(t.working).child(div().text_color(t.working).child(this.notice)));
    }

    if (!this.data) {
      return body.child(emptyState(t, "Loading RSI workbench…", "Reading rsi.toml and latest run state."));
    }

    if (!this.data.configured) {
      return body.child(emptyState(
        t,
        "Recursive Self-Improvement (RSI)",
        "Add a frozen referee and rsi.toml to run unattended overnight optimization with strict $ circuit breakers and host-pinned tamper checks.",
        button(t, view, "rsi-init", this.busy ? "Initializing…" : "Initialize rsi.toml",
          (_e, cx) => this.runAction("Initialize", "init", {}, cx), "primary"),
      ));
    }

    const dash = this.data;
    const summary = formatRsiSummary(dash);
    const run = dash.latest_run;
    const st = run?.state || null;
    const running = st?.status === "running";
    const pct = st ? budgetPercent(st.total_cost_usd, st.max_cost_usd || dash.max_cost_usd) : 0;

    const controls = h_flex().gap(8).items_center().flex_wrap();
    if (running) {
      controls
        .child(button(t, view, "rsi-stop", "Stop gracefully",
          (_e, cx) => this.runAction("Stop", "stop", {}, cx)))
        .child(button(t, view, "rsi-kill", "Kill now",
          (_e, cx) => this.runAction("Kill", "kill", {}, cx)).text_color(t.danger).border_color(t.danger));
    } else {
      controls
        .child(button(t, view, "rsi-preflight", this.busy === "Preflight" ? "Checking…" : "Preflight",
          (_e, cx) => this.runAction("Preflight", "preflight", {}, cx)))
        .child(button(t, view, "rsi-run", this.busy === "Start run" ? "Starting…" : "Start overnight run",
          (_e, cx) => this.runAction("Start run", "run", { bg: true }, cx), "primary"));
    }

    const headerCard = card(t).gap(8)
      .child(h_flex().items_center().gap(8).flex_wrap()
        .child(orbitIcon(t, "sparkle", t.action, 16))
        .child(div().text_size(15).font_bold().child(dash.project || "RSI Project"))
        .child(statusPill(t, running ? "working" : st?.status === "failed" ? "blocked" : "idle", summary.badge))
        .child(badge(t, dash.search_mode + " · " + dash.archive_type, t.secondary))
        .child(badge(t, "Harness " + (dash.harnesses?.active || "v000"), t.action))
        .child(div().flex_1())
        .child(controls))
      .child(div().text_color(t.secondary).child(dash.goal || ""))
      .child(h_flex().gap(12).items_center().flex_wrap()
        .child(v_flex().gap(4).flex_1().min_w(200)
          .child(h_flex().justify_between().text_size(12).text_color(t.muted)
            .child(div().child("Budget spend"))
            .child(data(t, summary.spend, 12)))
          .child(progressBar(t, pct, pct >= 90 ? t.danger : t.action)))
        .child(v_flex().gap(2).min_w(120)
          .child(sectionLabel(t, "Iterations"))
          .child(data(t, (st?.iterations ?? 0) + " / " + dash.max_iterations, 14)))
        .child(v_flex().gap(2).min_w(180)
          .child(sectionLabel(t, "Best Public Score"))
          .child(data(t, summary.headline, 14).text_color(t.working))));
    body.child(headerCard);

    const elites = Object.values(run?.archive?.entries || {})
      .sort((a, b) => (dash.higher_is_better !== false ? b.primary - a.primary : a.primary - b.primary))
      .slice(0, 6);
    const lockboxRows = run?.lockbox?.results || [];
    const elitesCard = card(t).gap(6)
      .child(h_flex().items_center().justify_between()
        .child(sectionLabel(t, "Archive Elites (" + elites.length + ")"))
        .when(lockboxRows.length > 0, (el) => el.child(badge(t, "Lockbox verified (" + lockboxRows.length + ")", t.working))));
    if (!elites.length) {
      elitesCard.child(div().text_color(t.muted).child("No elites recorded yet. Run Preflight or start an optimization run."));
    } else {
      for (const e of elites) {
        const lb = lockboxRows.find((r) => r.entry_id === e.entry_id);
        elitesCard.child(h_flex().items_center().gap(8).px(8).py(5).rounded(radius.action).bg(t.tile)
          .child(data(t, e.entry_id, 13).font_semibold().min_w(52))
          .child(data(t, String(e.primary), 13).text_color(t.working).min_w(72))
          .when(lb != null, (el) => el.child(badge(t, "Lockbox " + lb.primary, lb.feasible ? t.working : t.danger)))
          .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.muted)
            .child(e.diagnostics || e.branch || "baseline"))
          .child(data(t, "$" + Number(e.cost_usd || 0).toFixed(3), 12).text_color(t.muted))
          .when(e.entry_id !== "base" && run?.run_id, (el) => el.child(
            smallButton(t, view, "rsi-prom-" + e.entry_id, "Promote",
              (_ev, cx) => this.runAction("Promote " + e.entry_id, "promote", { runId: run.run_id, eliteId: e.entry_id }, cx)),
          )));
      }
    }
    body.child(elitesCard);

    const arms = Object.entries(run?.bandit?.arms || {});
    const banditCard = card(t).flex_1().min_w(260).gap(8)
      .child(sectionLabel(t, "Model Bandit ROI (Δ / $)"));
    if (!arms.length) {
      banditCard.child(div().text_color(t.muted).child("No bandit stats yet."));
    } else {
      for (const [key, stArm] of arms) {
        const meanRoi = stArm.pulls > 0 ? (stArm.total_reward / stArm.pulls).toFixed(2) : "—";
        banditCard.child(h_flex().items_center().gap(8).text_size(12)
          .child(div().flex_1().min_w(0).truncate().child(key))
          .child(data(t, stArm.pulls + "×", 12).text_color(t.muted))
          .child(data(t, "ROI " + meanRoi, 12).text_color(t.action)));
      }
    }

    const versions = dash.harnesses?.versions || [];
    const harnessCard = card(t).flex_1().min_w(260).gap(8)
      .child(h_flex().items_center().justify_between()
        .child(sectionLabel(t, "Outer-Loop Harnesses (AHE)"))
        .when(versions.length > 1, (el) => el.child(
          smallButton(t, view, "rsi-rollback", "Rollback",
            (_ev, cx) => this.runAction("Rollback harness", "harness", { sub: "rollback" }, cx)),
        )));
    for (const v of versions.slice(-5).reverse()) {
      harnessCard.child(h_flex().items_center().gap(8).text_size(12)
        .child(data(t, v.version, 12).font_semibold().text_color(v.active ? t.working : t.text))
        .child(badge(t, v.active ? "active" : (v.status || "saved"), v.active ? t.working : t.muted))
        .child(div().flex_1().min_w(0).truncate().text_color(t.muted)
          .child(v.ab_result?.reason || (v.parent_version ? ("from " + v.parent_version) : "initial"))));
    }
    body.child(h_flex().gap(12).items_start().flex_wrap().child(banditCard).child(harnessCard));

    const rows = parseTsvRows(run?.results_tsv || "").slice(-15).reverse();
    const iterCard = card(t).gap(6)
      .child(sectionLabel(t, "Recent Iterations (" + rows.length + ")"));
    if (!rows.length) {
      iterCard.child(div().text_color(t.muted).child("No iterations recorded yet."));
    } else {
      for (const r of rows) {
        const col = toneColor(t, statusTone(r.status));
        iterCard.child(h_flex().items_center().gap(8).text_size(11.5).py(3).border_b_1().border_color(t.stroke)
          .child(data(t, "#" + r.iter, 12).min_w(34).text_color(t.muted))
          .child(data(t, r.parent || "base", 12).min_w(46))
          .child(div().min_w(110).truncate().text_color(t.secondary).child(r.model || ""))
          .child(data(t, r.primary || "—", 12).min_w(56).text_color(t.text))
          .child(data(t, "$" + Number(r.cost_usd || 0).toFixed(3), 12).min_w(56).text_color(t.muted))
          .child(badge(t, r.status, col))
          .child(div().flex_1().min_w(0).truncate().text_color(t.muted).child(r.detail || "")));
      }
    }
    body.child(iterCard);

    return body;
  }
}
