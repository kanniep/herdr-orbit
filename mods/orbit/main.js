// Orbit — two AIs at full speed, one in charge. A Herdr mod.
//
// One cockpit per space, plus an optional Board tab:
//   [ Orbit · project · Overview / Board / Decisions · updates · Side panel · Settings · ⋯ ]
//   [ branch · Integration · lead decisions · I'm away · status · Start lead · devs · New ticket ]
//   [ lead header  | Dev Team header               ]
//   [ LEAD session | dev list or dev header + feed ]
// · The LEAD (Pi-Bolt) is the only one you talk to. It splits the work, briefs devs,
//   answers their questions, reviews and integrates; it brings you only what is yours to decide.
// · The DEVS (Pi-Bolt) run in herdr-core terminals without a pane, driven by the lead with `orbit-dev`.
//   Pick one in Devs to watch its feed until you go back or it exits. You never need to talk to a dev.
// · Each header shows its session (from `orbit-status`): model, thinking effort, context, cost and the
//   working folder. Settings (gear) changes models and effort; the lead is restarted on its session
//   (resume) to apply them; devs take them at their next start.
//
// Contracts (labels, settings files, status JSON): CONTRACT.md in the Orbit repository.
//
// Copies of this mod, told apart by props:
//   {}                                   launcher (palette / New tab): opens the real tab of the shown space, closes
//   {space, folder}                      main: the bar (also shows layout progress), the layout, the status poller
//   {space, folder, part: "head", slot}  header of the lead ("lead") or of the feed ("feed")
//   {space, folder, part: "settings"}    settings popup
//   {space, folder, part: "files"}       the side panel (pane "Inspector", right): changed files and +/− lines of
//                                        the main checkout or a dev's worktree and tickets
//                                        (files.js, git parsers in gitstat.js)
//   {space, folder, part: "board"}       full-tab ticket board (tickets.js)
//   {space, folder, part: "editor", file, root}  the editor window, one for all tabs (editor.js)
// A tab mod has no props().pane: the space in the props is how a copy finds its tab (one Orbit tab per space).
// Header panes are recognised by their NAME (pane.rename right after their split).
//
// Layout rules learnt the hard way: one pane action per timer turn; pane.resize moves the NEAREST border, so only
// the bar (top), the lead and the feed (their top border = their header) and the lead's right border are resized;
// missing panes are split off their neighbour and swapped into place; nothing is done to a tab that is not on screen.
import { View, div, image, svg } from "gpui-kit";
import { h_flex, v_flex, Checkbox, Input, InputState, Popover, Popup, ScrollHandle, Select, Textarea, TextareaState } from "gpui-base";
import { ago, engineTint, modelPicker, tok } from "./terms.js";
import { exec, hc, home, appHome, readTextFile, writeTextFile, checking, focused, panes, spaces, terminals, run, props, window, settings, shared, setShared, openOverlay, closeOverlay, notify } from "herdr";
import { agentTile, badge, button, card, chip, countPill, data, orbitIcon, orbitMark, orbitMarkPath, effortSlider, emptyState, engineIcon, hover, iconButton, initControls, menuList, navTab, paneBanner, paneIcon, panelHeader, popoverTrigger, progressBar, releaseControls, sectionLabel, smallButton, statusPill, statusPillColor, toggle } from "./components.js";
import { buttonSize, devEngine, devTerminalName, paneHeader, radius, validDevSlug } from "./orbit.js";
import { accentHex, accentHSV, accentKey, defaultAccent, parseAccent, presets } from "./accent.js";
import { accentPicker } from "./picker.js";
import { orbitTheme } from "./theme.js";
import { layoutAction, registerBar } from "./layout.js";
import { renderBrief } from "./brief.js";
import { FilesPart } from "./files.js";
import { TicketsPart, ticketCommand } from "./tickets.js";
import { RsiPart } from "./rsi.js";
import { READ, parseWorktrees } from "./gitstat.js";
import { EditorPart } from "./editor.js";

const MOD = "orbit";
const TAB_NAME = "Orbit";
const FEED = "Orbit";                     // feed pane name: "Orbit" or "Orbit · <task>"
const HEAD = { lead: "Tech lead", feed: "Dev team" };
const OLD_HEAD = { lead: ["🧑‍💼 Tech Lead Dev", "🧑‍🦱 Tech Lead Dev"], feed: ["🧑‍💻 Dev Team", "Dev Team"] };
// Copies of this source share a module. Only the main copy owns the live data for a space.
const live = new Map();
// Panes of New tab launcher copies still open. A main copy born from one must never take that pane as its bar:
// Herdr can publish the new tab after the main copy's init, when the launcher's pane is the only candidate.
const launchers = new Set();
const localTerminal = (t) => t?.state === "live" && !t.machine && t.address && !t.address.includes("/");
const localOnly = "Orbit needs a local space. Remote spaces are not supported.";
const unverified = "Unverified panes. Wait for reconnection or use Layout to create new panes.";
const redraw = () => setShared("orbit.rev", (Number(shared("orbit.rev")) || 0) + 1);
const isHead = (p) => p?.mod === MOD && Object.values(HEAD).includes(p?.name);
const FILES_NAME = "Inspector";              // the Files column pane (recognised by its name, like the headers)
const isFiles = (p) => p?.mod === MOD && [FILES_NAME, "Orbit files"].includes(p.name);
const BOARD_TITLE = "Orbit Board";
const RSI_TITLE = "Orbit RSI";
const decisionCount = tickets => tickets?.error ? 0
  : TicketsPart.decisionCount((tickets?.items || []).flatMap(t => t.decisions || []));
const openCount = tickets => tickets?.error ? "!" : tickets?.open?.length ?? "…";
// tab.new can publish the tab before the Board copy has named its pane. Never take it for a launcher or bar.
const isBoard = (p, tab) => p?.mod === MOD && (p.name === BOARD_TITLE
  || (!p.name && (tab?.name === BOARD_TITLE || tab?.name === "Board") && (tab.panes ?? 1) === 1));
function boardIn(space) {
  const tabs = new Map(space.tabs.map(tab => [tab.id, tab]));
  const candidates = panes().filter(p => tabs.has(p.tab) && isBoard(p, tabs.get(p.tab)));
  return candidates.find(p => p.name) || candidates[0];
}
const isRsi = (p, tab) => p?.mod === MOD && (p.name === RSI_TITLE
  || (!p.name && (tab?.name === RSI_TITLE || tab?.name === "RSI") && (tab.panes ?? 1) === 1));
function rsiIn(space) {
  const tabs = new Map(space.tabs.map(tab => [tab.id, tab]));
  const candidates = panes().filter(p => tabs.has(p.tab) && isRsi(p, tabs.get(p.tab)));
  return candidates.find(p => p.name) || candidates[0];
}

// Match Files' main checkout, including spaces opened inside a linked worktree.
async function projectWorktrees(folder) {
  const wt = await exec("env", ["LC_ALL=C", "git", ...READ, "worktree", "list", "--porcelain"], { cwd: folder, timeout: 10000 });
  if (wt.code !== 0 && /not a git repository/i.test(wt.stderr)) return [];
  const list = wt.code === 0 ? parseWorktrees(wt.stdout).filter(w => !w.bare && !w.prunable) : [];
  if (!list.length) throw new Error(wt.stderr?.trim() || "Cannot find the main checkout");
  return list;
}
const ROLE = "orbit.role", TASK = "orbit.task", PROJECT = "orbit.project", ENGINE = "orbit.engine";
// The lead and feed terminals also carry their split marker as a core label. Labels, the address and the creation time
// survive a core restart (the core relaunches a lost terminal as a plain shell); the marker in argv does not.
const MARKER = "orbit.marker";
const LAYOUT = "orbit-9";                 // stamp of the applied layout: change it to re-apply on every tab
const BAR = 44, HEADER_INSET = 10;           // Herdr's pane title extends ~10px below its minimum pane height
const CARD_W = 640, CARD_H = 148;
const FILES_W = 300;                        // px added to the Files column's minimum width
const STRIP_LIFT = 12;                       // lift both minimised terminal titles clear of the window edge
const RESIZE_PX = 80, RESIZE_WAIT = 180;    // window change on either axis, then ms without another change
const POLL_MS = 4000;
const RESTART_WAIT = 60000;
const restartQueued = "Restart queued. Waiting for the lead to be idle.";
const outsideGit = "This folder is not a Git repository. Open a project folder or choose Start anyway.";
const LOADER_MAX = 25000, LOADER_STALE = 6000;  // ms: the loader never covers the window longer / without a heartbeat
const LEAD_ENGINES = ["pi-bolt"];                  // the only engine
const INTEGRATIONS = [
  { value: "ask", label: "Ask", icon: "shield", color: "working", tip: "The lead merges a dev's work only on your go." },
  { value: "merge", label: "Local", icon: "merge", color: "action", tip: "The lead merges reviewed work locally when checks pass and reports what remains unpushed. It never prompts for a push and pushes only on request." },
  { value: "push", label: "Push", icon: "push", color: "attention", tip: "The lead merges reviewed work and pushes the branch when checks pass." },
];
const DECISIONS_HINT = "Use the Decisions menu to delegate choices, repository changes and sensitive actions.";
const DECISION_PRESETS = [
  { label: "Cautious", tip: "Turn off every decision.", enabled: () => false },
  { label: "Product", tip: "Delegate product choices only.", enabled: key => key === "product" },
  { label: "Free", tip: "Enable all decisions, including sensitive actions.", enabled: () => true },
];
const presetId = preset => "lead-decisions-preset-" + preset.label.toLowerCase();
const LEAD_DECISIONS = [
  { key: "product", label: "Product choices", tip: "Choose visible behavior and scope within your request and record the choice on the Board for you to revert." },
  { key: "conflicts", label: "Merge conflicts", tip: "Ask the dev to rebase on conflict or rebase unpublished dev commits directly." },
  { key: "missing_checks", label: "Checks that cannot run", tip: "Integrate if all runnable checks pass and record any checks that could not run locally on the ticket." },
  { key: "investigations", label: "Implement investigations", tip: "Implement the lead’s recommendation without waiting for you to click Implement." },
  { key: "closures", label: "Canceled or closed work", tip: "If closed or canceled before merge, stop the dev, keep the worktree and unmerged branch and record the outcome." },
  { key: "dependencies", label: "Canceled dependencies", tip: "Drop the canceled dependency or adjust the scope of the waiting ticket." },
  { key: "scope", label: "Ambiguous scope", tip: "Choose and record the narrowest interpretation that satisfies your request." },
  { key: "repo_changes", label: "Files, CI, migrations and dependencies", tip: "Delete repo files or user data, edit migrations, CI, workflows, manifests or lockfiles, or add dependencies. Flag each change on the ticket. Sensitive permissions still apply." },
  { key: "followups", label: "Run its own follow-ups", tip: "Move tickets the lead creates to todo and complete them, leaving your backlog untouched." },
  { key: "secrets", sensitive: true, label: "Secrets and credentials", tip: "Create, change or use tokens, keys or accounts." },
  { key: "money", sensitive: true, label: "Spending", tip: "Use paid APIs, spend on cloud services or run jobs well beyond the requested effort." },
  { key: "external_data", sensitive: true, label: "Data outside the repo", tip: "Delete data outside the repo or run migrations on shared databases." },
  { key: "git_history", sensitive: true, label: "Git history", tip: "Force push, rebase pushed commits or delete remote branches." },
  { key: "public", sensitive: true, label: "Public actions", tip: "Publish, deploy to production, post or open issues and pull requests on other repos." },
];
const decisionEnabled = (lead, key) => object(lead.decisions) && lead.decisions[key] === true;

const FULL_ENGINES = ["pi-bolt"];                    // full dev support
const validText = (value) => typeof value === "string" && Boolean(value.trim()) && !value.includes("\0");
const validKey = (key) => validText(key) && key !== MOD;
const engineKey = (key) => key;
const fullEngine = (key) => FULL_ENGINES.includes(key);
const leadEngine = (key) => LEAD_ENGINES.includes(key);
const changedPlaybookCopy = s => !s.current && s.version === s.current_version && /^\d+\.\d+\.\d+$/.test(s.version)
  ? `this lead read an older copy of the playbook (v${s.version}, changed since)` : "";
let programs = new Map(), refreshingAgents, nextAgentCheck = 0;
const modDir = () => `${appHome()}/mods/orbit`;
const toolPath = (name) => `${modDir()}/bin/${name}`;
const leadTools = ["orbit-dev", "orbit-ticket", "orbit-restart-lead", "orbit-issue"];
const interpreter = () => "python3"; // every bundled tool is a Python script (bin/*: #!/usr/bin/env python3)
const tool = (name, args, timeout) => exec(interpreter(name), [toolPath(name), ...args], { timeout });

const issueTool = (...args) => exec("env", [`HERDR_APP_HOME=${appHome()}`, "python3", "-I",
  toolPath("orbit-issue"), ...args], { timeout: args[0] === "_check" ? 90000 : 4000 });
async function issuePrefs(root) {
  const prefs = JSON.parse(await readTextFile(settingsDir() + "/auto-issue.json") ?? "{}");
  const entry = prefs.projects?.[root];
  const enabled = entry?.enabled === true && typeof entry.generation === "string" && !!entry.generation;
  return { enabled, status: enabled ? prefs.status : "Off" };
}
let nextIssueCheck = 0;
async function modFault(root, site, error, engine) {
  // Operational errors (including cancellation, timeout and refusal) aren't programming faults.
  try {
    if (!["TypeError", "RangeError", "ReferenceError", "SyntaxError", "URIError"].includes(error?.name)
        || !root || !(await issuePrefs(root)).enabled) return;
    await issueTool("_mod", "--root", root, site, error.name, ...(engine === "pi-bolt" ? [engine] : []));
  } catch {} // Reporting is always best effort, and never reports itself.
}

// Herdr keeps the environment it was started with. Started from a terminal, it carries that terminal's
// HC_TERMINAL_ID, and hc then tags each send as a message from it (<hc from="t1">…</hc>): a shell cannot
// parse that, and an agent reads it as a peer's report. Text the mod types speaks for no terminal.
const hcAnon = ["-u", "HC_TERMINAL_ID", "-u", "HC_SCOPE", "hc"];
async function hcSend(terminal, text) {
  const args = ["send", terminal, ...(text.startsWith("-") ? ["--"] : []), text];
  const r = await exec("env", [...hcAnon, ...args], { timeout: 120000 });
  return r.code === 127 ? hc(args) : r; // hc missing from PATH: Herdr's own hc still delivers it
}

// One installation for all spaces. Keep the in-flight click across popup closes and mod reloads,
// but never persist an install request. Only the revision used to redraw the views goes to disk.
const updates = globalThis[Symbol.for("orbit.updates")] ??= {};
let nextUpdateCheck = 0;
let installation;
const pendingProjects = new Map();

async function refreshInstall() {
  let manifest, info;
  try {
    manifest = await readTextFile(`${settingsDir()}/install.json`);
    info = JSON.parse(manifest ?? "null");
  } catch { info = null; }
  if (info?.mode === "link") {
    const source = typeof info.source === "string" && info.source.startsWith("/") ? info.source : `${modDir()}/../..`;
    const version = (await readTextFile(`${source}/VERSION`).catch(() => null))?.trim();
    // The recorded commit and date describe the old checkout when VERSION has moved on.
    if (/^(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}$/.test(version) && version !== info.version)
      info = { mode: "link", version };
  }
  const changed = installation?.version !== info?.version;
  if (changed && info?.version && !updates.busy && updates.check?.current !== info.version) {
    // Drop an offer for the previous version. An open Changelog needs fresh notes on the next check.
    if (updates.releases || updates.loading) updates.releases = [];
    updates.check = updates.latest = updates.result = updates.loading = null;
    nextUpdateCheck = 0;
  }
  installation = info;
  if (changed) redraw();
  return manifest;
}

const APPLY_MS = 180000;
// Each load of this module gets its own token. An apply started by an earlier copy cannot report back.
const MODULE = {};
// install.sh reloads this mod, which can end the task awaiting apply while `updates` (on globalThis)
// survives. A busy flag set by an earlier copy of the module, or older than the apply timeout, belongs
// to such a lost task: drop it and re-check at once (the check reports the installed version).
function expireUpdate() {
  if (!updates.busy) return false;
  if (updates.owner === MODULE && Date.now() - (updates.busyAt || 0) < APPLY_MS + 30000) return false;
  updates.busy = false;
  updates.owner = null;
  nextUpdateCheck = 0;
  return true;
}

async function updateTool(command, args = []) {
  const result = await tool("orbit-update", [command, ...args], command === "apply" ? APPLY_MS : 60000);
  if (result.code !== 0) throw new Error(result.stderr?.trim() || `orbit-update ${command} failed`);
  return JSON.parse(result.stdout);
}

async function loadChangelog() {
  const request = updates.loading = {};
  let releases;
  try {
    releases = (await updateTool("changelog")).releases;
  } catch {} // The update action still works without release notes.
  if (updates.loading !== request) return;
  updates.loading = null;
  updates.releases = Array.isArray(releases) ? releases.filter(r => r?.version && Array.isArray(r.entries)) : [];
  redraw();
}

async function checkUpdates() {
  const previous = updates.check;
  let check;
  try { check = await updateTool("check"); } catch {} // No bar warning for an unavailable update service.
  if (updates.busy || previous !== updates.check) return; // A click superseded this read.
  updates.check = check;
  updates.latest = check?.available === true && !check.error ? check.latest : null;
  if (updates.latest) updates.result = null;
  redraw();
  // changelog may fetch origin. Reuse its notes while the CLI returns the same cached check.
  const fresh = check?.checked_at !== previous?.checked_at || check?.latest !== previous?.latest;
  const installed = check?.current && previous?.current !== check.current;
  if ((updates.latest && (fresh || !updates.releases)) || (installed && updates.releases)) await loadChangelog();
}

const CHECK_SHOWN_MS = 5000;
const clock = (ms) => new Date(ms).toTimeString().slice(0, 5);

// Check for updates: a fresh lookup now (--max-age 0), shared with the hourly check. Up to date and
// Check failed stay for CHECK_SHOWN_MS. An available release turns the button into Update to vX.
function checkNow(cx) {
  if (updates.busy || updates.checking) return;
  updates.checking = true;
  updates.result = null;
  redraw();
  cx.spawn(async (cx) => {
    let check, error;
    try { check = await updateTool("check", ["--max-age", "0"]); } catch (e) { error = String(e?.message ?? e); }
    updates.checking = false;
    if (updates.busy) return redraw();
    if (check) {
      updates.check = check;
      updates.latest = check.available === true && !check.error ? check.latest : null;
      error = check.error || null;
    }
    const at = Date.now();
    const result = updates.latest ? null : error
      ? { ok: false, at, tip: error.replace(/^orbit-update:\s*/, "") }
      : { ok: true, at, tip: `Checked ${clock(Number.isInteger(check?.checked_at) ? check.checked_at * 1000 : at)}` };
    updates.result = result;
    redraw();
    if (result) cx.timer?.after?.(CHECK_SHOWN_MS, () => { if (updates.result === result) { updates.result = null; redraw(); } });
    if (updates.latest) await loadChangelog();
  }, { owner: null });
}

function applyUpdate(cx, space, version) {
  if (updates.busy || !version || updates.latest !== version) return;
  updates.busy = true;
  updates.busyAt = Date.now();
  updates.owner = MODULE;
  updates.space = space;
  updates.notice = null;
  redraw();
  cx.spawn(async () => {
    try {
      // Queued composer text lives only in this module. The CLI cannot see it before a reload.
      if ([...live.values()].some(s => s.message?.pending || s.sending?.()))
        throw new Error("Update deferred, retry when idle. A message is pending.");
      const { to } = await updateTool("apply");
      if (!to) throw new Error("Missing version from orbit-update apply");
      if (installation?.mode === "link") installation = { mode: "link", version: to };
      updates.check = { current: to };
      updates.latest = null;
      updates.failed = false;
      updates.notice = `Updated to v${to}. Restart the lead to use it.`;
      updates.releases = null;
    } catch (e) {
      updates.failed = true;
      updates.notice = String(e?.message ?? e);
    } finally { updates.busy = false; redraw(); }
    if (!updates.failed) await loadChangelog();
  }, { owner: null });
}

const object = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

// The overview lives in the header. Keep the feed's own terminal blank at minimum height (exiting closes its pane).
const FEED_SETUP = "trap : INT TERM HUP QUIT TSTP; stty -echo 2>/dev/null";
// Exact pre-monitor command for legacy pane adoption.
const FEED_ARGV = ["bash", "-c", [FEED_SETUP,
  "printf '\\033[?25l'; while :; do sleep 3600 & wait $!; done",
].join("\n")];
const splitMarker = slot => `orbit-${slot}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
const sameArgv = (argv, expected) => Array.isArray(argv) && argv.length === expected.length
  && expected.every((word, i) => argv[i] === word);
const feedLabels = (term, tab, marker) => !term.labels?.[ROLE]
  && (!term.labels?.["herdr.tab"] || term.labels["herdr.tab"] === tab)
  && (!term.labels?.[MARKER] || term.labels[MARKER] === marker);

// The Python process can outlive a mod reload. Stamp its source in the launch command once per load.
// This is a change detector only. Ownership still requires the exact launcher and pinned terminal.
async function activityRevision() {
  const source = await readTextFile(modDir() + "/activity.py");
  if (!source) return null;
  let hash = 2166136261;
  for (let i = 0; i < source.length; i++) hash = Math.imul(hash ^ source.charCodeAt(i), 16777619);
  return (hash >>> 0).toString(16);
}

// Only the feed reports aggregate activity. Clear stale work if the stream fails and reconnect.
function feedCommand(view, revision = view.activityRevision, reset = "clear") {
  const helper = quote(modDir() + "/activity.py");
  const args = quote(view.live.bar.tab) + " " + quote(view.spaceRoot || view.project || view.folder());
  return `${FEED_SETUP}; printf '\\033[?25l'; while :; do `
    + `hc events --json 2>/dev/null | python3 -I ${helper} ${args} 2>/dev/null; `
    + `printf '\\033]7501;state=${reset}:app=orbit\\007'; sleep 5; done`
    + (revision ? ` # orbit-activity-${revision}` : "");
}

const norm = (p) => (p ?? "").replace(/\/+$/, "");
const tilde = (p) => (p === "~" || p?.startsWith("~/") ? `${home()}${p.slice(1)}` : p);
const cut = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
const oneLine = (s) => String(s).replace(/[\x00-\x1f\x7f-\x9f\u2028\u2029]+/g, " ");
const base = (f) => norm(f).split("/").pop() || f;
const stateOf = (t) => (typeof t?.status === "string" ? t.status : t?.status?.state) || null;
const devSlug = (d) => d.labels?.["orbit.slug"];
const numberedTitle = (number, title) => number ? `Dev #${number} · ${title}` : title;
const devNumber = (t, cards) => {
  const label = t.labels?.["orbit.number"];
  const number = label && TicketsPart.devNumber(label);
  const saved = cards?.numbers?.[t.labels?.["orbit.slug"]];
  if (number || !saved) return number;
  return TicketsPart.matchDev(saved, TicketsPart.liveDevs(cards.root, [t])) ? saved.number : null;
};
const devLabel = (t, cards) => numberedTitle(devNumber(t, cards), t.labels?.[TASK] || t.name || t.address || "?");
// "Dev #3", or the dev's task or name before it has a number.
const devShort = (t, cards) => {
  const number = devNumber(t, cards);
  return number ? `Dev #${number}` : cut(t.labels?.[TASK] || t.name || t.address || "?", 24);
};

const concrete = value => validText(value) && !/^default( model)?$/i.test(value.trim()) ? value : "";
const defaultChoice = value => value ? `Default (${value})` : "Default";
function modelTag(engine, model, effort, compact = false) {
  return effort && !compact ? `${model} · ${effort}` : model;
}
// Pi-Bolt defaults are shared by the dialog, bar and headers. Publish only a redraw.
const defaultsCache = new Map();
function modelDefaults(cx, refresh = false) {
  const key = "pi-bolt", now = Date.now();
  const cached = defaultsCache.get(key);
  if (!refresh && cached?.expires > now) return cached;
  if (!cx) return {};
  const entry = { ...cached, expires: now + 180000 };
  defaultsCache.set(key, entry);
  cx.spawn(async () => {
    try {
      const r = await tool("orbit-status", ["defaults", "--engine", "pi-bolt", "--json"], 5000);
      if (r.code !== 0) throw new Error();
      const result = JSON.parse(r.stdout);
      entry.modelId = concrete(result.model);
      entry.model = concrete(result.model_label) || entry.modelId;
      entry.modelSource = result.source?.model;
      entry.effortSource = result.source?.effort;
      entry.effort = concrete(result.effort);
    } catch { entry.expires = Date.now() + 30000; }
    redraw();
  }, { owner: null });
  return entry;
}
function modelNote(engine, catalog, selected) {
  if (catalog.loading) return "Loading models…";
  if (catalog.source === "fallback" || !catalog.models.length)
    return "Model catalog unavailable. Showing Default and saved choices.";
  if (catalog.effortFallback && !Array.isArray(selected?.efforts))
    return "Thinking levels unavailable. Showing fallback choices.";
  return "Models from pi-bolt --list-models.";
}

async function noteCommand(root, cmd, ...args) {
  const r = await tool("orbit-dev", [cmd, "--root", root, "--data", settingsDir(), ...args], 12000);
  if (r.code !== 0) throw new Error(r.stderr?.trim() || "Cannot access dev notes.");
  return r.stdout.trim();
}

async function readNotes(directory, root, slug) {
  if (!validDevSlug(slug)) throw new Error("Invalid dev slug.");
  const text = await readTextFile(`${directory}/${slug}.json`);
  if (text === null) return [];
  const box = JSON.parse(text);
  if (box?.root !== root || box.slug !== slug || box.version !== 1 || !Array.isArray(box.notes)
      || box.notes.some((n, i) => n?.id !== i + 1 || !validText(n.text)
        || !["pending", "read", "done", "cancelled"].includes(n.state)))
    throw new Error("Cannot read dev notes.");
  return box.notes;
}

function idleDev(dev, root, previous, now) {
  const labels = dev.labels, instance = labels?.["orbit.instance"], slug = labels?.["orbit.slug"];
  if (!localTerminal(dev) || labels?.[ROLE] !== "dev" || labels[PROJECT] !== root || !labels[TASK]
      || !validDevSlug(slug) || dev.name !== devTerminalName(slug) || !instance || dev.program?.shell || stateOf(dev) !== "idle"
      || !Number.isSafeInteger(dev.created_ms) || !Number.isSafeInteger(dev.turn)) return null;
  const target = { address: dev.address, instance, created_ms: dev.created_ms, turn: dev.turn, pid: dev.foreground?.pid };
  const key = JSON.stringify(target);
  if (previous?.key === key && now - previous.last <= 1000) {
    previous.last = now;
    return previous;
  }
  return { key, target, last: now, since: now };
}

const ticketProgress = task => Number.isFinite(task?.progress) && task.progress >= 0 && task.progress <= 100
  ? { pct: task.progress, at: task.at } : null;

// A warning or a projected overrun is not a stopped session. A live report
// of work wins over old usage figures and over a ticket still marked review.
function paneStatus(reported, st, ticket, terminal) {
  if (terminal === "disconnected" || reported === "disconnected") return "disconnected";
  if (terminal === "exited" || reported === "exited" || reported === "stopped") return "stopped";
  if (reported === "working") return "working";
  if (["error", "starting", "queued"].includes(reported)) return reported;
  if (ticket?.waiting) return "external";
  if (reported === "blocked") return "blocked";
  if (ticket?.status === "review") return "review";
  return ["idle", "done"].includes(reported) ? "idle" : "unknown";
}

const projectTags = { none: "None", work: "Work", personal: "Personal" };
function projectTag(snapshot) {
  const tag = snapshot?.stateFile?.projects?.[snapshot.stateKey]?.tag;
  return tag === "work" || tag === "personal" ? tag : "none";
}
const validDevLimit = n => Number.isSafeInteger(n) && n > 0;
const slotLabel = (used, limit) => `${used}/${limit} devs`;
const freeSlots = (used, limit) => `${Math.max(0, limit - used)} free`;
const devCounts = (devs, limit) => {
  const working = devs.filter((d) => stateOf(d) === "working").length;
  const waiting = devs.filter((d) => stateOf(d) === "blocked").length;
  const count = limit ? `${devs.length}/${limit}` : devs.length;
  return { label: `${count}${waiting ? ` · ${waiting} waiting` : working ? ` · ${working} working` : ""}`,
    tip: `${devs.length} dev${devs.length === 1 ? "" : "s"} · ${working} working · ${waiting} waiting` };
};
const devAge = (d) => {
  if (!d.created_ms) return "";
  const m = Math.max(0, Math.floor((Date.now() - d.created_ms) / 60000));
  return m < 1 ? "<1m" : m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${Math.floor(m / 1440)}d`;
};
const quote = (s) => `'${String(s).replace(/'/g, "'\\''")}'`;
const uuid = () => globalThis.crypto?.randomUUID?.() || "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g,
  c => { const r = Math.random() * 16 | 0; return (c === "x" ? r : (r & 3 | 8)).toString(16); });
// Drop --name value and --name=value pairs from an argv.
function dropOption(argv, names) {
  const out = [];
  for (let i = 0; i < argv.length; i++) {
    const tok = argv[i], [name] = tok.split("=");
    if (names.includes(name)) {
      if (!tok.includes("=") && i + 1 < argv.length) i++;
      continue;
    }
    out.push(tok);
  }
  return out;
}
const bannerLine = () => h_flex().w_full().min_w(0).gap(6).items_center();
const metricsLine = () => bannerLine().h(paneHeader.metrics).flex_none();
const launcherWarning = name => `⚠ ${name} drops arguments. Forward "$@".`;

// Keep all ticket text, dev labels and report contents out of automatic terminal input.
function eventMessage(events) {
  const hints = new Map([
    ["dev-ended", "dev turn or report"], ["dev-asking", "dev question or approval"],
    ["dev-gone", "dev presence"], ["unblocked", "dependencies"], ["ready", "ready ticket"],
    ["ci-failed", "ci-failed (see ticket for check and link)"],
  ]);
  if (!Array.isArray(events) || !events.length) return null;
  const checks = new Set();
  for (const { id, kind } of events) {
    if (kind === "away-ended" && /^M-[1-9]\d*$/.test(id)) {
      checks.add(`${id} ended, write the return summary if missing (orbit-dev away show)`);
      continue;
    }
    if (!hints.has(kind) || typeof id !== "string" || (id && !/^T-[0-9]+$/.test(id))) return null;
    checks.add((id ? id + " " : "") + hints.get(kind));
  }
  return "Orbit: event — re-check " + [...checks].join(", ") + ". No new authorization.";
}

// Only quote text from the private queue. Keep terminal input on a single line.
function ticketMessage(event, status) {
  const { id, kind, assignee, outcome } = event;
  if (kind === "away" || kind === "back") {
    if (!/^M-[1-9]\d*$/.test(id) || !Number.isSafeInteger(event.until)) return;
    if (kind === "back") return `Orbit: the user is back (mandate ${id}). No new starts. Check orbit-dev away show and write the return summary.`;
    if (event.until * 1000 <= Date.now()) return;
    return `Orbit: the user is away until ${commitDate(event.until * 1000)} (mandate ${id}). Check orbit-dev away show before each dispatch. Use --mandate ${id} and Board decisions.`;
  }
  if (kind === "answer" || kind === "drop") {
    const links = event.linked_tickets;
    if (!Array.isArray(links) || !links.length || !links.every(link => /^T-\d+$/.test(link))) return;
    const context = `${id} (${links.join(", ")})`;
    if (kind === "drop") return `Orbit: the user dropped ${context} without approval. Recheck remaining waits.`;
    if (typeof event.answer !== "string" || !event.answer.trim()) return;
    const answer = [event.answer, event.answer_text].filter(Boolean).map(s => JSON.stringify(oneLine(s))).join(" · ");
    return `Orbit: the user answered ${context}: ${answer}. Check orbit-ticket show ${links[0]} and remaining waits.`;
  }
  const title = cut(oneLine(event.title), 120);
  const chars = typeof event.comment === "string" ? Array.from(oneLine(event.comment).trim()) : [];
  const clipped = chars.length > 300;
  const text = clipped ? chars.slice(0, 299).join("") + "…" : chars.join("");
  const comment = text ? ` Comment: ${JSON.stringify(text)}.` : "";
  const pickup = `"${title}" (assignee ${assignee}). Check the assignment in orbit-ticket show ${id} before dispatch.`;
  // Tell the lead only what really happened to the dev.
  const dev = {
    __proto__: null,
    interrupted: "Its dev was interrupted",
    "not-working": "Its dev was not working, so it was not interrupted",
    "not-running": "No running dev was found for it",
    unverified: "Its dev's terminal could not be verified, so nothing was interrupted",
    failed: "Orbit could not interrupt its dev, which may still be working: tell the user",
  }[outcome] || "Its dev was not interrupted";
  return {
    __proto__: null,
    now: `Orbit: the user forced ${id} now: ${pickup} Do it before anything else.${comment}`,
    cancel: `Orbit: the user canceled ${id}: "${title}". ${dev}.${comment} Stop its dev, keep the worktree and branch, and ask the user whether to keep or drop the work.`
      + (clipped ? ` Read orbit-ticket show ${id}.` : ""),
    pause: status === "backlog"
      ? `Orbit: the user moved ${id} to the backlog: "${title}". ${dev}; leave the ticket and its dev alone until it is moved back to todo.`
      : `Orbit: the user paused ${id}: "${title}". ${dev}; leave the ticket and its dev alone until it is resumed.`,
    blocked: `Orbit: the user marked ${id} blocked: "${title}". ${dev}.${comment} Stop dispatching it and leave its dev idle; read orbit-ticket show ${id}.`,
    close: `Orbit: the user closed ${id}: "${title}". Stop working on it: stop its dev, remove its worktree once its work is merged; ask the user before dropping unmerged work.`,
    resume: `Orbit: the user resumed ${id}: "${title}". Continue it (orbit-ticket show ${id}); its dev keeps its context.${comment}`,
    implement: `Orbit: the user approved implementation of ${id}: ${pickup} Read the investigation report.`
      + (assignee === "lead" ? "" : " Write a new brief. Reuse its idle dev only with ask --if-clean at the original base, otherwise restart from the report in a fresh worktree.") + comment,
    reopen: `Orbit: the user reopened ${id}: ${pickup} Pick it up again.${comment}`,
    comment: `Orbit: the user commented on ${id}: "${title}".${comment} Read orbit-ticket show ${id}, then act on it or answer with orbit-ticket comment ${id} --by lead.`,
    new: `Orbit: the user added ${id}: ${pickup} Pick it up.${comment}`,
  }[kind];
}

// An agent runs in the pane (not its shell): Pi-Bolt.
const engineIn = (p) => {
  const k = p?.program?.key, a = p?.app;
  if (p?.program?.shell) return null;
  if (k === "pi-bolt" || k === "pi" || a === "pi-bolt" || a === "pi") return "pi-bolt";
  return null;
};
const money = (n) => (n == null ? null : `$${Number(n).toFixed(2)}`);
const settingsDir = () => `${appHome()}/data/orbit`;
const commitDate = (iso) => {
  const d = new Date(iso);
  if (!iso || !Number.isFinite(d.getTime())) return "";
  const month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[d.getMonth()];
  const pad = (n) => String(n).padStart(2, "0");
  return `${month} ${d.getDate()}, ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

const awayActive = m => Boolean(m && m.stopped_at == null && m.until * 1000 > Date.now());
const awayLimit = (limit, m) => awayActive(m) ? Math.min(limit || Infinity, m.max_concurrent) : limit;
const awayTime = seconds => {
  const ms = seconds * 1000;
  return new Date(ms).toDateString() === new Date(Date.now()).toDateString() ? clock(ms) : commitDate(ms);
};
function awayDeadline(preset, custom) {
  const now = Date.now();
  if (preset === "1h" || preset === "4h") return Math.floor(now / 1000) + (preset === "1h" ? 3600 : 14400);
  const date = new Date(now);
  if (preset === "tomorrow") {
    date.setDate(date.getDate() + 1);
    date.setHours(9, 0, 0, 0);
  } else {
    if (!/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(custom)) return null;
    const [y, m, d, h, min] = custom.split(/\D/).map(Number);
    date.setFullYear(y, m - 1, d);
    date.setHours(h, min, 0, 0);
    if (date.getFullYear() !== y || date.getMonth() !== m - 1 || date.getDate() !== d
      || date.getHours() !== h || date.getMinutes() !== min || date.getTime() <= now) return null;
  }
  return date.getTime() / 1000;
}

export default class Orbit extends View {
  init(_props, cx) {
    const P = props() || {};
    this.part = P.part || (!P.space && !P.folder ? "launcher" : "main");
    if (cx.focus_handle && !checking()) {
      const tabs = ["overview", "board", "decisions", "preferences"].map(key => "orbit-" + key);
      const ids = {
        main: [...tabs, ...["check", "update", "update-restart", "start", "outdated", "reread", "lead-restart",
          "integration", "lead-decisions", "decisions-back", ...DECISION_PRESETS.map(presetId), "away", "dev-slots",
          "new-ticket", "feed", "files", "more", "settings", "layout", "exit",
          ...INTEGRATIONS.map(i => "integration-" + i.value)].map(key => "orbit-" + key)],
        head: P.slot === "lead" ? ["lead-brief", "lead-terminal", "lead-open", "lead-send", "lead-restore"] : null,
        board: tabs,
        settings: [...presets.map(([name]) => "s-accent-" + name), "s-accent-picker", "s-accent-field", "s-accent-hue",
          ...Object.keys(projectTags).map(key => "s-tag-" + key),
          "s-lead-effort", "s-dev-effort", "s-settings", "s-changelog", "s-layout", "s-layout-off", "s-close", "s-cancel", "s-save", "s-apply", "orbit-check", "orbit-update"],
        away: ["close", "start", "stop", "resume", "new", "1h", "4h", "tomorrow", "custom"].map(key => "away-" + key),
        exit: ["exit-cancel", "exit-confirm"],
      };
      if (ids[this.part]) initControls(this, cx, ids[this.part]);
    }
    this.config = {};
    this.stateFile = { projects: {} };
    this.pick = null;
    this.pickAt = Date.now();
    this.feedShows = null;
    if (this.part === "launcher") {
      if (checking()) { this.lost = true; return; }
      this.launcherFocus = focused();
      // Open where the tab we came from is (like a new app or zsh tab): orbit-open passes its cwd as `from`,
      // the palette leaves focus on the previous terminal for a moment.
      this.launcherFrom = { cwd: norm(P.from || this.launcherFocus?.cwd), space: P.from ? null : this.launcherFocus?.space };
      this.excludedTabs = new Set();
      this.launcher = this.captureLauncher();
      cx.timer.after(250, (cx) => this.launch(cx));
      return;
    }
    if (!checking()) {
      if (this.part === "loader") { this.initLoader(cx); return; }
      const space = this.space();
      if (!space) { this.unavailable = localOnly; return; }
      this.spaceId = space.id;
      if (["files", "editor", "board", "inbox"].includes(this.part)) {
        this.unavailable = "Checking project…";
        const folder = this.folder();
        cx.spawn(async cx => {
          try {
            await this.checkProject(folder);
            if (this.closed || folder !== this.folder()) return;
            this.unavailable = null;
            this.initPart(P, cx);
          } catch (error) { this.unavailable = error.message; }
          cx.notify();
        });
        return;
      }
    }
    this.initPart(P, cx);
  }
  initPart(P, cx) {
    if (!checking()) {
      const space = this.space();
      if (!space) { this.unavailable = localOnly; return; }
      if (this.part === "exit") {
        this.initExit(cx, P);
        return;
      }
      if (this.part === "inbox") {
        this.noteInput = TextareaState.new({ placeholder: "Leave an instruction for this dev…", value: "", rows: 3 });
        this.refreshNotes(cx);
        cx.timer.every(2000, cx => this.refreshNotes(cx));
        return;
      }
      if (this.part === "board") {
        this.syncBoard(cx, true);
        cx.timer.every(500, cx => this.syncBoard(cx));
        return;
      }
      if (this.part === "rsi") {
        this.syncRsi(cx, true);
        cx.timer.every(500, cx => this.syncRsi(cx));
        return;
      }
      if (this.part === "main" || this.part === "settings") {
        // Closing the popup must not strand a shared refresh in progress.
        cx.spawn(() => this.refreshAgents(), { owner: null });
        cx.timer.every(15 * 60 * 1000, cx => this.refreshIssues(cx, true, true));
        if (this.part === "settings") cx.timer.every(3000, cx => this.refreshIssues(cx, false));
      }
      if (this.part === "main") {
        // Open where this space's terminals are now (focused one first), not where the space was made.
        const ps = panes(), inSpace = new Set((space.tabs ?? []).map((t) => t.id));
        const here = (ps.find((p) => p.focused && inSpace.has(p.tab) && p.cwd) || ps.find((p) => inSpace.has(p.tab) && p.cwd))?.cwd;
        this.spaceFolder = norm(P.folder || here || space.folder || home());
        this.live = { folder: this.spaceFolder, sending: () => this.deliveringEvents || this.deliveringTickets };
        live.set(space.id, this.live);
        try { this.owned = JSON.parse(localStorage.getItem("orbit.panes")) || {}; } catch { this.owned = {}; }
        this.mine();
      }
    }
    if (this.part === "files" || this.part === "editor") {
      this.sub = this.part === "files" ? new FilesPart(this) : new EditorPart(this);
      if (!checking()) {
        if (this.part === "files") {
          this.filesFolder = this.panelFolder();
          cx.timer.every(500, (cx) => this.syncFiles(cx));
        }
        this.sub.init(cx);
      }
      return;
    }
    if (checking()) return;
    cx.spawn(async (cx) => {
      await this.loadSettings();
      if (this.projectBlocked) { cx.notify(); return; }
      if (this.part === "main" || this.part === "settings") this.refreshIssues(cx, true);
      if (this.part === "away") await this.loadAway();
      if (this.part === "settings") {
        await refreshingAgents;
        if (!this.settingsError) await this.loadEngines();
      }
      if (this.part === "main") {
        this.spaceRoot = this.project;
        this.activityRevision = await activityRevision().catch(() => null);
        try {
          const saved = JSON.parse(await readTextFile(this.sessionPath()));
          if (saved?.reopen === true && saved.folder === this.folder()) this.afterExit = saved;
        } catch {}
        await this.loadPrompts();
      }
      this.ready = true;
      if (this.part === "main") this.followProject(cx);
      cx.notify();
    });
    this.settingsRev = shared("orbit.settings.rev") || 0;
    if (this.part !== "main") {
      let folder = this.folder();
      cx.timer.every(500, cx => {
        if (!this.ready || this.closed || (this.part === "settings" && !this.draft)) return;
        const rev = shared("orbit.settings.rev") || 0;
        if (rev === this.settingsRev && folder === this.folder()) return;
        folder = this.folder();
        if (this.composer && this.composerFolder !== folder) {
          this.composerFolder = folder;
          this.composer.set_value("");
        }
        this.settingsRev = rev;
        cx.spawn(async cx => {
          // Keep unsaved edits and their original conflict checks in an open Settings dialog.
          if (await this.loadSettings() && this.draft && this.draft.lead.integration === this.draftBase.lead.integration)
            this.draft.lead.integration = this.draftBase.lead.integration = this.roles().lead.integration;
          cx.notify();
        });
      });
    }
    if (this.part === "away") {
      cx.timer.every(1500, cx => {
        if (!this.ready || this.awaySaving || this.closed) return;
        const m = this.mandates?.[this.mandates.length - 1];
        const current = live.get(this.spaceId);
        if (!this.loadingAway && current?.folder === this.folder()
            && (current.away?.id !== m?.id || current.away?.revision !== m?.revision
              || current.away?.returned_at !== m?.returned_at || (m?.status === "active" && !awayActive(m))))
          cx.spawn(async cx => { await this.loadAway(); cx.notify(); });
      });
      return;
    }
    if (this.part === "settings") {
      this.accentColor = parseAccent(shared(accentKey)) || defaultAccent;
      this.accentPosition = accentHSV(this.accentColor);
      this.accentInput = InputState.new({ placeholder: "#RRGGBB", value: this.accentColor });
      this.accentInput.on("change", (_e, cx) => {
        const value = this.accentInput.value();
        // set_value can also emit change. Keep the unrounded picker coordinates.
        if (value !== this.accentColor || this.invalidAccent) this.applyAccent(value, cx);
      });
      layoutAction(this, cx, "status");
      this.draft = null;
      this.initMenus(cx);
      return;
    }
    if (this.part === "head") {
      if (P.slot === "feed") cx.timer.every(2000, (cx) => this.pollDevCards(cx));
      else {
        this.composerFolder = this.folder();
        this.composer = InputState.new({ placeholder: "Message your lead…", value: "" });
        this.composer.on("change", (_, cx) => cx.notify());
        this.composer.on("submit", (_, cx) => this.submitMessage(cx));
      }
      return;
    }
    // ── main ──
    this.bornAt = Date.now();
    const kick = cx.timer.every(150, (cx) => {
      if (!this.ready || window()?.visible === false) return;
      kick.cancel();
      if (!this.building && this.onScreen() && !this.leadOf(this.inTab())) { this.builtAt = Date.now(); this.ensure(false, cx); }
    });
    // Saved settings and "Save and restart lead" requests: two shared reads, checked often so Save acts at once.
    cx.timer.every(200, (cx) => {
      if (!this.ready || (this.building && this.onScreen())) return;
      // Project and watcher settings can change while the tab is hidden.
      if (this.followProject(cx)) return;
      const rev = shared("orbit.settings.rev") || 0;
      if (!this.onScreen()) {
        if (rev !== this.settingsRev) {
          this.settingsRev = rev;
          cx.spawn(async (cx) => { await this.loadSettings(); cx.notify(); });
        }
        return;
      }
      const req = shared("orbit.restart");
      const restart = req?.space === (props() || {}).space && req.at > (this.restartAt || this.bornAt);
      if (restart && req.folder && req.folder !== this.folder()) {
        this.restartAt = req.at;
        this.notice = "Settings saved. Restart cancelled because the project changed.";
        cx.notify();
      } else if (restart && this.restartLead(cx, "Settings applied")) {
        this.restartAt = req.at;
        if (this.launching) this.settingsRev = rev; // Start lead already reloads the saved settings.
      }
      this.syncLeadView(cx);
      this.checkResize(cx);
      if (rev === this.settingsRev) return;
      this.settingsRev = rev;
      cx.spawn(async (cx) => { await this.loadSettings(); cx.notify(); });
    });
    // orbit-restart-lead writes data/orbit/restart.json {terminal, at}; consumed once (marked done) by our lead.
    cx.timer.every(1000, (cx) => {
      if (!this.ready || this.building || !this.onScreen() || this.readingRestart) return;
      const lead = this.leadOf(this.inTab());
      if (!lead) return;
      const target = this.owned.lead;
      this.readingRestart = true;
      cx.spawn(async (cx) => {
        try {
          const path = `${settingsDir()}/restart.json`, text = await readTextFile(path), req = JSON.parse(text ?? "null");
          if (req?.terminal !== lead.terminal || req.done || !Number.isFinite(req.at)
            || Date.now() - req.at >= 600000 || target !== this.owned.lead || !this.currentLead(target)) return;
          // If the expected-text write failed, retry just the acknowledgement for that request.
          if (this.accepted?.target !== target || this.accepted.at !== req.at) {
            if (!this.restartLead(cx, "Restart requested")) return;
            this.accepted = { target, at: req.at };
          }
          await writeTextFile(path, JSON.stringify({ ...req, done: Date.now() }) + "\n", text);
        } catch {} finally { this.readingRestart = false; }
      });
    });
    cx.timer.every(500, (cx) => { if (this.ready) this.checkRestart(cx); });
    cx.timer.every(500, (cx) => {
      if (!this.ready) return;
      if (!this.releasePicture && /^orbit-[a-f0-9]{12}$/.test(shared("layout"))) registerBar(this);
      this.pollAway(cx);
      this.deliverMessage(cx);
      this.deliverTickets(cx);
      this.watchProject(cx);
      this.pollInboxes(cx);
    });
    cx.timer.every(1500, (cx) => {
      if (!this.ready || this.building || !this.onScreen()) return;
      const t = this.inTab();
      // A header pane still under an earlier name takes the current one (one pane action per turn).
      const old = ["lead", "feed"].map((slot) => [slot, this.headOf(t, slot)]).find(([slot, h]) => h && h.name !== HEAD[slot]);
      if (old) { run("pane.rename", { pane: old[1].pane, name: HEAD[old[0]] }); return; }
      const files = this.filesOf(t);
      const has = Boolean(files); // Files column closed by hand: hidden, and kept hidden
      if (this.filesSeen && !has) this.setFilesWanted(false);
      this.filesSeen = has;
      const hasFeed = Boolean(this.feedOf(t)), hasFeedHead = Boolean(this.headOf(t, "feed"));
      if ((this.feedSeen && !hasFeed) || (this.feedHeadSeen && !hasFeedHead)) {
        this.setFeedWanted(false);
        this.pick = this.feedPane = this.feedShows = null;
        delete this.live.shown;
      }
      this.feedSeen = hasFeed;
      this.feedHeadSeen = hasFeedHead;
      const wantFeed = this.feedWanted();
      const broken = !this.leadOf(t) || !this.headOf(t, "lead") || hasFeed !== wantFeed || hasFeedHead !== wantFeed
        || localStorage.getItem("orbit.layout") !== LAYOUT || has !== this.filesWanted();
      if (!broken && this.notice === unverified) { this.notice = null; cx.notify(); }
      if (broken && Date.now() - (this.builtAt || 0) > 5000) { this.builtAt = Date.now(); this.ensure(false, cx); }
      this.labelPanes(cx, t);
      if (!broken) {
        this.recoverLead(cx);
        this.recoverFeed(cx);
        this.upgradeFeed(cx);
        if (files && files.name !== FILES_NAME) run("pane.rename", { pane: files.pane, name: FILES_NAME });
        else {
          const bar = t.find(p => p.pane === this.live.bar?.pane);
          if (bar && !bar.name) run("pane.rename", { pane: bar.pane, name: TAB_NAME });
        }
      }
    });
    // Respond to picks promptly. Only scan the terminals once a second when the feed is settled.
    cx.timer.every(150, (cx) => {
      // The dialog can close immediately. Only the main copy can own its teardown task.
      if (this.exitPending) {
        const req = this.exitPending;
        this.exitPending = null;
        cx.spawn(cx => this.exitProject(req, cx));
        return;
      }
      if (!this.ready || this.building) return;
      const now = Date.now(), last = this.feedCheck || 0;
      if (now - last < 1000 && (shared("orbit.pick")?.at || 0) < last) return;
      this.feedCheck = this.syncFeed(cx) ? now : 0;
    });
    cx.timer.every(POLL_MS, (cx) => {
      if (expireUpdate()) redraw();
      if (!updates.busy && Date.now() >= nextUpdateCheck) {
        nextUpdateCheck = Date.now() + 3600000;
        cx.spawn(checkUpdates, { owner: null });
      }
      if (this.ready && this.onScreen()) {
        // With a lead, syncPlaybook already refreshes the linked version on its own poll.
        if (installation?.mode === "link" && !this.syncedLead) cx.spawn(refreshInstall);
        if (Date.now() >= nextAgentCheck) cx.spawn(() => this.refreshAgents(), { owner: null });
        this.poll(cx);
      }
    });
  }

  // Herdr calls close() when this copy goes (reload, pane or overlay closed): bounded cleanup per part.
  async close(cx) {
    this.closed = true;
    this.releasePicture?.();
    if (this.orbitFocus) releaseControls(this);
    if (this.composer) {
      const current = live.get(this.spaceId);
      if (current?.viewRequest?.composer === this.composer) current.viewRequest = null;
      this.composer.release();
    }
    if (this.live && live.get(this.spaceId) === this.live) {
      live.delete(this.spaceId);
      redraw();
    }
    if (this.launcherPane) launchers.delete(this.launcherPane);
    this.board?.close();
    this.rsi?.close();
    for (const field of Object.values(this.awayFields || {})) field.release();
    this.accentInput?.release();
    this.devLimitInput?.release();
    for (const input of this.commandInputs?.values() || []) input.release();
    this.closeLoader();
    await this.sub?.close?.(cx);
  }

  // ── Settings: config.json (hand-written defaults) + state.json (this popup's choices, per project) ──
  refreshAgents() {
    programs = new Map([["pi-bolt", { name: "Pi-Bolt" }]]);
    return Promise.resolve();
  }
  async syncAgents() {
    programs = new Map([["pi-bolt", { name: "Pi-Bolt" }]]);
  }

  async loadEngines() {
    try {
      const result = await exec("env", [`HERDR_APP_HOME=${appHome()}`, "python3", toolPath("orbit-dev"), "engines", "--json"],
        { cwd: this.folder(), timeout: 5000 });
      const rows = result.code === 0 && JSON.parse(result.stdout);
      if (!Array.isArray(rows) || !rows.some((e) => e.default)) throw new Error();
      if (this.closed) return;
      this.engines = rows.sort((a, b) => Number(b.installed) - Number(a.installed));
      this.tagBase = this.tagDraft = projectTag(this);
      this.draftBase = this.roles();
      this.draft = JSON.parse(JSON.stringify(this.draftBase));
      const dev = this.draft.dev;
      this.devLimitInput = InputState.new({ placeholder: "No limit", value: String(dev.max_concurrent ?? "") });
      this.devLimitInput.on("change", (_e, cx) => {
        if (this.error) { this.error = null; cx.notify(); }
      });
      this.selectedAgent = dev.engine = rows.find(e => e.default).key;
      dev.engines = [dev.engine];
      this.commandInputs = new Map();
    } catch { this.settingsError = "Cannot list dev engines. Check orbit-dev engines --json and reopen Settings."; }
  }
  engineName(key, reported) {
    return programs.get(key)?.name || reported || (key === "pi-bolt" ? "Pi-Bolt" : key);
  }
  engineTint(t, key) { return engineTint(key, t); }

  // Keep the working directory for launch, even in a subdirectory or a linked worktree.
  async checkProject(folder) {
    const manifest = JSON.parse((await readTextFile(settingsDir() + "/install.json")) ?? "null");
    if (manifest?.schema !== 3) return null;
    if (manifest.recovery && this.part === "main") {
      const pins = Object.values(this.owned || {});
      const unresolved = pins.some(id => id?.marker && !/^orbit-(lead|feed)-/.test(id.marker)
        && terminals().some(term => localTerminal(term) && term.address === id.terminal));
      if (unresolved) throw new Error("Previous session preserved. Verify and close its old shell before reopening Orbit.");
    }
    // Restored panes in one space can all open the same project in one frame.
    if (!pendingProjects.has(folder)) pendingProjects.set(folder,
      exec("python3", ["-B", settingsDir() + "/migration/runtime.py", appHome(), folder],
        { timeout: 120000 }).finally(() => pendingProjects.delete(folder)));
    const result = await pendingProjects.get(folder);
    if (result.code !== 0) throw new Error(result.stderr?.trim() || "Project maintenance interrupted. Reopen to retry.");
    const verified = JSON.parse(result.stdout);
    if (!verified?.root?.startsWith("/") || typeof verified.git !== "boolean") throw new Error("Unverified project");
    return verified;
  }
  async projectRoot() {
    const folder = this.folder();
    if (this.project && this.projectFolder === folder) return this.project;
    let verified;
    try { verified = await this.checkProject(folder); }
    catch (error) {
      this.projectBlocked = true;
      this.unavailable = error.message;
      throw error;
    }
    if (verified) {
      if (folder !== this.folder()) throw new Error("Project changed. Reopen Settings.");
      this.nonGit = !verified.git;
      this.projectFolder = folder;
      return this.project = verified.root;
    }
    const git = await exec("env", ["LC_ALL=C", "git", "-C", folder, "rev-parse", "--path-format=absolute", "--git-common-dir"]);
    const common = git.stdout.replace(/\n$/, "");
    if (folder !== this.folder()) throw new Error("Project changed. Reopen Settings.");
    if (git.code !== 0 && !/not a git repository/i.test(git.stderr)) throw new Error("Cannot resolve the Git project");
    this.nonGit = git.code !== 0;
    this.project = common && git.code === 0 ? common.replace(/\/\.git$/, "") || "/" : folder;
    this.projectFolder = folder;
    return this.project;
  }
  async readSettings(root) {
    root ??= await this.projectRoot();
    const read = async (name) => {
      try {
        const text = await readTextFile(`${settingsDir()}/${name}`);
        const data = JSON.parse(text ?? "{}");
        if (!object(data) || ("projects" in data && !object(data.projects))) throw new Error();
        return { text, data };
      } catch { throw new Error(`Cannot read or parse ${name} in ${settingsDir()}`); }
    };
    const { data: config } = await read("config.json");
    const { text: stateText, data: stateFile } = await read("state.json");
    // Match orbit-dev's real paths for project aliases and folder rules. Resolve only paths, never commands.
    const aliases = table => table && !Object.hasOwn(table, root) ? Object.keys(table) : [];
    const rules = Array.isArray(config.rules) ? config.rules : [];
    const paths = [...new Set([...aliases(stateFile.projects), ...aliases(config.projects),
      ...rules.map(r => r?.prefix)].filter(validText))];
    const resolved = new Map();
    if (paths.length) {
      const r = await exec("python3", ["-I", "-c", `import json, os, sys
print(json.dumps([os.path.realpath(os.path.expanduser(p)) for p in sys.argv[1:]]))`, ...paths]);
      if (r.code !== 0) throw new Error("Cannot resolve project folders");
      const dirs = JSON.parse(r.stdout);
      paths.forEach((p, i) => resolved.set(p, dirs[i]));
      for (const rule of rules) if (resolved.has(rule?.prefix)) rule.prefix = resolved.get(rule.prefix);
    }
    const key = table => aliases(table).find(k => resolved.get(k) === root) ?? root;
    const stateKey = key(stateFile.projects), project = stateFile.projects?.[stateKey];
    const commands = config.projects?.[key(config.projects)];
    if (project !== undefined && !object(project)) throw new Error("Invalid project in state.json");
    const limit = project?.dev?.max_concurrent;
    if (limit != null && limit !== "" && !validDevLimit(limit))
      throw new Error("Invalid dev.max_concurrent in state.json. Use a positive integer or leave it empty.");
    if ("models" in config && (!object(config.models) || FULL_ENGINES.some((e) => e in config.models
        && (!Array.isArray(config.models[e]) || config.models[e].some((m) => typeof m !== "string")))))
      throw new Error("Invalid model list in config.json");
    if (("roles" in config && !object(config.roles)) || (commands !== undefined && !object(commands))
        || ("rules" in config && (!Array.isArray(config.rules) || config.rules.some((r) => !object(r) || typeof r.prefix !== "string")))
        || [config, commands, ...(config.rules || [])].some((c) => c && FULL_ENGINES.some((e) => e in c && typeof c[e] !== "string")))
      throw new Error("Invalid commands or roles in config.json");
    for (const role of ["lead", "dev"]) {
      const r = project?.[role];
      // Accept legacy engine keys (claude, codex, etc.) from earlier releases; roles() coerces to pi-bolt.
      if (config.roles && role in config.roles && !validKey(config.roles[role])) throw new Error(`Invalid roles.${role} in config.json`);
      if (r !== undefined && (!object(r) || ("engine" in r && !validKey(r.engine))
          || (role === "dev" && "engines" in r && (!Array.isArray(r.engines) || r.engines.some((key) => !validKey(key))))
          || (role === "dev" && "agents" in r && (!object(r.agents) || Object.entries(r.agents).some(([key, a]) =>
            !validKey(key) || !object(a) || ["model", "effort"].some((k) => k in a && typeof a[k] !== "string"))))
          || ["model", "effort"].some((k) => k in r && typeof r[k] !== "string")))
        throw new Error(`Invalid ${role} settings in state.json`);
    }
    // Convert this project's legacy level before merging edits so a save preserves implicit permissions.
    const lead = project?.lead;
    if (lead?.integration === "auto") {
      lead.integration = "push";
      lead.decisions = { product: true, repo_changes: true, ...(object(lead.decisions) ? lead.decisions : {}) };
    }
    return { config, stateFile, stateText, stateKey, commands };
  }
  async loadSettings() {
    // A restart and a settings notification can overlap. Publish only one complete snapshot.
    const request = this.loadingSettings = {};
    try {
      const snapshot = await this.readSettings();
      if (this.part === "main" || this.part === "settings") await refreshInstall();
      if (this.part === "main") await this.prepareLead(snapshot);
      if (request !== this.loadingSettings) return false;
      Object.assign(this, snapshot);
      if (this.live) {
        this.live.reducedMotion = snapshot.config.reduced_motion === true;
      }
      this.settingsError = null;
      return true;
    } catch (e) {
      if (request !== this.loadingSettings) return false;
      modFault(this.project, "settings", e);
      this.settingsError = `Lead paused. ${e.message}`;
      this.restartPending = null;
      return false;
    } finally { if (request === this.loadingSettings) this.loadingSettings = null; }
  }
  agentSettings(key, dev, resolved, savedEngine = dev.engine) {
    const saved = Object.hasOwn(dev.agents || {}, key) ? dev.agents[key] : null;
    const legacy = !savedEngine || savedEngine === key ? dev : null;
    const values = saved ?? { ...resolved, ...legacy };
    return { model: values.model ?? "", effort: values.effort ?? "" };
  }
  roles(snapshot = this) {
    const saved = snapshot.stateFile.projects?.[snapshot.stateKey] || {};
    const legacyLead = saved.lead?.engine && saved.lead.engine !== "pi-bolt";
    const lead = { model: "", effort: "", ...saved.lead, engine: "pi-bolt",
      ...(legacyLead ? { model: "", effort: "" } : null) };
    if (!INTEGRATIONS.some(i => i.value === lead.integration)) lead.integration = "ask";
    const savedDevEngine = saved.dev?.engine;
    const dev = { ...saved.dev, engine: "pi-bolt" };
    if (!dev.max_concurrent) delete dev.max_concurrent;
    const agents = new Map([["pi-bolt", null]]);
    for (const row of this.engines || []) agents.set(row.key, row.settings);
    dev.agents = Object.fromEntries([...agents].map(([key, resolved]) => [key, this.agentSettings(key, dev, resolved, savedDevEngine)]));
    Object.assign(dev, { model: "", effort: "" }, dev.agents[dev.engine]);
    return { lead, dev };
  }
  mergeAgents(next, before, now, edit) {
    const swap = this.part === "main";
    for (const [key, base] of Object.entries(before.agents)) {
      const target = swap ? (key === edit.engine ? edit : base) : edit.agents[key];
      const saved = Object.hasOwn(next.agents || {}, key) ? next.agents[key] : null;
      // Seed the original default even when the first save also changes it. A new default
      // needs its own entry too, so it cannot inherit another engine's legacy fields.
      const seed = !saved && (key === before.engine || key === edit.engine);
      const changed = Object.keys(base).filter(k => target[k] !== base[k]);
      if (!seed && !changed.length) continue;
      const current = now.agents[key];
      if (!current) throw new Error("Dev engines changed elsewhere. Reopen Settings.");
      const agent = { ...(saved || current) };
      for (const k of changed) {
        if (current[k] !== base[k] && current[k] !== target[k])
          throw new Error(`dev.agents.${key}.${k} changed elsewhere. Reopen Settings.`);
        agent[k] = target[k];
      }
      next.agents = { ...next.agents, [key]: agent };
    }
  }
  async saveRoles(roles, original = this.draftBase || this.roles()) {
    // The bar edits only the chosen lead settings. Skip dev defaults and legacy agent migration.
    const barEdit = !roles.dev;
    const folder = this.folder();
    const latest = await this.readSettings(), current = this.roles(latest);
    const { stateFile, stateText, stateKey } = latest;
    const project = { ...stateFile.projects?.[stateKey] };
    if (this.part === "settings" && this.tagDraft !== this.tagBase) {
      const currentTag = projectTag(latest);
      if (currentTag !== this.tagBase && currentTag !== this.tagDraft)
        throw new Error("Project tag changed elsewhere. Reopen Settings.");
      if (this.tagDraft === "none") delete project.tag;
      else project.tag = this.tagDraft;
    }
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    for (const name of Object.keys(roles)) {
      const before = original[name], now = current[name], edit = roles[name];
      const next = { ...project[name] };
      if (next.engine && next.engine !== "pi-bolt") {
        next.engine = "pi-bolt";
        delete next.model;
        delete next.effort;
        if (name === "dev") next.engines = ["pi-bolt"];
      }
      const fields = barEdit ? Object.keys(edit)
        : name === "dev" ? ["engine"] : ["engine", "model", "effort"];
      if (name === "lead" && this.part === "settings") fields.push("integration", "watch", "follow_ci");
      const devSettings = name === "dev" && this.part === "settings";
      if (devSettings) fields.push("engines", "max_concurrent");
      for (const k of fields) {
        if (k === "decisions") {
          // A checkbox edits one key. Presets set every known key.
          const decisions = object(now.decisions) ? { ...now.decisions } : {};
          for (const [key, value] of Object.entries(edit.decisions)) {
            const enabled = decisionEnabled(now, key);
            if (enabled !== decisionEnabled(before, key) && enabled !== value)
              throw new Error(`lead.decisions.${key} changed elsewhere. Reopen Decisions.`);
            decisions[key] = value;
          }
          next.decisions = decisions;
          continue;
        }
        // The default grants permission too. Save it with the first list, even when inherited from config.
        const saveDefault = devSettings && k === "engine" && edit.engines && !same(edit.engines, before.engines);
        const changed = saveDefault || !same(edit[k], before[k]);
        // A model or effort selected for one engine must never migrate to another on merge.
        const paired = ["model", "effort"].includes(k);
        if (!changed && !(paired && edit.engine !== before.engine)) continue;
        if ((paired && now.engine !== before.engine && now.engine !== edit.engine)
            || (!same(now[k], before[k]) && !same(now[k], edit[k])))
          throw new Error(`${name}.${k} changed elsewhere. Reopen Settings.`);
        next[k] = edit[k];
      }
      if (name === "dev") this.mergeAgents(next, before, now, edit);
      if (Object.keys(next).length) project[name] = next;
    }
    const next = { ...stateFile, projects: { ...stateFile.projects, [stateKey]: project } };
    const dir = settingsDir(), text = JSON.stringify(next, null, 2) + "\n";
    await exec("mkdir", ["-p", dir]);
    if (folder !== this.folder()) throw new Error("Project changed. Try again.");
    await writeTextFile(`${dir}/state.json`, text, stateText);
    // Both Settings and the bar save here. Compare the net change across quick edits.
    const data = live.get(this.spaceId);
    if (data?.folder === folder && project.lead) {
      const before = data.recheck?.before || current.lead, after = project.lead;
      const rank = lead => INTEGRATIONS.findIndex(i => i.value === (lead.integration || "ask"));
      const raised = rank(after) > rank(before)
        || LEAD_DECISIONS.some(({ key }) => !decisionEnabled(before, key) && decisionEnabled(after, key));
      data.recheck = raised ? { before, due: Date.now() + 800 } : null;
    }
    const rev = Math.max(Date.now(), (shared("orbit.settings.rev") || 0) + 1);
    if (folder === this.folder()) {
      if (barEdit) Object.assign(this, { stateKey, stateFile: next, stateText: text });
      else {
        Object.assign(this, latest, { stateFile: next, stateText: text, leadBase: null });
        // Avoid a second reload from our own revision during Ctrl-C.
        if (this.part === "main" && this.leadOf(this.inTab()) && !this.restarting) this.settingsRev = rev;
      }
    }
    setShared("orbit.settings.rev", rev);
  }
  async prepareLead(snapshot) {
    // Use the bundled dev resolver for both launches. Only the resolved command enters the view.
    const result = await exec("python3", ["-I", "-c", `import json, os, runpy, sys
root, *tools = sys.argv[1:]
missing = [os.path.basename(t) for t in tools if not os.path.isfile(t) or not os.access(t, os.R_OK)]
dev = runpy.run_path(tools[0])
words = dev["base_command"]("pi-bolt", root)
print(json.dumps([words, missing, os.environ.get("SHELL") or "bash"]))
`, this.project, ...[...leadTools, "orbit-status"].map(toolPath)])
      .catch(() => { throw new Error("Cannot run python3 to prepare the lead"); });
    if (result.code !== 0) throw new Error("Cannot parse the pi-bolt command. Check config.json and ORBIT_PI_BOLT.");
    const [words, missing, shell] = JSON.parse(result.stdout);
    snapshot.leadShellName = base(shell || "bash");
    snapshot.toolError = missing.length ? `Missing ${missing.join(", ")} in ${modDir()}/bin` : null;
    const prefix = ["env"];
    if (appHome() !== `${home()}/.config/herdr-app`) prefix.push(`HERDR_APP_HOME=${appHome()}`);
    snapshot.leadBase = { prefix, argv: words, path: null };
  }
  // Keep requests in this dialog only. One Pi-Bolt catalog serves both roles.
  syncModelChoices(cx, draft) {
    if (!cx || this.catalogs?.get("pi-bolt")) return;
    modelDefaults(cx, true);
    const entry = { loading: true, models: [], efforts: [] };
    this.catalogs.set("pi-bolt", entry);
    cx.spawn(async cx => {
      try {
        const args = ["models", "--engine", "pi-bolt", "--json", "--details", "--refresh"];
        const r = await tool("orbit-status", args, 5000);
        const data = r.code === 0 && JSON.parse(r.stdout);
        if (!Array.isArray(data?.models)) throw new Error();
        entry.models = data.models.filter(m => validText(m?.id));
        for (const m of entry.models) if (Array.isArray(m.efforts)) m.efforts = [...new Set(m.efforts.filter(validText))];
        entry.source = data.source;
        entry.effortFallback = data.effort_fallback === true;
        entry.efforts = Array.isArray(data.efforts) ? [...new Set(data.efforts.filter(validText))] : [];
      } catch { entry.failed = true; }
      entry.loading = false;
      cx.notify();
    });
  }
  modelSelect(t, role, picker, defaults, pinned) {
    const choices = [{ value: "", label: defaultChoice(defaults.model), tip: "Use the engine default" }];
    for (const value of picker.ids) {
      const m = picker.rows.get(value);
      const label = validText(m?.label) ? m.label : value;
      const tip = m?.variants ? m.efforts.join(" · ") : m?.target || value;
      choices.push({ value, label: m?.target ? `${value} · ${label}` : label,
        tip: pinned.includes(value) ? `${tip} · config.json` : tip });
    }
    return this.settingsSelect(t, role, "model", { model: picker.current }, choices, picker.chooseModel);
  }
  leadCommand({ lead }, resume, stamp = true) {
    const { prefix, argv } = this.leadBase;
    const prompt = this.prompts?.[lead.engine];
    const freshId = uuid();
    const flags = (sessionFlag, sessionValue) => {
      let out = [...argv];
      out = dropOption(out, ["--session", "--session-id", "--append-system-prompt"]);
      if (lead.model) out = dropOption(out, ["--model"]);
      if (lead.effort) out = dropOption(out, ["--thinking"]);
      if (!out.includes("--herdr-pi")) out.push("--herdr-pi");
      if (lead.model) out.push("--model", lead.model);
      if (lead.effort) out.push("--thinking", lead.effort);
      out.push(sessionFlag, sessionValue);
      if (prompt) out.push("--append-system-prompt", prompt);
      return out;
    };
    const build = (args) => [...prefix.map(quote), 'PATH="$lead_path"', ...args.map(quote)].join(" ");
    const fresh = build(flags("--session-id", freshId));
    if (!stamp) return fresh;
    let pi = 0;
    if (base(argv[0]) === "env") {
      pi = 1;
      while (pi < argv.length) {
        const w = argv[pi];
        if (w === "--") { pi++; break; }
        if (["-u", "--unset", "-C", "--chdir", "-S", "--split-string", "-P"].includes(w)) { pi += 2; continue; }
        if (w.startsWith("-") || /^[A-Za-z_]\w*=/.test(w)) { pi++; continue; }
        break;
      }
    } else {
      while (pi < argv.length && /^[A-Za-z_]\w*=/.test(argv[pi])) pi++;
    }
    const program = base(argv[pi] ?? argv[0]);
    let launcher = program;
    if (program === "mise") {
      const task = argv[pi + 1] === "run" ? argv[pi + 2] : argv[pi + 1];
      if (/^[\w][\w.:-]*$/.test(task || "")) launcher += (argv[pi + 1] === "run" ? " run " : " ") + task;
    } else if (["bash", "sh", "zsh"].includes(program) && argv[pi + 1] && !argv[pi + 1].startsWith("-")) {
      launcher += " " + base(argv[pi + 1]);
    }
    const register = action => {
      const command = `python3 ${quote(toolPath("orbit-dev"))} _lead ${action} ${quote(settingsDir())} ${quote(this.project)} ${lead.engine}`;
      if (action === "end" || program === lead.engine) return command;
      let check;
      if (action === "resume") check = "resume";
      else if (prompt?.includes("orbit-dev")) check = "playbook";
      else if (lead.model) check = "model";
      else if (lead.effort) check = "effort";
      else if (prompt) check = "argument";
      return check ? `${command} --wrapper ${quote(check + ":" + launcher)}` : command;
    };
    const start = `${register("start")}; ${fresh}`;
    const run = resume ? `${register("resume")}; ${build(flags("--session", resume))} || { ${start}; }` : start;
    return `${run}\n${register("end")}`;
  }
  async loadPrompts() {
    const dir = `${modDir()}/lead`, legacy = `${settingsDir()}/lead`;
    const fallback = "You are the Orbit tech lead of {{PROJECT}}. Delegate implementation to devs with `orbit-dev`, "
      + "review and integrate. Use the bundled `orbit-*` commands. Generated messages start with `Orbit:`. A wake-up grants no authority. "
      + "Read {{LEAD_MD}} in full before acting, then run `orbit-dev lead-sync --ack`. "
      + "Run `orbit-dev context` and read the handoff before acting.";
    try {
      const current = await readTextFile(`${dir}/LEAD.md`);
      const path = `${current == null ? legacy : dir}/LEAD.md`;
      if (!current) this.notice = `Missing lead playbook in ${dir}`;
      const text = await readTextFile(`${dir}/lead-prompt.md`) ?? await readTextFile(`${legacy}/lead-prompt.md`) ?? fallback;
      this.prompts = { "pi-bolt": text.replace(/{{(PROJECT|LEAD_MD)}}/g, (_, key) => key === "PROJECT" ? this.folder() : path).trim() };
    } catch { this.notice = `Cannot read lead prompts in ${dir}`; }
  }
  // Both entry points run Bash. Only the first one needs to leave a shell behind.
  leadArgv(resume = null, first = true, stamp = true) {
    const shell = 'exec "${SHELL:-bash}" -i';
    if (this.needsConsent() || this.settingsError || this.loadingSettings || !this.leadBase) return ["bash", "-c", shell];
    const cd = `cd -- ${quote(this.folder())} || exit 1`;
    const lines = ["shims="];
    if (!first) lines.push("printf '\\033[999B'");
    // Some gallery copies lose executable bits. Provide short-lived launchers for those tools only.
    const bin = `${modDir()}/bin`;
    lines.push(`lead_path=${quote(bin)}:${this.leadBase.path == null ? '"$PATH"' : quote(this.leadBase.path)}`);
    for (const name of leadTools) {
      const path = quote(toolPath(name));
      lines.push(`if [[ -f ${path} && ! -x ${path} ]]; then`,
        '  if [[ -z ${shims:-} ]]; then',
        '    shims=$(mktemp -d) || exit 1',
        '    trap \'rm -f -- "$shims"/orbit-*; rmdir -- "$shims"\' EXIT',
        '    lead_path="$shims:$lead_path"', '  fi',
        `  printf '%s\\n' '#!/bin/sh' ${quote(`exec ${interpreter(name)} ${path} "$@"`)} > "$shims/${name}" && chmod 700 "$shims/${name}" || exit 1`, "fi");
    }
    if (first) {
      const leadEnvLoaderPy = [
        "import json,os,re,shlex,signal,subprocess,sys,uuid",
        "lead_path=sys.argv[1];prefix=int(sys.argv[2]);sh=os.environ.get('SHELL','').strip()",
        "if os.environ.get('ORBIT_NO_SHELL_ENV')=='1' or not sh or not os.path.isabs(sh) or not os.access(sh,os.X_OK) or os.path.basename(sh) in ('nologin','false','true'):sys.exit(0)",
        "tok=uuid.uuid4().hex;st=f'__ORBIT_ENV_{tok}_START__';en=f'__ORBIT_ENV_{tok}_END__'",
        "probe=f'import json,os,sys;sys.stdout.write({st!r}+json.dumps(dict(os.environ))+{en!r})'",
        "cmd=f'{shlex.quote(sys.executable)} -c {shlex.quote(probe)}'",
        "try:p=subprocess.Popen([sh,'-ilc',cmd],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,errors='replace',start_new_session=True)",
        "except OSError:sys.exit(0)",
        "try:out,_=p.communicate(timeout=3.0)",
        "except subprocess.TimeoutExpired:",
        "  try:os.killpg(p.pid,signal.SIGKILL)",
        "  except OSError:p.kill()",
        "  try:p.communicate(timeout=1.0)",
        "  except subprocess.TimeoutExpired:pass",
        "  sys.exit(0)",
        "except OSError:sys.exit(0)",
        "si=out.find(st);ei=out.find(en,si+len(st)) if si>=0 else -1",
        "if p.returncode!=0 or si<0 or ei<0:sys.exit(0)",
        "try:d=json.loads(out[si+len(st):ei])",
        "except Exception:sys.exit(0)",
        "if not isinstance(d,dict):sys.exit(0)",
        "skip={'PWD','OLDPWD','SHLVL','_','TERM','COLORTERM','TERM_PROGRAM','TERM_PROGRAM_VERSION','SHELL','USER','LOGNAME','HOME','TMPDIR','HERDR_APP_HOME','HC_TERMINAL_ID','HC_SCOPE','HC_SESSION'}",
        "pref=('ORBIT_','HC_','PI_SAWTOOTH_');sysp={'/usr/bin','/bin','/usr/sbin','/sbin'}",
        "for k,v in d.items():",
        "  if isinstance(k,str) and isinstance(v,str) and '\\0' not in v and k!='PATH' and k not in os.environ and k not in skip and not k.startswith(pref) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',k):print(f'export {k}={shlex.quote(v)}')",
        "sp=d.get('PATH','')",
        "if isinstance(sp,str) and sp:",
        "  op=[x for x in lead_path.split(os.pathsep) if x];seen=set(op);np=[x for x in sp.split(os.pathsep) if x and x not in seen and not seen.add(x)]",
        "  if np:",
        "    at=next((i for i in range(min(prefix,len(op)),len(op)) if op[i] in sysp),len(op))",
        "    print(f'lead_path={shlex.quote(os.pathsep.join(op[:at]+np+op[at:]))}')",
      ].join("\n");
      lines.push("lead_prefix=1; [[ -n ${shims:-} ]] && lead_prefix=2");
      lines.push(`lead_env=$(python3 -c ${quote(leadEnvLoaderPy)} "$lead_path" "$lead_prefix" 2>/dev/null) && [[ -n $lead_env ]] && eval "$lead_env"`);
    }
    lines.push(this.leadCommand(this.roles(), resume, stamp));
    const script = lines.join("\n");
    return ["bash", "-c", `${cd}\n${first ? `(\n${script}\n)\n${shell}` : script}`];
  }

  initMenus(cx) {
    this.catalogs = new Map();
    this.menus = {};
    for (const id of ["s-lead-model", "s-dev-model"]) {
      this.menus[id] = { trigger: cx.focus_handle(), list: cx.focus_handle(), scroll: ScrollHandle.new() };
    }
  }

  // ── Launcher copy: open (or show) the real tab of the shown space, then close itself ──
  captureLauncher() {
    const all = spaces();
    if (all.some((s) => s.active && s.machine)) { this.unavailable = localOnly; return null; }
    const sole = new Map(), candidates = [];
    for (const p of panes()) sole.set(p.tab, sole.has(p.tab) ? null : p);
    for (const sp of all) {
      if (sp.machine) continue;
      const bar = live.get(sp.id)?.bar;
      for (const tab of sp.tabs || []) {
        const p = sole.get(tab.id);
        // A split or otherwise ineligible tab must not become a launcher during a retry.
        if (tab.id === bar?.tab || tab.panes > 1 || p === null || (p && (p.mod !== MOD || p.name || isBoard(p, tab)))) {
          this.excludedTabs.add(tab.id);
          continue;
        }
        if (p?.pane) candidates.push({ space: sp.id, tab: tab.id, pane: p.pane });
      }
    }
    // Tab mods have no props().pane and focus can stay on the previous terminal.
    if (!candidates.length) return null;
    const f = this.launcherFocus;
    const id = candidates.length === 1 ? candidates[0]
      : candidates.find((id) => id.tab === f?.tab && id.pane === f.pane);
    if (!id || this.excludedTabs.has(id.tab)) { this.lost = true; return null; }
    return id;
  }
  launch(cx, attempt = 1) {
    // Herdr can publish the new tab and pane after init. Wait up to 3 s for both.
    if (this.lost || this.unavailable) return;
    this.launcher ??= this.captureLauncher();
    if (!this.launcher && !this.lost && !this.unavailable && attempt < 12) {
      cx.timer.after(250, (cx) => this.launch(cx, attempt + 1));
      return;
    }
    const id = this.launcher;
    if (id) launchers.add(this.launcherPane = id.pane);
    const current = () => {
      const sp = spaces().find((s) => s.id === id?.space);
      if (sp?.machine) { this.unavailable = localOnly; return null; }
      const tab = sp?.tabs?.find((t) => t.id === id.tab);
      if (!tab || tab.panes > 1 || live.get(sp.id)?.bar?.tab === id.tab) return null;
      const ps = panes().filter((p) => p.tab === id.tab);
      return ps.length === 1 && ps[0].pane === id.pane && ps[0].mod === MOD && !ps[0].name && !isBoard(ps[0], tab) ? sp : null;
    };
    const sp = id && current();
    if (!sp) { this.lost = true; cx.notify(); return; }
    const other = this.barIn(sp, id.tab);
    // barIn's fallback can also match a second launcher on its own.
    if (other && (live.get(sp.id)?.bar || panes().some((p) => p.tab === other.tab && p.pane !== other.pane)))
      run("tab.select", { id: other.tab });
    else {
      const from = this.launcherFrom, folder = from?.cwd && (!from.space || from.space === sp.id) ? from.cwd : norm(sp.folder);
      // Herdr keys localStorage by serialized props. Match the key order it restores after a reboot.
      run("tab.new", { space: sp.id, mod: MOD, name: TAB_NAME, props: { folder, space: sp.id } });
    }
    if (current()) run("tab.close", { id: id.tab });
  }

  // ── Where this copy lives ──
  space() {
    const P = props() || {}, all = spaces();
    const s = all.find((s) => s.id === (this.spaceId || P.space));
    if (!s || s.machine) return null;
    // Restored remote props can still carry the machine-local id. Never resolve those by folder.
    if (all.some((r) => r.machine && r.id === `${r.machine}/${s.id}`
      && r.tabs?.some((t) => panes().some((p) => p.tab === t.id && p.mod === MOD)))) return null;
    return s;
  }
  panelFolder() {
    return live.get(this.spaceId)?.folder || norm((props() || {}).folder || this.space()?.folder || home());
  }
  folder() {
    // Keep an open dialog, editor or in-flight Files refresh bound to its original target.
    if (this.part === "settings" || this.part === "away" || this.part === "editor") return norm(props().folder);
    return this.filesFolder || this.panelFolder();
  }
  needsConsent() { return this.nonGit && this.allowedFolder !== this.folder(); }
  leadFolder(term) {
    const label = term?.labels?.[PROJECT];
    const root = typeof label === "string" && label.startsWith("/") && !label.includes("\0") ? norm(label) : "";
    return root && root !== this.spaceRoot ? root : this.spaceFolder;
  }
  followProject(cx) {
    const id = this.owned.lead;
    if (!id || this.launching || this.restarting?.stopping) return false;
    const address = id.terminal || this.leadOf(this.inTab())?.terminal;
    const term = terminals().find((t) => t.address === address);
    const folder = this.leadFolder(term);
    // A project label can select a folder only after the pane passes normal ownership checks.
    if (folder === this.live.folder || !this.leadOf(this.inTab())) return false;
    if (this.restartPending || this.restarting) {
      this.restartPending = null;
      if (this.restarting) this.restarting.cancelled = true;
      this.notice = "Restart cancelled. The lead changed projects.";
    }
    this.live.newTicketFolder = null;
    this.live.away = this.live.awayTarget = this.awayStamp = null;
    this.awayPending = this.returnPending = false;
    this.nextAway = 0;
    this.live.folder = folder;
    this.leadViewRoot = null;
    this.live.brief = this.live.message = this.live.viewRequest = this.live.recheck = null;
    this.openBarMenu = null;
    this.live.batch = null;
    this.live.review = {};
    this.project = this.leadBase = this.prompts = null;
    this.filesSeen = this.feedSeen = this.feedHeadSeen = this.pick = this.ticketIdleSince = null;
    this.ready = false;
    redraw();
    cx.spawn(async (cx) => {
      await this.loadSettings();
      if (this.projectBlocked) { cx.notify(); return; }
      this.refreshIssues(cx, true);
      await this.loadPrompts();
      this.ready = true;
      cx.notify();
    });
    return true;
  }
  syncFiles(cx) {
    const folder = this.panelFolder(), files = this.sub;
    if (folder === this.filesFolder || files.closed || files.loading) return;
    // Finish any open ticket edit against the project where it began.
    if (files.tickets?.form || files.tickets?.saving) return;
    this.filesFolder = folder;
    files.cancelWatch();
    files.tickets = files.stats = files.mainPath = files.reviewBranch = null;
    files.local = false;
    files.error = null;
    files.worktrees = [];
    files.loadView();
    files.refresh(cx);
    cx.notify();
  }
  barIn(s, except) {
    const tabs = new Map(s.tabs.map((t) => [t.id, t]));
    const bar = live.get(s.id)?.bar;
    const matches = panes().filter((p) => p.mod === MOD && p.tab !== except && tabs.has(p.tab) && !launchers.has(p.pane)
      && !isHead(p) && !Object.values(OLD_HEAD).flat().includes(p.name) && !isFiles(p) && !isBoard(p, tabs.get(p.tab)));
    if (bar) return matches.find((p) => p.pane === bar.pane && p.tab === bar.tab);
    return matches.length === 1 ? matches[0] : null;
  }
  mine() {
    const s = !this.closed && this.space();
    if (!s || (this.live && live.get(s.id) !== this.live)) return null;
    // A bar whose pane has gone (closed launcher, closed pane) is forgotten, so the tab's own pane is found again.
    if (this.live?.bar && !panes().some((p) => p.pane === this.live.bar.pane)) this.live.bar = null;
    const bar = this.barIn(s);
    if (bar && this.live && !this.live.bar) this.live.bar = { tab: bar.tab, pane: bar.pane };
    return bar;
  }
  inTab() {
    const bar = this.mine();
    return bar ? panes().filter((p) => p.tab === bar.tab) : [];
  }
  onScreen() {
    if (window()?.visible === false) return false;
    const me = this.mine();
    return Boolean(me) && spaces().find((x) => x.active)?.tabs?.find((x) => x.active)?.id === me.tab;
  }
  legacyLead(argv) {
    // Pi-Bolt leads are only adopted through their own split marker.
    return false;
  }
  adoptLegacy(tab, all) {
    const candidates = { lead: [], feed: [] };
    let incomplete = !this.ready || this.loadingSettings; // A configured wrapper may still be loading.
    for (const p of tab) {
      if (p.tab !== this.live.bar.tab || !p.terminal || p.mod) continue;
      const t = all.find((t) => t.address === p.terminal);
      if (!t || (localTerminal(t) && !Number.isFinite(t.created_ms))) { incomplete = true; continue; }
      if (!localTerminal(t) || t.labels?.[ROLE] === "dev") continue;
      const argv = Array.isArray(t.argv) ? t.argv : [];
      if (Object.values(this.owned).some((id) => id?.pane === p.pane || id?.terminal === p.terminal
        || (id?.marker && argv.includes(id.marker)))) continue;
      // A restored tab can have a fresh store. A title alone never identifies a terminal.
      const marker = t.labels?.[MARKER];
      const labelled = typeof marker === "string" && marker.match(/^orbit-(lead|feed)-.+$/)?.[1];
      if (labelled && t.labels["herdr.tab"] && t.labels["herdr.tab"] !== p.tab) { incomplete = true; continue; }
      const feed = sameArgv(argv, FEED_ARGV);
      const slot = labelled || (feed ? "feed" : "lead");
      if (this.owned[slot] || (!labelled && !feed && !this.legacyLead(argv))) continue;
      candidates[slot].push({ tab: p.tab, pane: p.pane, terminal: p.terminal, created: t.created_ms,
        marker: labelled ? marker : null });
    }
    // A partial terminal snapshot cannot establish uniqueness. Retry on the next lookup.
    const ambiguous = [];
    let adopted = false;
    for (const [slot, matches] of Object.entries(candidates)) {
      if (matches.length > 1) {
        ambiguous.push(`${slot} (${matches.map((p) => p.pane).join(", ")})`);
      } else if (matches.length === 1 && !incomplete) {
        this.owned[slot] = matches[0];
        adopted = true;
      }
    }
    if (adopted) localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
    if (this.legacyIssue && this.notice === this.legacyIssue) this.notice = null;
    this.legacyIssue = ambiguous.length ? `Unverified panes. Ambiguous ${ambiguous.join(" and ")}.`
      : incomplete ? "Unverified panes. Waiting for settings and terminal data." : null;
    if (this.legacyIssue) this.notice = this.legacyIssue;
  }
  ownedPane(tab, slot) {
    if (!this.owned || !tab.length || tab[0].tab !== this.live?.bar?.tab) return;
    const all = terminals();
    if (!this.owned[slot] && !this.building) this.adoptLegacy(tab, all);
    const id = this.owned[slot];
    if (!id || id.tab !== tab[0].tab) return;
    const matches = tab.filter((p) => {
      if (p.tab !== id.tab || !p.terminal || (id.pane && (p.pane !== id.pane || p.terminal !== id.terminal))) return false;
      const t = all.find((t) => t.address === p.terminal);
      // A label only confirms a pinned identity: it never claims a new split.
      const labelled = id.pane && Number.isFinite(id.created) && t?.labels?.[MARKER] === id.marker;
      return localTerminal(t) && (!id.pane || t.created_ms === id.created)
        && (id.marker === null ? id.pane && Number.isFinite(id.created)
          : (Array.isArray(t.argv) && t.argv.includes(id.marker)) || labelled);
    });
    if (matches.length !== 1) return;
    const pane = matches[0];
    if (!id.pane) {
      // Only a split with our own marker can claim an id, even if a user split landed first.
      Object.assign(id, { pane: pane.pane, terminal: pane.terminal,
        created: all.find((t) => t.address === pane.terminal).created_ms });
      localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
    }
    return pane;
  }
  leadOf(tab) { return this.ownedPane(tab, "lead"); }
  feedOf(tab) { return this.ownedPane(tab, "feed"); }
  // Copy each owned split's marker from argv to a core label while argv still proves it, so it survives a core restart.
  labelPanes(cx, tab) {
    const all = terminals();
    for (const slot of ["lead", "feed"]) {
      const id = this.owned[slot], pane = this.ownedPane(tab, slot);
      const t = pane && id?.marker && all.find((t) => t.address === pane.terminal);
      if (!t || t.labels?.[MARKER] === id.marker || !Array.isArray(t.argv) || !t.argv.includes(id.marker)) continue;
      if (slot === "feed" && !feedLabels(t, id.tab, id.marker)) continue;
      const key = `${t.address} ${id.marker}`;
      if ((this.labelling ??= new Set()).has(key)) continue;
      this.labelling.add(key);
      cx.spawn(async () => {
        try {
          if ((await exec("hc", ["label", t.address, `${MARKER}=${id.marker}`], { timeout: 2000 })).code === 0) return;
        } catch {}
        this.labelling.delete(key); // retried on the next repair check
      });
    }
  }
  // Resume once per relaunched shell. The original launcher's shell (marker still in argv) waits for Start lead.
  recoverLead(cx) {
    if (this.needsConsent() || this.recovering || this.launching || this.restarting || this.restartPending || this.building || !this.onScreen()) return;
    const id = this.owned.lead, pane = this.currentLead(id);
    const term = pane && id.marker && terminals().find((t) => t.address === pane.terminal);
    if (!term || !Array.isArray(term.argv) || term.argv.includes(id.marker) || !this.paneShell(pane)) return;
    this.recovering = true;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("hc", ["get", id.terminal, "--json"], { timeout: 500 });
        const pid = r.code === 0 ? JSON.parse(r.stdout)?.pid : null;
        if (!Number.isSafeInteger(pid) || id.recovered === pid || id !== this.owned.lead || this.launching || this.restarting) return;
        // Recorded before trying: a failed start leaves its notice and Start lead, and is never retried on its own.
        id.recovered = pid;
        localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
        this.startInShell(id, true, cx);
      } catch {} finally { this.recovering = false; }
    });
  }
  // The feed's own terminal must stay alive even when it has nothing to show.
  recoverFeed(cx) {
    const id = this.owned.feed;
    if (!id?.marker || this.recoveringFeed || !this.paneShell(this.feedOf(this.inTab()))) return;
    const term = terminals().find((t) => t.address === id.terminal);
    if (term?.labels?.[MARKER] !== id.marker || !this.shellArgv(term.argv) || (id.recovered && id.recovered === term.pid)) return;
    this.recoveringFeed = true;
    cx.spawn(async () => {
      try {
        const r = await exec("hc", ["get", id.terminal, "--json"], { timeout: 500 });
        const current = r.code === 0 && JSON.parse(r.stdout);
        if (!this.verifiedShell(id, current) || current.labels?.[MARKER] !== id.marker || !this.shellArgv(current.argv)
            || current.pid === id.recovered || id !== this.owned.feed || this.building || !this.onScreen()
            || !this.paneShell(this.feedOf(this.inTab()))) return;
        id.recovered = current.pid;
        localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
        // Send one line, clearing the login prompt and echoed command from inside the new Bash.
        const idle = `printf "\\033[2J\\033[H"; ${feedCommand(this)}`;
        await hcSend(id.terminal, `exec bash -c ${quote(idle)}`);
      } catch {} finally { this.recoveringFeed = false; }
    });
  }
  // Only retire known launchers. A pinned label alone can also belong to a recovered login shell.
  staleFeed(id, term) {
    if (!localTerminal(term) || term.address !== id.terminal || !Number.isFinite(id.created)
        || term.created_ms !== id.created || !feedLabels(term, id.tab, id.marker)) return false;
    if (id.marker === null) return sameArgv(term.argv, FEED_ARGV);
    const command = term.argv?.[2];
    if (!/^orbit-feed-.+$/.test(id.marker) || typeof command !== "string"
        || !sameArgv(term.argv, ["bash", "-c", command, id.marker])) return false;
    if (command === FEED_ARGV[2]) return true;
    if (command === feedCommand(this)) return false;
    // Keep the exact script we launched for future wrapper changes. For the original unversioned
    // monitor or an adopted pane, reconstruct the complete command including this tab and root.
    const revision = command.match(/ # orbit-activity-([a-f0-9]{1,8})$/)?.[1] || null;
    return command === feedCommand(this, revision) || command === feedCommand(this, revision, "idle")
      || (revision !== null && command === id.monitor);
  }
  upgradeFeed(cx) {
    const id = this.owned.feed;
    if (!id?.pane || !this.activityRevision || this.upgradingFeed || this.failedUpgrade === id) return;
    const old = terminals().find(t => t.address === id.terminal);
    if (!this.staleFeed(id, old)) return;
    const eligible = () => {
      if (!this.ready || this.building || this.restarting || this.restartPending || this.launching
          || this.recovering || this.recoveringFeed || this.exiting || id !== this.owned.feed || !this.onScreen()) return;
      const tab = this.inTab(), pane = this.feedOf(tab), lead = this.leadOf(tab);
      if (!pane || pane.mod || !lead || lead.pane === id.pane || lead.terminal === id.terminal
          || !this.headOf(tab, "feed") || tab.some(p => p.zoomed)) return;
      const term = terminals().find(t => t.address === id.terminal);
      return this.staleFeed(id, term) && sameArgv(term.argv, old.argv);
    };
    if (!eligible()) return;
    const marker = id.upgrade || splitMarker("feed");
    const argv = ["bash", "-c", feedCommand(this), marker];
    const replacement = () => {
      const matches = terminals().filter(t => localTerminal(t) && sameArgv(t.argv, argv));
      const t = matches[0];
      if (matches.length !== 1 || !Number.isFinite(t.created_ms) || !feedLabels(t, id.tab, marker)
          || t.address === id.terminal || t.address === this.owned.lead?.terminal) return;
      const pane = this.inTab().find(p => !p.mod && p.terminal === t.address);
      // OSC 7501 state=clear leaves reported true. A new split with no report yet must wait.
      const cleared = t.reported === true && t.status === null && !t.report && !pane?.app;
      if (pane && pane.pane !== id.pane && (cleared || (t.report?.app || pane.app) === "orbit"))
        return { tab: id.tab, marker, monitor: argv[2], pane: pane.pane, terminal: t.address, created: t.created_ms };
    };
    // A split may be published late, even after a reload. Never issue it twice for this identity.
    if (id.upgrade && !replacement()) return;
    this.upgradingFeed = true;
    cx.spawn(async (cx) => {
      const verified = async () => {
        const r = await exec("hc", ["get", id.terminal, "--json"], { timeout: 500 });
        const t = r.code === 0 && JSON.parse(r.stdout);
        return this.staleFeed(id, t) && sameArgv(t.argv, old.argv)
          && Number.isSafeInteger(t.pid) && t.pid > 0 && (old.pid == null || old.pid === t.pid)
          && t.foreground?.pid === t.pid && sameArgv(t.foreground.argv, t.argv)
          && (t.status === null || t.status?.app === "orbit");
      };
      try {
        if (!id.upgrade) {
          if (!await verified()) { this.failedUpgrade = id; return; }
          if (!eligible()) return;
          id.upgrade = marker;
          localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
          // Split within the old pane, so removing that pane leaves its neighbours and borders intact.
          const was = focused()?.pane;
          run("pane.split", { pane: id.pane, direction: "right", argv });
          // Herdr focuses the split before publishing its terminal. Wait at most one repair interval.
          let fresh;
          for (let i = 0; i < 15 && !fresh; i++) {
            await cx.sleep(100);
            fresh = replacement();
          }
          if (!fresh || !eligible()) return;
          if (was && was !== id.pane && focused()?.pane === fresh.pane && this.inTab().some(p => p.pane === was))
            run("pane.focus", { pane: was });
        }
        if (!await verified()) { this.failedUpgrade = id; return; }
        const fresh = replacement();
        if (!fresh || !eligible()) return;
        this.owned.feed = fresh;
        localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
        run("pane.close", { pane: id.pane });
        // Keep the existing size. syncFeed will restore the selected dev and title on its next turn.
        if (this.feedPane === id.pane) {
          this.feedPane = fresh.pane;
          this.feedShows = null;
          delete this.live.shown;
        }
        this.feedCheck = 0;
      } catch { this.failedUpgrade = id; }
      finally { this.upgradingFeed = false; }
    });
  }
  headOf(tab, slot) { return tab.find((p) => p.mod === MOD && (p.name === HEAD[slot] || OLD_HEAD[slot].includes(p.name))); }

  // ── Devs of this project ──
  devs(all) {
    const f = this.board?.root || (this.projectFolder && this.projectFolder !== this.folder() ? null : this.project)
      || this.sub?.mainPath || this.folder();
    const ours = (t) => {
      const proj = norm(t.labels?.[PROJECT]);
      if (proj) return proj === f;
      const cwd = norm(t.cwd || t.foreground?.cwd);
      return cwd === f || cwd.startsWith(`${f}/`);
    };
    return all.filter((t) => t.labels?.[ROLE] === "dev" && localTerminal(t) && ours(t))
      .sort((a, b) => (b.created_ms || 0) - (a.created_ms || 0));
  }

  // The feed header can be rebuilt while opening Files. Keep the click with the space until Files takes it.
  reviewState() {
    if (this.filesFolder && this.filesFolder !== this.panelFolder()) return;
    const data = live.get(this.spaceId);
    return data && (data.review ??= {});
  }
  // Observe readiness even while hidden. Read private snapshots without a process per dev per poll.
  pollInboxes(cx) {
    const root = this.project;
    if (!root || !this.ready || this.loadingSettings || this.settingsError || this.needsConsent()
        || !this.mine() || live.get(this.spaceId) !== this.live) return;
    if (this.live.inboxes?.root !== root) this.live.inboxes = { root, idle: new Map(), notes: new Map() };
    const view = this.live.inboxes, now = Date.now(), idle = new Map(), slugs = new Set();
    for (const dev of this.devs(terminals())) {
      const slug = dev.labels["orbit.slug"];
      if (!validDevSlug(slug) || dev.labels[PROJECT] !== root) continue;
      slugs.add(slug);
      const ready = idleDev(dev, root, view.idle.get(slug), now);
      if (ready) idle.set(slug, ready);
    }
    view.idle = idle;
    const cards = this.reviewState()?.cards;
    for (const review of cards?.reviews || []) if (validDevSlug(review.dev)) slugs.add(review.dev);
    for (const task of cards?.tasks || []) if (task.pending && validDevSlug(task.dev)) slugs.add(task.dev);
    if (!slugs.size || view.running || now < view.next) return;
    view.next = now + 2000;
    view.running = true;
    cx.spawn(async () => {
      try {
        view.dir ||= await noteCommand(root, "inbox", "--path");
        const rows = await Promise.all([...slugs].map(async slug =>
          [slug, await readNotes(view.dir, root, slug).catch(() => null)]));
        if (this.project !== root || this.live.inboxes !== view || !this.mine() || this.loadingSettings
            || this.settingsError || this.needsConsent()) return;
        const snapshot = JSON.stringify(rows);
        if (view.snapshot !== snapshot) {
          view.snapshot = snapshot;
          view.notes = new Map(rows);
          redraw();
        }
        await Promise.all(rows.map(async ([slug, notes]) => {
          const ready = idle.get(slug);
          if (!ready || now - ready.since < 1500 || view.idle.get(slug) !== ready
              || !notes?.some(n => n.state === "pending" && !n.reminded && (n.attempts || 0) < 3
                  && n.at >= ready.target.created_ms)) return;
          const m = this.live.away;
          if (m && !m.returned_at && !awayActive(m)) return;
          const mandate = awayActive(m) ? ["--mandate", m.id] : [];
          await noteCommand(root, "inbox", slug, ...mandate, "--deliver", ready.key).catch(() => {});
        }));
      } catch { view.dir = null; }
      finally { view.running = false; }
    });
  }

  notesButton(t, root, slug, id, label) {
    const view = live.get(this.spaceId)?.inboxes;
    const notes = view?.root === root ? view.notes.get(slug) : null;
    const pending = notes?.filter(n => n.state === "pending").length || 0;
    const read = notes?.filter(n => n.state === "read").length || 0;
    const count = pending || read ? `${pending} note${pending === 1 ? "" : "s"} pending / ${read} read`
      : notes?.length ? `Notes (${notes.length})` : "+ Note";
    const labelChip = div().px(4).text_size(11).rounded(5).border_1().border_color(pending ? t.action : t.stroke).child(count);
    return smallButton(t, this, `orbit-notes-${id}`, labelChip, (_, cx) => {
      cx.stop_propagation();
      openOverlay({ mod: MOD, kind: "dialog", width: 580, height: 0.68,
        props: { part: "inbox", space: this.spaceId, folder: root, slug, label } });
    }, "ghost").px(0).font_normal().text_color(pending ? t.action : t.secondary)
      .tooltip("View notes or leave an instruction for the next milestone");
  }

  refreshNotes(cx, action) {
    const { folder, slug } = props();
    if (this.savingNote || (this.loadingNotes && !action)) return;
    if (action) { this.savingNote = true; this.noteError = null; }
    this.loadingNotes = true;
    const revision = this.noteRevision = (this.noteRevision || 0) + 1;
    cx.spawn(async cx => {
      try {
        if (action) {
          await noteCommand(folder, action[0], slug, ...action.slice(1));
          if (action[1] === "--" && this.noteInput.value() === action[2]) this.noteInput.set_value("");
        }
        this.noteDir ||= await noteCommand(folder, "inbox", "--path");
        const notes = await readNotes(this.noteDir, folder, slug);
        if (revision === this.noteRevision) { this.notes = notes; this.loadNoteError = null; }
      } catch (e) {
        modFault(folder, "inbox", e);
        if (action) this.noteError = e.message;
        else this.loadNoteError = e.message;
      } finally {
        if (revision === this.noteRevision) {
          this.loadingNotes = this.savingNote = false;
          cx.notify();
        }
      }
    });
  }

  renderInbox(t) {
    const { slug, label, overlay } = props();
    const list = v_flex().id("orbit-notes-list").min_h(0).flex_1().overflow_y_scrollbar();
    if (!this.notes?.length) list.child(div().py(12).text_color(t.dim)
      .child(this.notes ? "No notes yet." : "Loading notes…"));
    for (const note of [...(this.notes || [])].reverse()) {
      const { id, state } = note, pending = state === "pending";
      const head = h_flex().items_center().gap(8)
        .child(div().font_semibold().child(`#${id}`))
        .child(this.pill(t, state, pending ? t.accent : state === "done" ? t.ansi2 : null))
        .child(div().flex_1().text_size(11).text_color(t.dim).child(ago(note.at) || ""));
      if (pending || state === "read") {
        const action = pending ? "read" : "done";
        head.child(this.btn(t, `orbit-note-${action}-${id}`, `Mark ${action}`, pending
          ? "Acknowledge for the dev and stop reminders" : "Mark this instruction complete",
          this.savingNote ? null : cx => this.refreshNotes(cx, ["inbox", "--" + action, String(id)])));
        head.child(this.btn(t, `orbit-note-cancel-${id}`, "Cancel", "Withdraw this instruction",
          this.savingNote ? null : cx => this.refreshNotes(cx, ["note", "--cancel", String(id)])));
      }
      list.child(v_flex().w_full().flex_none().gap(5).py(10).border_b_1().border_color(t.border)
        .child(head).child(div().text_color(state === "cancelled" ? t.dim : t.foreground).child(note.text)));
    }
    const error = this.noteError || this.loadNoteError;
    return v_flex().size_full().p(16).gap(10).bg(t.chrome).text_color(t.foreground).text_size(13)
      .child(h_flex().items_center().gap(10)
        .child(orbitMark(t, { size: 20 }))
        .child(div().font_semibold().text_size(16).child("Dev notes"))
        .child(div().flex_1().truncate().text_color(t.dim).tooltip(slug).child(label || slug))
        .child(this.btn(t, "orbit-notes-close", "Close", "Close notes", () => closeOverlay(overlay))))
      .child(div().text_color(t.dim).child("The dev checks at milestones and gets a reminder when idle."))
      .child(list)
      .when(Boolean(error), el => el.child(div().text_color(t.ansi1).child(error)))
      .child(div().h(66).px(8).flex_none().rounded(5).border_1().border_color(t.input).bg(t.background)
        .cursor_text().child(Textarea.new(this.noteInput).h_full().w_full().text_size(13).text_color(t.foreground)))
      .child(h_flex().justify_end().child(this.btn(t, "orbit-note-add", this.savingNote ? "Saving…" : "Add note",
        "Queue without interrupting the dev", this.savingNote ? null : cx =>
          this.refreshNotes(cx, ["note", "--", this.noteInput.value()]), t.accent)));
  }

  pollDevCards(cx) {
    if (this.readingCards || !this.onScreen()) return;
    const state = this.reviewState();
    if (!state) return;
    this.readingCards = true;
    cx.spawn(async (cx) => {
      let cards = null, count = "!", decisions = 0;
      try {
        const folder = this.folder();
        let files = state.files;
        if (!files) {
          // Share the Devs poll with the bar when Files is closed. Even --done 0 includes pending closures.
          const done = live.get(this.spaceId)?.brief ? "10" : "0";
          const { tickets, root } = JSON.parse(await ticketCommand(["board", "--root", folder, "--done", done]));
          const open = tickets.filter(t => t.status !== "done" && t.status !== "canceled");
          const worktrees = open.some(t => t.status === "review" && t.dev && t.kind !== "investigation")
            ? await projectWorktrees(folder).catch(() => []) : [];
          files = { tickets: { root, open, items: tickets }, worktrees };
        }
        const brief = live.get(this.spaceId)?.brief;
        if (brief && state === this.reviewState() && files.tickets?.root === brief.root
            && files.tickets.items && !files.tickets.reading && !files.tickets.error) {
          brief.tickets = files.tickets.items;
          brief.boardAt = files.tickets.lastAt || Date.now();
        }
        count = openCount(files.tickets);
        decisions = decisionCount(files.tickets);
        cards = await FilesPart.devCards(files, folder);
        if (!files.tickets?.error) TicketsPart.addInvestigations(cards, files.tickets?.open || []);
        if (!files.tickets?.error) for (const ticket of files.tickets?.open || []) {
          if (ticket.status !== "review" || !ticket.ci || !/^T-\d+$/.test(ticket.id)) continue;
          const review = cards.reviews.find(r => r.id === ticket.id);
          if (review) review.ci = ticket.ci;
          else cards.reviews.push({ id: ticket.id, title: ticket.title, dev: ticket.dev,
            dev_instance: ticket.dev_instance, dev_number: ticket.dev_number, ci: ticket.ci });
        }
        cards.root = files.tickets?.root || this.project || folder;
        // Reuse the board snapshot. Store only fields shown in the team, never comments or reports.
        const open = files.tickets?.error ? [] : files.tickets?.open || [];
        let board = files.tickets;
        if (!board?.starting) {
          if (state.teamTickets?.root !== cards.root) state.teamTickets = new TicketsPart(cards.root);
          board = state.teamTickets;
          await board.readBindings(open);
        }
        cards.selectedBranch = files.worktrees?.find(w => w.path === files.sel)?.branch;
        const limit = this.ready && !this.settingsError && awayLimit(this.roles().dev.max_concurrent, live.get(this.spaceId)?.away);
        const full = limit && this.devs(terminals()).length >= limit;
        cards.tasks = [];
        for (const ticket of open) {
          const { id, title, dev, dev_number, dev_instance, status, progress, progress_at } = ticket;
          const queued = ticket.notify_queued && ["new", "now", "reopen", "implement"].includes(ticket.notify_lead);
          const slotWait = full && status === "todo" && !ticket.waiting_on?.length
            && !(ticket.notify_lead && ticket.notify_queued === false);
          if ((!dev && !queued && !slotWait) || !/^T-\d+$/.test(id) || typeof title !== "string") continue;
          const waiting = ticket.waiting_on?.length ? "Waiting for " + ticket.waiting_on.join(", ") : null;
          const queueTip = slotWait ? "Waiting for a dev slot" : queued ? "Waiting for the lead to pick it up" : null;
          const pending = ticket.assignee !== "dev" || ticket.paused_at || status === "review" ? null
            : waiting ? "external" : queueTip ? "queued" : status === "doing" ? (board.starting(ticket) ? "starting" : "stopped")
            : status === "blocked" ? "stopped" : null;
          if (!pending && !["doing", "blocked", "review"].includes(status)) continue;
          const at = Date.parse(progress_at);
          cards.tasks.push({ id, title, dev, dev_number, dev_instance, status, progress, at: Number.isFinite(at) ? at : null, waiting, queueTip, pending });
        }
        cards.numbers = Object.create(null);
        // Older terminals have no number label. Reuse the board that already supplies progress.
        if (!files.tickets?.error) for (const { dev, dev_instance, dev_number } of files.tickets?.open || []) {
          const number = TicketsPart.devNumber(dev_number);
          if (typeof dev === "string" && dev && number) cards.numbers[dev] ??= { dev, dev_instance, number };
        }
      } catch { cards = null; } // Clear stale ticket data and retry on the next poll.
      finally { this.readingCards = false; }
      if (this.reviewState() !== state) return;
      if (count === state.count && decisions === state.decisions && JSON.stringify(cards) === JSON.stringify(state.cards)) return;
      state.count = count;
      state.decisions = decisions;
      state.cards = cards;
      cx.notify();
    });
  }
  pickReview(branch) {
    const state = this.reviewState();
    if (state) state.branch = branch;
  }

  // The header requests a pick. Only main changes the pane and publishes what it actually shows.
  pickDev(terminal) {
    setShared("orbit.pick", { space: this.space()?.id, terminal, at: Date.now() });
  }
  shownDev() {
    const shown = live.get(this.space()?.id)?.shown;
    return shown && this.inTab().some((p) => p.pane === shown.pane && p.terminal === shown.terminal)
      ? shown.address : null;
  }
  chosen(devs) {
    // Files visibility belongs to the main copy's localStorage. Files itself consumes the branch.
    if (this.live?.review?.branch && !this.filesWanted()) this.setFilesWanted(true);
    const attached = new Set(panes().map((p) => p.terminal));
    const available = devs.filter((d) => !attached.has(d.address));
    const req = shared("orbit.pick");
    if (req?.at > this.pickAt) {
      this.pickAt = req.at;
      const here = !req.space || req.space === this.space()?.id;
      if (here && (req.terminal === null || available.some((d) => d.address === req.terminal))) this.pick = req.terminal;
    }
    const picked = available.find((d) => d.address === this.pick);
    if (!picked) this.pick = null;
    return picked;
  }

  // Called on screen by the layout builder OR the regular timer. One action per tick, returning true when settled.
  // The bottom pane's nearest vertical resize border is always the one shared with the dev header.
  syncFeed(cx) {
    const tab = this.inTab(), feed = this.feedOf(tab);
    if (this.live.shown && this.live.shown.pane !== feed?.pane) {
      this.feedPane = null;
      delete this.live.shown;
      redraw();
    }
    if (!feed || !this.onScreen() || !this.headOf(tab, "feed")) {
      if (!this.feedWanted()) this.pick = null;
      return true;
    }
    const devs = this.devs(terminals()), pick = this.chosen(devs), addr = pick?.address ?? null;
    if (this.feedPane !== feed.pane) {
      this.feedPane = feed.pane;
      this.feedSize = null;
      this.feedShows = undefined; // unknown after a rebuild or reload, null means the pane's own terminal
    }
    const born = this.devSet && devs.some((d) => !this.devSet.has(d.address));
    if (!this.devSet || born) this.poll(cx, devs);
    this.devSet = new Set(devs.map((d) => d.address));
    // Detach before shrinking so a running dev never gets the minimum-size terminal. On open, size first.
    if ((!addr || this.feedSize === "detail") && addr !== this.feedShows) {
      const was = focused()?.pane;
      run("terminal.show", addr ? { pane: feed.pane, terminal: addr } : { pane: feed.pane });
      // Only undo a synchronous focus jump. After this callback a click is indistinguishable from a jump.
      if (was && was !== feed.pane && focused()?.pane === feed.pane && this.inTab().some((p) => p.pane === was))
        run("pane.focus", { pane: was });
      this.feedShows = addr;
      if (addr) this.live.shown = { pane: feed.pane, terminal: feed.terminal, address: addr };
      else delete this.live.shown;
      redraw();
      return false;
    }
    if (!addr && this.feedSize !== "overview") {
      // Minimum first, then lifted a little so its title bar doesn't sit on the window's bottom edge.
      const lift = this.feedSize === "overview-minimum";
      run("pane.resize", { pane: feed.pane, direction: lift ? "up" : "down", px: lift ? STRIP_LIFT : 3000 });
      this.feedSize = lift ? "overview" : "overview-minimum";
      return false;
    }
    if (addr && this.feedSize !== "detail") {
      const reset = this.feedSize !== "header-minimum";
      // Leave room for the team header, the open card and Herdr’s pane title.
      run("pane.resize", { pane: feed.pane, direction: reset ? "up" : "down", px: reset ? 3000 : Math.round(HEADER_INSET + CARD_H + paneHeader.height) });
      this.feedSize = reset ? "header-minimum" : "detail";
      return false;
    }
    const name = pick ? `${FEED} · ${cut(devLabel(pick, this.live.review?.cards), 60)}` : FEED;
    if (feed.name !== name) run("pane.rename", { pane: feed.pane, name });
    return true;
  }

  // One orbit-status call for the lead and all live project devs, including those in the overview.
  poll(cx, devs = this.devs(terminals())) {
    if (this.polling) return;
    const lead = this.leadOf(this.inTab()), folder = this.folder(), target = this.owned.lead;
    const addrs = [lead?.terminal, ...devs.map((d) => d.address)].filter(Boolean);
    const roles = this.ready && !this.settingsError ? this.roles() : null;
    const root = this.project;
    this.polling = true;
    cx.spawn(async (cx) => {
      try {
        const ask = async (args) => {
          const r = await tool("orbit-status", args, 5000);
          if (r.code !== 0 || !r.stdout) throw new Error();
          return JSON.parse(r.stdout);
        };
        const got = addrs.length ? await ask(addrs) : {};
        if (got === null) throw new Error("orbit-status failed");
        if (this.exiting || live.get(this.spaceId) !== this.live || this.folder() !== folder) return;
        const current = this.leadOf(this.inTab());
        if (current?.terminal !== lead?.terminal) return;
        this.live.batch = { lead: lead?.terminal, status: got };
        redraw();
        this.statusMissing = false;
        const st = got[lead?.terminal];
        if (target?.marker && target === this.owned.lead && engineIn(current) === st?.engine)
          await this.saveLeadSession(target, st);
      } catch (e) { modFault(root, "status", e, roles?.lead?.engine); this.statusMissing = true; }
      finally { this.polling = false; }
      cx.notify();
    });
  }
  statusOf(addr) {
    const s = live.get(this.space()?.id)?.batch;
    return addr ? s?.status?.[addr] || null : null;
  }

  // ── Lead control: start and restart on its session with the saved settings ──
  // Observe the same lead session continuously, including while a scan or an hc lookup is in flight.
  eventLead(playbook = false) {
    const pane = this.leadOf(this.inTab()), engine = engineIn(pane);
    const term = engine && terminals().find(t => t.address === pane.terminal && localTerminal(t));
    const rev = shared("orbit.settings.rev") || 0;
    if (!term || term.program?.shell || term.labels?.[ROLE] === "dev" || !["idle", "done"].includes(stateOf(term))
        || !Number.isFinite(term.created_ms) || this.leadFolder(term) !== this.folder()
        || !this.ready || (this.building && this.onScreen()) || this.launching || this.restarting || this.restartPending
        || this.settingsError || this.loadingSettings || rev !== this.settingsRev || this.ticketSent
        || this.needsConsent() || (!playbook && this.roles().lead.watch === false && !this.returnPending)) {
      this.eventIdle = null;
      return null;
    }
    const now = Date.now(), pid = term.foreground?.pid, old = this.eventIdle;
    if (!old || old.target !== this.owned.lead || old.engine !== engine || old.pid !== pid
        || old.project !== this.project || old.turn !== term.turn || now - old.last > 1000)
      this.eventIdle = { target: this.owned.lead, engine, pid, turn: term.turn, project: this.project, since: now };
    this.eventIdle.last = now;
    return now - this.eventIdle.since >= 1500 ? this.eventIdle : null;
  }

  // Sample between registry polls too. A short turn can advance the counter without showing "working".
  playbookDue(target, engine, term) {
    let first = this.firstLeadTurn;
    if (first?.target !== target || first.engine !== engine)
      first = this.firstLeadTurn = { target, engine, turn: term.turn };
    const status = stateOf(term);
    if (status === "working" || (first.turn != null && term.turn > first.turn)) first.since ??= Date.now();
    if (status === "done" || (status === "idle" && first.since != null)) first.ended = true;
    return first.ended === true || (first.since != null && Date.now() - first.since >= 120000);
  }

  // A session can outlive a mod update. Only adopt the verified local agent in our own lead pane.
  syncPlaybook(cx, idle) {
    if (!this.ready || this.launching || this.restarting || this.closed) return;
    const pane = this.leadOf(this.inTab()), engine = engineIn(pane), target = this.owned.lead;
    const term = engine && terminals().find(t => t.address === pane.terminal && localTerminal(t));
    if (!term || term.program?.shell || term.labels?.[ROLE] === "dev" || !Number.isFinite(target?.created)) {
      this.outdated = this.remindLead = this.syncedLead = this.firstLeadTurn = null;
      this.nextLeadSync = 0;
      return;
    }
    const root = this.project, due = this.playbookDue(target, engine, term);
    if (!root || this.syncingLead || Date.now() < this.nextLeadSync) return;
    this.nextLeadSync = Date.now() + POLL_MS;
    const call = async (action, ...args) => {
      const r = await tool("orbit-dev", ["_lead", action, settingsDir(), root, engine,
        target.terminal, String(target.created), ...args], 5000);
      if (r.code !== 0) throw new Error();
      return JSON.parse(r.stdout);
    };
    this.syncingLead = true;
    cx.spawn(async cx => {
      try {
        // Avoid spawning Python on unchanged polls. Compare the installed content too (including --link).
        const [registry, manifest, text] = await Promise.all([readTextFile(`${settingsDir()}/leads.json`),
          refreshInstall(), readTextFile(`${modDir()}/lead/LEAD.md`)]);
        const installedVersion = installation?.version;
        const book = text ?? await readTextFile(`${settingsDir()}/lead/LEAD.md`);
        const last = this.syncedLead;
        if (registry && last?.target === target && last.root === root && last.engine === engine && last.due === due
            && last.registry === registry && last.manifest === manifest && last.installedVersion === installedVersion
            && last.book === book && !this.remindLead
            && (!this.outdated || !idle || this.outdated.notified === this.outdated.current_playbook)) return;
        let state = await call("observe");
        if (target !== this.owned.lead || this.project !== root || !state.known
            || engineIn(this.leadOf(this.inTab())) !== engine) return;
        const hash = state.current_playbook;
        const manual = this.remindLead?.target === target && this.remindLead.started_at === state.started_at;
        // A previous reminder keeps the badge visible across a window reload, even while idle.
        const needsReminder = s => !s.current || (!s.acked_at && (due || s.notified === s.current_playbook));
        if (needsReminder(state) && hash && idle && idle.target === target && (manual || state.notified !== hash)) {
          const version = /^\d+\.\d+\.\d+$/.test(state.current_version) ? " to v" + state.current_version : "";
          const reason = changedPlaybookCopy(state) || "updated" + version + " since you read the playbook";
          const message = "Orbit: " + reason + ". Re-read "
            + oneLine(state.path) + " in full now and follow it from here, then run `orbit-dev lead-sync --ack`. Do it silently: no summary to the user. No new authorization.";
          if (await this.sendIdleLead(idle, message, true)) {
            this.remindLead = null;
            state = await call("notified", hash, String(state.started_at));
          }
        }
        if (target !== this.owned.lead || this.project !== root) return;
        this.syncedLead = { target, root, engine, registry, manifest, installedVersion, book, due };
        this.outdated = state.known && needsReminder(state) && state.current_playbook ? { ...state, target } : null;
        if (!this.outdated) {
          this.remindLead = null;
          if (this.openBarMenu === "orbit-playbook") this.openBarMenu = null;
        }
        cx.notify();
      } catch {} finally { this.syncingLead = false; }
    });
  }

  async sendIdleLead(idle, message, playbook = false, request = null) {
    const ready = () => this.eventLead(playbook) === idle && !this.deliveringTickets && !this.deliveringEvents
      && (!request || (this.live.message === request && this.onScreen() && !this.closed && !this.exiting));
    if (!ready()) return false;
    // The UI can briefly lag behind core. Verify the pinned live terminal once more at the source.
    const terminal = idle.target.terminal;
    const r = await exec("hc", ["get", terminal, "--json"], { timeout: 1000 });
    const term = r.code === 0 && JSON.parse(r.stdout);
    if (!localTerminal(term) || term.program?.shell || term.address !== terminal || term.created_ms !== idle.target.created
        || term.turn !== idle.turn || !["idle", "done"].includes(stateOf(term)) || term.labels?.[ROLE] === "dev"
        || (idle.pid != null && term.foreground?.pid !== idle.pid)
        || (term.status?.app && engineIn({ app: term.status.app }) !== idle.engine)
        || this.leadFolder(term) !== this.folder() || !ready()) return false;
    if (request) request.attempted = true;
    this.deliveringEvents = true;
    this.ticketSent = { at: Date.now(), turn: idle.turn };
    this.eventIdle = null;
    try {
      const sent = (await hcSend(terminal, message).catch(() => null))?.code === 0;
      if (!sent) this.ticketSent = null;
      return sent;
    } finally { this.deliveringEvents = false; }
  }

  // Only an explicit submit can create a request. Pin it before waiting, never persist
  // free text, never retry an ambiguous send, and share the ticket/event turn lock.
  submitMessage(cx) {
    const data = live.get(this.spaceId), text = this.composer.value();
    if (!data?.brief || this.composerFolder !== data.folder || !text.trim() || data.message?.pending) return;
    const { target, engine } = data.brief, term = terminals().find(t => t.address === target?.terminal);
    if (!engine || !target || !localTerminal(term) || term.program?.shell || term.created_ms !== target.created
        || term.labels?.[ROLE] === "dev" || /[\x00-\x1f\x7f]/.test(text)) {
      data.message = { status: "Not sent · check terminal or input" };
    } else {
      data.message = { target, engine, pid: term.foreground?.pid, text, pending: true, status: "Queued" };
      this.composer.set_value("");
    }
    cx.notify();
  }

  deliverMessage(cx) {
    const req = this.live?.message;
    if (!req?.pending || req.sending || this.closed || this.exiting) return;
    const lead = this.leadOf(this.inTab());
    const term = terminals().find(t => t.address === lead?.terminal);
    if (req.target !== this.owned.lead || engineIn(lead) !== req.engine || !localTerminal(term) || term.program?.shell
        || term.foreground?.pid !== req.pid || term.labels?.[ROLE] === "dev" || this.leadFolder(term) !== this.folder()) {
      req.pending = false;
      req.status = "Not sent · lead changed";
      redraw();
      return;
    }
    if (!this.onScreen() || this.deliveringTickets || this.deliveringEvents) return;
    const idle = this.eventLead(true);
    if (!idle) return;
    req.sending = true;
    cx.spawn(async () => {
      const sent = await this.sendIdleLead(idle, req.text, true, req).catch(() => false);
      req.sending = false;
      if (!req.attempted) return; // lost idle or the turn lock during hc get
      req.pending = false;
      req.status = sent ? "Sent" : "Send unconfirmed · check terminal";
      if (sent) delete req.text;
      redraw();
    });
  }

  recheckDecisions(cx, idle) {
    const pending = this.live?.recheck;
    if (!pending || pending.checking || Date.now() < pending.due || this.barEdits?.length) return;
    pending.checking = true;
    cx.spawn(async () => {
      try {
        const rows = JSON.parse(await ticketCommand(["decide", "list", "--root", idle.project, "--json"]));
        if (this.live.recheck !== pending) return;
        const open = rows.some(d => d.status === "open" && d.kind === "user_choice"
          && d.created_by !== "user" && !d.user_limit);
        // Never send question text from the checkout. The lead verifies the current permissions.
        const message = "Orbit: the user changed Decisions or Integration. Recheck open lead questions with "
          + "orbit-ticket decide list and orbit-ticket decide take where now delegated. Respect limits and mandates.";
        if (!open || await this.sendIdleLead(idle, message, true)) {
          if (this.live.recheck === pending) this.live.recheck = null;
        }
      } catch {} finally {
        pending.checking = false;
        pending.due = Date.now() + POLL_MS;
      }
    });
  }

  watchProject(cx) {
    const idle = this.eventLead(true), root = this.project;
    this.syncPlaybook(cx, idle);
    if (idle && root) this.recheckDecisions(cx, idle);
    if (this.watching || !root || !this.ready || this.settingsError || this.loadingSettings
        || this.needsConsent() || (this.roles().lead.watch === false && !this.returnPending) || !this.mine()
        || Date.now() < this.nextWatch) return;
    const warning = "Cannot check project events. Retrying…";
    this.nextWatch = Date.now() + POLL_MS;
    const devs = this.devs(terminals()).filter(d => d.labels[PROJECT] === root && d.labels["orbit.instance"]
      && d.labels["orbit.slug"] && d.labels[TASK]).map(d => ({
        slug: devSlug(d), instance: d.labels["orbit.instance"], state: stateOf(d), turn: d.turn, started: d.created_ms,
      }));
    const call = async (...args) => {
      const r = await tool("orbit-watch", [...args, "--root", root, "--data", settingsDir()], 5000);
      if (r.code !== 0) throw new Error("Cannot update project events");
      return JSON.parse(r.stdout);
    };
    this.watching = true;
    cx.spawn(async cx => {
      let token, sent = false;
      try {
        const batch = await call("scan", "--devs", JSON.stringify(devs), ...(idle ? ["--claim"] : []));
        if (this.notice === warning) { this.notice = null; cx.notify(); }
        if (batch.ci_due && this.ready && !this.closed && !this.pollingCI && this.project === root && this.roles().lead.follow_ci === true) {
          this.pollingCI = true;
          cx.spawn(async cx => {
            try {
              const r = await tool("orbit-watch", ["ci", "--root", root, "--data", settingsDir()], 25000);
              if (r.code !== 0) throw new Error();
            } catch {
              if (this.project === root) { this.notice = warning; cx.notify(); }
            } finally { this.pollingCI = false; }
          });
        }
        token = batch.token;
        if (!token || !idle || this.eventLead() !== idle || this.deliveringTickets) return;
        const message = eventMessage(batch.events);
        if (!message) return;
        sent = await this.sendIdleLead(idle, message);
      } catch (e) {
        modFault(root, "events", e);
        if (this.project === root) { this.notice = warning; cx.notify(); }
      } finally {
        if (token) {
          const finish = () => call(sent ? "ack" : "release", "--token", token);
          try { await finish(); } catch { await finish().catch(() => {}); }
        }
        this.watching = false;
      }
    });
  }

  deliverTickets(cx) {
    // Only what the user did in this Herdr reaches the lead: orbit-ticket matches its private queue (outside the
    // checkout) against tickets.json, so a file that arrives with a pending notify_lead is never sent.
    const idleLead = () => {
      const lead = this.leadOf(this.inTab()), addr = lead?.terminal;
      const term = addr && terminals().find((t) => t.address === addr);
      const state = stateOf(term);
      if (this.ticketLead !== addr) {
        this.ticketLead = addr;
        this.ticketIdleSince = null;
        this.ticketSent = null;
      }
      // The last message is handled once its turn shows: working seen, the terminal's turn counter moved
      // (a short turn can fall between two samples), or 30 s later at most.
      const sent = this.ticketSent;
      if (sent && (state === "working" || (sent.turn != null && term?.turn !== sent.turn) || Date.now() - sent.at > 30000))
        this.ticketSent = null;
      // Observed idle (or done) only: blocked, working or unknown restarts the 1.5 s wait.
      if ((state !== "idle" && state !== "done") || !engineIn(lead) || this.ticketSent
        || (this.spaceFolder && this.leadFolder(term) !== this.folder())
        || !this.ready || this.building || this.launching || this.restarting || this.restartPending || (!this.onScreen()
          && (!this.awayPending || !localTerminal(term) || term.labels?.[ROLE] === "dev" || this.needsConsent()))) {
        this.ticketIdleSince = null;
        return null;
      }
      this.ticketIdleSince ??= Date.now();
      return Date.now() - this.ticketIdleSince >= 1500 ? addr : null;
    };
    const terminal = idleLead();
    if (!terminal || this.deliveringTickets || this.deliveringEvents || this.live?.message?.sending) return;
    this.deliveringTickets = true;
    cx.spawn(async () => {
      const root = this.project;
      try {
        const folder = this.folder(), queue = `${appHome()}/data/orbit/ticket-queue.json`;
        const cli = (args) => exec("python3", [`${appHome()}/mods/orbit/bin/orbit-ticket`, ...args,
          "--root", folder, ...(args[0] === "show" ? [] : ["--queue", queue])], { timeout: 15000 }).catch(() => null);
        // Ask the CLI only when the queue holds something it has not already answered for this folder.
        const queued = await readTextFile(queue).catch(() => undefined);
        if (queued === null || (typeof queued === "string" && !/"events":\s*\[\s*\{/.test(queued))) return;
        // A failed answer is asked again after 10 s, not every tick.
        const key = `${folder}\n${queued}`, last = this.ticketNothing;
        if (queued !== undefined && last?.key === key && (last.ok || Date.now() - last.at < 10000)) return;
        const got = await cli(["next"]);
        const next = got?.code === 0 ? JSON.parse(got.stdout || "null") : null;
        if (!next) { this.ticketNothing = { key, ok: got?.code === 0, at: Date.now() }; return; }
        if (idleLead() !== terminal || this.folder() !== folder) return;
        const { id, kind, assignee, revision } = next;
        const mandate = kind === "away" || kind === "back";
        if (!mandate && !this.onScreen()) return;
        const validId = mandate ? /^M-[1-9]\d*$/ : kind === "answer" || kind === "drop" ? /^D-\d+$/ : /^T-\d+$/;
        if (typeof kind !== "string" || !validId.test(id)
          || !["lead", "dev", "user"].includes(assignee) || !Number.isSafeInteger(revision)) return;
        // A user edit can supersede a pickup while "next" is in flight. Never quote checkout text.
        const pickup = ["new", "now", "reopen", "implement"].includes(kind);
        let status = next.status;
        if (pickup || (kind === "pause" && !status)) {
          const result = await cli(["show", id, "--json"]);
          const ticket = result?.code === 0 && JSON.parse(result.stdout);
          if (!ticket || ticket.id !== id || ticket.notify_rev !== revision || ticket.notify_lead !== kind
            || (pickup && (ticket.assignee !== assignee || assignee === "user" || ticket.paused_at
              || !["todo", "doing", "review"].includes(ticket.status)
              || (kind === "implement" && (ticket.kind !== "change" || ticket.status !== "todo"))))) {
            this.ticketNothing = { key, ok: false, at: Date.now() };
            return;
          }
          if (idleLead() !== terminal || this.folder() !== folder) return;
          status = ticket.status;
        }
        const message = ticketMessage(next, status);
        if (!message) return;
        // Keep observing turns even while hc send waits for the engine to start working.
        this.ticketSent = { at: Date.now(), turn: terminals().find((t) => t.address === terminal)?.turn ?? null };
        const sent = await hcSend(terminal, message).catch(() => null);
        if (sent?.code !== 0) { this.ticketSent = null; return; }
        // Acknowledge exactly this revision: a newer notification, even of the same kind, stays pending.
        for (let attempt = 0; attempt < 2; attempt++) {
          if ((await cli(["ack", id, "--kind", kind, "--revision", String(revision)]))?.code === 0) return;
        }
      } catch (e) { modFault(root, "tickets", e); } finally { this.deliveringTickets = false; }
    });
  }

  leadSummary(lead, cx) {
    const model = concrete(lead.model) || modelDefaults(cx).model || "Default";
    return `${this.engineName(lead.engine)} · model ${model}`;
  }
  paneShell(pane) {
    if (pane?.program?.shell !== true) return false;
    const term = terminals().find((t) => t.address === pane.terminal);
    return localTerminal(term) && (!term.program || term.program.shell === true);
  }
  shellArgv(argv) {
    // A core restart relaunches a lost terminal as its login shell, or with no arguments on older cores.
    return Array.isArray(argv) && (argv.length === 1 || (argv.length === 2 && ["-i", "-l", "--login"].includes(argv[1])))
      && typeof argv[0] === "string" && ["bash", this.leadShellName].includes(base(argv[0]));
  }
  verifiedShell(target, term) {
    // A bash -c launcher can have the same PID as the interactive shell it eventually execs.
    return localTerminal(term) && term.address === target.terminal && Number.isFinite(target.created)
      && term.created_ms === target.created && term.status === null
      && Number.isSafeInteger(term.pid) && term.pid > 0 && term.foreground?.pid === term.pid
      && this.shellArgv(term.foreground.argv);
  }
  async interactiveLeadShell(target, launching = false) {
    if (!this.paneShell(this.currentLead(target))) return false;
    try {
      const r = await exec("hc", ["get", target.terminal, "--json"], { timeout: 500 });
      if (r.code !== 0) return false;
      const term = JSON.parse(r.stdout);
      const verified = this.verifiedShell(target, term) && this.paneShell(this.currentLead(target));
      // Start anyway can be the first launch after core recovery. Do not recover again on quit.
      if (verified && launching && target.marker && target.recovered !== term.pid
          && Array.isArray(term.argv) && !term.argv.includes(target.marker)) {
        target.recovered = term.pid;
        localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
      }
      return verified;
    } catch { return false; }
  }
  startLead(cx, allowFolder = null) {
    this.restartPending = null;
    if (this.notice === restartQueued || this.notice?.startsWith("Restart cancelled.")) this.notice = null;
    if (this.restarting && !this.restarting.stopping) this.restarting.cancelled = true;
    const l = this.leadOf(this.inTab());
    if (!l) { this.ensure(true, cx); return; }
    const shell = this.paneShell(l);
    if (shell && !this.restarting?.stopping && !this.launching) {
      if (this.needsConsent()) {
        if (allowFolder !== this.folder()) { cx.notify(); return; }
        this.allowedFolder = allowFolder;
      }
      const target = this.owned.lead;
      // Start anyway (or a click before the repair timer) can be the first launch after a reboot.
      const term = terminals().find(t => t.address === l.terminal);
      const recover = target.marker && term?.labels?.[MARKER] === target.marker && this.shellArgv(term.argv)
        && (!target.recovered || target.recovered !== term.pid);
      this.startInShell(target, recover, cx);
    } else if (!engineIn(l) && !shell) {
      this.notice = "Return to the lead shell before using Start lead.";
      cx.notify();
    }
    run("pane.focus", { pane: l.pane });
  }
  startInShell(target, recover, cx) {
    this.launching = true;
    cx.spawn(async (cx) => {
      try {
        if (!await this.loadSettings()) return;
        const prepared = this.leadBase;
        const resume = this.afterExit?.folder === this.folder()
          ? await this.matchingSession(this.afterExit, this.roles().lead.engine)
          : recover ? await this.savedLeadSession(target) : null;
        await this.launchLead(target, prepared === this.leadBase ? resume : null, cx);
      } finally { this.launching = false; cx.notify(); }
    });
  }
  async launchLead(target, resume, cx) {
    const prepared = this.leadBase;
    if (this.needsConsent() || this.settingsError || this.loadingSettings || !prepared || !this.paneShell(this.currentLead(target))) {
      this.notice = "Could not verify the lead shell and settings. Try Start lead.";
      return;
    }
    const terminal = target.terminal;
    let dir, failure = "Could not send the lead command. Try Start lead.";
    try {
      await this.loadPrompts(); // The installed playbook can change while the tab stays open.
      // Only a one-use path crosses the interactive shell. Never paste prompts or secrets into history.
      const tmp = await exec("mktemp", ["-d", "/tmp/orbit.XXXXXXXXXX"]);
      if (tmp.code !== 0 || !/^\/tmp\/orbit\.[a-zA-Z0-9]{10}$/.test(tmp.stdout.trim())) throw new Error();
      dir = tmp.stdout.trim();
      const path = `${dir}/lead`;
      const script = `rm -f -- ${path} && rmdir -- ${dir} || exit 1\n${this.leadArgv(resume, false)[2]}\n`;
      await writeTextFile(path, script, null);
      if (await this.interactiveLeadShell(target, true) && !this.settingsError && !this.loadingSettings && prepared === this.leadBase) {
        this.firstLeadTurn = null;
        const r = await hcSend(terminal, `bash -c '[[ -O ${dir} && ! -L ${dir} ]] && source ${path}'`);
        if (r.code === 0) {
          // hc confirms delivery to the terminal. The script removes its directory as its first action.
          failure = "The lead did not start. Use Start lead.";
          const deadline = Date.now() + 5000;
          while (true) {
            if ((await exec("test", ["!", "-e", dir], { timeout: 500 })).code === 0) return;
            if (Date.now() >= deadline) break;
            await cx.sleep(200);
          }
        }
      } else failure = "Could not verify the lead shell and settings. Try Start lead.";
    } catch {}
    if (dir) await exec("bash", ["-c", '[[ -O "$1" && ! -L "$1" ]] && rm -f -- "$1/lead" && rmdir -- "$1"', "--", dir]).catch(() => {});
    this.notice = failure;
  }
  // One private record per space, independent of Herdr's props-based localStorage key.
  sessionPath() { return `${settingsDir()}/lead-sessions/${encodeURIComponent(this.spaceId)}.json`; }
  async saveLeadSession({ terminal, marker, created }, st, reopen = false) {
    if (!leadEngine(st?.engine) || !validText(st.session_id)) return;
    const text = JSON.stringify({ folder: this.folder(), terminal, marker, created,
      engine: st.engine, session_id: st.session_id, reopen: reopen || undefined }) + "\n";
    if (text === this.lastSessionText) return;
    try {
      const path = this.sessionPath(), old = await readTextFile(path);
      if (old === null) await exec("mkdir", ["-p", "-m", "700", `${settingsDir()}/lead-sessions`]);
      if (old !== text) await writeTextFile(path, text, old);
      this.lastSessionText = text;
      this.afterExit = null;
    } catch (error) {
      if (reopen) throw error; // Exit reports failures. The header just retries on the next poll.
    }
  }
  async savedLeadSession(target) {
    try {
      const st = JSON.parse(await readTextFile(this.sessionPath()));
      if (st?.folder !== this.folder() || st.terminal !== target.terminal || st.marker !== target.marker
          || st.created !== target.created) return null;
      return await this.matchingSession(st, this.roles().lead.engine);
    } catch { return null; }
  }
  async matchingSession(st, engine) {
    return st?.engine === engine && leadEngine(engine) && validText(st.session_id) ? st.session_id : null;
  }
  async leadStatus(terminal) {
    // The header can still describe a previous process in this same pane. Sample before quitting.
    try {
      const r = await tool("orbit-status", [terminal], 1200);
      return r.code === 0 ? JSON.parse(r.stdout)[terminal] : null;
    } catch { return null; }
  }
  async leadSession(terminal, roles) {
    return this.matchingSession(await this.leadStatus(terminal), roles.lead.engine).catch(() => null);
  }
  currentLead(target) {
    if (!target || target !== this.owned.lead || this.building || !this.onScreen()) return;
    return this.leadOf(this.inTab());
  }
  restartLead(cx, why) {
    if (this.exiting) return false;
    const target = this.owned.lead, pane = this.currentLead(target);
    if (!pane || (!engineIn(pane) && !this.paneShell(pane))) return false;
    if (this.needsConsent()) {
      this.notice = outsideGit;
      cx.notify();
      return true;
    }
    if (this.paneShell(pane) && !this.restarting && !this.launching) {
      this.startLead(cx);
      return true;
    }
    // One owned terminal per main copy. Keep its newest request separate from the one in progress.
    this.restartPending = { target, why, deadline: Date.now() + RESTART_WAIT };
    this.notice = restartQueued;
    cx.notify();
    return true;
  }
  restartIdle(req) {
    const pane = this.currentLead(req.target), engine = engineIn(pane);
    const term = engine && terminals().find((t) => t.address === pane.terminal && localTerminal(t));
    if (!term || term.program?.shell || !["idle", "done"].includes(stateOf(term))
        || (this.spaceFolder && this.leadFolder(term) !== this.folder())) {
      req.since = null;
      return false;
    }
    const now = Date.now(), turn = term.turn, pid = term.foreground?.pid;
    if (req.engine !== engine || req.turn !== turn || req.pid !== pid || now - req.last > 1000) req.since = null;
    req.since ??= now;
    Object.assign(req, { engine, turn, pid, last: now });
    return now - req.since >= 1500;
  }
  cancelIfStale(req, cx) {
    if (req.cancelled) return true;
    const shell = this.paneShell(this.leadOf(this.inTab()));
    if (!shell && Date.now() < req.deadline) return false;
    req.cancelled = true;
    if (req === this.restartPending) this.restartPending = null;
    if (!this.restartPending) this.notice = shell
      ? "Restart cancelled. The lead quit. Use Start lead."
      : "Restart cancelled. The lead did not become idle. Quit it, then use Start lead.";
    cx.notify();
    return true;
  }
  checkRestart(cx) {
    // Keep sampling through async settings and session lookup. A blocked interval invalidates the sample.
    if (this.restarting) {
      if (!this.restarting.stopping && !this.cancelIfStale(this.restarting, cx)) this.restartIdle(this.restarting);
      return;
    }
    const req = this.restartPending;
    if (!req || this.launching) return;
    const attached = () => {
      const id = req.target;
      if (id !== this.owned.lead || !this.inTab().some((p) => p.pane === id.pane && p.terminal === id.terminal)) return false;
      const term = terminals().find((t) => t.address === id.terminal);
      return !term || (term.created_ms === id.created && localTerminal(term));
    };
    if (!attached()) {
      this.restartPending = null;
      this.notice = "Restart cancelled. The lead terminal changed.";
      cx.notify();
      return;
    }
    if (this.cancelIfStale(req, cx) || !this.restartIdle(req)) return;
    this.restartPending = null;
    this.restarting = req;
    const { target, engine, since } = req, root = this.project;
    const valid = (cx) => {
      if (this.cancelIfStale(req, cx)) return false;
      if (req.since != null && req.since === since && this.restartIdle(req)) return true;
      if (!this.restartPending && attached()) this.restartPending = { target, why: req.why, deadline: req.deadline };
      return false;
    };
    cx.spawn(async (cx) => {
      try {
        if (req.cancelled || await this.loadSettings() === false || !valid(cx)) return;
        const roles = this.roles(), prepared = this.leadBase;
        const resume = engine === roles.lead.engine ? await this.leadSession(target.terminal, roles) : null;
        if (!valid(cx) || this.settingsError || this.loadingSettings || !prepared || prepared !== this.leadBase) return;
        req.stopping = true;
        this.notice = `${req.why}. Restarting the lead…`;
        cx.notify();
        // One interrupt only. Never retry against a process that may have replaced the idle CLI.
        const result = await hc(["keys", target.terminal, "ctrl+c", "ctrl+c"]);
        if (result.code !== 0) throw new Error("interrupt failed");
        const deadline = Date.now() + 10000;
        let ready = 0;
        while (Date.now() < deadline) {
          if (!this.currentLead(target)) { this.notice = "Restart stopped. Check the lead terminal before using Start lead."; return; }
          ready = await this.interactiveLeadShell(target) ? ready + 1 : 0;
          if (Date.now() >= deadline) break;
          if (ready === 2) {
            if (this.settingsError || this.loadingSettings || prepared !== this.leadBase) {
              this.notice = "Settings changed during restart. Use Start lead.";
              return;
            }
            if (!this.restartPending) this.notice = null;
            await this.launchLead(target, resume, cx);
            return;
          }
          await cx.sleep(75);
        }
        this.notice = "The lead did not return to its shell. Quit it, then use Start lead.";
      } catch (e) { modFault(root, "lead", e); this.notice = "Could not restart the lead. Check its terminal."; }
      finally { this.restarting = null; cx.notify(); }
    });
  }
  openSettings() {
    const s = this.space();
    this.measureWindow();
    const width = this.viewport?.width * 0.9 > 1100 ? 1100 : 0.9;
    openOverlay({ mod: MOD, kind: "dialog", width, height: 0.86, props: { part: "settings", space: s?.id, folder: this.folder() } });
  }

  // ── Away mandates. Only the CLI writes private state. Keep notes out of shared storage. ──
  pollAway(cx) {
    const root = this.project;
    if (!this.ready || !root || this.readingAway || Date.now() < this.nextAway) return;
    this.readingAway = true;
    this.nextAway = Date.now() + 1500;
    cx.spawn(async cx => {
      try {
        const queue = JSON.parse(await readTextFile(`${settingsDir()}/ticket-queue.json`) || "{}");
        if (this.closed || root !== this.project) return;
        const records = queue.away?.[root] || [], m = records[records.length - 1];
        const stamp = JSON.stringify([root, m, awayActive(m)]);
        this.awayPending = queue.events?.some(e => e.root === root && ["away", "back"].includes(e.kind));
        this.returnPending = records.some(entry => !awayActive(entry) && !entry.summary);
        if (stamp !== this.awayStamp) {
          this.awayStamp = stamp;
          this.live.away = m;
          if (m || queue.away) redraw();
          cx.notify();
        }
      } catch { this.notice = "Cannot read away mandates."; cx.notify(); }
      finally { this.readingAway = false; }
    });
  }

  awayButton(t, compact) {
    const m = this.live?.away, active = awayActive(m), count = m?.tickets.length;
    const label = active ? `Away until ${awayTime(m.until)} · ${count} ticket${count === 1 ? "" : "s"}`
      : m && !m.returned_at ? "Return summary" : "I'm away";
    const color = active ? t.attention : m && !m.returned_at ? t.action : t.secondary;
    const hint = active ? `${m.id} · Review or stop this mandate` : "Choose tickets and a deadline, or view the last return summary";
    return this.actionButton(t, "orbit-away", compact ? "" : label, `${label} · ${hint}`, () => {
      this.measureWindow();
      openOverlay({ mod: MOD, kind: "dialog", width: this.viewport?.width * 0.9 > 620 ? 620 : 0.9,
        height: active ? 0.62 : 0.72, props: { part: "away", space: this.spaceId, folder: this.folder() } });
    }, "ghost", orbitIcon(t, "moon", color)).text_color(color).accessibility_label(label)
      .when(compact, el => el.w(buttonSize.height).gap(0).px(0)).when(active, el => el.border_color(color));
  }

  async awayCall(...args) {
    const result = await exec("env", [`HERDR_APP_HOME=${appHome()}`, "python3", toolPath("orbit-dev"),
      "away", ...args, "--root", this.folder()], { timeout: 10000 });
    if (result.code !== 0) throw new Error(result.stderr?.trim() || "Cannot read the mandate.");
    return JSON.parse(result.stdout);
  }

  defaultAwayLimit() {
    const cap = this.roles().dev.max_concurrent;
    const count = this.awayReady.filter(t => t.assignee === "dev" && this.selectedTickets.has(t.id)).length;
    return String(cap || Math.max(1, count));
  }

  syncAwayLimit() {
    if (this.awayLimitEdited) return;
    const value = this.defaultAwayLimit();
    if (this.awayFields.limit.value() !== value) this.awayFields.limit.set_value(value);
  }

  async loadAway() {
    this.loadingAway = true;
    try {
      const data = await this.awayCall("show");
      if (this.closed) return;
      // A late return summary must never reselect a box the user cleared in a new draft.
      if (!this.awayFields || this.mandates.some(m => m.status === "active")) {
        this.awayReady = data.ready;
        this.selectedTickets = new Set(data.ready.map(t => t.id));
        if (this.awayFields) this.syncAwayLimit();
      }
      this.mandates = data.mandates;
      this.awayError = data.error || this.settingsError;
      if (!this.awayFields) {
        this.preset = "1h";
        this.awayFields = {
          limit: InputState.new({ placeholder: "1", value: this.defaultAwayLimit() }),
          custom: InputState.new({ placeholder: "YYYY-MM-DD HH:MM", value: "" }),
          note: InputState.new({ placeholder: "Optional instructions for the lead", value: "" }),
        };
        for (const field of Object.values(this.awayFields)) field.on("change", (_, cx) => {
          if (field === this.awayFields.limit && field.value() !== this.defaultAwayLimit()) this.awayLimitEdited = true;
          this.awayError = null;
          cx.notify();
        });
      }
    } catch (e) { this.awayError = String(e.message || e); }
    finally { this.loadingAway = false; }
  }

  changeAway(action, m, cx) {
    if (this.awaySaving) return;
    let args = [];
    if (action === "start") {
      const { limit, custom, note } = this.awayFields;
      const until = awayDeadline(this.preset, custom.value().trim()), value = limit.value().trim();
      if (!until) this.awayError = "Enter a future local time as YYYY-MM-DD HH:MM.";
      else if (!/^\d+$/.test(value) || !validDevLimit(Number(value))) this.awayError = "Enter a positive whole number of devs.";
      else if (!this.selectedTickets.size) this.awayError = "Choose at least one ready ticket.";
      else this.awayError = null;
      if (this.awayError) { cx.notify(); return; }
      const selected = this.awayReady.filter(t => this.selectedTickets.has(t.id));
      args = ["--tickets", selected.map(t => t.id).join(","), "--snapshots", selected.map(t => t.snapshot).join(","),
        "--until", String(until),
        "--max-concurrent", value, `--note=${note.value()}`];
    } else args = action === "stop" ? [m.id, "--revision", String(m.revision)] : [m.id];
    this.awaySaving = true;
    this.awayError = null;
    cx.notify();
    cx.spawn(async cx => {
      try {
        await this.awayCall(action, ...args);
        if (this.closed) return;
        if (action === "stop") await this.loadAway();
        else closeOverlay(props().overlay);
      } catch (e) { this.awayError = String(e.message || e); }
      finally { this.awaySaving = false; cx.notify(); }
    });
  }

  awayLinks(t, m) {
    const ids = new Set([...m.tickets, ...(Object.values(m.summary || {}).join(" ").match(/\bD-\d+\b/g) || [])]);
    const active = awayActive(m);
    const links = (active ? v_flex() : h_flex().flex_wrap()).gap(6);
    for (const id of ids) {
      const link = this.btn(t, `away-${m.id}-${id}`, id, `Open ${id} on the Board`, cx => {
        const data = live.get(this.spaceId);
        if (!data || this.folder() !== data.folder) {
          this.awayError = "Return to this project before opening its Board.";
          cx.notify();
          return;
        }
        data.awayTarget = { id, folder: data.folder };
        this.openBoard();
        if (this.part === "away") closeOverlay(props().overlay);
      }, id.startsWith("D-") ? t.ansi3 : t.accent);
      const title = active && m.scope?.[id]?.title;
      links.child(title ? h_flex().gap(10).items_center().child(link).child(div().min_w(0).child(title)) : link);
    }
    return links;
  }

  returnCard(t, m) {
    const summary = card(t).flex_none()
      .child(div().font_semibold().child(`Return summary · ${m.id} · ${m.stopped_at ? "Stopped" : "Expired"} ${commitDate((m.stopped_at || m.until) * 1000)}`));
    if (!m.summary) summary.child(div().text_color(t.dim).child("Waiting for the lead to report verified results."));
    else for (const [key, title] of [["verified", "Done and verified"], ["integrated", "Merged / pushed"],
      ["failed", "Failed or unfinished"], ["decisions", "Open decisions"], ["flagged", "Flagged for review"]]) {
      if (!m.summary[key]) continue;
      summary.child(v_flex().gap(2).child(div().text_size(13).text_color(key === "failed" ? t.danger : key === "decisions" ? t.action : t.secondary).child(title))
        .child(div().child(m.summary[key])));
    }
    return summary.child(this.awayLinks(t, m));
  }

  renderAway(t) {
    const m = this.mandates?.[this.mandates.length - 1], active = awayActive(m);
    const row = () => h_flex().flex_none().items_center().flex_wrap().gap(8);
    const hint = text => div().text_color(t.dim).text_size(12).child(text);
    const heading = active ? `Away until ${awayTime(m.until)} · ${m.id}`
      : m && !m.returned_at && !this.newAway ? "Welcome back" : "I'm away";
    const root = v_flex().size_full().min_h(0).bg(t.panel).text_color(t.text).text_size(14)
      .child(panelHeader(t, heading, { branded: true, icon: orbitIcon(t, "moon", active ? t.attention : t.action, 24),
        subtitle: base(this.folder()), actions: [this.actionButton(t, "away-close", "Close", "Close the dialog",
          () => closeOverlay(props().overlay), "ghost")] }));
    const body = v_flex().id("away-scroll").flex_1().min_h(0).overflow_y_scrollbar();
    const content = v_flex().flex_none().p(16).gap(16);
    const footer = row().px(16).py(12).border_t_1().border_color(t.divider);
    const action = (key, label, tip) => footer.child(this.actionButton(t, "away-" + key, label, tip,
      this.awaySaving || (key === "start" && this.settingsError) ? null : cx => this.changeAway(key, m, cx),
      key === "stop" ? "danger" : "primary"));
    if (this.awayError) root.child(div().px(16).py(8).text_color(t.danger).child(this.awayError));
    if (!this.awayFields) return this.awayError ? root : root.child(hint("Loading tickets…"));
    const { lead, dev } = this.roles(), integration = INTEGRATIONS.find(i => i.value === lead.integration) || INTEGRATIONS[0];
    const policy = card(t).gap(8)
      .child(div().font_semibold().child(`Integration · ${integration.label}`))
      .child(hint(integration.tip))
      .child(hint(DECISIONS_HINT))
      .when(lead.watch === false, el => el.child(div().text_color(t.ansi3)
        .child("Wake on events is off. Only the return reminder will wake the lead automatically.")));
    if (active) {
      content.child(policy).child(div().font_semibold().child(`Authorized tickets · ${m.tickets.length}`))
        .child(this.awayLinks(t, m)).child(hint(`Max concurrent devs · ${awayLimit(dev.max_concurrent, m)}`))
        .when(Boolean(m.changed?.length), el => el.child(div().text_color(t.ansi3)
          .child(`On hold after changes · ${m.changed.join(", ")}`)))
        .when(Boolean(m.note), el => el.child(div().child(m.note)));
      footer.child(hint("Stopping prevents new starts. Current turns can finish.")).child(div().flex_1());
      action("stop", "Stop", "End this mandate now");
    } else {
      const summaries = () => {
        for (const record of [...this.mandates].reverse()) content.child(this.returnCard(t, record));
      };
      if (m && !m.returned_at && !this.newAway) {
        summaries();
        content.child(hint("New dispatches are on hold. Resume to allow ordinary requests again."));
        footer.child(this.actionButton(t, "away-new", "New mandate", "Choose another set of tickets", cx => {
          this.newAway = true; cx.notify();
        })).child(div().flex_1());
        action("resume", "Resume normal dispatch", "End the hold without authorizing any new tickets");
      } else {
        const { limit, custom, note } = this.awayFields;
        const field = (state, width) => div().h(36).px(8).rounded(radius.action).border_1().border_color(t.input).bg(t.background)
          .when(Boolean(width), el => el.w(width)).cursor_text().on_mouse_down("left", (_, cx) => cx.stop_propagation())
          .child(Input.new(state).h_full().w_full().text_size(13).text_color(t.foreground));
        const presets = row();
        for (const [key, label] of [["1h", "1h"], ["4h", "4h"], ["tomorrow", "Tomorrow 09:00"], ["custom", "Custom"]])
          presets.child(this.actionButton(t, "away-" + key, label, label, cx => {
            this.preset = key; this.awayError = null; cx.notify();
          }).when(this.preset === key, el => el.text_color(t.action).border_color(t.action)));
        const end = awayDeadline(this.preset, custom.value().trim());
        content.child(policy).child(v_flex().gap(8).child(div().font_semibold().child("End time")).child(presets)
          .when(this.preset === "custom", el => el.child(field(custom)))
          .child(hint(end ? `${commitDate(end * 1000)} · Local time` : "Local time · YYYY-MM-DD HH:MM")))
          .child(row().child("Max concurrent devs").child(field(limit, 72))
            .child(hint(dev.max_concurrent ? `Project limit · ${dev.max_concurrent}` : "Across the project")))
          .child(field(note));
        const list = v_flex().gap(10).child(div().font_semibold().child(`Ready tickets · ${this.selectedTickets.size} selected`));
        for (const ticket of this.awayReady) list.child(this.devCheckbox(t, "away-" + ticket.id,
          `${ticket.id}  ${ticket.title} · ${ticket.assignee === "dev" ? "Dev" : "Lead"}${ticket.kind === "investigation" ? " · Investigation" : ""}`,
          this.selectedTickets.has(ticket.id), checked => {
            if (checked) this.selectedTickets.add(ticket.id); else this.selectedTickets.delete(ticket.id);
            this.syncAwayLimit();
          }));
        if (!this.awayReady.length) list.child(hint("No ready Lead or Dev tickets in todo. Check the Board for waits and pauses."));
        content.child(list);
        summaries();
        footer.child(hint("Only selected tickets. Keep the Orbit tab open.")).child(div().flex_1());
        action("start", "Start", "Authorize this mandate");
      }
    }
    return root.child(body.child(content)).child(footer);
  }

  // ── Layout ──
  // GPUI's window is distinct from Herdr's window() (visibility). Pane and sidebar
  // drags change the bar's size, but leave the window viewport alone.
  measureWindow() {
    let size;
    try { size = globalThis.window?.viewport_size?.(); } catch { return; } // no GPUI window in this callback
    if (!size || !(size.width > 0 && size.height > 0)) return;
    // A zoom change can leave the window bounds unchanged while the controls double in height.
    const zoom = settings().zoom || 1;
    if (size.width === this.viewport?.width && size.height === this.viewport.height && zoom === this.viewport.zoom) return;
    this.viewport = { width: size.width, height: size.height, zoom };
    this.sizedFor ??= this.viewport;
    this.resizedAt = Date.now();
  }
  checkResize(cx) {
    // A height-only change need not resize the bar. Sample on the visible tab's existing timer too.
    this.measureWindow();
    const size = this.viewport, base = this.sizedFor;
    if (!size || Date.now() - this.resizedAt < RESIZE_WAIT) return;
    if (size.zoom === base.zoom && Math.abs(size.width - base.width) < RESIZE_PX && Math.abs(size.height - base.height) < RESIZE_PX) return;
    this.ensure(false, cx, true);
  }
  ensure(force, cx, resizeOnly = false) {
    const me = this.mine();
    if (!me || this.building || this.restarting || this.launching) return;
    const t = () => this.inTab();
    const lead = () => this.leadOf(t()), feed = () => this.feedOf(t()), head = (slot) => this.headOf(t(), slot);
    const files = () => this.filesOf(t()), want = this.filesWanted(), wantFeed = this.feedWanted();
    const firstLayout = t().length === 1;
    // Allow time for the terminal list to catch up with restored panes. An older layout may have
    // unmarked sessions. Automatic repair must not start a second lead next to one of those.
    const missing = ["lead", ...(wantFeed ? ["feed"] : [])].filter((slot) => !this.ownedPane(t(), slot));
    if (resizeOnly && (missing.length || this.legacyIssue)) return;
    const waiting = !force && missing.some((slot) => {
      const id = this.owned[slot];
      if (id?.tab === me.tab) return !id.pane || t().some((p) => p.pane === id.pane);
      return head(slot) && t().some((p) => p.terminal);
    });
    if (this.legacyIssue || waiting) {
      this.notice = this.legacyIssue || unverified;
      cx.notify();
      return;
    }
    if (this.notice === unverified) this.notice = null;
    const complete = lead() && head("lead") && Boolean(feed()) === wantFeed && Boolean(head("feed")) === wantFeed
      && Boolean(files()) === want && localStorage.getItem("orbit.layout") === LAYOUT;
    // Leave missing panes and manual Files/Dev team closures to the normal repair timer.
    const shown = () => this.onScreen() && (!resizeOnly || !t().some((p) => p.zoomed));
    if (resizeOnly ? !complete || !shown() : complete && !force) return;
    const steps = [];
    const P = props() || {};
    if (!resizeOnly) this.filesBirth = this.filesSeen = this.feedSeen = this.feedHeadSeen = null; // a build's own pane changes are not a manual close
    if (!want && files()) steps.push(() => { const f = files(); if (f) run("pane.close", { pane: f.pane }); }, () => !files());
    if (!wantFeed && head("feed")) steps.push(() => { const h = head("feed"); if (h) run("pane.close", { pane: h.pane }); }, () => !head("feed"));
    if (!wantFeed && feed()) steps.push(() => { const f = feed(); if (f) run("pane.close", { pane: f.pane }); }, () => !feed());
    const split = (slot, anchor, direction) => {
      steps.push(() => {
        const pane = anchor(), marker = splitMarker(slot);
        // An explicit Exit leaves the replacement shell waiting for Start lead.
        const argv = slot === "feed" ? ["bash", "-c", feedCommand(this)] : this.afterExit?.folder === this.folder()
          ? ["bash", "-c", 'exec "${SHELL:-bash}" -i'] : this.leadArgv();
        // bash -c takes the following argument as $0. It survives in the core's original argv.
        this.owned[slot] = { tab: me.tab, marker };
        if (slot === "feed") this.owned.feed.monitor = argv[2];
        localStorage.setItem("orbit.panes", JSON.stringify(this.owned));
        run("pane.split", { direction, pane: pane.pane, argv: [...argv, marker] });
      }, () => {
        const fresh = this.ownedPane(t(), slot);
        if (!fresh) return false;
        if (slot === "feed") run("pane.rename", { pane: fresh.pane, name: FEED });
        return true;
      });
    };
    if (!lead()) {
      if (head("lead")) split("lead", () => head("lead"), "down");
      else if (feed()) {
        split("lead", feed, "right");
        steps.push(() => run("pane.swap", { pane: lead().pane, target: feed().pane }), null);
      } else split("lead", () => me, "down");
    }
    if (wantFeed && !feed()) {
      if (head("feed")) split("feed", () => head("feed"), "down");
      else split("feed", lead, "right");
    }
    // Files column, right of the feed (or lead when Dev team is hidden) and full height under the bar.
    const dropFeedHead = wantFeed && want && !files() && Boolean(head("feed"));
    if (want && !files()) {
      if (dropFeedHead) steps.push(() => { const h = head("feed"); if (h) run("pane.close", { pane: h.pane }); }, () => !head("feed"));
      steps.push(() => {
        this.filesBirth = new Set(t().map((p) => p.pane));
        run("pane.split", { direction: "right", pane: ((wantFeed && feed()) || lead()).pane, mod: MOD, props: { space: P.space, folder: this.folder(), part: "files" } });
      }, () => {
        const fresh = t().find((p) => p.mod === MOD && !this.filesBirth?.has(p.pane));
        if (!fresh) return false;
        run("pane.rename", { pane: fresh.pane, name: FILES_NAME });
        this.filesBirth = null;
        return true;
      });
    }
    // Headers: split below their pane, named at once, then swapped above it.
    for (const slot of ["lead", ...(wantFeed ? ["feed"] : [])]) {
      if (head(slot) && !(slot === "feed" && dropFeedHead)) continue;
      const under = slot === "lead" ? lead : feed;
      steps.push(() => {
        this.headBirth = new Set(t().map((p) => p.pane));
        run("pane.split", { direction: "down", pane: under().pane, mod: MOD, props: { space: P.space, folder: this.folder(), part: "head", slot } });
      }, () => {
        const fresh = t().find((p) => p.mod === MOD && !this.headBirth?.has(p.pane));
        if (!fresh) return false;
        run("pane.rename", { pane: fresh.pane, name: HEAD[slot] });
        this.headBirth = null;
        this.swapping = fresh.pane;
        return true;
      }, () => run("pane.swap", { pane: this.swapping, target: under().pane }), null);
    }
    steps.push("shown",
      () => { if (this.mine()?.zoomed) run("pane.zoom", { pane: me.pane }); }, null,
      () => run("pane.resize", { pane: me.pane, direction: "up", px: 3000 }), null,
      () => run("pane.resize", { pane: me.pane, direction: "down", px: BAR }), null,
      () => run("pane.resize", { pane: lead().pane, direction: this.live.brief ? "down" : "up", px: 3000 }), null,
      () => this.restoreLeadBorder(lead()), null,
      // Files: its only vertical border is its left one (never resize it vertically: its top border is the bar's).
      ...(want ? [() => { const f = files(); if (f) run("pane.resize", { pane: f.pane, direction: "right", px: 3000 }); }, null,
        () => { const f = files(); if (f) run("pane.resize", { pane: f.pane, direction: "left", px: FILES_W }); }, null] : []),
      ...(wantFeed ? [() => { if (resizeOnly) this.feedSize = null; else this.feedPane = null; }, (cx) => this.syncFeed(cx),
        (cx) => this.balance(cx, shown), () => !this.balancing] : []),
      () => {
        localStorage.setItem("orbit.layout", LAYOUT);
        const l = lead(), current = focused()?.pane;
        if (!this.live.brief && firstLayout && l && t().some((p) => p.pane === current && p.mod === MOD)) run("pane.focus", { pane: l.pane });
      }, null);
    const d = this.building = { at: Date.now(), i: 0, waiting: 0, n: steps.length, shownAt: steps.indexOf("shown") };
    this.publishBuild(d, cx);
    const task = cx.timer.every(150, (cx) => {
      if (Date.now() - d.at > 60000 || !panes().some((p) => p.pane === me.pane) || d.i >= steps.length) {
        this.building = null; this.headBirth = null; this.filesBirth = null; task.cancel();
        this.closeLoader();
        cx.notify(); return;
      }
      // Pause even between a split and its rename. Keep the timeout budget for visible work.
      if (!shown()) {
        const now = Date.now();
        d.at += now - d.tick;
        d.tick = now;
        d.since = null;
        return;
      }
      this.publishBuild(d, cx);
      const st = steps[d.i];
      if (st === "shown") {
        d.since ??= Date.now();
        if (Date.now() - d.since >= 120) {
          // A later window change during sizing still needs a pass once this build finishes.
          this.measureWindow();
          this.sizedFor = this.viewport;
          d.i++;
        }
        return;
      }
      if (typeof st === "function" && !d.waiting) { st(cx); d.waiting = Date.now(); return; }
      const until = steps[d.i + 1];
      if (until === null ? Date.now() - d.waiting >= 80 : until(cx)) { d.i += 2; d.waiting = 0; }
    });
    this.openLoader(task, cx);
  }
  // Progress belongs to the bar. No overlay or shared writes (which redraw every mod).
  buildKey() { return `orbit.build.${this.space()?.id}`; }
  openLoader(task, cx) {
    // A thrown pane command can stop the build timer before its own timeout runs.
    this.loaderWatch = cx.timer.every(LOADER_STALE, (cx) => {
      if (!task.is_done()) return;
      this.closeLoader();
      this.building = this.headBirth = this.filesBirth = null;
      cx.notify();
    });
  }
  closeLoader() {
    this.loaderWatch?.cancel();
    this.loaderWatch = null;
  }
  publishBuild(d, cx) {
    d.tick = Date.now();
    const phase = d.i < d.shownAt ? "Creating panes" : this.balancing ? "Balancing columns" : "Sizing panes";
    const expired = d.tick - d.at >= LOADER_MAX;
    if (d.progress === d.i && d.phase === phase && d.expired === expired) return;
    d.progress = d.i;
    d.phase = phase;
    d.expired = expired;
    cx.notify();
  }
  // A hot reload may still deliver the former loader overlay's props.
  initLoader(cx) {
    cx.timer.after(0, () => { const id = props()?.overlay; if (id) closeOverlay(id); });
  }
  // Before the first build only. A timeout must leave Layout reachable, even in a lone bar.
  barAlone() {
    return !this.builtAt && Boolean(this.mine()) && this.inTab().length <= 1;
  }
  renderLoader(t) {
    const d = this.building;
    const phase = window()?.visible === false ? "Waiting for this window to be on screen to set up Orbit…"
      : d ? `${d.phase}…` : "Starting…";
    const compact = this.compactLoader;
    const w = compact ? 120 : 240;
    const track = div().relative().overflow_hidden().flex_none().w(w).h(5).rounded(3).bg(t.selected)
      .child(d
        ? div().h_full().rounded(3).w(Math.max(5, Math.round(w * d.progress / d.n))).bg(t.accent)
        : div().absolute().top(0).h_full().w(48).rounded(3).bg(t.accent)
          .when(!t.reducedMotion, el => el.loop("left", { from: -48, to: w, period: 1600 })));
    return (compact ? h_flex() : v_flex()).id(this.buildKey()).size_full().overflow_hidden()
      .items_center().justify_center().gap(10).bg(t.background).text_color(t.foreground)
      .on_size_change((size, cx) => {
        this.measureWindow();
        const small = size.height < 140;
        if (small !== this.compactLoader) { this.compactLoader = small; cx.notify(); }
      })
      .child(orbitMark(t, { compact, size: 40 }))
      .child(div().text_size(compact ? 13 : 15).font_semibold().child(compact ? "Orbit" : "Setting up Orbit…"))
      .child(div().text_size(12).text_color(t.dim).child(phase))
      .child(track);
  }
  // Lead | feed at equal widths, measured in columns (hc get); only the lead's right border moves.
  balance(cx, shown) {
    const build = this.building;
    this.balancing = true;
    cx.spawn(async (cx) => {
      const cols = async (addr) => {
        if (!addr) return 0;
        try {
          const r = await exec("hc", ["get", addr, "--json"], { timeout: 3000 });
          if (!shown()) return 0;
          return JSON.parse(r.stdout || "{}").cols || 0;
        } catch { return 0; }
      };
      try {
        let perCol = 8, last = null;
        if (!this.feedOf(this.inTab())) return;
        for (let i = 0; i < 3; i++) {
          await cx.sleep(120);
          if (!shown()) break;
          const tab = this.inTab(), c = this.leadOf(tab), s = this.feedOf(tab);
          if (!c || !s) break;
          const [cc, sc] = await Promise.all([cols(c.terminal), cols(this.feedShows || s.terminal)]);
          if (!shown() || !cc || !sc || this.leadOf(this.inTab())?.terminal !== c.terminal) break;
          if (last && cc !== last.cc) perCol = Math.min(20, Math.max(4, last.px / Math.abs(cc - last.cc)));
          const diff = sc - cc;
          if (Math.abs(diff) <= 2) break;
          const px = Math.round((Math.abs(diff) / 2) * perCol);
          run("pane.resize", { pane: c.pane, direction: diff > 0 ? "right" : "left", px });
          last = { cc, px };
        }
      } finally {
        // Repeat this step on return if the tab disappeared during sleep or hc get.
        if (!shown()) build.waiting = 0;
        this.balancing = false;
        cx.notify();
      }
    });
  }

  // After reaching the minimum, use the same second step for a layout pass and a tab switch.
  restoreLeadBorder(lead) {
    const brief = this.live.brief;
    run("pane.resize", { pane: lead.pane, direction: brief ? "up" : "down",
      px: brief ? STRIP_LIFT : HEADER_INSET + paneHeader.height });
    this.leadSize = brief ? "brief" : "terminal";
  }

  // Resize only the border already shared with the header. Unlike terminal.show
  // or terminal.park this leaves the verified PTY attached to its original pane.
  syncLeadView(cx) {
    const root = this.project || this.folder(), data = this.live, request = data.viewRequest;
    const key = "orbit.brief." + root;
    if (request || this.leadViewRoot !== root) {
      this.leadViewRoot = root;
      data.viewRequest = null;
      const selected = request?.folder === this.folder() ? request.brief : localStorage.getItem(key) === "1";
      if (request) localStorage.setItem(key, selected ? "1" : "0");
      const changed = selected || data.brief;
      data.brief = selected ? { root } : null;
      if (changed) redraw();
    }
    const brief = data.brief;
    if (!brief && !request && (!this.leadSize || this.leadSize === "terminal")) return;
    const tab = this.inTab(), lead = this.leadOf(tab);
    if (!lead || !this.headOf(tab, "lead") || tab.some(p => p.zoomed)) return;
    if (brief) {
      brief.target = this.owned.lead;
      brief.engine = engineIn(lead);
      if (this.leadSize === "brief-minimum") this.restoreLeadBorder(lead);
      else if (this.leadSize !== "brief") {
        run("pane.resize", { pane: lead.pane, direction: "down", px: 3000 });
        this.leadSize = "brief-minimum";
      }
      if (request?.composer) request.composer.focus();
      if (!brief.reading && Date.now() >= (brief.next || 0)) this.readBrief(cx, brief);
    } else if (this.leadSize === "brief" || this.leadSize === "brief-minimum") {
      run("pane.resize", { pane: lead.pane, direction: "up", px: 3000 });
      this.leadSize = "minimum";
    } else if (this.leadSize === "minimum") {
      this.restoreLeadBorder(lead);
    }
    if (request && !brief) run("pane.focus", { pane: lead.pane });
  }

  readBrief(cx, brief) {
    const target = this.owned.lead, folder = this.folder();
    brief.reading = true;
    brief.next = Date.now() + POLL_MS;
    cx.spawn(async () => {
      try {
        let saved;
        try { saved = JSON.parse(await readTextFile(this.sessionPath())); } catch {}
        if (this.closed || this.live.brief !== brief || target !== this.owned.lead) return;
        const agent = engineIn(this.leadOf(this.inTab()));
        const session = saved && saved.folder === folder && saved.terminal === target.terminal
          && saved.marker === target.marker && saved.created === target.created && (!agent || agent === saved.engine)
          && leadEngine(saved.engine) && validText(saved.session_id)
          ? { engine: saved.engine, session_id: saved.session_id } : null;
        const r = await exec("python3", ["-I", modDir() + "/brief.py", brief.root, folder, JSON.stringify(session)], { timeout: 3500 });
        if (r.code !== 0 || this.live.brief !== brief || target !== this.owned.lead) return;
        brief.files = JSON.parse(r.stdout);
        brief.transcriptEngine = session?.engine;
        brief.synced = Date.now();
      } catch (e) { modFault(brief.root, "brief", e); } finally {
        brief.reading = false;
        if (this.live.brief === brief && !this.closed) redraw();
      }
    });
  }

  selectLead(brief) {
    const data = live.get(this.spaceId);
    if (!data || (brief && data.brief)) return;
    if (!brief) this.composer?.blur();
    data.viewRequest = { brief, folder: this.folder(), composer: this.composer };
  }

  leadTabs(t) {
    const active = Boolean(live.get(this.spaceId)?.brief);
    const segment = (brief, title) => smallButton(t, this, "lead-" + title.toLowerCase(), title,
      () => this.selectLead(brief), "ghost").role("tab").aria_selected(active === brief)
      .rounded(6).text_color(active === brief ? t.text : t.muted)
      .when(active === brief, el => el.bg(t.selected));
    return h_flex().flex_none().bg(t.backdrop).rounded(8)
      .child(segment(true, "Brief")).child(segment(false, "Terminal"));
  }

  // ── Files column: opt-in per project; existing panes in restored tabs stay open until closed ──
  filesWanted() {
    try {
      const saved = (JSON.parse(localStorage.getItem("orbit.files") || "{}") || {})[this.folder()];
      if (typeof saved === "boolean") return saved;
    } catch {}
    return Boolean(this.filesOf(this.inTab()));
  }
  setFilesWanted(v) {
    let all = {};
    try { all = JSON.parse(localStorage.getItem("orbit.files") || "{}") || {}; } catch {}
    all[this.folder()] = Boolean(v);
    localStorage.setItem("orbit.files", JSON.stringify(all));
  }
  filesOf(tab) { return tab.find(isFiles); }
  toggleFiles(cx) {
    this.setFilesWanted(!this.filesWanted());
    if (!this.building) { this.builtAt = Date.now(); this.ensure(true, cx); } // else the 1500 ms check picks it up
    cx.notify();
  }

  // ── Dev team pane: opt-in per project; existing panes in restored tabs stay open until closed ──
  feedWanted() {
    try {
      const saved = (JSON.parse(localStorage.getItem("orbit.feed") || "{}") || {})[this.folder()];
      if (typeof saved === "boolean") return saved;
    } catch {}
    const t = this.inTab();
    return Boolean(this.feedOf(t) || this.headOf(t, "feed"));
  }
  setFeedWanted(v) {
    let all = {};
    try { all = JSON.parse(localStorage.getItem("orbit.feed") || "{}") || {}; } catch {}
    all[this.folder()] = Boolean(v);
    localStorage.setItem("orbit.feed", JSON.stringify(all));
  }
  toggleFeed(cx) {
    const next = !this.feedWanted();
    this.setFeedWanted(next);
    if (!next) {
      this.pick = this.feedPane = this.feedShows = null;
      delete this.live.shown;
    }
    if (!this.building) { this.builtAt = Date.now(); this.ensure(true, cx); } // else the 1500 ms check picks it up
    cx.notify();
  }

  // ── Board is its own tab. Only the cockpit owns the layout and the lead. ──
  openBoard(decisions = false, newTicket = false) {
    const space = this.space();
    if (!space || this.closed) return;
    const data = live.get(this.spaceId);
    if (!data) return;
    data.showDecisions = decisions;
    data.newTicketFolder = newTicket ? this.folder() : null;
    const pane = boardIn(space);
    if (pane) {
      data.openingBoard = null;
      return run("tab.select", { id: pane.tab });
    }
    // Ignore repeat clicks until Herdr publishes the new pane. Allow a retry if creation failed.
    if (Date.now() < data.openingBoard) return;
    data.openingBoard = Date.now() + 3000;
    run("tab.new", { space: space.id, mod: MOD, name: BOARD_TITLE,
      props: { space: space.id, folder: this.folder(), part: "board" } });
  }
  visibleBoard(space = this.space()) {
    if (window()?.visible === false) return;
    if (!space?.active) return;
    const tab = space.tabs.find(t => t.active);
    return tab && panes().find(p => p.tab === tab.id && isBoard(p, tab) && (!tab.zoomed || p.zoomed));
  }
  boardNeedsProject() {
    return !this.board || (this.boardFolder !== this.panelFolder() && !this.board.form && !this.board.decisionDraft && !this.board.saving);
  }
  // Only the full Board shows project capacity. A dev exit changes the hint without a ticket write.
  createBoard(root) {
    class ProjectBoard extends TicketsPart {
      header(t, seg, doneTip) {
        const row = super.header(t, seg, doneTip, { showTitle: false }); // navigation owns the title
        if (!this.limit) return row;
        return row.child(div().flex_none().text_size(11.5).text_color(t.dim)
          .tooltip("Each live dev uses one slot until it exits.")
          .child(`${slotLabel(this.used, this.limit)} · ${freeSlots(this.used, this.limit)}`));
      }
      activityBadge(t, ticket, live, compact) {
        if (this.limit && this.used >= this.limit && ticket.status === "todo" && ticket.assignee === "dev"
            && !ticket.paused_at && !ticket.waiting_on?.length && !TicketsPart.matchDev(ticket, live)
            && !(ticket.notify_lead && ticket.notify_queued === false)) {
          return div().text_size(11).text_color(t.ansi3).child("waiting for a dev slot")
            .tooltip("The lead rechecks ready tickets when a dev exits.");
        }
        return super.activityBadge(t, ticket, live, compact);
      }
    }
    return new ProjectBoard(root, { layout: "board" });
  }
  pollBoard(cx) {
    const board = this.board;
    board.poll(cx);
    const rev = shared("orbit.settings.rev") || 0;
    if (board.settingsRev === rev) return;
    board.settingsRev = rev;
    cx.spawn(async cx => {
      const saved = await this.readSettings(board.root).catch(() => null);
      if (this.closed || board !== this.board || board.settingsRev !== rev) return;
      board.tag = projectTag(saved);
      board.projectLimit = saved?.stateFile.projects?.[saved.stateKey]?.dev?.max_concurrent;
      cx.notify();
    });
  }
  syncBoard(cx, mount = false) {
    if (this.closed) return;
    const space = this.space();
    const pane = mount ? boardIn(space) : this.visibleBoard(space);
    if (!mount && !pane) return;
    const data = live.get(this.spaceId);
    if (data?.openingBoard && pane) data.openingBoard = null;
    const tab = pane && space.tabs.find(t => t.id === pane.tab);
    if (tab?.name === "Board") run("tab.rename", { id: tab.id, name: BOARD_TITLE });
    if (pane && pane.name !== BOARD_TITLE) run("pane.rename", { pane: pane.pane, name: BOARD_TITLE });
    if (this.boardNeedsProject()) {
      if (this.loadingBoard || (this.boardError && Date.now() < this.retryBoardAt)) return;
      const folder = this.panelFolder();
      this.loadingBoard = true;
      this.board?.close();
      this.board = this.boardError = null;
      cx.notify();
      cx.spawn(async cx => {
        let root;
        try {
          root = this.reviewState()?.files?.tickets?.root || (await projectWorktrees(folder))[0]?.path || folder;
          if (this.closed || folder !== this.panelFolder()) return;
          this.boardFolder = folder;
          this.board = this.createBoard(root);
          this.pollBoard(cx);
        } catch (e) {
          modFault(root, "board", e);
          this.boardError = String(e.message || e);
          this.retryBoardAt = Date.now() + 2000;
        } finally {
          this.loadingBoard = false;
          cx.notify();
        }
      });
      return;
    }
    const target = data?.awayTarget, board = this.board;
    // A Brief action can replace an inline confirmation just like a click on the Board.
    if (target && board.items && !board.saving && !board.form && this.boardFolder === target.folder
      && (!board.decisionDraft || (target.mode && !board.decisionModal))) {
      data.awayTarget = null;
      if (target.id.startsWith("D-")) {
        board.firstDecision = target.id;
        board.setView({ boardView: "decisions", showDecisions: true }, cx);
        const decision = board.decisions?.find(d => d.id === target.id && d.status === "open");
        if (target.mode && decision && decision.revision === target.revision) board.startDecision(target.mode, decision, cx);
      } else {
        const ticket = board.items.find(item => item.id === target.id);
        if (ticket) {
          if (board.view.boardView === "decisions") board.setView({ boardView: "board" }, cx);
          board.startForm(ticket, cx);
        } else {
          board.closeNotice = `${target.id} is no longer on this Board.`;
          cx.notify();
        }
      }
    }
    // Consume this once, even when switching to an existing draft. Never queue a second edit behind it.
    if (data?.newTicketFolder) {
      const folder = data.newTicketFolder;
      data.newTicketFolder = null;
      if (folder === this.boardFolder && folder === this.panelFolder() && !board.form && !board.decisionDraft && !board.saving) {
        if (board.view.boardView === "decisions") board.setView({ boardView: "board" }, cx);
        board.startForm(null, cx);
      }
    }
    if (data?.showDecisions) {
      data.showDecisions = false;
      this.board.setView({ boardView: "decisions", showDecisions: false }, cx);
    }
    this.pollBoard(cx);
    const sig = TicketsPart.devSig(this.devs(terminals()));
    if (sig !== this.boardSig) { this.boardSig = sig; cx.notify(); }
  }
  openRsi() {
    const space = this.space();
    if (!space || this.closed) return;
    const data = live.get(this.spaceId);
    if (!data) return;
    const pane = rsiIn(space);
    if (pane) {
      data.openingRsi = null;
      return run("tab.select", { id: pane.tab });
    }
    if (Date.now() < data.openingRsi) return;
    data.openingRsi = Date.now() + 3000;
    run("tab.new", { space: space.id, mod: MOD, name: RSI_TITLE,
      props: { space: space.id, folder: this.folder(), part: "rsi" } });
  }
  visibleRsi(space = this.space()) {
    if (window()?.visible === false) return;
    if (!space?.active) return;
    const tab = space.tabs.find(t => t.active);
    return tab && panes().find(p => p.tab === tab.id && isRsi(p, tab) && (!tab.zoomed || p.zoomed));
  }
  syncRsi(cx, mount = false) {
    if (this.closed) return;
    const space = this.space();
    const pane = mount ? rsiIn(space) : this.visibleRsi(space);
    if (!mount && !pane) return;
    const data = live.get(this.spaceId);
    if (data?.openingRsi && pane) data.openingRsi = null;
    if (pane && pane.name !== RSI_TITLE) run("pane.rename", { pane: pane.id, name: RSI_TITLE });
    const folder = this.panelFolder();
    if (!this.rsi || this.rsiFolder !== folder) {
      this.rsi?.close();
      this.rsiFolder = folder;
      this.rsi = new RsiPart(folder);
      this.rsi.poll(cx, true);
      cx.notify();
      return;
    }
    this.rsi.poll(cx);
  }
  renderRsi(t) {
    if (!this.rsi) return div().p(10).text_size(12).text_color(t.dim).child("Loading RSI workbench…");
    return v_flex().size_full().min_h(0).on_size_change((size, cx) => this.measureBar(size, cx))
      .child(this.navigation(t)).child(div().flex_1().min_h(0).child(this.rsi.render(t, this)));
  }
  rsiButton(t, compact) {
    const active = Boolean(this.rsi);
    const open = () => { if (!this.rsi) this.openRsi(); };
    return navTab(t, this, "orbit-rsi", "RSI", active, open, null,
      { icon: orbitIcon(t, "sparkle", active ? t.text : t.secondary), compact })
      .tooltip("Open Orbit RSI workbench · overnight self-improvement loops");
  }
  renderBoard(t) {
    // On return to a hidden tab, don't offer edits on the old project before the next timer tick.
    if (this.boardNeedsProject()) return div().p(10).text_size(12).text_color(this.boardError ? t.ansi1 : t.dim)
      .child(this.boardError || "Loading tickets…");
    const devs = this.devs(terminals());
    this.board.limit = awayLimit(this.board.projectLimit, live.get(this.spaceId)?.away);
    this.board.used = devs.length;
    const liveDevs = TicketsPart.liveDevs(this.board.root, devs, d => this.statusOf(d.address));
    const content = this.board.render(t, FilesPart.prototype.seg.bind(this.board), liveDevs);
    return v_flex().size_full().min_h(0).on_size_change((size, cx) => this.measureBar(size, cx))
      .child(this.navigation(t)).child(div().flex_1().min_h(0).child(content));
  }

  measureBar({ width }, cx) {
    this.measureWindow();
    if (width !== this.barWidth) { this.barWidth = width; cx.notify(); }
  }
  barSpace() {
    return this.barWidth ? this.barWidth / (settings().zoom || 1) : this.viewport?.width || 1440;
  }

  boardButton(t, compact) {
    const state = this.reviewState(), tickets = this.board || state?.files?.tickets;
    const count = tickets ? openCount(tickets) : state?.count ?? "…";
    const active = Boolean(this.board && this.board.view.boardView !== "decisions");
    const open = (_event, cx) => {
      if (!this.board) this.openBoard();
      else if (!active) this.board.setView({ boardView: "board" }, cx);
    };
    return navTab(t, this, "orbit-board", "Board", active, open, count,
      { icon: orbitIcon(t, "board", active ? t.text : t.secondary), compact })
      .tooltip(count === "!" ? "Cannot read tickets. Open Orbit Board" : "Open Orbit Board");
  }
  decisionButton(t, compact) {
    const state = this.reviewState(), tickets = this.board || state?.files?.tickets;
    const count = tickets ? decisionCount(tickets) : state?.decisions ?? 0;
    const active = this.board?.view.boardView === "decisions";
    const open = (_event, cx) => {
      if (!this.board) this.openBoard(true);
      else if (!active) this.board.setView({ boardView: "decisions", showDecisions: false }, cx);
    };
    return navTab(t, this, "orbit-decisions", "Decisions", active, open, count,
      { icon: orbitIcon(t, "choice", active ? t.text : t.secondary), compact, waiting: Boolean(count) })
      .tooltip(`To decide · ${count}\nOpen questions and unreviewed lead decisions on the Board`);
  }

  navigation(t, roles, bar = null) {
    const width = this.barSpace(), compact = width < 960, small = width < 720;
    const tabTitle = this.board ? BOARD_TITLE : this.rsi ? RSI_TITLE : TAB_NAME;
    const isSubTab = Boolean(this.board || this.rsi);
    const folder = this.boardFolder || this.rsiFolder || this.folder(), version = this.versionInfo();
    const tag = this.board ? this.board.tag : roles && this.projectFolder === folder && projectTag(this);
    const label = tag && tag !== "none" && projectTags[tag];
    const title = h_flex().id("orbit-title").gap(6).items_center().flex_none()
      .tooltip((version?.tip || tabTitle) + (label && width < 560 ? " · " + label : ""))
      .child(orbitMark(t, { size: 22 }))
      .when(!small, el => el.child(div().text_size(15).font_bold().child(tabTitle)));
    const left = h_flex().flex_1().min_w(0).gap(8).items_center().overflow_hidden().child(title)
      .when(width >= 560, el => el.child(h_flex().id("orbit-project").min_w(0).gap(6).items_center()
        .border_l_1().border_color(t.stroke).pl(8).tooltip(folder)
        .child(orbitIcon(t, "folder")).child(div().min_w(0).truncate().text_size(13).child(base(folder)))));
    if (label && width >= 560) {
      const color = tag === "work" ? t.doing : t.review;
      left.child(div().id("orbit-project-tag").flex_none().rounded(5).px(5).py(2)
        .text_size(11).font_semibold().bg(t.tile).text_color(color).border_1().border_color(color)
        .tooltip("Project tag · " + label).accessibility_label(label).child(compact ? label[0] : label));
    }
    if (bar?.branch && width >= 1040) {
      left.child(h_flex().id("orbit-branch").min_w(0).max_w(140).gap(4).pl(8).items_center()
        .border_l_1().border_color(t.stroke).tooltip(bar.branch)
        .child(orbitIcon(t, "git")).child(data(t, bar.branch, 11.5).min_w(0).truncate().text_color(t.secondary)));
    }
    const space = this.space(), overview = space && this.barIn(space);
    const tabs = h_flex().role("tab_list").flex_none().items_center()
      .child(navTab(t, this, "orbit-overview", "Overview", !isSubTab,
        overview ? () => run("tab.select", { id: overview.tab }) : null, null,
        { icon: orbitIcon(t, "overview", isSubTab ? t.secondary : t.text), compact }).tooltip("Overview · Lead terminal"))
      .child(this.boardButton(t, compact)).child(this.decisionButton(t, compact)).child(this.rsiButton(t, compact));
    const actions = h_flex().flex_1().min_w(0).gap(4).items_center().justify_end();
    if (!isSubTab && bar) {
      if (bar.notice) actions.child(div().id("orbit-notice").min_w(0).max_w(260).truncate()
        .text_size(12).text_color(bar.noticeColor).tooltip(bar.notice).cursor_pointer().on_click((_e, cx) => {
          if (bar.updateNotice) { updates.notice = null; redraw(); }
          else { this.notice = null; cx.notify(); }
        }).child(bar.noticeLabel));
      if (bar.updateNotice && !updates.failed && !bar.issue && engineIn(bar.lead)) {
        actions.child(this.actionButton(t, "orbit-update-restart", "Restart lead", "Restart when the lead is idle", cx => {
          if (this.restartLead(cx, "Orbit updated")) { updates.notice = null; redraw(); }
        }));
      }
      if (bar.outdated) actions.child(this.playbookMenu(t, compact));
      if (this.building) actions.child(badge(t, "Setting up…", t.doing));
      if (bar.lead?.program?.shell) {
        actions.child(this.actionButton(t, "orbit-start", bar.guarded ? "Start anyway" : "Start lead",
          bar.guarded ? "Start the lead in " + folder : roles ? this.leadSummary(roles.lead, bar.cx) : "Reload settings and try again",
          cx => { if (bar.guarded) this.notice = null; this.startLead(cx, bar.guarded ? folder : null); })
          .when(bar.guarded, btn => btn.text_color(t.attention).border_color(t.attention)));
      }
      const updateActive = Boolean(updates.busy || updates.latest || updates.checking
        || (updates.result && Date.now() - updates.result.at < CHECK_SHOWN_MS));
      if (updateActive) actions.child(this.updateButton(t));
      const away = this.live?.away;
      if (away && (awayActive(away) || !away.returned_at)) actions.child(this.awayButton(t, compact));
      const feedTip = "Dev team (" + bar.capacity + ") · Show or hide dev team pane";
      actions
        .child(this.actionButton(t, "orbit-new-ticket", compact ? "" : "New ticket", "New ticket on the Board",
          () => this.openBoard(false, true), "primary", orbitIcon(t, "plus", t.ink))
          .accessibility_label("New ticket").when(compact, btn => btn.w(buttonSize.height).px(0).gap(0)))
        .child(iconButton(t, this, "orbit-feed", orbitIcon(t, "team", this.feedWanted() ? t.action : t.secondary),
          feedTip, (_event, cx) => this.toggleFeed(cx))
          .when(this.feedWanted(), el => el.bg(t.selected).border_color(t.action)))
        .child(iconButton(t, this, "orbit-files", orbitIcon(t, "panel", this.filesWanted() ? t.action : t.secondary),
          "Side panel · Show or hide files and tickets", (_event, cx) => this.toggleFiles(cx))
          .when(this.filesWanted(), el => el.bg(t.selected).border_color(t.action)))
        .child(this.barMenu(t, roles, bar, version));
    } else {
      if (version) actions.child(data(t, version.short, 11).id("orbit-version").min_w(0).truncate()
        .max_w(Math.min(96, width * 0.12)).text_color(t.muted).tooltip(version.tip));
      actions.child(iconButton(t, this, "orbit-preferences", orbitIcon(t, "settings", t.text),
        "Settings", () => this.openSettings()));
    }
    return h_flex().id("orbit-navigation").flex_none().h(BAR).items_center().px(small ? 8 : 12)
      .gap(6).bg(t.panel).text_color(t.text).when(isSubTab, el => el.border_b_1().border_color(t.stroke))
      .child(left).child(tabs).child(actions.when(width < 1100, el => el.flex_none()))
      .when(width < 560, el => el.overflow_x_scrollbar());
  }

  // Keep the existing actions that only take cx while using Orbit controls.
  actionButton(t, id, label, tip, action, variant = "secondary", icon) {
    return button(t, this, id, label, action && ((_event, cx) => action(cx)), variant, icon).tooltip(tip);
  }

  // ── Drawing ──
  buttonFrame(t, id, tip, enabled, color) {
    return h_flex().id(id).h(buttonSize.small).px(buttonSize.smallPadding).flex_none().items_center().rounded(6).text_size(12)
      .border_1().border_color(color || t.border).text_color(color || (enabled ? t.foreground : t.dim)).tooltip(tip)
      .when(enabled, el => hover(t, el.cursor_pointer(), this, id, t.hover, 6));
  }
  btn(t, id, label, tip, action, color) {
    return this.buttonFrame(t, id, tip, Boolean(action), color)
      .when(Boolean(action), el => el.on_click((_e, cx) => action(cx))).child(label);
  }
  pill(t, label, color, tip) {
    return h_flex().min_w(40).px(6).h(18).items_center().rounded(5).text_size(11).border_1().border_color(color || t.border)
      .text_color(color || t.dim).when(Boolean(tip), (el) => el.tooltip(tip))
      .child(div().min_w(0).truncate().child(label));
  }
  meter(t, pct) {
    const p = Math.max(0, Math.min(100, pct || 0)), color = p > 85 ? t.ansi1 : p > 60 ? t.ansi3 : t.ansi2;
    return div().flex_none().w(46).h(6).rounded(3).bg(t.selected).child(div().h_full().rounded(3).w(Math.max(2, Math.round(46 * p / 100))).bg(color));
  }
  badgeTip(engine, reported) {
    return this.engineName(engine, reported);
  }
  placeLabel(t, place) {
    const { cwd, root, repo_name, branch, worktree } = place;
    const label = repo_name ? [repo_name, branch].filter(Boolean).join(" · ") : base(cwd);
    const tip = root && cwd && root !== cwd ? `${root}\n${cwd}` : root || cwd;
    return h_flex().min_w(0).overflow_hidden().items_center().gap(4).text_size(11.5).text_color(t.dim).tooltip(tip)
      .child(div().min_w(0).truncate().font_family(t.type?.data).text_ellipsis_middle().child(label))
      .when(Boolean(worktree), (el) => el.child(div().flex_none().text_size(10).px(4).rounded(4).bg(t.selected).child("worktree")));
  }

  render(cx) {
    // All copies follow Herdr on each render, including already open overlays.
    const reduced = live.get(this.spaceId)?.reducedMotion ?? (this.config?.reduced_motion === true);
    const t = orbitTheme(cx, reduced);
    return this.renderPart(t, cx).font_family(t.type.ui);
  }
  renderPart(t, cx) {
    if (this.unavailable) return h_flex().size_full().px(12).items_center().bg(t.background)
      .text_color(t.ansi3).text_size(12).child(this.unavailable);
    if (this.part === "launcher") {
      return h_flex().size_full().px(12).items_center().bg(t.background).text_color(t.dim).text_size(12)
        .gap(8).child(orbitMark(t, { compact: true }))
        .child(this.lost ? "Orbit: open it from the palette or the New tab menu while a space is shown." : "Opening Orbit…");
    }
    if (this.part === "head") return this.renderHead(t, cx);
    if (this.part === "inbox") return this.renderInbox(t);
    if (this.part === "exit") return this.renderExit(t);
    if (this.part === "away") return this.renderAway(t);
    if (this.part === "board") return this.renderBoard(t);
    if (this.part === "rsi") return this.renderRsi(t);
    if (this.filesFolder && this.filesFolder !== this.panelFolder() && this.sub.tickets?.form) {
      return v_flex().size_full().child(div().p(8).text_size(12).text_color(t.ansi3)
        .child(`Save or cancel the ticket in ${this.filesFolder} to switch projects.`))
        .child(div().flex_1().min_h(0).child(this.sub.render(t)));
    }
    if (this.sub) return this.sub.render(t);
    if (this.part === "settings") return this.renderSettings(t, cx);
    if (this.part === "loader") return div();
    return this.renderBar(t, cx);
  }

  updateButton(t, inMenu = false) {
    const compact = !inMenu && this.part !== "settings" && this.barSpace() < 1200;
    if (updates.busy) return badge(t, "Updating…", t.doing);
    const version = updates.latest;
    if (!version) {
      if (updates.checking) return badge(t, "Checking…", t.doing).tooltip("Looking for a newer Orbit release");
      const result = updates.result && Date.now() - updates.result.at < CHECK_SHOWN_MS ? updates.result : null;
      if (result) return badge(t, result.ok ? "✓ Up to date" : "Check failed", result.ok ? t.working : t.danger)
        .id("orbit-check").tooltip(result.tip);
      return this.actionButton(t, "orbit-check", compact ? "↻" : "Check for updates", "Check for updates",
        cx => checkNow(cx), "ghost").accessibility_label("Check for updates").text_color(t.secondary)
        .when(compact, el => el.w(buttonSize.height).px(0).text_size(buttonSize.icon));
    }
    const tip = (updates.releases || []).filter(r => r.new && r.entries.length)
      .map(r => [`v${r.version}`, ...r.entries.map(entry => `• ${entry}`)].join("\n")).join("\n\n");
    const label = `Update to v${version}`;
    return this.actionButton(t, "orbit-update", compact ? "↑" : label,
      [compact && label, tip || "Pull and reinstall Orbit"].filter(Boolean).join("\n"),
      cx => applyUpdate(cx, this.spaceId, version)).accessibility_label(label).border_color(t.action).text_color(t.action)
      .when(compact, el => el.w(buttonSize.height).px(0).text_size(buttonSize.icon));
  }

  versionInfo() {
    const current = updates.check?.current;
    const install = installation?.mode !== "link" && current && current !== installation?.version
      ? { version: current } : installation;
    if (!install?.version) return null;
    const { version, commit, dirty, mode } = install;
    const date = commitDate(install.commit_date);
    const label = `v${version}${commit ? ` · ${commit}` : ""}${dirty ? "*" : ""}`;
    return { short: `v${version}`, label, tip: [`Orbit ${label}`, date, mode && `${mode} install`].filter(Boolean).join(" · ") };
  }

  barPopover(t, id, makeTrigger, content) {
    const setOpen = (open, cx) => {
      if (!open && this.openBarMenu !== id) return;
      this.openBarMenu = open ? id : null;
      if (!open) this.morePage = null;
      cx.notify();
    };
    const open = this.openBarMenu === id;
    const trigger = makeTrigger((_event, cx) => setOpen(!open, cx)).when(open, el => el.bg(t.selected));
    const menu = Popover.new(id).anchor(id === "orbit-actions" ? "top_right" : "top_left")
      .trigger(trigger).open(open).on_open_change(setOpen);
    if (!open) return menu;
    const panel = v_flex().p(8).rounded(radius.panel).shadow_md().bg(t.panel)
      .font_family(t.type.ui).text_size(14).text_color(t.text).border_1().border_color(t.stroke);
    const list = menuList(id + "-options").w(192).gap(4);
    return menu.content(panel.child(content(list, cx => setOpen(false, cx))));
  }

  saveBarEdit(cx, folder, roles, lead) {
    // Serialize quick clicks so each change merges into the previous guarded write.
    const edits = this.barEdits ??= [];
    edits.push({ folder, roles, lead });
    if (edits.length > 1) return;
    cx.spawn(async cx => {
      while (edits.length) {
        const edit = edits[0];
        try {
          if (edit.folder === this.folder()) {
            await this.saveRoles({ lead: edit.lead }, edit.roles);
            if (edits[1]?.folder === this.folder()) edits[1].roles = this.roles();
          }
        } catch (e) { this.notice = String(e?.message ?? e); }
        edits.shift();
        cx.notify();
      }
    });
  }

  integrationMenu(t, roles, compact) {
    const current = INTEGRATIONS.find(i => i.value === roles?.lead.integration);
    const icon = orbitIcon(t, current?.icon ?? "shield", t[current?.color ?? "muted"]);
    if (!current) return this.actionButton(t, "orbit-integration", compact ? "" : "Integration",
      this.settingsError || "Loading settings…", null, "ghost", icon);
    const label = `Integration · ${current.label} ▾`;
    const trigger = toggle => popoverTrigger(t, this, "orbit-integration",
      compact ? label + "\n" + current.tip : current.tip, toggle, icon, compact ? null : label);
    const folder = this.folder();
    return this.barPopover(t, "orbit-integrations", trigger, (panel, close) => {
      panel.child(sectionLabel(t, "Integration").p(8));
      for (const { value, label, tip } of INTEGRATIONS) {
        const selected = current.value === value;
        panel.child(this.actionButton(t, `orbit-integration-${value}`, selected ? `✓ ${label}` : label, tip, cx => {
          close(cx);
          if (!selected) this.saveBarEdit(cx, folder, roles, { integration: value });
        }, "ghost").justify_start().when(selected, el => el.bg(t.tile).text_color(t.action)));
      }
      return panel;
    });
  }

  playbookMenu(t, compact) {
    const state = this.outdated;
    const version = v => v ? "v" + v : "unknown";
    const last = state.notified_at ? new Date(state.notified_at).toLocaleString() : "never";
    const reason = state.current ? "No acknowledgement for the installed playbook"
      : changedPlaybookCopy(state) || `Lead ${version(state.version)} → installed ${version(state.current_version)}`;
    const label = state.current ? "Lead hasn't read the playbook" : "Lead outdated";
    const tip = `${reason}\nLast notified: ${last}`;
    const trigger = toggle => popoverTrigger(t, this, "orbit-outdated", compact ? label + "\n" + tip : tip,
      toggle, orbitIcon(t, "choice", t.attention), compact ? null : label).text_color(t.attention).border_color(t.attention);
    return this.barPopover(t, "orbit-playbook", trigger, (panel, close) => panel
      .child(this.actionButton(t, "orbit-reread", "Tell it to re-read", "Remind the lead when idle.", cx => {
        close(cx);
        this.remindLead = state;
        this.nextLeadSync = 0;
      }))
      .child(this.actionButton(t, "orbit-lead-restart", "Restart lead", "Restart when the lead is idle.", cx => {
        close(cx);
        if (this.currentLead(state.target)) this.restartLead(cx, "Orbit updated");
      })));
  }

  // ── Exit: the dialog owns the preview, the pinned main copy owns shutdown ──
  openExit() {
    const bar = this.mine();
    if (!bar || this.exiting) return;
    this.live.exit = { main: this, tab: bar.tab, pane: bar.pane, root: this.project, folder: this.folder(),
      target: this.leadOf(this.inTab()) && this.owned.lead };
    openOverlay({ mod: MOD, kind: "dialog", width: this.viewport?.width < 620 ? 0.9 : 560, height: 0.6,
      props: { part: "exit", space: this.spaceId, pane: bar.pane } });
  }
  initExit(cx, P) {
    const request = live.get(this.spaceId)?.exit;
    if (!request || request.pane !== P.pane) return;
    this.exitRequest = request;
    cx.spawn(async cx => {
      try {
        const trees = await projectWorktrees(request.root);
        this.exitTrees = await Promise.all(trees.map(async w => {
          const git = (...args) => exec("env", ["LC_ALL=C", "git", ...READ, ...args], { cwd: w.path, timeout: 5000 });
          const changes = [];
          try {
            const status = await git("status", "--porcelain", "--untracked-files=normal");
            if (status.code !== 0) throw new Error();
            if (status.stdout) changes.push("uncommitted");
            if (w !== trees[0] && w.head !== trees[0].head) {
              const merged = await git("merge-base", "--is-ancestor", w.head, trees[0].head);
              if (merged.code === 1) changes.push("unmerged");
              else if (merged.code !== 0) throw new Error();
            }
          } catch { changes.push("could not check changes"); }
          return changes.length ? `${w.branch || w.path} · ${changes.join(" and ")}` : null;
        }));
        this.exitTrees = this.exitTrees.filter(Boolean);
      } catch { this.exitTrees = ["Could not check worktrees"]; }
      cx.notify();
    });
  }
  exitDevs(root) {
    // Display heuristics may use cwd for legacy cards. Shutdown requires an exact project label.
    return this.devs(terminals()).filter(d => d.labels[PROJECT] === root);
  }
  exitCurrent(req) {
    const bar = this.mine();
    if (req.changed || !bar || bar.tab !== req.tab || bar.pane !== req.pane || this.live.exit !== req
        || !req.root || this.project !== req.root || this.folder() !== req.folder) return false;
    const lead = this.leadOf(this.inTab());
    if (!lead) return !req.target;
    const term = terminals().find(t => t.address === lead.terminal);
    return req.target === this.owned.lead && term?.labels?.[ROLE] !== "dev" && this.leadFolder(term) === req.folder;
  }
  renderExit(t) {
    const req = this.exitRequest, main = req?.main, current = main?.exitCurrent(req);
    const overlay = props().overlay;
    const root = v_flex().size_full().min_h(0).bg(t.panel).text_color(t.text).text_size(14);
    const body = v_flex().id("exit-scroll").flex_1().min_h(0).overflow_y_scrollbar();
    const list = v_flex().flex_none().p(16).gap(8);
    const heading = (label, color = t.secondary) => list.child(div().font_semibold().text_color(color).child(label));
    const line = label => list.child(div().whitespace_normal().child(label));
    root.child(panelHeader(t, "Exit Orbit?", { branded: true,
      subtitle: req?.root || "" }));
    const busy = () => !main.ready || main.launching || main.restarting || main.recovering || main.building;
    if (!current) line("Project or panes changed. Cancel and open Exit again.");
    else {
      const term = terminals().find(t => t.address === req.target?.terminal);
      const devs = main.exitDevs(req.root);
      const running = term && !main.paneShell(main.leadOf(main.inTab()));
      if (running || devs.length) heading("Will stop", t.danger);
      if (running) line(`Lead · ${stateOf(term) || "unknown"}`);
      for (const dev of devs) line(numberedTitle(devNumber(dev, main.live.review?.cards),
        `${devSlug(dev) || dev.address} · ${stateOf(dev) || "starting"}`));
      if (!this.exitTrees) line("Checking worktrees…");
      else if (this.exitTrees.length) {
        heading("Worktrees kept");
        for (const label of this.exitTrees) line(label);
      }
      if (busy()) line("Waiting for the lead or layout to finish starting…");
      line("Close this project’s panes? Worktrees, tickets and settings stay.");
    }
    const confirm = () => {
      if (busy() || !main.exitCurrent(req)) return;
      main.exiting = true;
      main.ready = false; // suspend repairs, restarts, scans and delivery, including in-flight readiness checks
      main.restartPending = null;
      main.exitPending = req;
      closeOverlay(overlay);
    };
    return root.child(body.child(list)).child(h_flex().flex_none().items_center().gap(8).px(16).py(12)
      .border_t_1().border_color(t.border).child(div().flex_1())
      .child(this.actionButton(t, "exit-cancel", "Cancel", "Keep Orbit open", () => closeOverlay(overlay)))
      .child(this.actionButton(t, "exit-confirm", "Exit Orbit", "Stop this project and close its panes",
        current && !busy() && this.exitTrees ? confirm : null, "danger")));
  }
  async rememberExit(req, engine) {
    const { target } = req;
    let st = engine && await this.leadStatus(target.terminal);
    if (!st?.session_id || st.engine !== engine) {
      // The agent may already be back at the shell. Only transfer its own last pinned record.
      st = JSON.parse(await readTextFile(this.sessionPath()));
      if (st?.terminal !== target.terminal || st.created !== target.created || st.marker !== target.marker
          || st.folder !== req.folder || (engine && engine !== st.engine)) return;
    }
    if (this.exitCurrent(req)) await this.saveLeadSession(target, st, true);
  }
  async quitLead(req, engine, cx) {
    const { target } = req;
    const get = async () => {
      const r = await exec("hc", ["get", target.terminal, "--json"], { timeout: 1000 });
      if (r.code !== 0) throw new Error();
      const term = JSON.parse(r.stdout);
      if (!localTerminal(term) || term.address !== target.terminal || term.created_ms !== target.created
          || term.labels?.[ROLE] === "dev" || this.leadFolder(term) !== req.folder) {
        // Core can know about a replacement before panes() does. Do not close its tab or end its registry entry.
        req.changed = true;
        throw new Error();
      }
      return term;
    };
    const term = await get();
    if (!this.exitCurrent(req) || engineIn(this.leadOf(this.inTab())) !== engine
        || engineIn({ app: term.status?.app }) !== engine) throw new Error();
    // Same single interrupt as restart. Never send text or retry against a replacement process.
    const result = await hc(["keys", target.terminal, "ctrl+c", "ctrl+c"]);
    if (result.code !== 0) throw new Error();
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline) {
      await cx.sleep(100);
      if (this.verifiedShell(target, await get())) return;
    }
    throw new Error();
  }
  async exitProject(req, cx) {
    const failures = [];
    const attempt = async (label, action) => {
      try { await action(); } catch { failures.push(label); }
    };
    const { root, target } = req;
    const stopped = new Set();
    const stopDevs = () => Promise.all(this.exitDevs(root).map(dev => {
      if (stopped.has(dev.address)) return;
      stopped.add(dev.address);
      return attempt(devSlug(dev) || dev.address, async () => {
        const slug = dev.labels["orbit.slug"];
        if (!validDevSlug(slug) || !dev.labels[TASK] || dev.name !== devTerminalName(slug)) throw new Error();
        // stop rechecks role, project and full slug, addresses the verified terminal and updates doing tickets.
        const r = await exec("python3", [toolPath("orbit-dev"), "stop", "--", slug], { cwd: root, timeout: 15000 });
        if (r.code !== 0) throw new Error();
      });
    }));
    if (this.exitCurrent(req)) await stopDevs();
    if (target && this.exitCurrent(req)) {
      const engine = engineIn(this.leadOf(this.inTab()));
      await attempt("lead session", () => this.rememberExit(req, engine));
      if (engine) await attempt("graceful lead shutdown", () => this.quitLead(req, engine, cx));
      await attempt("lead registry", async () => {
        if (!this.exitCurrent(req)) throw new Error();
        const r = await tool("orbit-dev", ["_lead", "end", settingsDir(), root, engine || this.roles().lead.engine,
          target.terminal, String(target.created)], 5000);
        if (r.code !== 0) throw new Error();
      });
      if (this.exitCurrent(req)) await stopDevs(); // a busy lead may have launched one more while stopping
    }
    // No persistent CI daemon. The main copy owns the scan and CI timers. Preserve pending queue entries.
    if (this.exitCurrent(req)) await attempt("Files watcher", () => this.live.review?.files?.cancelWatch());
    await attempt("Orbit tab", async () => {
      if (!this.exitCurrent(req)) throw new Error();
      const tab = this.inTab(), lead = this.leadOf(tab), feed = this.feedOf(tab);
      const ours = tab.filter(p => p.pane === req.pane || p === lead || p === feed || isHead(p) || isFiles(p));
      if (ours.length === tab.length) run("tab.close", { id: req.tab, confirmed: true });
      else {
        // Never let tab.close end a terminal the user split in alongside Orbit.
        for (const p of ours) if (p.pane !== req.pane) {
          await attempt(p.name || p.pane, () => {
            if (this.inTab().some(q => q.pane === p.pane && q.terminal === p.terminal))
              run("pane.close", { pane: p.pane });
          });
          await cx.sleep(100);
        }
        if (this.mine()?.pane !== req.pane) throw new Error();
        run("pane.close", { pane: req.pane });
      }
    });
    if (failures.includes("Orbit tab")) {
      this.exiting = false;
      this.ready = true;
      cx.notify();
    }
    if (failures.length) notify({ title: "Orbit exit incomplete", icon: orbitMarkPath, level: "warning", timeout: 12000,
      body: `Could not finish: ${failures.join(", ")}` });
  }

  barMenu(t, roles, bar, version) {
    const trigger = toggle => popoverTrigger(t, this, "orbit-more", "Orbit menu · Integration, Decisions, Settings, Layout and Exit",
      toggle, div().text_size(18).child("⋯"));
    const folder = this.folder();
    return this.barPopover(t, "orbit-actions", trigger, (panel, close) => {
      if (this.morePage === "decisions" && roles) {
        const id = "orbit-lead-decisions";
        const width = Math.max(0, Math.min(288, (this.viewport?.width || 800) - 24));
        const columns = Math.max(1, Math.floor((width - 22) / 7));
        const line = new RegExp(`.{1,${columns}}(?:\\s|$)|.{${columns}}`, "gmu");
        const tip = text => (text.match(line) || []).map(s => s.trimEnd()).join("\n");
        const checked = LEAD_DECISIONS.filter(d => decisionEnabled(roles.lead, d.key));
        const current = DECISION_PRESETS.find(p => LEAD_DECISIONS.every(d => p.enabled(d.key) === checked.includes(d)));
        const save = (cx, decisions) => this.saveBarEdit(cx, folder, roles, { decisions });
        panel.w(Math.max(0, width - 16)).p(4).gap(6).text_size(12.5)
          .child(h_flex().items_center().gap(6)
            .child(this.actionButton(t, "orbit-decisions-back", "← Back", "Back to menu", cx => {
              this.morePage = null; cx.notify();
            }, "ghost"))
            .child(sectionLabel(t, "Lead decisions")));
        const presets = h_flex().gap(4).flex_none().min_w(0).flex_wrap();
        for (const preset of DECISION_PRESETS) {
          const selected = current === preset;
          const apply = cx => save(cx, Object.fromEntries(LEAD_DECISIONS.map(d => [d.key, preset.enabled(d.key)])));
          const text = div().min_w(0).whitespace_normal().child((selected ? "✓ " : "") + preset.label);
          presets.child(this.actionButton(t, "orbit-" + presetId(preset), text, tip(preset.tip), apply)
            .px(6).min_w(0).max_w("100%").h_auto().min_h(buttonSize.small).aria_selected(selected)
            .when(selected, el => el.bg(t.selected).text_color(t.action).border_color(t.action))
            .when(preset.label === "Free", el => el.text_color(t.attention).border_color(t.attention)));
        }
        panel.child(presets);
        const list = v_flex().id(id + "-list").flex_none().min_w(0).gap(2);
        for (const sensitive of [false, true]) {
          list.child(div().flex_none().min_w(0).whitespace_normal().pt(4).pb(2)
            .font_semibold().text_color(sensitive ? t.attention : t.text)
            .child(sensitive ? "Sensitive" : "The lead decides alone"));
          for (const d of LEAD_DECISIONS) {
            if (Boolean(d.sensitive) !== sensitive) continue;
            const row = id + "-" + d.key;
            list.child(div().id(row + "-row").flex_none().min_w(0).whitespace_normal()
              .py(3).px(4).rounded(radius.action).hover(s => s.bg(t.hover)).tooltip(tip(d.tip))
              .child(toggle(t, row, d.label, checked.includes(d), (value, cx) => save(cx, { [d.key]: value }))));
          }
        }
        return panel.child(list).child(div().flex_none().min_w(0).whitespace_normal().pt(2).text_size(11).text_color(t.dim)
          .child("Within your request only. Each choice is recorded."));
      }
      panel.w(232).gap(4);
      const currentInt = INTEGRATIONS.find(i => i.value === roles?.lead.integration);
      if (currentInt) {
        panel.child(sectionLabel(t, "Integration").px(6).pt(2));
        const seg = h_flex().gap(4).px(2);
        for (const { value, label, tip } of INTEGRATIONS) {
          const selected = currentInt.value === value;
          seg.child(this.actionButton(t, "orbit-integration-" + value, label, tip, cx => {
            if (!selected) this.saveBarEdit(cx, folder, roles, { integration: value });
          }, "ghost").flex_1().justify_center().aria_selected(selected)
            .when(selected, el => el.bg(t.selected).text_color(t.action).border_color(t.action)));
        }
        panel.child(seg);
      }
      if (roles) {
        const checked = LEAD_DECISIONS.filter(d => decisionEnabled(roles.lead, d.key));
        const current = DECISION_PRESETS.find(p => LEAD_DECISIONS.every(d => p.enabled(d.key) === checked.includes(d)));
        const summary = current?.label ?? `${checked.length}/${LEAD_DECISIONS.length}`;
        const decisionsTip = checked.length
          ? checked.map(d => `${d.label} (${d.key})`).join(", ")
          : "Ask before deciding";
        panel.child(this.actionButton(t, "orbit-lead-decisions", `Decisions · ${summary} ›`,
          decisionsTip, cx => { this.morePage = "decisions"; cx.notify(); },
          "ghost", orbitIcon(t, "layers")).justify_start()
          .when(checked.some(d => d.sensitive), el => el.text_color(t.attention).border_color(t.attention)));
      }
      const away = this.live?.away;
      const awayInBar = Boolean(away && (awayActive(away) || !away.returned_at));
      const updateInBar = Boolean(updates.busy || updates.latest || updates.checking
        || (updates.result && Date.now() - updates.result.at < CHECK_SHOWN_MS));
      panel.child(div().h(1).my(2).bg(t.divider))
        .when(!awayInBar, el => el.child(this.awayButton(t, false).justify_start()))
        .child(this.actionButton(t, "orbit-dev-slots", bar?.limit ? slotLabel(bar.used, bar.limit) : bar?.connected || "0 devs",
          `${bar?.capacity || "0 devs"} · Change Max concurrent devs in Settings`, cx => { close(cx); this.openSettings(); },
          "ghost", div().size(8).rounded_full().bg(bar?.used ? t.working : t.muted)).justify_start().text_color(t.secondary))
        .when(!updateInBar, el => el.child(this.updateButton(t, true).justify_start()))
        .child(div().h(1).my(2).bg(t.divider))
        .child(this.actionButton(t, "orbit-settings", "Settings", "Models, effort and changelog.", cx => {
          close(cx);
          this.openSettings();
        }, "ghost").justify_start())
        .child(this.actionButton(t, "orbit-layout", "Layout", "Recreate missing panes and set the sizes again.", cx => {
          close(cx);
          this.ensure(true, cx);
        }, "ghost").justify_start())
        .child(this.actionButton(t, "orbit-exit", "Exit",
          "Close the lead, devs and panes of this project. Keeps worktrees, tickets and settings.", cx => {
            close(cx);
            this.openExit();
          }, "danger").justify_start());
      if (version) panel.child(data(t, version.short, 11).id("orbit-version").px(6).pt(2).text_color(t.muted).tooltip(version.tip));
      return panel;
    });
  }

  renderBar(t, cx) {
    if (this.exiting) return h_flex().size_full().items_center().px(12).text_color(t.ansi3).child("Exiting Orbit…");
    if (this.building ? !this.building.expired : this.barAlone()) return this.renderLoader(t);
    const tab = this.inTab(), lead = this.leadOf(tab);
    // The pane list can still be incomplete while the window is hidden.
    if (!this.building && !this.builtAt && !lead && !this.legacyIssue && window()?.visible === false)
      return this.renderLoader(t);
    // No bottom border: Herdr's pane divider is already the line under the bar (two lines 2 px apart otherwise).
    const root = v_flex().id("orbit-bar").size_full().bg(t.backdrop).text_color(t.text)
      .on_size_change((size, cx) => this.measureBar(size, cx));
    const roles = this.ready && !this.settingsError ? this.roles() : null;
    const issue = this.settingsError || this.toolError || (this.statusMissing && `Cannot run orbit-status. Check python3 and ${toolPath("orbit-status")}`);
    const guarded = this.needsConsent() && lead?.program?.shell;
    const updateNotice = updates.space === this.spaceId && updates.notice;
    const notice = updateNotice || issue || (guarded ? outsideGit : this.notice);
    const noticeColor = updateNotice ? (updates.failed ? t.danger : t.working) : issue ? t.danger : t.attention;
    const limit = awayLimit(roles?.dev.max_concurrent, this.live?.away);
    const used = this.devs(terminals()).length;
    const connected = `${used} dev${used === 1 ? "" : "s"} connected`;
    const capacity = limit ? `${slotLabel(used, limit)} · ${freeSlots(used, limit)}` : connected;
    const noticeLabel = notice === unverified ? "Panes not verified · ⋯ → Layout" : notice;
    const outdated = this.outdated && this.outdated.target === this.owned.lead && engineIn(lead);
    const place = this.live?.batch?.status?.[lead?.terminal]?.place;
    const branch = place?.repo && place.repo === this.project && place.branch;
    return root.child(this.navigation(t, roles, {
      cx, lead, issue, guarded, updateNotice, notice, noticeColor, noticeLabel,
      limit, used, connected, capacity, outdated, branch,
    }));
  }

  // Match the exact instance just like the Board. Keep a report with its own ticket,
  // even when a dev has several assignments or the slug was reused.
  devWork(dev, cards, running) {
    const slug = running ? dev.labels?.["orbit.slug"] : devSlug(dev);
    const matches = item => TicketsPart.matchDev(item, running)?.address === dev.address;
    const report = cards?.progress?.[slug];
    const progress = report && (!running || matches(report)) ? report : null;
    const tasks = cards?.tasks?.filter(matches) || [];
    const ticket = (progress && tasks.find(item => ["doing", "blocked"].includes(item.status)
      && item.progress === progress.pct && item.at === progress.at))
      || tasks.find(item => item.status !== "review") || tasks[0];
    return { ticket, progress: progress || (ticket?.status === "review" && ticketProgress(ticket)) };
  }

  renderDevs(t, devs, status, team, roles, cx) {
    const root = v_flex().id("orbit-devs").size_full().min_h(0).overflow_hidden()
      .bg(t.panel).text_color(t.text).text_size(12).child(team);
    const addr = this.shownDev();
    const cards = this.reviewState()?.cards;
    const running = cards?.root && TicketsPart.liveDevs(cards.root, devs, d => status?.[d.address]);
    const draw = (dev, opened, taken) => this.devBanner(t, dev, status?.[dev.address], roles, opened,
      this.devWork(dev, cards, running), cx, taken);
    if (addr) {
      // Keep Back available until the feed detaches, even if the terminal just exited.
      const dev = devs.find(d => d.address === addr) || { address: addr, state: "exited" };
      return root.child(v_flex().p(8).child(draw(dev, true)));
    }
    const reviews = (cards?.reviews || []).filter(item => item.kind === "investigation" || item.ci
      || !TicketsPart.matchDev(item, running));
    const pending = (cards?.tasks || []).filter(item => item.pending && !TicketsPart.matchDev(item, running));
    // A disconnected local session is display-only. Never add it to the live count or attach its terminal.
    const disconnected = terminals().filter(d => d.state === "disconnected" && !d.machine && d.address && !d.address.includes("/")
      && d.labels?.[ROLE] === "dev" && d.labels[PROJECT] && d.labels[PROJECT] === cards?.root && d.labels["orbit.slug"]);
    const m = live.get(this.spaceId)?.away;
    const showReturn = m && !awayActive(m) && !m.returned_at;
    const filter = this.teamFilter;
    const visible = filter ? devs.filter(dev => devEngine(dev, status?.[dev.address]) === filter) : devs;
    const attached = new Set(panes().map(p => p.terminal));
    const list = v_flex().id("orbit-dev-list").flex_1().min_h(0).overflow_y_scrollbar()
      .p(this.denseTeam ? 8 : 12).gap(8)
      .on_size_change(({ height }, cx) => {
        const dense = height / (settings().zoom || 1) < 590;
        if (this.denseTeam !== dense) { this.denseTeam = dense; cx.notify(); }
      });
    if (showReturn) list.child(this.returnCard(t, m));
    if (!visible.length && (filter || (!showReturn && !reviews.length && !pending.length))) {
      list.child(filter ? emptyState(t, "No live dev on " + this.engineName(filter), "Choose another engine or clear the filter.",
        this.btn(t, "orbit-all-devs", "Show all", "Clear the engine filter", cx => { this.teamFilter = null; cx.notify(); }))
        : emptyState(t, "No dev running.", "Enter a first goal in the Tech lead terminal to get started."));
    }
    for (const dev of visible) list.child(draw(dev, false, attached.has(dev.address)));
    if (!filter) {
      for (const review of reviews) list.child(this.ticketCard(t, review, TicketsPart.matchDev(review, running),
        cards.tasks?.find(task => task.id === review.id)));
      for (const task of pending) {
        const lost = disconnected.find(d => d.labels["orbit.slug"] === task.dev
          && (!task.dev_instance || task.dev_instance === d.labels["orbit.instance"]));
        list.child(this.ticketCard(t, task, null, lost ? { ...task, pending: "disconnected", engine: devEngine(lost) } : task));
      }
    }
    return root.child(list);
  }

  ticketCard(t, review, terminal, task) {
    const { id, title, branch, dev_number, dev } = review;
    const number = terminal?.number ?? TicketsPart.devNumber(dev_number);
    const history = !terminal && number;
    const last = history && `last: Dev #${number}${dev ? " · " + dev : ""}`;
    const state = task?.pending || "review";
    const key = `orbit-review-${id}`;
    const selected = branch && this.reviewState()?.cards?.selectedBranch === branch;
    const root = card(t, selected).id(key).flex_none().gap(4).px(12).py(8);
    if (branch) hover(t, root.cursor_pointer(), this, key, t.hover, 12)
      .tooltip([`${id} · ${title}`, last, `Show ${branch} in Files`].filter(Boolean).join("\n")).on_click(() => this.pickReview(branch));
    const engine = terminal?.engine || task?.engine;
    const caption = engine ? this.paneEngine(engine) : branch || dev || "Dev";
    root.child(bannerLine().child(agentTile(t, number, 32, { engine, caption, history }).when(last, el => el.tooltip(last)))
      .child(div().flex_1()).child(statusPill(t, state).bg(t.panel).when(task?.waiting || task?.queueTip, el => el.tooltip(task.waiting || task.queueTip))))
      .child(this.taskLine(t, id, title, this.project, dev, id, (history ? "Last " : "") + numberedTitle(number, id)));
    const progress = ["doing", "blocked", "review"].includes(task?.status) && ticketProgress(task);
    if (progress) root.child(this.devProgress(t, progress, state));
    if (review.kind === "investigation") root.child(TicketsPart.reportActions(t, this, this.folder(), review, cx => this.pollDevCards(cx)));
    else if (review.ci) root.child(TicketsPart.ciBadge(t, review, "dev"));
    return root;
  }

  taskLine(t, id, title, project, slug, key, label) {
    return bannerLine().when(id, el => el.child(data(t, id).flex_none().text_color(t.muted)))
      .child(div().flex_1().min_w(0).truncate().text_size(t.type.control).font_semibold().tooltip(title).child(title))
      .when(project && validDevSlug(slug), el => el.child(this.notesButton(t, project, slug, key, label)));
  }

  paneEngine(engine, reported) {
    return this.engineName(engine, reported);
  }

  // ── Dev Team header: the single Pi-Bolt engine ──
  teamEngines(roles, devs = [], status = {}) {
    const members = devs.filter((d) => devEngine(d, status?.[d.address]) === "pi-bolt");
    return [{ key: "pi-bolt", allowed: true, default: true, count: members.length, members,
      installed: this.engines?.find(e => e.key === "pi-bolt")?.installed !== false }];
  }
  // Preview the settings a new dev starts with.
  teamModel(key, roles, cx) {
    const agent = roles.dev.agents?.[key] || {};
    const model = concrete(agent.model), effort = concrete(agent.effort);
    const defaults = !model || !effort ? modelDefaults(cx) : {};
    const tag = modelTag(key, model || defaultChoice(defaults.model), effort || defaultChoice(defaults.effort));
    return `Model and thinking: ${tag}`;
  }
  teamTip(a) {
    const lines = [`${this.engineName(a.key)} · ${a.default ? "Default for new devs" : "Allowed for new devs"}`];
    if (!a.installed) lines.push("Not installed");
    const cards = this.reviewState()?.cards;
    lines.push(a.count ? `Running now: ${a.count} dev${a.count === 1 ? "" : "s"} (${(a.members || []).map((d) => devShort(d, cards)).join(", ")})`
      : "No dev running on it");
    if (a.model) lines.push(a.model);
    return lines.join("\n");
  }
  teamBadge(t, a) {
    const active = this.teamFilter === a.key;
    return chip(t, this.engineName(a.key), active).id("orbit-filter-" + a.key).h(20).py(0).px(6).flex().items_center()
      .text_size(11).max_w(160).cursor_pointer().hover(s => s.bg(t.hover))
      .child(engineIcon(t, a.key, 14))
      .when(a.count > 0, el => el.child(data(t, a.count, 11).pl(4)))
      .tooltip(this.teamTip(a) + (active ? "\nShow all devs" : ""))
      .on_click((_event, cx) => { this.teamFilter = active ? null : a.key; cx.notify(); });
  }
  teamHead(t, root, roles, devs, pub, cx) {
    const counts = devCounts(devs, awayLimit(roles?.dev.max_concurrent, live.get(this.spaceId)?.away));
    const row = panelHeader(t, HEAD.feed, { compact: true, icon: paneIcon(t, "team") })
      .w_full().child(countPill(t, counts.label).py(1).whitespace_nowrap().tooltip(counts.tip));
    if (!roles) return root.child(row.child(this.pill(t, "—")));
    const agents = this.teamEngines(roles, devs, pub.status).map((a) => ({
      ...a, model: this.teamModel(a.key, roles, cx),
    }));
    const groups = h_flex().id("orbit-engine-filters").min_w(0).overflow_x_scroll().gap(8).items_center()
      .children(agents.map((a) => this.teamBadge(t, a)));
    if (this.stacked !== false) return root.child(row.child(div().flex_1()))
      .child(metricsLine().child(groups));
    return root.child(row.child(groups.flex_1()));
  }
  devProgress(t, { pct, at }, state) {
    const age = ago(at), color = statusPillColor(t, state);
    return h_flex().flex_1().min_w(68).items_center().gap(8)
      .when(Boolean(age), el => el.tooltip(age === "now" ? "Reported <1 min ago" : `Reported ${age}`))
      .child(div().flex_1().child(progressBar(t, pct, color)))
      .child(data(t, pct + "%").flex_none().text_color(color));
  }

  // Live fields win. Before the first report, preview this role's settings.
  sessionLabels(cx, engine, st, settings) {
    const preview = settings;
    const reported = concrete(st?.model_label) || concrete(st?.model);
    const model = reported || concrete(st?.model_default) || concrete(preview?.model);
    const effort = concrete(st?.effort) || concrete(preview?.effort);
    const defaults = (!model || !effort) ? modelDefaults(cx) : {};
    const origin = source => ({ config: "Pi-Bolt config", settings: "Pi-Bolt config",
      last_session: "Last session" })[source] || "Engine default";
    const modelSource = concrete(st?.model) || (reported && reported !== st?.model_default) ? "Session status"
      : concrete(st?.model_default) ? "Engine default" : model ? "Orbit settings" : origin(defaults.modelSource);
    const effortSource = concrete(st?.effort) ? "Session status"
      : effort ? "Orbit settings" : origin(defaults.effortSource);
    return { ...(st ?? {}), engine: engine || "pi-bolt", model_label: model || defaults.model || "Default",
      effort: effort || defaults.effort || "Default", modelSource, effortSource };
  }

  devBanner(t, dev, st, roles, opened, { ticket, progress } = {}, cx, taken = false) {
    const width = Math.min((this.headW ?? Infinity) - (opened ? 40 : 48), CARD_W);
    const engine = devEngine(dev, st);
    const cards = this.reviewState()?.cards, number = devNumber(dev, cards);
    const title = devLabel(dev, cards), slug = devSlug(dev);
    const state = paneStatus(stateOf(dev) || st?.state, st, ticket, dev.state);
    const key = `orbit-dev-${dev.address}`;
    const selected = opened || (slug && cards?.selectedBranch === "orbit/" + slug);
    const dense = this.denseTeam && !opened;
    const root = card(t, selected).id(key).flex_none().px(12).py(8).gap(4).text_size(12)
      .when(dense, el => el.py(4).gap(2).line_height("16px"));
    const age = devAge(dev);
    const tip = [title, age && `Time since start: ${age}`, taken ? "Already open in its own pane" : "Show terminal"];
    if (!opened && !taken) hover(t, root.cursor_pointer(), this, key, t.hover, 12).on_click(() => this.pickDev(dev.address));
    if (!opened) root.tooltip(tip.filter(Boolean).join("\n"));
    const caption = engine ? this.paneEngine(engine, st?.engine_name) : "Dev";
    const engineTip = engine && this.badgeTip(engine, st?.engine_name);
    const identity = agentTile(t, number, dense ? 32 : 36, { engine, caption }).when(engineTip, el => el.tooltip(engineTip));
    root.child(bannerLine().child(identity).child(div().flex_1())
      .child(statusPill(t, state).bg(t.panel).when(ticket?.waiting, el => el.tooltip(ticket.waiting))));
    root.child(this.taskLine(t, ticket?.id, ticket?.title || dev.labels?.[TASK] || dev.name || dev.address,
      dev.labels?.[PROJECT], dev.labels?.["orbit.slug"], dev.address, title));
    const row = bannerLine();
    if (opened) row.child(this.btn(t, "orbit-back", "← Devs", "Back to all devs", () => this.pickDev(null)));
    else row.child(div().min_w(0).truncate().text_color(t.secondary).font_semibold()
      .child(taken ? "Terminal open" : number ? `Dev ${String(number).padStart(2, "0")} terminal ↗` : "Show terminal ↗"));
    if (slug) row.child(data(t, slug, 11).min_w(0).truncate().text_color(t.muted).tooltip(st?.place?.cwd || dev.cwd || slug));
    if (progress) row.child(this.devProgress(t, progress, state));
    if (age) row.child(data(t, age, 11).flex_none().text_color(t.muted).tooltip("Time since start"));
    const settings = roles?.dev.agents?.[engine];
    this.finishBanner(t, root, row, "dev", this.sessionLabels(cx, engine, st && { ...st, state }, settings), width);
    return root;
  }

  renderHead(t, cx) {
    const slot = props()?.slot === "feed" ? "feed" : "lead", team = slot === "feed";
    const pub = live.get(this.space()?.id)?.batch || {};
    const roles = this.ready && !this.settingsError ? this.roles() : null;
    const devs = team ? this.devs(terminals()) : null;
    let st = team ? null : pub.status?.[pub.lead];
    const root = paneBanner(t, `orbit-head-${slot}`, this.stacked !== false)
      .on_size_change((size, cx) => {
        // GPUI measures in window pixels, but sizes the contents in logical pixels.
        const zoom = settings().zoom || 1;
        const width = size.width / zoom, two = size.height / zoom >= 45;
        if (Math.abs((this.headW ?? -100) - width) > 8 || two !== this.stacked) {
          this.headW = width; this.stacked = two; cx.notify();
        }
      });
    if (team) return this.renderDevs(t, devs, pub.status, this.teamHead(t, root, roles, devs, pub, cx), roles, cx);
    const engine = st?.engine || roles?.lead.engine;
    const name = engine && this.paneEngine(engine, st?.engine_name);
    const row = panelHeader(t, HEAD.lead, { compact: true, icon: paneIcon(t, "lead"), subtitle: name && "· " + name }).w_full()
      .when(engine, el => el.tooltip(this.badgeTip(engine, st?.engine_name)));
    if (st) {
      const session = terminals().find(term => term.address === pub.lead);
      const state = paneStatus(stateOf(session) || st.state, st, null, session?.state);
      st = { ...st, state };
      row.child(statusPill(t, state, state === "blocked" ? "Needs you" : null).py(1).gap(4));
    } else if (this.ready) row.child(div().text_color(t.muted).truncate().child("Waiting for the lead's first status…"));
    const place = this.project && st?.place?.repo !== this.project && live.get(this.spaceId)?.folder
      ? { cwd: this.project } : st?.place;
    if (place?.cwd && (this.headW ?? Infinity) >= 240) row.child(this.placeLabel(t, place).flex_1());
    if (fullEngine(engine)) st = this.sessionLabels(cx, engine, st, roles?.lead.engine === engine ? roles.lead : null);
    const header = this.finishBanner(t, root, row, slot, st);
    const data = live.get(this.spaceId), brief = data?.brief;
    if (!brief) return header;
    const navigate = (id, mode, revision) => {
      if (data.brief !== brief) return;
      data.awayTarget = { folder: this.folder(), id, mode, revision };
      this.openBoard();
    };
    const cards = data.review?.cards, teamDevs = this.devs(terminals());
    const running = cards?.root && TicketsPart.liveDevs(cards.root, teamDevs);
    const teamStates = teamDevs.map(dev => {
      const { ticket } = this.devWork(dev, cards, running), status = pub.status?.[dev.address];
      const number = devNumber(dev, cards), engine = devEngine(dev, status);
      const label = number ? `Dev ${String(number).padStart(2, "0")}` : devShort(dev, cards);
      return { label, engine, name: engine && this.paneEngine(engine, status?.engine_name),
        state: paneStatus(stateOf(dev) || status?.state, status, ticket, dev.state) };
    });
    return v_flex().size_full().bg(t.panel).text_color(t.text).font_family(t.type.ui)
      .child(header)
      .child(renderBrief(t, this, brief, teamStates, data.message, navigate, commitDate));
  }

  // On one line the identity can shrink, but the limits and controls must stay in view.
  finishBanner(t, root, row, slot, st, width = this.headW ?? Infinity) {
    const controls = line => line.when(slot === "lead", el => el.child(this.leadTabs(t)));
    if (!st) return root.child(controls(row.child(div().flex_1())));
    const stacked = slot === "dev" || this.stacked !== false;
    if (st.dropped_args) {
      const message = launcherWarning(st.dropped_args);
      const warning = div().min_w(0).flex_1().truncate().text_color(t.attention).tooltip(message).child(message);
      if (!stacked) return root.child(controls(bannerLine().child(warning)));
      if (slot === "lead") return root.child(controls(row)).child(metricsLine().child(warning));
      root.child(bannerLine().child(warning));
    }
    const line = stacked ? row : bannerLine().child(row.overflow_hidden());
    const figures = slot === "dev" ? bannerLine() : stacked ? metricsLine() : line;
    const ctx = st.context || {};
    const pct = ctx.percent ?? (ctx.used && ctx.window ? (100 * ctx.used) / ctx.window : null);
    // Leave room for a readable identity before adding optional details.
    const budget = stacked ? width : width - 310;
    const w = budget;
    const model = st.model_label || st.model;
    if (model && w >= 80) {
      const effort = st.effort;
      const label = modelTag("pi-bolt", model, effort, w < 150);
      const tip = [`Model: ${model} · ${st.modelSource}`];
      if (effort) tip.push(`Thinking: ${effort} · ${st.effortSource}`);
      figures.child(this.pill(t, label, t.secondary, tip.join("\n")));
    }
    figures.when(pct != null && w >= 150, (el) => el.child(h_flex().flex_none().gap(4).items_center().tooltip(`Context: ${tok(ctx.used)} / ${tok(ctx.window)} tokens`)
        .child(this.meter(t, pct)).child(div().text_color(t.dim).child(`${Math.round(pct)}%`))))
      .when(st.cost_usd != null && budget >= 440, (el) => el.child(div().flex_none().text_color(t.dim)
        .tooltip("Session cost, as Pi-Bolt reports it").child(money(st.cost_usd))))
      .when(Boolean(st.tokens?.total) && budget >= 640, (el) => el.child(div().flex_none().text_color(t.dim)
        .tooltip(`Session tokens: input ${tok(st.tokens.input)} (cached ${tok(st.tokens.cached)}), output ${tok(st.tokens.output)}`).child(`${tok(st.tokens.total)} tok`)));
    if (slot !== "dev") controls(line.when(stacked && !st.place?.cwd, el => el.child(div().flex_1())));
    return root.child(line).when(stacked, (el) => el.child(figures));
  }
  gear(t, slot) {
    return h_flex().id(`orbit-gear-${slot}`).flex_none().size(buttonSize.small).items_center().justify_center().rounded(5).cursor_pointer().text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).tooltip("Settings")
      .on_click(() => this.openSettings())
      .child("⚙");
  }

  settingsSelect(t, role, field, R, choices, change, disabled = false, blocked = () => false, tip = "") {
    const id = `s-${role}-${field}`, menu = this.menus[id], open = !disabled && this.openSelect === id;
    const selected = Math.max(0, choices.findIndex(a => a.value === (R[field] || "")));
    const current = choices[selected], highlighted = choices.findIndex(a => a.value === menu.value);
    const active = highlighted < 0 ? selected : highlighted;
    const toggle = (show, cx) => {
      if (disabled) return;
      this.openSelect = show ? id : null;
      if (show) {
        menu.value = current.value;
        menu.scroll.scroll_to_item(selected);
        menu.list.focus();
      } else menu.trigger.focus();
      cx.notify();
    };
    const choose = (a, cx) => { if (!disabled && !blocked(a)) { change(a.value); toggle(false, cx); } };
    const restricted = blocked(current);
    const trigger = h_flex().id(`${id}-trigger`).track_focus(menu.trigger).tab_stop(!disabled)
      .w_full().min_w(0).h(buttonSize.height).px(buttonSize.padding).gap(buttonSize.gap).items_center().rounded(radius.action).border_1()
      .border_color(open || menu.trigger.is_focused() ? t.accent : t.border)
      .when(disabled, el => el.opacity(0.55))
      .when(!disabled, el => el.cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { cx.stop_propagation(); toggle(!open, cx); }))
      .tooltip(disabled || restricted ? tip : `${current.label} · ${current.tip}`)
      .child(div().flex_1().min_w(0).truncate().child(restricted ? choices[0].label : current.label))
      .child(div().flex_none().text_color(t.dim).child("▾"));
    const popup = Popup.new(`${id}-popup`, trigger).w_full().min_w(0).anchor("bottom_left");
    if (open) {
      const rowHeight = 50;
      const list = menuList(`${id}-list`, Math.min(choices.length, 4), rowHeight)
        .w_full().role("list_box").track_focus(menu.list).track_scroll(menu.scroll)
        .on_key_down((e, cx) => {
          if (e.key !== "up" && e.key !== "down") return;
          cx.stop_propagation();
          const step = e.key === "up" ? -1 : 1;
          let index = active;
          // The engine default is always selectable.
          do { index = (index + step + choices.length) % choices.length; }
          while (index !== active && blocked(choices[index]));
          menu.value = choices[index].value;
          menu.scroll.scroll_to_item(index);
          cx.notify();
        });
      choices.forEach((a, i) => list.child(v_flex().id(`${id}-${i}`).role("list_box_option").aria_selected(i === selected)
        .flex_none().h(rowHeight).px(8).justify_center().rounded(5).disabled(blocked(a)).tooltip(blocked(a) ? tip : `${a.label} · ${a.tip}`)
        .when(i === active, (el) => el.aria_active_descendant().bg(t.selected))
        .when(blocked(a), el => el.opacity(0.5))
        .when(!blocked(a), el => el.cursor_pointer().hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => { cx.stop_propagation(); choose(a, cx); }))
        .child(div().truncate().text_color(i === selected ? t.accent : t.foreground).child(a.label))
        .child(div().truncate().text_size(11).text_color(t.dim).child(a.tip))));
      const width = (this.sw || 372) / (settings().zoom || 1);
      popup.content(v_flex().w(Math.min(340, width - 32)).p(8).rounded(radius.panel).shadow_md()
        .bg(t.popover ?? t.background).border_1().border_color(t.border)
        .on_scroll_wheel((_e, cx) => cx.stop_propagation())
        .on_mouse_down_out((_e, cx) => toggle(false, cx)).child(list));
    }
    const select = Select.new(id).accessibility_label(`${role} ${field}`).disabled(disabled).open(open)
      .track_focus(menu.trigger).content_focus_handle(menu.list)
      .on_open_change(toggle).on_confirm((_e, cx) => choose(choices[active], cx)).child(popup);
    return v_flex().id(`${id}-field`).w_full().min_w(0).max_w(360).gap(4).child(select)
      .when(restricted, el => el.child(div().text_size(11.5).text_color(t.dim).tooltip(`${current.tip} · ${tip}`)
        .child(`Saved choice ${current.label} is unavailable. Using the default.`)));
  }

  refreshIssues(cx, check, periodic = false) {
    const root = this.project;
    if (!root || this.projectFolder !== this.folder()) return;
    cx.spawn(async cx => {
      try {
        const prefs = await issuePrefs(root);
        if (root !== this.project) return;
        if (this.part === "settings") {
          this.issueSaved = prefs.enabled === true;
          this.issueStatus = prefs.status;
          cx.notify();
        }
        if (!check || prefs.enabled !== true || ((periodic || this.part === "main") && Date.now() < nextIssueCheck)) return;
        nextIssueCheck = Date.now() + 15 * 60 * 1000;
        cx.spawn(async () => { try { await issueTool("_check", "--root", root); } catch {} }, { owner: null });
      } catch {
        this.issueStatus = "Cannot read Auto issue settings";
        cx.notify();
      }
    });
  }

  autoIssue(t) {
    const checked = this.issueDraft ?? this.issueSaved ?? false;
    const status = checked !== this.issueSaved && this.issueSaved != null
      ? checked ? "Enable on save" : "Clear queue on save"
      : this.issueStatus || (checked ? "Checking GitHub…" : "Off");
    const tip = "For this project only. Posts public issues to kanniep/herdr-orbit from your GitHub account. "
      + "Includes versions, OS, engine, command, error type and Orbit stack frames or a filtered lead description. "
      + "Turning off clears this project’s pending reports.";
    return h_flex().id("s-issue-row").items_center().gap(10).flex_wrap().tooltip(tip)
      .child(this.devCheckbox(t, "s-auto-issue", "Auto issue", checked, value => { this.issueDraft = value; }, this.issueSaved == null))
      .child(div().text_size(13).text_color(status.startsWith("Active") ? t.working :
        /^(Paused|Temporary)/.test(status) ? t.attention : t.muted).child(status));
  }

  devCheckbox(t, id, label, checked, change, disabled = false, compact = false) {
    return Checkbox.new(id).accessibility_label(label).checked(checked).disabled(disabled)
      .on_change((value, cx) => { if (!disabled) change(value, cx); cx.notify(); })
      .child(h_flex().gap(8).items_center().when(!disabled, el => el.cursor_pointer())
        .child(h_flex().flex_none().size(16).rounded(4).border_1().border_color(checked ? t.action : t.muted)
          .items_center().justify_center().when(checked, (el) => el.bg(t.primary).text_color(t.ink).child("✓")))
        .when(!compact, el => el.child(div().min_w(0).child(label))));
  }

  disclosure(t, id, label, open, toggle) {
    return div().id(id).role("button").flex_none().py(3).rounded(4).text_size(12).text_color(t.dim)
      .cursor_pointer().hover(s => s.bg(t.hover).text_color(t.foreground))
      .on_click((_e, cx) => { toggle(!open); cx.notify(); }).child(`${label} ${open ? "▾" : "▸"}`);
  }

  agentIcon(t, { key, name }, size) {
    return h_flex().flex_none().size(size).items_center().justify_center().rounded(4).bg(t.selected)
      .text_color(this.engineTint(t, key)).font_semibold().child(name.slice(0, 1).toUpperCase());
  }
  renderChangelog(t, root) {
    const list = v_flex().p(16).gap(8);
    if (!updates.releases?.length) list.child(div().text_color(t.dim)
      .child(updates.loading ? "Loading…" : "No release notes available."));
    const releases = updates.releases || [];
    const installed = releases.findIndex(release => release.installed);
    for (const [i, release] of releases.entries()) {
      if (installed >= 0 && i === installed + 1) {
        list.child(this.disclosure(t, "s-older", `Older releases (${releases.length - i})`, this.showOlder,
          value => { this.showOlder = value; }));
        if (!this.showOlder) break;
      }
      const heading = h_flex().gap(8).items_center()
        .child(div().font_semibold().child(`v${release.version}`))
        .child(div().text_color(t.dim).child(release.date));
      if (release.installed) heading.child(badge(t, "installed", t.action));
      if (release.new) heading.child(badge(t, "new", t.working));
      const block = card(t).gap(8).child(heading);
      for (const entry of release.entries) block.child(div().child(`• ${entry}`));
      list.child(block);
    }
    root.child(div().id("s-releases").flex_1().min_h(0).overflow_y_scrollbar().child(list));
    const notice = updates.space === this.spaceId && updates.notice;
    root.child(h_flex().flex_none().px(16).py(10).gap(8).items_center()
      .border_t_1().border_color(t.border)
      .child(div().flex_1().min_w(0).truncate().text_color(updates.failed ? t.ansi1 : t.ansi2)
        .when(Boolean(notice), (el) => el.tooltip(notice).child(notice)))
      .child(this.updateButton(t)));
    return root;
  }
  applyAccent(value, cx, position) {
    const color = position ? accentHex(position) : parseAccent(value);
    this.invalidAccent = !color;
    if (color) {
      this.accentPosition = position || accentHSV(color, this.accentPosition);
      this.accentColor = color;
      if (position && this.accentInput.value() !== color) this.accentInput.set_value(color);
      // Keep pointer previews local. Publishing also invalidates palettes in every other view.
      if (!this.accentDrag && color !== shared(accentKey)) setShared(accentKey, color);
    }
    cx.notify();
  }

  accentPopup(t) {
    const open = Boolean(this.pickerOpen);
    const toggle = (show, cx) => {
      if (this.accentDrag) return;
      this.pickerOpen = show;
      this.orbitFocus.get(show ? "s-accent-field" : "s-accent-picker").focus();
      cx.notify();
    };
    const trigger = popoverTrigger(t, this, "s-accent-picker", "Pick color, current accent " + this.accentColor,
      (_e, cx) => toggle(!open, cx), div().size(18).rounded(5).bg(this.accentColor).border_1().border_color(t.muted), "Pick color")
      .bg(t.tile).border_color(open ? t.action : t.input);
    const menu = Popover.new("s-accent-popup").anchor("top_left").trigger(trigger).open(open)
      .track_focus(this.orbitFocus.get("s-accent-field")).on_open_change(toggle);
    if (!open) return menu;
    const zoom = settings().zoom || 1;
    return menu.content(accentPicker(t, this, cx => toggle(false, cx),
      (this.sw || 400) / zoom, (this.sh || 280) / zoom));
  }

  accentRow(t) {
    const swatches = presets.map(([name, color]) => {
      const selected = color === this.accentColor, first = color === defaultAccent;
      const label = name + (first ? " (default)" : "");
      const dot = div().size(16).rounded_full().bg(color).flex_none();
      return button(t, this, "s-accent-" + name, first ? "Default" : "", (_e, cx) => {
        this.applyAccent(color, cx, accentHSV(color));
      }, "ghost", dot).px(5).gap(first ? 5 : 0).aria_selected(selected).accessibility_label(label)
        .tooltip(label + " · " + color).when(selected, el => el.bg(t.selected).border_color(t.action));
    });
    return h_flex().flex_wrap().items_center().gap(8)
      .child(div().child("Accent color"))
      .child(h_flex().items_center().flex_wrap().gap(4).children(swatches))
      .child(this.accentPopup(t))
      .child(h_flex().id("s-accent-hex").w(92).h(32).px(8).items_center().gap(6).rounded(radius.action)
        .border_1().border_color(this.invalidAccent ? t.danger : t.input).bg(t.tile).cursor_text()
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .child(Input.new(this.accentInput).h_full().flex_1().min_w(0).font_family(t.type.data)
          .text_size(13).text_color(t.text).accessibility_label("Custom accent hex color")))
      .child(div().text_size(12).text_color(this.invalidAccent ? t.danger : t.muted)
        .child(this.invalidAccent ? "Use #RRGGBB. Kept " + this.accentColor + "." : "Applies immediately to all projects."));
  }

  renderSettings(t, cx) {
    const P = props() || {}, version = this.versionInfo();
    const root = v_flex().id("orbit-settings").size_full().min_h(0).overflow_hidden().bg(t.panel).text_color(t.text).text_size(t.type.control)
      .on_size_change((s, cx) => {
        if (Math.abs((this.sw || 0) - s.width) > 4 || Math.abs((this.sh || 0) - s.height) > 4) {
          this.sw = s.width; this.sh = s.height; cx.notify();
        }
      });
    root.child(h_flex().id("s-head").flex_none().h(56).px(16).gap(8).items_center().border_b_1().border_color(t.divider)
      .child(orbitMark(t))
      .child(h_flex().role("tab_list").flex_none().gap(4)
        .child(navTab(t, this, "s-settings", "Settings", !this.showChangelog, (_e, cx) => {
          this.showChangelog = false;
          cx.notify();
        }).tooltip("Lead and dev settings"))
        .child(navTab(t, this, "s-changelog", "Changelog", Boolean(this.showChangelog), (_e, cx) => {
          this.showChangelog = true;
          if (!updates.loading && !updates.releases?.length) cx.spawn(loadChangelog, { owner: null });
          cx.notify();
        }).tooltip("Orbit releases and updates")))
      .when(Boolean(version), el => el.child(data(t, version.label, 12).min_w(0).truncate().text_color(t.muted).tooltip(version.tip)))
      .child(div().flex_1().min_w(0).truncate().text_color(t.secondary).tooltip(this.folder()).child(`· ${base(this.folder())}`))
      .child(iconButton(t, this, "s-close", orbitIcon(t, "close"), "Close without saving", () => closeOverlay(P.overlay))));
    if (this.showChangelog) return this.renderChangelog(t, root);
    if (!this.ready) return root.child(div().p(16).text_color(t.dim).child("Loading…"));
    if (this.settingsError) return root.child(div().p(16).text_color(t.ansi1).child(this.settingsError));
    const accentRow = this.accentRow(t);
    const D = this.draft, { dev, lead } = D, wide = this.sw >= 1040, stacked = (this.sw || 0) < 680;
    this.syncModelChoices(cx, D);
    const choice = (id, label, on, click, tip, caution = false) => h_flex().id(id).role("button").aria_selected(on).flex_none().max_w_full().items_center()
      .cursor_pointer().rounded(radius.action).hover(s => s.bg(t.hover)).tooltip(tip || label)
      .on_click((_e, cx) => { click(); cx.notify(); })
      .child(chip(t, label, on).max_w_full().truncate().px(buttonSize.smallPadding).py(0)
        .h(buttonSize.height).flex().items_center()
        .bg(on ? t.action + "14" : t.panel).hover(s => s.bg(t.hover))
        .when(caution,
          el => el.text_color(t.attention)));
    const line = (label, items) => h_flex().gap(8).items_start()
      .child(h_flex().w(84).h(buttonSize.height).flex_none().items_center().text_color(t.secondary).child(label))
      .child(h_flex().flex_1().min_w(0).flex_wrap().gap(4).children(items));
    const note = text => div().text_size(13).text_color(t.muted).whitespace_normal().child(text);
    const fullSettings = (panel, role, R) => {
      const engine = "pi-bolt";
      const defaults = modelDefaults(cx);
      const catalog = this.catalogs.get(engine) || { loading: true, models: [], efforts: [] };
      const pinned = (this.config.models?.[engine] || []).filter(validText);
      const picker = modelPicker(engine, R, catalog, defaults, pinned);
      const { selected, levels, level, fallback, chooseEffort } = picker;
      const reset = "Use the engine default";
      return panel
        .child(line("Model", [this.modelSelect(t, role, picker, defaults, pinned)]))
        .child(note(modelNote(engine, catalog, selected)))
        .child(line("Thinking", [effortSlider(t, this, role, "Thinking", levels, level,
          selected && !levels.length ? "Not adjustable" : defaultChoice(fallback), chooseEffort, reset)]));
    };
    const panel = title => card(t).gap(8)
      .child(div().text_size(19).font_semibold().child(title));
    const leadPanel = fullSettings(panel("Tech lead").when(wide, el => el.w(426).flex_none())
      .child(note("Engine: Pi-Bolt")), "lead", lead)
      .child(sectionLabel(t, "Integration").pt(8).border_t_1().border_color(t.stroke))
      .child(h_flex().flex_wrap().gap(4).children(INTEGRATIONS.map(({ value, label, tip }) =>
        choice(`s-lead-integration-${value}`, label, lead.integration === value, () => { lead.integration = value; }, tip, value === "push"))))
      .child(note(INTEGRATIONS.find(i => i.value === lead.integration).tip))
      .child(note(DECISIONS_HINT).text_color(t.foreground))
      .child(sectionLabel(t, "Automation").pt(8).border_t_1().border_color(t.stroke))
      .child(toggle(t, "s-lead-watch", "Wake on events", lead.watch !== false,
        value => { lead.watch = value; }))
      .child(note("When idle, the lead checks dev updates and ready tickets even if this tab is hidden. Each wake starts a Pi-Bolt turn."))
      .child(toggle(t, "s-lead-ci", "Follow GitHub CI", lead.follow_ci === true,
        value => { lead.follow_ci = value; }, lead.watch === false))
      .child(note(lead.watch === false ? "Enable Wake on events to follow GitHub CI."
        : "Use signed-in gh to check pushed commits every 2 min for up to 24 h. Failures wake the lead."));
    const row = this.engines.find(e => e.key === this.selectedAgent);
    const devPanel = panel("Dev team").when(wide, el => el.flex_1())
      .child(note("Devs use these settings at their next start."))
      .child(h_flex().items_center().gap(8).flex_wrap()
        .child(div().child("Max concurrent devs"))
        .child(div().id("s-dev-max-concurrent").w(88).h(32).px(8).flex().items_center()
          .rounded(radius.action).border_1().border_color(t.input).bg(t.panel).cursor_text()
          .tooltip("Each live dev uses one slot until it exits. Lowering the limit keeps current devs running.")
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .child(Input.new(this.devLimitInput).h_full().w_full().text_size(12.5).text_color(t.foreground)))
        .child(note("Across all agents. Leave empty for no limit.")))
      .child(fullSettings(v_flex().gap(8).child(h_flex().gap(6).items_center()
        .child(this.agentIcon(t, row, 20))
        .child(div().flex_1().min_w(0).truncate().font_semibold().child(row.name))
        .child(this.pill(t, "Full support", t.dim, "Model, effort, session status and context")
          .flex_none())
        .child(div().text_size(11.5).text_color(t.dim).child(row.installed ? "installed" : "not installed"))), "dev", dev.agents["pi-bolt"]));
    const save = (restart) => (cx) => {
      cx.spawn(async (cx) => {
        try {
          const value = this.devLimitInput.value().trim();
          if (value && (!/^\d+$/.test(value) || !validDevLimit(Number(value))))
            throw new Error("Max concurrent devs must be a positive whole number or empty.");
          dev.max_concurrent = value ? Number(value) : undefined;
          await this.saveRoles(D);
          if (this.issueDraft != null && this.issueDraft !== this.issueSaved) {
            const result = await issueTool("_set", this.issueDraft ? "on" : "off", "--root", this.project);
            if (result.code !== 0) throw new Error("Could not save Auto issue.");
          }
          if (restart) setShared("orbit.restart", { space: (props() || {}).space, folder: this.folder(), at: Date.now() });
          closeOverlay((props() || {}).overlay);
        } catch (e) { this.error = String(e?.message ?? e); cx.notify(); }
      });
    };
    const layout = this.chrome || { busy: true };
    const layoutLabel = layout.confirm ? "Confirm switch" : layout.enabled ? "Refresh" : "Turn on";
    const source = `“${layout.source}”`;
    const effect = "Adds the Orbit mark to Herdr tabs and pane headers.";
    const detail = layout.missing ? `Your original layout ${source} was deleted. Turn off to switch to Herdr’s main layout.`
      : layout.message || (layout.busy ? "Checking Herdr layout…"
        : !layout.enabled ? `${effect} Herdr switches all spaces to a copy of your current layout ${source}. Turn off to restore it.`
        : !layout.selected ? `Another layout is active. Turn off to remove the unused copy of ${source} without switching layouts.`
        : layout.confirm ? `${effect} Herdr switches all spaces to a fresh copy of your original layout ${source}. Turn off to restore it.`
        : `${effect} ${layout.stale ? "The copy is out of date. " : ""}Refresh to copy changes from ${source}. Turn off to restore the original.`);
    const layoutRow = h_flex().flex_wrap().gap(8).items_center()
      .child(div().child("Orbit layout"))
      .child(div().flex_1().min_w(210).child(note(detail))
        .when(layout.tabsOnly, el => el.child(note("Tabs only: your pane header is customised."))))
      .when(!layout.busy && !layout.missing && (layout.enabled ? layout.selected : !layout.message), el =>
        el.child(this.actionButton(t, "s-layout", layoutLabel, layoutLabel, cx => {
          if (layout.confirm) layoutAction(this, cx, layout.enabled ? "refresh" : "enable");
          else { layout.confirm = true; layout.message = null; cx.notify(); }
        })))
      .when(layout.enabled || layout.confirm, el => el.child(this.actionButton(t, "s-layout-off",
        layout.confirm ? "Cancel" : layout.missing ? "Turn off to main" : "Turn off", "Orbit layout", cx => {
          if (layout.confirm) { layout.confirm = false; cx.notify(); }
          else layoutAction(this, cx, layout.missing ? "disable-main" : "disable");
        })));
    const restartNote = "Restart tries to resume the same Pi-Bolt session. A failed resume starts a new conversation.";
    const batch = live.get(this.spaceId)?.batch;
    const warnings = new Set();
    for (const [addr, st] of Object.entries(batch?.status || {})) {
      if (st?.dropped_args) warnings.add(`${addr === batch.lead ? "Lead" : "Dev"} · ${launcherWarning(st.dropped_args)}`);
    }
    return root
      .child(div().id("s-body").flex_1().min_h(0).overflow_y_scrollbar()
        .child(v_flex().p(16).gap(12)
          .child(h_flex().items_center().gap(8).flex_wrap()
            .child(div().child("Project tag"))
            .children(Object.entries(projectTags).map(([key, label]) =>
              button(t, this, "s-tag-" + key, label, (_e, cx) => { this.tagDraft = key; cx.notify(); }, "ghost")
                .aria_selected(this.tagDraft === key)
                .when(this.tagDraft === key, el => el.bg(t.selected).border_color(t.action).text_color(t.action)))))
          .child(this.autoIssue(t))
          .child(accentRow)
          .child(layoutRow)
          .child(wide ? h_flex().items_start().gap(12).child(leadPanel).child(devPanel)
            : v_flex().gap(12).child(devPanel).child(leadPanel))))
      .child(h_flex().id("s-foot").flex_none().px(16).py(10).gap(8).items_center().flex_wrap().border_t_1().border_color(t.border)
        .child(v_flex().id("s-error").flex_1().min_w(210)
          .children([...warnings].map(message => note(message).text_color(t.attention)))
          .child(this.error ? div().text_color(t.ansi1).child(this.error) : note(restartNote)))
        .child(this.actionButton(t, "s-cancel", "Cancel", "Close without saving", () => closeOverlay(P.overlay)))
        .child(this.actionButton(t, "s-save", "Save", "Save and keep the lead running", save(false), "primary"))
        .child(this.actionButton(t, "s-apply", "Save and restart lead", "Save, then restart the lead with these settings", save(true))
          .text_color(t.attention).border_color(t.attention)));
  }
}
